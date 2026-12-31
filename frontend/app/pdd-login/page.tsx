"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, pddApi, type QrLoginState } from "../../lib/api";
import Spinner, { Working } from "../../components/Spinner";

// 핀둬둬 로그인(관리자): 노트북 화면의 QR을 휴대폰에서 보고 핀둬둬 앱으로 승인한다(backend/app/agent/qr_login.py).
// QR은 이 화면의 메모리에만 있고, 바뀌거나 만료되거나 화면을 나가면 지운다.

const BUSY_POLL_MS = 2000;
const RETRY_MS = 10000; // 처음 불러오기가 실패했을 때

/** home: 연결기가 쓰는 핀둬둬 주소(서버가 정해진 두 주소일 때만 준다. 모르면 빈 글자) */
type View = QrLoginState & { home?: string };

const MANUAL_TEXT: Record<string, string> = {
  chooser: "로그인 방법을 고르는 화면이에요.",
  sms: "문자 인증 화면이 나왔어요.",
  puzzle: "퍼즐 맞추기 화면이 나왔어요.",
  password: "QR 없이 비밀번호를 넣는 화면이에요.",
};

function clock(seconds: number) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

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

async function saveImage(blob: Blob) {
  const file = new File([blob], "pdd-login.png", { type: "image/png" });
  // 아이폰은 내려받으면 사진첩이 아니라 파일 앱에 들어간다. 공유 창의 [이미지 저장]을 쓴다
  if (/iPhone|iPad|iPod/.test(navigator.userAgent) && navigator.canShare?.({ files: [file] })) {
    await navigator.share({ files: [file] }).catch(() => undefined); // 창을 그냥 닫은 경우
    return;
  }
  const url = URL.createObjectURL(file);
  const a = document.createElement("a");
  a.href = url;
  a.download = file.name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function PddLoginPage() {
  const [view, setView] = useState<View | null>(null);
  const [readAt, setReadAt] = useState(0);
  const [now, setNow] = useState(0);
  const [qr, setQr] = useState<{ no: number; url: string; blob: Blob } | null>(null);
  const [busy, setBusy] = useState(false);
  const [again, setAgain] = useState(false); // 직접 하는 동안 [QR 보기]를 다시 눌렀다
  const [error, setError] = useState("");
  const [denied, setDenied] = useState(false);
  const [hidden, setHidden] = useState(false);
  const alive = useRef(true);

  const show = useCallback((v: View) => {
    if (!alive.current) return;
    setView(v);
    setReadAt(Date.now());
    setNow(Date.now());
    setError("");
  }, []);

  const fail = useCallback((e: unknown) => {
    if (!alive.current) return;
    if (e instanceof ApiError && e.status === 403) setDenied(true);
    setError(e instanceof Error ? e.message : "불러오지 못했어요.");
  }, []);

  const load = useCallback(() => pddApi.qrLogin().then(show, fail), [show, fail]);

  useEffect(() => {
    alive.current = true;
    void load();
    // 가려지면 되풀이 불러오기를 멈추고, 핀둬둬 앱에 다녀와 다시 보이면 바로 한 번 읽는다
    const back = () => {
      const visible = document.visibilityState === "visible";
      setHidden(!visible);
      if (visible) void load();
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
  useEffect(() => {
    if (denied || hidden || !(first || working)) return;
    const timer = setInterval(() => void load(), working ? BUSY_POLL_MS : RETRY_MS);
    return () => clearInterval(timer);
  }, [load, first, working, denied, hidden]);

  const passed = Math.max(0, Math.floor((now - readAt) / 1000));
  const imageLeft = view ? Math.max(0, view.image_left - passed) : 0;
  const left = Math.min(imageLeft, view ? Math.max(0, view.left - passed) : 0);
  useEffect(() => {
    if (view?.state !== "qr") return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [view?.state]);

  // 새 QR이 오면 받고, 보일 때가 아니면 지운다
  const imageNo = view?.state === "qr" ? view.image_no : 0;
  useEffect(() => {
    if (!imageNo) return;
    let url = "";
    let current = true;
    pddApi
      .qrLoginImage()
      .then(withMargin)
      .then(
        (blob) => {
          if (!current) return;
          url = URL.createObjectURL(blob);
          setQr({ no: imageNo, url, blob });
        },
        () => current && void load(), // 그새 만료됐거나 끝났다
      );
    return () => {
      current = false;
      if (url) URL.revokeObjectURL(url);
      setQr(null);
    };
  }, [imageNo, load]);

  async function start() {
    setBusy(true);
    try {
      const v = await pddApi.startQrLogin();
      show(v);
      setAgain(v.state === "manual" || v.by_hand);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  const s = view?.state;
  const image = s === "qr" && imageLeft > 0 ? qr : null;

  return (
    <main>
      <Link href="/" className="back">
        홈
      </Link>
      <h1>핀둬둬 로그인</h1>
      <p className="muted">노트북에 뜬 로그인 QR을 여기서 보고, 핀둬둬 앱으로 찍어 승인해요.</p>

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
              <p>노트북의 연결기가 꺼져 있어요. 켜지면 바로 시작해요.</p>
            </div>
          )}

          {(s === "loading" || (s === "qr" && !image)) && (
            <Working>
              {view.queued ? "도우미 차례를 기다려요. 앞의 일이 끝나면 QR을 불러와요." : "QR을 불러오는 중이에요…"}
            </Working>
          )}

          {image && (
            <section className="card" aria-label="로그인 QR">
              <h2 style={{ marginTop: 0 }}>찍어 주세요</h2>
              {/* 어두운 화면에서도 읽히게 흰 바탕에 크게 */}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={image.url}
                alt="핀둬둬 로그인 QR"
                style={{ display: "block", width: "100%", maxWidth: 320, margin: "0 auto", background: "#fff", borderRadius: 8 }}
              />
              <p className="muted" style={{ textAlign: "center" }}>
                남은 시간 {clock(left)}
              </p>
              <div className="actions">
                <button type="button" className="btn grow" onClick={() => void saveImage(image.blob)}>
                  이미지 저장
                </button>
              </div>
              <p className="card-sub">
                휴대폰 하나로 할 때: 이미지를 저장한 뒤 핀둬둬 앱의 스캔 화면에서 앨범으로 고르세요. 안 되면 다른 화면(컴퓨터나 다른
                휴대폰)에 이 화면을 띄워 찍으세요. 다 쓴 이미지는 사진첩에서 지워 주세요.
              </p>
            </section>
          )}

          {s === "expired" && (
            <div className="notice warn" role="status">
              <p>
                QR이 만료됐어요.{" "}
                {view.by_hand
                  ? "노트북 Aside에 뜬 핀둬둬 화면에서 새로 고쳐 주세요. 새 QR이 뜨면 여기에도 저절로 보여요."
                  : view.left > 0
                    ? "새 QR이 뜨면 저절로 바뀌어요. 안 바뀌면 [QR 보기]를 눌러 주세요."
                    : "[QR 보기]를 다시 눌러 주세요."}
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
            </div>
          )}

          {s === "manual" && (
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

          {s === "failed" && (
            <div className="notice error" role="alert">
              <p>{view.message || "QR을 불러오지 못했어요."}</p>
            </div>
          )}

          <div className="actions">
            <button
              type="button"
              className={image ? "btn grow" : "btn primary grow"}
              disabled={busy || s === "loading" || image !== null}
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
          {again && view.left > 0 && (s === "manual" || view.by_hand) && (
            <p className="muted" role="status">
              노트북을 계속 보고 있어요. QR이 뜨면 여기에 바로 나와요.
            </p>
          )}
        </>
      )}
    </main>
  );
}
