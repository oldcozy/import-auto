"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  asapApi,
  PURPOSE_LABEL,
  SHIP_PORTS,
  type BundleDetail,
  type BundleOrder,
  type BundleStatus,
  type UploadJob,
} from "../../../lib/api";

const STEPS: { status: BundleStatus; label: string }[] = [
  { status: "draft", label: "모으는 중" },
  { status: "excel_made", label: "엑셀 받음" },
  { status: "applied", label: "에이셉에 올림" },
  { status: "arrived", label: "입고" },
  { status: "shipping_paid", label: "배송비" },
];

function message(e: unknown, fallback: string) {
  return e instanceof Error ? e.message : fallback;
}

/** 엑셀 받기를 누를 수 없는 이유 한 줄. */
function blockReason(bundle: BundleDetail): string {
  const { check } = bundle;
  if (bundle.purpose !== "personal") return "판매용은 아직 엑셀로 만들 수 없어요.";
  if (bundle.order_count === 0) return "주문을 먼저 넣어 주세요.";
  if (bundle.tracking_problem_count > 0)
    return `트래킹 번호가 없거나 틀린 주문 ${bundle.tracking_problem_count}건을 먼저 고쳐 주세요.`;
  if (check.missing.length > 0) return "신청 정보(받는 사람·통관번호)를 먼저 적어 주세요.";
  if (check.errors.length > 0) return "위 빨간 칸의 문제를 먼저 고쳐 주세요.";
  return "";
}

const UPLOAD_VIEW: Record<UploadJob["view"], { label: string; tone: string; help: string }> = {
  waiting: { label: "기다리는 중", tone: "", help: "PC 연결기가 가져가기를 기다려요." },
  running: { label: "올리는 중", tone: "warn", help: "Aside가 에이셉 화면에서 일하고 있어요." },
  ready: {
    label: "시험 올리기 잘 됨",
    tone: "ok",
    help: "끝까지 채워 보고 확인만 했어요. 에이셉에는 아직 신청하지 않았어요.",
  },
  submitted: { label: "신청됨", tone: "ok", help: "" },
  already_applied: {
    label: "이미 신청됨",
    tone: "warn",
    help: "에이셉 신청 내역에 이 묶음 트래킹 번호가 있어요. 확인하고 맞으면 [에이셉에 올렸어요]를 눌러요.",
  },
  needs_check: {
    label: "확인 필요",
    tone: "error",
    help: "신청까지 됐는지 몰라요. 에이셉 신청 내역을 확인해 주세요. 다시 올리지 마세요.",
  },
  failed: { label: "멈춤", tone: "error", help: "" },
  cancelled: { label: "멈춤(사람이 멈춤)", tone: "", help: "" },
};

function UploadStatus({ job }: { job: UploadJob }) {
  const view = UPLOAD_VIEW[job.view] ?? UPLOAD_VIEW.needs_check;
  return (
    <div className="card">
      <div className="row">
        <strong>올리기</strong>
        <span className={`badge ${view.tone}`}>{view.label}</span>
        {!job.submit && <span className="muted">신청 직전까지</span>}
      </div>
      {job.request_no && (
        <span className="card-sub">
          신청서 번호 <span className="mono">{job.request_no}</span>
        </span>
      )}
      {job.message && <span className="card-sub">{job.message}</span>}
      {view.help && <span className="card-sub">{view.help}</span>}
    </div>
  );
}

function TrackingLine({ order }: { order: BundleOrder }) {
  if (order.tracking_problem === "missing") return <span className="badge error">트래킹 번호 없음</span>;
  return (
    <span className="row">
      {order.tracking_problem === "invalid" && <span className="badge error">트래킹 번호 확인</span>}
      <span className="mono">{order.tracking_no}</span>
    </span>
  );
}

function OrderBody({ order }: { order: BundleOrder }) {
  return (
    <>
      <div className="row">
        <strong className={order.pdd_order_no ? "mono" : undefined}>
          {order.pdd_order_no || `주문 #${order.id}`}
        </strong>
        <span className="muted">¥{order.total_cny}</span>
      </div>
      <TrackingLine order={order} />
      {order.items.map((item) => (
        <span key={item.id} className="card-sub title-line">
          {item.name_en || item.title || "이름 없음"} · ¥{item.unit_price_cny} × {item.qty}
        </span>
      ))}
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

  const load = useCallback(() => {
    asapApi.bundle(id).then(setBundle, (e) => setError(message(e, "묶음을 불러오지 못했어요.")));
  }, [id]);

  useEffect(load, [load]);

  // 올리기 작업이 기다리거나 진행 중이면 5초마다 다시 읽는다
  const uploadView = bundle?.upload?.view;
  useEffect(() => {
    if (uploadView !== "waiting" && uploadView !== "running") return;
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [uploadView, load]);

  async function run(action: () => Promise<BundleDetail | void>, fallback: string) {
    setBusy(true);
    setError("");
    try {
      const next = await action();
      if (next) setBundle(next);
    } catch (e) {
      setError(message(e, fallback));
    } finally {
      setBusy(false);
    }
  }

  if (!bundle) {
    return (
      <main>
        <Link href="/bundles" className="back">
          묶음 목록
        </Link>
        <h1>묶음</h1>
        {error ? (
          <p className="notice error" role="alert">
            {error}
          </p>
        ) : (
          <p className="muted">불러오는 중…</p>
        )}
      </main>
    );
  }

  const editable = bundle.status === "draft" || bundle.status === "excel_made";
  const { check } = bundle;
  const stepIndex = STEPS.findIndex((s) => s.status === bundle.status);
  const reason = blockReason(bundle);

  const addPicked = () =>
    run(async () => {
      const next = await asapApi.addOrders(id, picked);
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

  const uploadBlock =
    bundle.upload_block ||
    (!bundle.has_aside_profile
      ? "이 계정의 Aside 브라우저 프로필이 정해지지 않았어요."
      : !bundle.agent_online
        ? "PC의 연결기(Aside)가 꺼져 있어요. 연결기를 켠 뒤 눌러 주세요."
        : "");

  const startUpload = () =>
    run(async () => {
      const what = bundle.auto_submit
        ? "Aside가 에이셉 엑셀등록 화면에 이 묶음 엑셀을 넣고 [신청하기]까지 눌러요."
        : "시험 올리기예요. Aside가 에이셉 엑셀등록 화면을 끝까지 채워 보고 확인만 해요(신청은 안 해요).";
      if (!window.confirm(`${what} 예치금 자동결제[배송비]는 끄고 올려요. 시작할까요?`)) return;
      return asapApi.upload(id);
    }, "올리기를 시작하지 못했어요.");

  const submitUpload = () =>
    run(async () => {
      if (
        !window.confirm(
          "시험 올리기와 같은 엑셀로 에이셉에 신청할까요? Aside가 모든 확인을 다시 하고 [신청하기]를 눌러요. 예치금 자동결제[배송비]는 끄고 올려요.",
        )
      )
        return;
      return asapApi.submitUpload(id);
    }, "신청을 시작하지 못했어요.");

  const submitBlock =
    bundle.submit_block ||
    (!bundle.agent_online ? "PC의 연결기(Aside)가 꺼져 있어요. 연결기를 켠 뒤 눌러 주세요." : "");

  const cancelUpload = (jobId: number) =>
    run(async () => {
      await asapApi.cancelUpload(jobId);
      return asapApi.bundle(id);
    }, "올리기를 멈추지 못했어요.");

  const remove = () =>
    run(async () => {
      if (!window.confirm("이 묶음을 지울까요? 들어 있던 주문은 구매 목록에 그대로 남아요.")) return;
      await asapApi.deleteBundle(id);
      router.replace("/bundles");
    }, "묶음을 지우지 못했어요.");

  return (
    <main>
      <Link href="/bundles" className="back">
        묶음 목록
      </Link>
      <div className="page-head">
        <h1 className="mono">{bundle.bundle_no}</h1>
        <span className={`badge ${bundle.purpose}`}>{PURPOSE_LABEL[bundle.purpose]}</span>
      </div>
      <ol className="steps" aria-label="진행 단계">
        {STEPS.map((s, i) => (
          <li
            key={s.status}
            className={i < stepIndex ? "done" : i === stepIndex ? "current" : undefined}
            aria-current={i === stepIndex ? "step" : undefined}
          >
            {s.label}
          </li>
        ))}
      </ol>
      <p>
        주문 {bundle.order_count}건 · <strong>¥{bundle.total_cny}</strong>{" "}
        <span className="muted">(약 {bundle.approx_usd}달러)</span>
      </p>

      {error && (
        <div className="notice error" role="alert">
          {error.split("\n").map((line, i) => (
            <p key={i}>{line}</p>
          ))}
        </div>
      )}

      {/* 막힘: 무엇을 어디서 고치는지 */}
      {editable && (check.missing.length > 0 || check.errors.length > 0) && (
        <div className="notice error" role="note">
          <p>
            <strong>엑셀을 받으려면 고쳐 주세요</strong>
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

      <section className="section">
        <h2>들어간 주문</h2>
        {bundle.orders.length === 0 && <p className="muted">아직 없어요. 아래에서 골라 넣어 주세요.</p>}
        <div className="stack">
          {bundle.orders.map((order) => (
            <div key={order.id} className="card">
              <OrderBody order={order} />
              <div className="actions">
                <Link href={`/orders/${order.id}`} className="btn ghost small">
                  {order.tracking_problem ? "트래킹 번호 적기" : "주문 고치기"}
                </Link>
                {editable && (
                  <button
                    type="button"
                    className="btn ghost small"
                    disabled={busy}
                    onClick={() => run(() => asapApi.removeOrder(id, order.id), "주문을 빼지 못했어요.")}
                  >
                    묶음에서 빼기
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      {editable && (
        <section className="section">
          <h2>넣을 수 있는 주문</h2>
          <p className="muted">같은 용도({PURPOSE_LABEL[bundle.purpose]})이고 아직 묶음에 안 든 주문이에요.</p>
          {bundle.available_orders.length === 0 && <p className="muted">넣을 주문이 없어요.</p>}
          <div className="stack">
            {bundle.available_orders.map((order) => {
              const on = picked.includes(order.id);
              return (
                <label key={order.id} className="check-row">
                  <input
                    type="checkbox"
                    checked={on}
                    onChange={() => setPicked(on ? picked.filter((x) => x !== order.id) : [...picked, order.id])}
                  />
                  <div className="stack">
                    <OrderBody order={order} />
                  </div>
                </label>
              );
            })}
          </div>
          {bundle.available_orders.length > 0 && (
            <div className="actions">
              <button type="button" className="btn grow" disabled={busy || picked.length === 0} onClick={addPicked}>
                선택한 주문 넣기{picked.length > 0 ? ` (${picked.length}건)` : ""}
              </button>
            </div>
          )}
        </section>
      )}

      {editable && (
        <section className="section">
          <h2>항구</h2>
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
              <option value="">자동: 지난 묶음과 다른 항구({bundle.ship_method_name})</option>
              {SHIP_PORTS.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </select>
            <p className="hint">이번 묶음은 {bundle.ship_method_name}(으)로 보내요.</p>
          </div>
        </section>
      )}

      <section className="section">
        <h2>에이셉에 자동으로 올리기</h2>
        {bundle.asap_request_no && (
          <p>
            신청서 번호 <strong className="mono">{bundle.asap_request_no}</strong>
          </p>
        )}
        {bundle.upload && <UploadStatus job={bundle.upload} />}
        {bundle.upload?.view === "waiting" && (
          <div className="actions">
            <button
              type="button"
              className="btn ghost small"
              disabled={busy}
              onClick={() => cancelUpload(bundle.upload!.id)}
            >
              올리기 멈추기
            </button>
          </div>
        )}
        {editable && bundle.upload?.view === "ready" && bundle.submit_block !== null && (
          <div className="notice warn" role="note">
            <p>
              <strong>시험 올리기가 잘 됐어요. 이대로 신청할까요?</strong>
            </p>
            <p>누르면 Aside가 같은 엑셀로 모든 확인을 다시 하고 에이셉 [신청하기]를 눌러요.</p>
            {submitBlock && <p>{submitBlock}</p>}
            <div className="actions">
              <button type="button" className="btn grow" disabled={busy || !!submitBlock} onClick={submitUpload}>
                에이셉에 신청하기
              </button>
            </div>
          </div>
        )}
        {editable && bundle.upload?.view !== "waiting" && bundle.upload?.view !== "running" && (
          <>
            <p className="muted">
              {bundle.auto_submit
                ? "Aside가 엑셀을 넣고 [신청하기]까지 눌러요."
                : "먼저 시험 올리기를 해요. Aside가 끝까지 채워 보고 확인만 하고, 신청은 앱에서 한 번 더 승인한 뒤에 해요."}{" "}
              예치금 자동결제[배송비]는 끄고 올려요.
            </p>
            {uploadBlock && <p className="notice error">{uploadBlock}</p>}
            <div className="actions">
              <button type="button" className="btn ghost grow" disabled={busy || !!uploadBlock} onClick={startUpload}>
                {bundle.auto_submit
                  ? "에이셉에 올리기(신청까지)"
                  : bundle.upload?.view === "ready"
                    ? "시험 올리기 다시 하기"
                    : "시험 올리기(신청 안 함)"}
              </button>
            </div>
          </>
        )}
      </section>

      <section className="section">
        <h2>손으로 올리기</h2>
        <div className="notice warn" role="note">
          <p>
            <strong>예치금 자동결제[배송비]는 꺼 주세요.</strong> 입고 사진을 보고 나서 배송비를 내요.
          </p>
          <p>1. [엑셀 받기]를 눌러 파일을 받아요.</p>
          <p>2. 에이셉 마이페이지 → 엑셀대량등록 → 배송대행신청에서 받은 파일을 올려요.</p>
          <p>3. 다 올렸으면 [에이셉에 올렸어요]를 눌러요.</p>
        </div>
        {bundle.status === "applied" && (
          <>
            <p className="muted">에이셉에 올린 묶음이에요. 입고되면 사진을 확인하고 배송비를 내요.</p>
            <div className="actions">
              <button type="button" className="btn ghost small" disabled={busy} onClick={() => setStatus("excel_made")}>
                아직 안 올렸어요(되돌리기)
              </button>
            </div>
          </>
        )}
        {bundle.status === "draft" && (
          <div className="actions">
            <button type="button" className="btn danger small" disabled={busy} onClick={remove}>
              묶음 지우기
            </button>
          </div>
        )}
      </section>

      {editable && (
        <div className="sticky-actions">
          {reason && <p className="hint muted">{reason}</p>}
          <div className="inner">
            {bundle.status === "excel_made" ? (
              <>
                <button type="button" className="btn grow" disabled={busy || !check.can_download} onClick={downloadExcel}>
                  엑셀 다시 받기
                </button>
                <button type="button" className="btn primary grow" disabled={busy} onClick={() => setStatus("applied")}>
                  에이셉에 올렸어요
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn primary grow"
                disabled={busy || !check.can_download}
                onClick={downloadExcel}
              >
                엑셀 받기
              </button>
            )}
          </div>
        </div>
      )}
    </main>
  );
}
