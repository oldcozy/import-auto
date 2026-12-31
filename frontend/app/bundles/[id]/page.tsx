"use client";

// 상자(묶음) 하나. 화면 말은 docs/ui-guide.md '화면 말': 묶음 → 상자, 연결기 → 'PC', Aside → '자동 도우미',
// 트래킹 번호 → '트래킹 넘버'. 묶음번호·항구·직접 올리기는 관리자에게만 보인다. 코드 이름은 그대로 둔다.

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import ImageViewer from "../../../components/ImageViewer";
import ArrivalItems, { arrivalSummary } from "../../../components/asap/ArrivalItems";
import OrderPicker from "../../../components/asap/OrderPicker";
import Steps from "../../../components/asap/Steps";
import {
  ApiError,
  asapApi,
  PURPOSE_LABEL,
  SHIP_PORTS,
  type BundleDetail,
  type BundleItem,
  type BundleOrder,
  type BundleStatus,
  type UploadJob,
} from "../../../lib/api";
import { Working } from "../../../components/Spinner";
import { useReload } from "../../../lib/useReload";

/** 한 번에 넣을 수 있는 주문 수(서버 OrderIds 한도) */
const ADD_LIMIT = 200;

function message(e: unknown, fallback: string) {
  return e instanceof Error ? e.message : fallback;
}

/** 올리기를 누를 수 없는 이유 한 줄(엑셀 막힘). */
function blockReason(bundle: BundleDetail): string {
  const { check } = bundle;
  if (bundle.purpose !== "personal") return "판매용은 아직 에이셉에 올릴 수 없어요.";
  if (bundle.order_count === 0) return "주문을 먼저 넣어 주세요.";
  if (bundle.tracking_problem_count > 0)
    return `트래킹 넘버가 없거나 틀린 주문 ${bundle.tracking_problem_count}건을 먼저 고쳐 주세요.`;
  if (check.missing.length > 0) return "신청 정보(받는 사람·통관번호)를 먼저 적어 주세요.";
  if (check.errors.length > 0) return "위 빨간 칸의 문제를 먼저 고쳐 주세요.";
  return "";
}

const UPLOAD_VIEW: Record<UploadJob["view"], { label: string; tone: string; help: string }> = {
  waiting: { label: "기다리는 중", tone: "", help: "PC가 일을 가져가기를 기다려요." },
  running: { label: "올리는 중", tone: "warn", help: "자동 도우미가 에이셉 화면에서 일하고 있어요." },
  ready: {
    label: "신청 준비 끝",
    tone: "ok",
    help: "신청서를 끝까지 채워 보고 확인만 했어요. 에이셉에는 아직 신청하지 않았어요.",
  },
  submitted: { label: "신청함", tone: "ok", help: "에이셉에 신청했어요. 창고에 도착하면 배송내역에서 알려 드려요." },
  already_applied: {
    label: "이미 신청함",
    tone: "warn",
    help: "에이셉 신청 내역에 이 상자의 트래킹 넘버가 이미 있어요.",
  },
  needs_check: {
    label: "확인 필요",
    tone: "error",
    help: "신청까지 됐는지 몰라요. 에이셉 신청 내역을 봐야 해요.",
  },
  rejected: {
    label: "에이셉이 안 받음",
    tone: "error",
    help: "신청은 되지 않았어요. 고친 뒤 신청서 미리 채워 보기부터 다시 할 수 있어요.",
  },
  failed: { label: "멈춤", tone: "error", help: "중간에 멈췄어요." },
  cancelled: { label: "멈춤(직접 멈춤)", tone: "", help: "올리기를 멈췄어요. 다시 할 수 있어요." },
};

// 신청됐는지 모를 때 어머니에게 보이는 것. 확인은 관리자가 하므로 할 일이 없다
const CHECKING = { label: "확인 중", tone: "warn", help: "확인하고 있어요. 다시 누르지 마세요. 기다리면 돼요." };

// 신청을 누르지 않는 미리 채워 보기가 끊긴 것(결과를 모름). 다시 해도 된다
const PREVIEW_LOST = { label: "멈춤", tone: "error", help: "미리 채워 보기가 끊겼어요. 다시 눌러 주세요." };

// 어머니에게는 상태에 맞는 고정 문구(view.help)만 보인다. 작업 결과 원문(job.message: GR 번호·에이셉 오류 줄 등)은 관리자에게만.
function UploadStatus({ job, isAdmin, editable }: { job: UploadJob; isAdmin: boolean; editable: boolean }) {
  const previewLost = !job.submit && job.view === "failed" && job.status !== "failed";
  const view = previewLost
    ? PREVIEW_LOST
    : job.view === "needs_check" && !isAdmin
      ? CHECKING
      : (UPLOAD_VIEW[job.view] ?? UPLOAD_VIEW.needs_check);
  return (
    <div className="card">
      <div className="row">
        <strong>{job.submit ? "신청" : "신청서 미리 채워 보기"}</strong>
        <span className={`badge ${view.tone}`}>{view.label}</span>
      </div>
      {isAdmin && job.request_no && (
        <span className="card-sub">
          신청서 번호 <span className="mono">{job.request_no}</span>
        </span>
      )}
      {view === CHECKING ? <strong>{view.help}</strong> : view.help && <span className="card-sub">{view.help}</span>}
      {job.view === "failed" && !previewLost && editable && (
        <span className="card-sub">아래 단추를 눌러 다시 해 주세요.</span>
      )}
      {isAdmin && job.message && <span className="card-sub">관리자용: {job.message}</span>}
      {isAdmin && job.admin_detail && <span className="card-sub mono">관리자용: {job.admin_detail}</span>}
    </div>
  );
}

function TrackingLine({ order }: { order: BundleOrder }) {
  if (order.tracking_problem === "missing") return <span className="badge error">트래킹 넘버 없음</span>;
  return (
    <span className="row">
      {order.tracking_problem === "invalid" && <span className="badge error">트래킹 넘버 확인</span>}
      <span className="mono">{order.tracking_no}</span>
    </span>
  );
}

// 물건 한 줄: 사진 + 이름 + 영문 이름 + 품목(번호와 이름) + 단가·수량. 신청 전에 훑어보고 이상한 것만 고친다.
// 이미 신청한 상자(에이셉에서 찾은 상자 포함)는 영문 이름·품목이 필요 없으니, 빈 칸은 '비었어요' 없이 줄을 숨긴다.
function ItemLine({ item, editable }: { item: BundleItem; editable: boolean }) {
  const empty = editable && (!item.name_en.trim() || item.hs_no === null);
  const showName = editable || Boolean(item.name_en.trim());
  const showHs = editable || item.hs_no !== null;
  return (
    <div className="media">
      {item.image_url && <ImageViewer images={[item.image_url]} alt={item.name_en || item.title || "물건 사진"} max={1} />}
      <div className="body">
        <span className="row">
          <span className="title-line">{item.name_ko || item.name_en || item.title || "이름 없음"}</span>
          {empty && <span className="badge error">비었어요</span>}
        </span>
        {showName && <span className="muted">영문 이름: {item.name_en || "비었어요"}</span>}
        {showHs && (
          <span className="muted">
            품목: {item.hs_no !== null ? `${item.hs_no}${item.hs_name ? ` ${item.hs_name}` : ""}` : "비었어요"}
          </span>
        )}
        <span className="muted">
          약 {item.unit_price_krw}원 × {item.qty}개
          {[item.color, item.size].filter(Boolean).length > 0 && ` · ${[item.color, item.size].filter(Boolean).join(" / ")}`}
        </span>
      </div>
    </div>
  );
}

function OrderBody({ order, editable = true }: { order: BundleOrder; editable?: boolean }) {
  return (
    <>
      <div className="row">
        <strong className={order.pdd_order_no ? "mono" : undefined}>
          {order.pdd_order_no || `주문 #${order.id}`}
        </strong>
        <span className="muted">약 {order.approx_krw}원</span>
      </div>
      <TrackingLine order={order} />
      {order.items.map((item) => (
        <ItemLine key={item.id} item={item} editable={editable} />
      ))}
    </>
  );
}

type OtherBoxProps = {
  bundle: BundleDetail;
  busy: boolean;
  onApplied: () => void;
  onNotInAsap: () => void;
  onExcel: () => void;
};

// 관리자가 연 다른 사람 상자(이슈 #48). 할 수 있는 것은 [에이셉에 올렸어요]·[에이셉에 없음]·엑셀 받기뿐이다(서버도 그것만 받는다).
function OtherBox({ bundle, busy, onApplied, onNotInAsap, onExcel }: OtherBoxProps) {
  const { check, can_help: canHelp } = bundle;
  const editable = bundle.status === "draft" || bundle.status === "excel_made";
  const unknown = editable && bundle.upload?.status === "needs_check" && bundle.upload.view === "needs_check";
  const problems = [...check.missing, ...check.errors];
  const applied = (
    <button type="button" className={unknown ? "btn primary grow" : "btn grow"} disabled={busy} onClick={onApplied}>
      에이셉에 올렸어요
    </button>
  );
  const excel = (
    <button
      type="button"
      className={unknown ? "btn grow" : "btn primary grow"}
      disabled={busy || !check.can_download}
      onClick={onExcel}
    >
      {bundle.status === "excel_made" ? "엑셀 다시 받기" : "엑셀 받기"}
    </button>
  );
  return (
    <>
      {editable && !canHelp && (
        <p className="notice" role="note">
          지금은 풀어 줄 것이 없어요. 이 상자는 {bundle.owner_name}님만 바꿀 수 있어요.
        </p>
      )}
      {!editable && (
        <p className="notice" role="note">
          에이셉에 신청한 상자예요. 더 할 일이 없어요.
        </p>
      )}

      {unknown && (
        <section className="section">
          <h2>에이셉에 신청됐나요?</h2>
          <p>에이셉 신청 내역에서 아래 트래킹 넘버를 찾아보고 눌러 주세요.</p>
          <ul>
            {bundle.orders.map((o) => (
              <li key={o.id} className="mono">
                {o.tracking_no || "트래킹 넘버 없음"}
              </li>
            ))}
          </ul>
          {/* 한 줄에 하나씩: 글자가 끊기지 않고 잘못 누르기 어렵다 */}
          <div className="actions">{applied}</div>
          <div className="actions">
            <button type="button" className="btn grow" disabled={busy} onClick={onNotInAsap}>
              에이셉에 없음
            </button>
          </div>
        </section>
      )}

      {editable && bundle.upload && (
        <section className="section">
          <h2>마지막 올리기</h2>
          <UploadStatus job={bundle.upload} isAdmin editable={false} />
        </section>
      )}

      {canHelp && !unknown && (
        <section className="section">
          <h2>엑셀로 직접 올리기</h2>
          <p>
            엑셀을 받아 에이셉 엑셀대량등록 → 배송대행신청에 올리고(예치금 자동결제[배송비]는 끄고), 다 올렸으면 [에이셉에
            올렸어요]를 눌러요.
          </p>
          {problems.length > 0 && (
            <div className="notice error" role="note">
              <p>
                <strong>{bundle.owner_name}님이 먼저 고쳐야 해요</strong>
              </p>
              {problems.map((m, i) => (
                <p key={i}>{m}</p>
              ))}
            </div>
          )}
          <div className="actions">{excel}</div>
          {bundle.status === "excel_made" && <div className="actions">{applied}</div>}
        </section>
      )}
      {canHelp && unknown && (
        <section className="section">
          <details className="more plain">
            <summary>엑셀 받기</summary>
            <p>신청 내역에 없는 것을 확인한 뒤에만 올려 주세요. 두 번 신청될 수 있어요.</p>
            <div className="actions">{excel}</div>
          </details>
        </section>
      )}

      <section className="section">
        <h2>들어간 주문</h2>
        {bundle.orders.length === 0 && <p className="muted">아직 없어요.</p>}
        <div className="stack">
          {bundle.orders.map((order) => (
            <div key={order.id} className="card">
              <OrderBody order={order} editable={editable} />
            </div>
          ))}
        </div>
      </section>

      {bundle.admin_notes.length > 0 && editable && (
        <div className="notice" role="note">
          {bundle.admin_notes.map((n, i) => (
            <p key={i} className="mono">
              {n}
            </p>
          ))}
        </div>
      )}
    </>
  );
}

export default function BundleDetailPage() {
  const params = useParams<{ id: string }>();
  const id = Number(params.id);
  const router = useRouter();
  const [bundle, setBundle] = useState<BundleDetail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState<number[]>([]);

  const fetchBundle = useCallback(() => asapApi.bundle(id), [id]);
  const { loadError, load, discard } = useReload(fetchBundle, setBundle, "상자를 불러오지 못했어요.", () => setError(""));

  // 새로 불러온 뒤 없어졌거나 못 보내게 된 주문은 체크에서 뺀다
  useEffect(() => {
    if (!bundle) return;
    const sendable = new Set(bundle.available_orders.filter((o) => !o.blocked).map((o) => o.id));
    setPicked((prev) => prev.filter((x) => sendable.has(x)));
  }, [bundle]);

  // 올리기가 기다리거나 진행 중이면 5초마다 다시 읽는다
  const uploadView = bundle?.upload?.view;
  useEffect(() => {
    if (uploadView !== "waiting" && uploadView !== "running") return;
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [uploadView, load]);

  async function run(action: () => Promise<BundleDetail | void>, fallback: string) {
    setBusy(true);
    setError("");
    try {
      const next = await action();
      if (next) {
        discard();
        setBundle(next);
      }
    } catch (e) {
      setError(message(e, fallback));
      await load(true); // 답만 못 받았으면 바뀐 모습이 보인다(다시 누르지는 않는다)
    } finally {
      setBusy(false);
    }
  }

  if (!bundle) {
    return (
      <main>
        <Link href="/bundles" className="btn small">
          ‹ 배송신청
        </Link>
        <h1>상자</h1>
        {loadError ? (
          <div className="notice error" role="alert">
            <p>{loadError}</p>
            <p>
              <button type="button" className="btn small" onClick={() => void load(true)}>
                다시 불러오기
              </button>
            </p>
          </div>
        ) : (
          <Working>불러오는 중…</Working>
        )}
      </main>
    );
  }

  const editable = bundle.status === "draft" || bundle.status === "excel_made";
  const { check } = bundle;
  const reason = blockReason(bundle);
  const working = uploadView === "waiting" || uploadView === "running";
  // 신청됐는지 모르는 상자: 확인이 끝날 때까지 바꾸거나 지우지 못한다(서버도 막는다)
  const checking = editable && uploadView === "needs_check";
  // 손으로 '신청함'이 된 상자에는 멈춘 옛 작업('확인 중'·'멈춤')을 보이지 않는다
  const upload = editable || uploadView === "submitted" ? bundle.upload : null;
  const canSubmit = editable && uploadView === "ready" && bundle.submit_block === "";
  const uploadBlock = bundle.upload_block || reason;

  // 서버는 한 번에 200건까지 받는다. 중간에 실패하면 run이 다시 불러와 남은 것만 체크해 둔다
  const addPicked = () =>
    run(async () => {
      let next: BundleDetail | undefined;
      for (let i = 0; i < picked.length; i += ADD_LIMIT) {
        next = await asapApi.addOrders(id, picked.slice(i, i + ADD_LIMIT));
      }
      setPicked([]);
      return next;
    }, "주문을 넣지 못했어요.");

  const downloadExcel = () =>
    run(async () => {
      await asapApi.downloadExcel(id, bundle.bundle_no);
      return asapApi.bundle(id);
    }, "엑셀을 만들지 못했어요.");

  const setStatus = (status: BundleStatus) =>
    run(() => asapApi.updateBundle(id, { status }), "상태를 바꾸지 못했어요.");

  // 되돌리기 어려우니 어느 상자의 무엇이 바뀌는지 보이고 한 번 더 묻는다
  const which = bundle.mine ? bundle.box_name : `${bundle.owner_name}님의 ${bundle.box_name}`;
  const markApplied = () => {
    const after = bundle.mine
      ? "'신청함'으로 바뀌고 배송내역으로 넘어가요."
      : `'신청함'으로 바뀌고 ${bundle.owner_name}님 배송내역으로 넘어가요. 되돌릴 수 없어요.`;
    if (window.confirm(`${which}\n\n에이셉 신청 내역에 이 상자가 있나요? ${after}`)) void setStatus("applied");
  };

  const startUpload = () =>
    run(async () => {
      const what = bundle.auto_submit
        ? "자동 도우미가 에이셉에 이 상자를 올리고 [신청하기]까지 눌러요."
        : "신청서 미리 채워 보기예요. 자동 도우미가 에이셉 신청서를 끝까지 채워 보고 확인만 해요(신청은 안 해요).";
      if (!window.confirm(`${what} 예치금 자동결제[배송비]는 끄고 올려요. 시작할까요?`)) return;
      return asapApi.upload(id);
    }, "올리기를 시작하지 못했어요.");

  const submitUpload = () =>
    run(async () => {
      if (
        !window.confirm(
          "미리 채워 본 것과 같은 내용으로 에이셉에 신청할까요? 자동 도우미가 모든 확인을 다시 하고 [신청하기]를 눌러요. 예치금 자동결제[배송비]는 끄고 올려요.",
        )
      )
        return;
      return asapApi.submitUpload(id);
    }, "신청을 시작하지 못했어요.");

  // 관리자가 에이셉 신청 내역을 직접 보고 없을 때만 누른다. 다시 올리기는 따로 누른다(자동으로 다시 하지 않음).
  const confirmNotInAsap = () =>
    run(async () => {
      if (
        !window.confirm(
          `${which}\n\n에이셉 신청 내역에 이 상자가 정말 없나요? 신청 안 된 것으로 바뀌고, ${bundle.mine ? "" : `${bundle.owner_name}님이 `}다시 신청할 수 있게 돼요. 되돌릴 수 없어요.`,
        )
      )
        return;
      return asapApi.confirmNotInAsap(id);
    }, "바꾸지 못했어요.");

  const cancelUpload = (jobId: number) =>
    run(async () => {
      await asapApi.cancelUpload(jobId);
      return asapApi.bundle(id);
    }, "올리기를 멈추지 못했어요.");

  const remove = () =>
    run(async () => {
      if (!window.confirm("이 상자를 지울까요? 들어 있던 주문은 구매 목록에 그대로 남아요.")) return;
      try {
        await asapApi.deleteBundle(id);
      } catch (e) {
        // 답만 못 받았거나 이미 지운 상자면 목록으로
        const gone = await asapApi.bundle(id).then(
          () => false,
          (x) => x instanceof ApiError && x.status === 404,
        );
        if (!gone) throw e;
      }
      router.replace("/bundles");
    }, "상자를 지우지 못했어요.");

  // 주 버튼은 하나: 고른 주문 넣기 > 신청 승인 > 올리기(시험 또는 신청까지). 일하는 중에는 없다.
  const primary = !editable || working || checking
    ? null
    : picked.length > 0
      ? { label: `선택한 주문 넣기 (${picked.length}건)`, onClick: addPicked, disabled: busy, hint: "" }
      : canSubmit
      ? { label: "에이셉에 신청하기", onClick: submitUpload, disabled: busy, hint: "" }
      : {
          label: bundle.auto_submit
            ? "에이셉에 올리기(신청까지)"
            : uploadView === "ready"
              ? "신청서 다시 채워 보기"
              : "신청서 미리 채워 보기",
          onClick: startUpload,
          disabled: busy || !!uploadBlock,
          hint: uploadBlock,
        };
  const pcNote = bundle.agent_online
    ? ""
    : working
      ? "PC가 꺼져 있어요. PC가 켜지면 이어서 해요."
      : "PC가 꺼져 있어요. 눌러 두면 PC가 켜질 때 올려요.";

  const loadNotice = loadError && (
    <div className="notice error" role="alert">
      <p>{loadError}</p>
      <p>
        <button type="button" className="btn small" onClick={() => void load(true)}>
          다시 불러오기
        </button>
      </p>
    </div>
  );
  const errorNotice = error && (
    <div className="notice error" role="alert">
      {error.split("\n").map((line, i) => (
        <p key={i}>{line}</p>
      ))}
    </div>
  );

  if (!bundle.mine) {
    return (
      <main>
        <Link href="/bundles" className="btn small">
          ‹ 배송신청
        </Link>
        <h1>{bundle.owner_name}님 상자</h1>
        <p>
          <strong>{bundle.box_name}</strong> · 약 {bundle.approx_krw}원 · <span className="mono">{bundle.bundle_no}</span>
        </p>
        <Steps status={bundle.status} />
        {loadNotice}
        {errorNotice}
        <OtherBox
          bundle={bundle}
          busy={busy}
          onApplied={markApplied}
          onNotInAsap={confirmNotInAsap}
          onExcel={downloadExcel}
        />
      </main>
    );
  }

  return (
    <main>
      <Link href="/bundles" className="btn small">
        ‹ 배송신청
      </Link>
      <div className="page-head">
        <h1>{bundle.box_name}</h1>
        {bundle.purpose !== "personal" && <span className={`badge ${bundle.purpose}`}>{PURPOSE_LABEL[bundle.purpose]}</span>}
      </div>
      <p className="muted">
        이 상자에 든 물건을 에이셉에 보내 달라고 신청해요.
        {bundle.is_admin && (
          <>
            {" "}
            <span className="mono">{bundle.bundle_no}</span>
          </>
        )}
      </p>
      <Steps status={bundle.status} />
      {!editable && (
        <Link href="/shipments" className="card link-card">
          <strong>배송내역에서 보기</strong>
          <span className="card-sub">창고 도착·창고 사진·배송비·한국 트래킹 넘버를 따라가요.</span>
        </Link>
      )}
      {bundle.arrival && (
        <section className="section">
          {arrivalSummary(bundle.arrival) && <p>{arrivalSummary(bundle.arrival)}</p>}
          <ArrivalItems
            arrival={bundle.arrival}
            showPending={bundle.status === "applied" || bundle.status === "arrived"}
          />
        </section>
      )}
      <p>
        물건 {bundle.item_count}개 · <strong>약 {bundle.approx_krw}원</strong>
      </p>

      {loadNotice}
      {errorNotice}

      {/* 막힘: 무엇을 어디서 고치는지 */}
      {editable && !checking && (check.missing.length > 0 || check.errors.length > 0) && (
        <div className="notice error" role="note">
          <p>
            <strong>에이셉에 올리려면 고쳐 주세요</strong>
          </p>
          {check.missing.length > 0 && (
            <>
              {check.missing.map((m, i) => (
                <p key={`m${i}`}>{m}</p>
              ))}
              <p>
                <Link href="/asap/settings">신청 정보에서 고치기 ›</Link>
              </p>
            </>
          )}
          {check.errors.map((m, i) => (
            <p key={`e${i}`}>{m}</p>
          ))}
        </div>
      )}
      {check.warnings.length > 0 && (
        <div className="notice warn" role="note">
          <p>
            <strong>알아 두세요</strong>
          </p>
          {check.warnings.map((m, i) => (
            <p key={i}>{m}</p>
          ))}
        </div>
      )}

      {/* 에이셉에 올리기(자동 도우미). 신청 뒤에는 제목을 '신청'으로 */}
      <section className="section">
        <h2>{editable ? "에이셉에 올리기" : "신청"}</h2>
        {bundle.is_admin && bundle.asap_request_no && (
          <p>
            신청서 번호 <strong className="mono">{bundle.asap_request_no}</strong>
          </p>
        )}
        {upload && <UploadStatus job={upload} isAdmin={bundle.is_admin} editable={editable} />}
        {!editable && !upload && <p>에이셉에 신청했어요.</p>}
        {bundle.is_admin && checking && (
          <>
            <p>에이셉 신청 내역에서 이 상자를 찾아보고 눌러 주세요.</p>
            <div className="actions">
              <button type="button" className="btn grow" disabled={busy} onClick={markApplied}>
                에이셉에 올렸어요
              </button>
            </div>
            <div className="actions">
              <button type="button" className="btn grow" disabled={busy} onClick={confirmNotInAsap}>
                에이셉에 없음
              </button>
            </div>
          </>
        )}
        {working && (
          <Working className="notice">
            {uploadView === "waiting" ? "도우미 차례를 기다려요." : "자동 도우미가 에이셉에 올리는 중이에요."} 화면을 닫아도 돼요. 끝나면 알림이 와요.
          </Working>
        )}
        {bundle.upload?.view === "waiting" && (
          <div className="actions">
            <button type="button" className="btn ghost small" disabled={busy} onClick={() => cancelUpload(bundle.upload!.id)}>
              올리기 멈추기
            </button>
          </div>
        )}
        {editable && uploadView === "ready" && bundle.submit_block !== null && (
          <div className="notice warn" role="note">
            <p>
              <strong>신청 준비가 끝났어요. 이대로 신청할까요?</strong>
            </p>
            {bundle.submit_block ? (
              <p>{bundle.submit_block}</p>
            ) : (
              <p>아래 [에이셉에 신청하기]를 누르면 자동 도우미가 모든 확인을 다시 하고 신청해요.</p>
            )}
            <p>신청 전에 아래 &apos;들어간 주문&apos;에서 물건 이름과 품목을 한 번 훑어봐 주세요.</p>
          </div>
        )}
        {editable && !working && !checking && (
          <p className="muted">
            {bundle.auto_submit
              ? "자동 도우미가 에이셉에 올리고 [신청하기]까지 눌러요."
              : "먼저 신청서를 미리 채워 봐요. 자동 도우미가 끝까지 채워 보고 확인만 하고, 신청은 앱에서 한 번 더 누른 뒤에 해요."}{" "}
            예치금 자동결제[배송비]는 끄고 올려요(창고 사진을 보고 나서 배송비를 내요).
          </p>
        )}
        {pcNote && editable && !checking && <p className="notice warn">{pcNote}</p>}
        {bundle.is_admin && bundle.admin_notes.length > 0 && (
          <div className="notice" role="note">
            <p>
              <strong>관리자용</strong>
            </p>
            {bundle.admin_notes.map((n, i) => (
              <p key={i} className="mono">
                {n}
              </p>
            ))}
          </div>
        )}
      </section>

      <section className="section">
        <h2>들어간 주문</h2>
        {editable && !checking && bundle.orders.length > 0 && (
          <p className="muted">
            신청 전에 물건 이름과 품목을 한 번 훑어봐 주세요. 이상한 것만 [주문 고치기]에서 고치면 돼요.
          </p>
        )}
        {bundle.orders.length === 0 && <p className="muted">아직 없어요. 아래에서 골라 넣어 주세요.</p>}
        <div className="stack">
          {bundle.orders.map((order) => (
            <div key={order.id} className="card">
              <OrderBody order={order} editable={editable} />
              <div className="actions">
                <Link href={`/orders/${order.id}`} className="btn ghost small">
                  {!editable || checking ? "주문 보기" : order.tracking_problem ? "트래킹 넘버 적기" : "주문 고치기"}
                </Link>
                {editable && !working && !checking && (
                  <button
                    type="button"
                    className="btn ghost small"
                    disabled={busy}
                    onClick={() => run(() => asapApi.removeOrder(id, order.id), "주문을 빼지 못했어요.")}
                  >
                    상자에서 빼기
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      {editable && !working && !checking && (
        <OrderPicker
          orders={bundle.available_orders}
          picked={picked}
          onChange={setPicked}
          disabled={busy}
          renderOrder={(order) => <OrderBody order={order} />}
        />
      )}

      {bundle.is_admin && editable && !working && !checking && (
        <section className="section">
          <h2>항구 선택</h2>
          <div className="field">
            <label htmlFor="port">운송방법</label>
            <select
              id="port"
              value={bundle.ship_method_auto ? "" : String(bundle.ship_method)}
              disabled={busy}
              onChange={(e) =>
                run(
                  () => asapApi.updateBundle(id, { ship_method: e.target.value ? Number(e.target.value) : null }),
                  "항구를 바꾸지 못했어요.",
                )
              }
            >
              <option value="">
                {bundle.previous_ship_method_name
                  ? `자동(지난 신청과 다른 항구: ${bundle.auto_ship_method_name})`
                  : `자동(${bundle.auto_ship_method_name})`}
              </option>
              {SHIP_PORTS.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </select>
            <p className="hint">
              이번 상자는 {bundle.ship_method_name}(으)로 보내요.
              {bundle.previous_ship_method_name && ` 지난 신청은 ${bundle.previous_ship_method_name}이었어요.`}
            </p>
          </div>
        </section>
      )}

      {/* 손으로 하는 길: 관리자에게만, 접어 둔다 */}
      {bundle.is_admin && (
        <section className="section">
        <details className="more">
          <summary>더 보기(직접 올리기, 관리자)</summary>
          <div className="notice warn" role="note">
            <p>1. [엑셀 받기]를 눌러 파일을 받아요(예치금 자동결제[배송비]는 꺼서 올려요).</p>
            <p>2. 에이셉 마이페이지 → 엑셀대량등록 → 배송대행신청에서 받은 파일을 올려요.</p>
            <p>3. 다 올렸으면 [에이셉에 올렸어요]를 눌러요.</p>
          </div>
          {editable && (
            <div className="actions">
              <button
                type="button"
                className="btn grow"
                disabled={busy || working || !check.can_download}
                onClick={downloadExcel}
              >
                {bundle.status === "excel_made" ? "엑셀 다시 받기" : "엑셀 받기"}
              </button>
              {bundle.status === "excel_made" && !checking && (
                <button type="button" className="btn grow" disabled={busy || working} onClick={markApplied}>
                  에이셉에 올렸어요
                </button>
              )}
            </div>
          )}
          {bundle.status === "applied" && (
            <div className="actions">
              <button type="button" className="btn ghost small" disabled={busy} onClick={() => setStatus("excel_made")}>
                아직 안 올렸어요(되돌리기)
              </button>
            </div>
          )}
        </details>
        </section>
      )}

      {/* 신청 전 상자는 주인이 지울 수 있다(확인 창). 일하는 중과 신청됐는지 모를 때는 숨긴다 */}
      {editable && !working && !checking && !bundle.asap_request_no && (
        <section className="section">
          <div className="actions">
            <button type="button" className="btn danger small" disabled={busy} onClick={remove}>
              상자 지우기
            </button>
          </div>
        </section>
      )}

      {bundle.status === "applied" && (
        <p className="muted">에이셉에 신청한 상자예요. 창고에 도착하면 사진을 확인하고 배송비를 내요.</p>
      )}

      {primary && (
        <div className="sticky-actions">
          {primary.hint && <p className="hint">{primary.hint}</p>}
          <div className="inner">
            <button type="button" className="btn primary grow" disabled={primary.disabled} onClick={primary.onClick}>
              {primary.label}
            </button>
          </div>
        </div>
      )}
    </main>
  );
}
