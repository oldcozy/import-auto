"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, pddApi, type QrLoginState } from "../../lib/api";
import Spinner, { Working } from "../../components/Spinner";

// 핀둬둬 로그인: 노트북 화면의 QR을 휴대폰에서 보고 핀둬둬 앱으로 승인한다(backend/app/agent/qr_login.py).
// 어머니가 혼자 자기 휴대폰 한 대로 한다(2026-12-31 사용자, 이슈 #81). 관리자용 글은 서버가 관리자에게만 준다.
// QR은 이 화면의 메모리에만 있고, 바뀌거나 만료되거나 화면을 나가면 지운다.

const BUSY_POLL_MS = 2000;
const NEXT_POLL_MS = 1000; // 새 그림을 기다리는 동안. 나오면 바로 받는다
const SAVE_MIN_S = 35; // 저장해서 핀둬둬 앱에서 고를 만큼 남았을 때만 [이미지 저장]을 켠다. QR은 60초쯤만 산다(2026-12-31 실제)
const NEXT_GAP_S = 10; // 그림의 시간이 끝난 뒤 새 그림이 나올 때까지
const SETTLE_MS = 8000; // 앱에서 돌아온 뒤 이만큼은 로그인됐는지 확인하는 중으로 본다(연결기가 알아채는 데 몇 초 걸린다)
const RETRY_MS = 10000; // 처음 불러오기가 실패했을 때

const MANUAL_TEXT: Record<string, string> = {
  chooser: "로그인 방법을 고르는 화면이에요.",
  sms: "문자 인증 화면이 나왔어요.",
  puzzle: "퍼즐 맞추기 화면이 나왔어요.",
  password: "QR 없이 비밀번호를 넣는 화면이에요.",
};

/** QR 둘레에 흰 여백을 넣은 PNG. 여백이 없으면 스캔이 잘 안 되고, 어두운 화면에서는 더 그렇다. */
async function withMargin(blob: Blob): Promise<Blob> {
  const bitmap = await createImageBitmap(blob);
  const margin = Math.round(bitmap.width * 0.12);
  const canvas = document.createElement("canvas");
  canvas.width = bitmap.width + margin * 2;
  canvas.height = bitmap.height + margin * 2;
  const ctx = canvas.getContext("2d");
  if (!ctx) return blob;
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(bitmap, margin, margin);
  return new Promise((resolve) => canvas.toBlob((b) => resolve(b ?? blob), "image/png"));
}

/** 저장했으면(내려받기를 시작했으면) true */
async function saveImage(blob: Blob): Promise<boolean> {
  const file = new File([blob], "pdd-login.png", { type: "image/png" });
  // 아이폰은 내려받으면 사진첩이 아니라 파일 앱에 들어간다. 공유 창의 [이미지 저장]을 쓴다
  if (/iPhone|iPad|iPod/.test(navigator.userAgent) && navigator.canShare?.({ files: [file] })) {
    return navigator.share({ files: [file] }).then(
      () => true,
      () => false, // 창을 그냥 닫은 경우
    );
  }
  const url = URL.createObjectURL(file);
  const a = document.createElement("a");
  a.href = url;
  a.download = file.name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}

// 저장한 그림의 번호. 핀둬둬 앱에 다녀오는 사이 휴대폰이 이 화면을 새로 열어도 남게 탭에 적어 둔다(그림은 적지 않는다)
const SAVED_KEY = "pdd-login-saved";

function readSaved() {
  try {
    return sessionStorage.getItem(SAVED_KEY) ?? "";
  } catch {
    return "";
  }
}

function writeSaved(id: string) {
  try {
    if (id) sessionStorage.setItem(SAVED_KEY, id);
    else sessionStorage.removeItem(SAVED_KEY);
  } catch {
    /* 못 적어도 이 화면이 열려 있는 동안은 안다 */
  }
}

/** 휴대폰 한 대로 하는 순서. 앱의 스캔 화면은 아직 못 봐서 단추 이름 대신 자리와 모양으로 말한다. */
function Steps({ saved, isAdmin }: { saved: boolean; isAdmin: boolean }) {
  return (
    <section className="section">
      <h2>이 휴대폰으로 하는 순서</h2>
      <ol className="qr-steps">
        <li className={saved ? "done" : "next"}>위의 [이미지 저장]을 누르세요.{saved && " (했어요)"}</li>
        <li className={saved ? "next" : ""}>핀둬둬 앱을 여세요.</li>
        <li>오른쪽 위 카메라 그림을 누르세요.</li>
        <li>스캔 화면에서 사진첩을 눌러, 저장한 그림을 고르세요.</li>
        <li>승인을 누르세요.</li>
        <li>이 화면으로 돌아오세요.</li>
      </ol>
      <p className="card-sub">
        사진첩이 안 보이면 다른 휴대폰이나 컴퓨터에 이 화면을 띄워 찍어 주세요.{!isAdmin && " 없으면 아들에게 말해 주세요."}
      </p>
      <p className="card-sub">다 쓴 그림은 사진첩에서 지워 주세요.</p>
      <details className="more plain">
        <summary>휴대폰이 두 대일 때</summary>
        <p className="card-sub">다른 휴대폰이나 컴퓨터에 이 화면을 띄우고, 원래 쓰던 휴대폰의 핀둬둬 앱으로 그림을 찍으세요.</p>
      </details>
    </section>
  );
}

/** [이미지 저장] 자리에 대신 보이는 글. 그림을 쓸 시간이 모자라거나 새 그림을 기다릴 때 */
function waitText(imageLeft: number, left: number, savedNow: boolean) {
  if (savedNow) return `저장한 그림은 ${imageLeft}초 뒤에 바뀌어요.`;
  // 작업이 곧 끝나 새 그림이 와도 저장할 시간이 없다
  if (left - imageLeft < SAVE_MIN_S + NEXT_GAP_S) return `시간이 거의 끝났어요. ${left}초 뒤에 [QR 보기]를 다시 눌러 주세요.`;
  return imageLeft > 0 ? `곧 새 그림이 나와요. ${imageLeft}초만 기다려 주세요.` : "새 그림이 곧 나와요.";
}

/** 어머니에게 보이는 'QR이 안 나올 때'. 까닭과 노트북에서 할 일은 관리자에게만 알린다. */
function NoQr({ view }: { view: QrLoginState }) {
  if (view.unsure) {
    return (
      <div className="notice warn" role="status">
        <p>로그인이 됐는지 확인하지 못했어요. [QR 보기]를 다시 눌러 주세요.</p>
      </div>
    );
  }
  const waiting = view.left > 0;
  return (
    <div className="notice warn" role="status">
      <p>
        <strong>지금은 QR이 안 나와요.</strong> {view.told ? "아들에게 알렸어요." : !waiting && "아들에게 말해 주세요."}
      </p>
      {waiting && <p>{view.told ? "QR이 나오면 여기에 바로 보여요." : "조금 더 찾아보고 있어요."}</p>}
    </div>
  );
}

export default function PddLoginPage() {
  const [view, setView] = useState<QrLoginState | null>(null);
  const [readAt, setReadAt] = useState(0);
  const [now, setNow] = useState(0);
  const [qr, setQr] = useState<{ id: string; url: string; blob: Blob } | null>(null);
  const [saved, setSaved] = useState(""); // 저장한 그림의 번호(image_id)
  const [busy, setBusy] = useState(false);
  const [again, setAgain] = useState(false); // 직접 하는 동안 [QR 보기]를 다시 눌렀다
  const [card, setCard] = useState(false); // QR 자리를 보인다. 그림이 바뀌는 동안에도 두어 화면이 흔들리지 않게 한다
  const [backAt, setBackAt] = useState(0); // 핀둬둬 앱 등에 다녀와 이 화면이 다시 보인 때
  const [error, setError] = useState("");
  const [denied, setDenied] = useState(false);
  const [hidden, setHidden] = useState(false);
  const alive = useRef(true);

  const remember = useCallback((id: string) => {
    writeSaved(id);
    setSaved(id);
  }, []);

  const show = useCallback((v: QrLoginState) => {
    if (!alive.current) return;
    if (!["loading", "qr", "expired"].includes(v.state)) remember(""); // 저장한 그림을 쓸 일이 끝났다
    setCard((was) => v.state === "qr" || (was && v.state === "loading"));
    setView(v);
    setReadAt(Date.now());
    setNow(Date.now());
    setError("");
  }, [remember]);

  const fail = useCallback((e: unknown) => {
    if (!alive.current) return;
    if (e instanceof ApiError && e.status === 403) setDenied(true);
    setError(e instanceof Error ? e.message : "불러오지 못했어요.");
  }, []);

  const load = useCallback(() => pddApi.qrLogin().then(show, fail), [show, fail]);

  useEffect(() => {
    alive.current = true;
    const before = readSaved();
    setSaved(before);
    if (before) setBackAt(Date.now()); // 다녀오는 사이 휴대폰이 이 화면을 새로 열었다
    void load();
    // 가려지면 되풀이 불러오기를 멈추고, 핀둬둬 앱에 다녀와 다시 보이면 바로 한 번 읽는다
    const back = () => {
      const visible = document.visibilityState === "visible";
      setHidden(!visible);
      if (visible) {
        setBackAt(Date.now());
        setNow(Date.now());
        void load();
      }
    };
    setHidden(document.visibilityState !== "visible");
    document.addEventListener("visibilitychange", back);
    return () => {
      alive.current = false;
      document.removeEventListener("visibilitychange", back);
    };
  }, [load]);

  // 할 일이 끝났으면(로그인됨, 멈춤, 아무것도 안 함) 되풀이해서 부르지 않는다
  const first = view === null;
  const working = view !== null && (["loading", "qr"].includes(view.state) || (view.state !== "ok" && view.left > 0));
  const passed = Math.max(0, Math.floor((now - readAt) / 1000));
  const imageLeft = view ? Math.max(0, view.image_left - passed) : 0;
  const left = view ? Math.max(0, view.left - passed) : 0;
  const pollMs = !working ? RETRY_MS : view.state === "qr" && imageLeft <= 0 ? NEXT_POLL_MS : BUSY_POLL_MS;
  useEffect(() => {
    if (denied || hidden || !(first || working)) return;
    const timer = setInterval(() => void load(), pollMs);
    return () => clearInterval(timer);
  }, [load, first, working, pollMs, denied, hidden]);

  useEffect(() => {
    if (view?.state !== "qr") return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [view?.state]);

  // 새 QR이 오면 받고, 보일 때가 아니면 지운다
  const imageId = view?.state === "qr" && imageLeft > 0 ? view.image_id : "";
  useEffect(() => {
    if (!imageId) return;
    let url = "";
    let current = true;
    pddApi
      .qrLoginImage()
      .then(withMargin)
      .then(
        (blob) => {
          if (!current) return;
          url = URL.createObjectURL(blob);
          setQr({ id: imageId, url, blob });
        },
        () => current && void load(), // 그새 만료됐거나 끝났다
      );
    return () => {
      current = false;
      if (url) URL.revokeObjectURL(url);
      setQr(null);
    };
  }, [imageId, load]);

  async function start() {
    setBusy(true);
    try {
      const v = await pddApi.startQrLogin();
      if (v.left <= 0) remember(""); // 새로 시작했다. 앞에 저장한 그림과 견주지 않는다
      show(v);
      setAgain(v.state === "manual" || v.by_hand);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  async function save(image: { id: string; blob: Blob }) {
    if (await saveImage(image.blob)) remember(image.id);
  }

  const s = view?.state;
  const image = s === "qr" && imageLeft > 0 ? qr : null;
  const isAdmin = view?.can_start === undefined; // 보통 계정에게만 온다
  const savedNow = saved !== "" && s === "qr" && imageLeft > 0 && view?.image_id === saved; // 저장한 그림을 아직 쓸 수 있다
  const gone = saved !== "" && s === "qr" && !savedNow; // 저장한 그림의 시간이 지났다
  // 로그인됐는지 아직 모르면 '시간이 지났어요'라고 하지 않는다: 다녀온 뒤 새로 읽기 전, 연결기가 알아채기 전, 확인하는 중
  const settling = saved !== "" && !savedNow && (s === "loading" || (backAt > 0 && (readAt < backAt || now - backAt < SETTLE_MS)));
  const canSave = image !== null && imageLeft >= SAVE_MIN_S;
  const noQr = !isAdmin && (s === "manual" || s === "failed");
  // 어머니에게는 눌러서 될 때만 단추를 보인다
  const canPress = isAdmin || (view.can_start && !card && s !== "loading" && s !== "qr" && s !== "ok" && !(noQr && view.left > 0));

  return (
    <main>
      {/* QR이 보이는 동안은 작은 휴대폰에서도 [이미지 저장]까지 한눈에 보이게 줄인다(홈은 아래 탭에 있다) */}
      {!card && (
        <Link href="/" className="back">
          홈
        </Link>
      )}
      <h1>핀둬둬 로그인</h1>
      {view && isAdmin && !card && <p className="muted">노트북에 뜬 로그인 QR을 여기서 보고, 핀둬둬 앱으로 승인해요.</p>}

      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}
      {!view && !error && <Working>불러오는 중…</Working>}

      {view && !denied && (
        <>
          {!view.agent_online && (
            <div className="notice warn" role="note">
              <p>{isAdmin ? "노트북의 연결기가 꺼져 있어요." : "자동 도우미가 잠시 쉬고 있어요."} 켜지면 바로 시작해요.</p>
            </div>
          )}

          {s === "loading" && !card && (
            <Working>
              {view.queued
                ? "도우미 차례를 기다려요. 앞의 일이 끝나면 QR을 불러와요."
                : saved
                  ? "확인하는 중이에요. 잠시만 기다려 주세요…"
                  : "QR을 불러오는 중이에요…"}
            </Working>
          )}

          {card && (
            <>
              <section className="card qr-card" aria-label="로그인 QR">
                <p className="qr-left">
                  {image ? (
                    <>
                      이 그림은 <strong>{imageLeft}초</strong> 남았어요
                    </>
                  ) : (
                    settling ? "로그인됐는지 보고 있어요" : "그림이 바뀌는 중이에요"
                  )}
                </p>
                {image ? (
                  // 어두운 화면에서도 읽히게 흰 바탕에
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={image.url} alt="핀둬둬 로그인 QR" className="qr-img" />
                ) : (
                  <div className="qr-img empty">
                    <Working>{settling ? "확인하는 중이에요…" : "새 그림을 불러오고 있어요"}</Working>
                  </div>
                )}
                <div className="qr-save">
                  {canSave ? (
                    <button type="button" className={savedNow ? "btn grow" : "btn primary grow"} onClick={() => void save(image)}>
                      {savedNow ? "이미지 다시 저장" : "이미지 저장"}
                    </button>
                  ) : (
                    <p>{settling ? "잠시만 기다려 주세요." : waitText(imageLeft, left, savedNow)}</p>
                  )}
                </div>
                {/* 글이 바뀌거나 사라져도 아래가 흔들리지 않게 자리를 잡아 둔다 */}
                <div className="qr-note" role="status">
                  {savedNow ? (
                    <p>
                      저장했어요. <strong>1분 안에</strong> 핀둬둬 앱에서 골라 주세요
                    </p>
                  ) : gone && !settling ? (
                    <p className="over">시간이 지났어요. 새 그림을 다시 저장해 주세요</p>
                  ) : settling && image ? (
                    <p>확인하는 중이에요…</p>
                  ) : (
                    !canSave && !settling && <p className="small">핀둬둬 앱에서 스캔 화면의 사진첩을 먼저 열어 보고 오면 빨라요.</p>
                  )}
                </div>
              </section>
              <Steps saved={savedNow} isAdmin={isAdmin} />
            </>
          )}

          {s === "expired" && (
            <div className="notice warn" role="status">
              <p>
                {isAdmin && view.by_hand
                  ? "QR이 만료됐어요. 노트북 Aside에 뜬 핀둬둬 화면에서 새로 고쳐 주세요. 새 QR이 뜨면 여기에도 저절로 보여요."
                  : "시간이 끝났어요. [QR 보기]를 다시 눌러 주세요."}
              </p>
            </div>
          )}

          {s === "ok" && (
            <div className="notice" role="status">
              <p>
                <span className="badge ok">완료</span> 로그인됐어요.
              </p>
              {view.for_pick && <p>멈춰 있던 고르기를 이어서 하고 있어요.</p>}
              {view.resumed && <p>멈췄던 {view.resumed}도 다시 시작했어요.</p>}
              {!isAdmin && <p>저장한 그림은 사진첩에서 지워 주세요.</p>}
            </div>
          )}

          {!isAdmin && s === "idle" && (
            <p>{view.can_start ? "아래 [QR 보기]를 누르면 로그인 그림이 나와요. 핀둬둬 앱에서 그 그림을 골라 승인하면 끝나요." : "지금은 여기서 할 일이 없어요."}</p>
          )}

          {noQr && <NoQr view={view} />}

          {isAdmin && s === "manual" && (
            <div className="notice error" role="alert">
              <p>
                <strong>{MANUAL_TEXT[view.seen] ?? "QR을 찾지 못했어요."}</strong>
              </p>
              <p>
                노트북 Aside에서 핀둬둬 로그인 화면
                {view.home && <span style={{ overflowWrap: "anywhere" }}>({view.home})</span>}을{" "}
                {view.seen === "puzzle" ? "열어 직접 풀어 주세요." : "열어 주세요."}
              </p>
              <p>
                {view.seen !== "puzzle" && "‘Sign in with QR code’를 누르면 QR이 나와요. "}
                QR을 띄운 채 두고 여기서 [QR 보기]를 다시 누르세요.
              </p>
              <p>밖에 있으면 크롬 원격 데스크톱으로 노트북을 여세요.</p>
            </div>
          )}

          {isAdmin && s === "failed" && (
            <div className="notice error" role="alert">
              <p>{view.message || "QR을 불러오지 못했어요."}</p>
            </div>
          )}

          {canPress && (
            <div className="actions">
              <button
                type="button"
                className={card ? "btn grow" : "btn primary grow"}
                disabled={busy || s === "loading" || card}
                onClick={() => void start()}
              >
                {busy ? (
                  <>
                    <Spinner />
                    불러오는 중…
                  </>
                ) : (
                  "QR 보기"
                )}
              </button>
            </div>
          )}
          {!isAdmin && (s === "ok" || (s === "idle" && !view.can_start)) && (
            <div className="actions">
              <Link href="/" className="btn primary grow">
                홈으로
              </Link>
            </div>
          )}
          {isAdmin && again && view.left > 0 && (s === "manual" || view.by_hand) && (
            <p className="muted" role="status">
              노트북을 계속 보고 있어요. QR이 뜨면 여기에 바로 나와요.
            </p>
          )}
        </>
      )}
    </main>
  );
}
