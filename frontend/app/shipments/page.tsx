"use client";

// 배송내역: 에이셉에 신청한 뒤 창고 도착 → 입고 사진 → 배송비 → 출고 → 한국 운송장 → 받음.
// 상태는 자동 도우미가 에이셉 신청 내역을 읽기만 해서 하루 3번 가져온다. 배송비 결제는 사람이 에이셉에서 한다.

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ImageViewer from "../../components/ImageViewer";
import { BUNDLE_STATUS_LABEL, shipmentApi, type BundleStatus, type Shipment, type ShipmentList } from "../../lib/api";

const STEPS = ["신청", "입고", "배송비", "출고", "받음"];
// 지금 하고 있는 단계(이전은 끝남). received는 모두 끝남.
const CURRENT: Partial<Record<BundleStatus, number>> = {
  applied: 1,
  arrived: 2,
  payment_wait: 2,
  shipping_paid: 3,
  shipped: 4,
  received: 5,
};

function shortDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return `${d.getMonth() + 1}월 ${d.getDate()}일`;
}

function timeOf(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function Steps({ status }: { status: BundleStatus }) {
  const current = CURRENT[status] ?? 0;
  return (
    <ol className="steps" aria-label="배송 단계">
      {STEPS.map((label, i) => (
        <li
          key={label}
          className={i < current ? "done" : i === current ? "current" : undefined}
          aria-current={i === current ? "step" : undefined}
        >
          {label}
        </li>
      ))}
    </ol>
  );
}

// 앱에서 올리지 않고 에이셉 신청 내역에서 찾아 만든 묶음
function FoundBadge({ s }: { s: Shipment }) {
  return s.found_in_asap ? <span className="badge">에이셉에서 찾음</span> : null;
}

function ShipmentCard({
  s,
  busy,
  onReceived,
}: {
  s: Shipment;
  busy: boolean;
  onReceived: (id: number) => void;
}) {
  return (
    <div className="card">
      <div className="row">
        <strong className="mono">{s.bundle_no}</strong>
        <span className={`badge ${s.status === "payment_wait" || s.status === "arrived" ? "warn" : "ok"}`}>
          {BUNDLE_STATUS_LABEL[s.status] ?? s.status}
        </span>
        <FoundBadge s={s} />
      </div>
      <Steps status={s.status} />
      <span className="card-sub">
        물건 {s.item_count}개
        {s.arrived_count > 0 && ` · 창고에 ${s.arrived_count}개 도착`}
        {s.weight_text && ` · ${s.weight_text}`}
        {s.asap_state && ` · 에이셉: ${s.asap_state}`}
      </span>
      {s.asap_request_no && s.asap_request_no !== s.bundle_no && (
        <span className="card-sub">
          신청서 <span className="mono">{s.asap_request_no}</span>
        </span>
      )}

      {s.photos.length > 0 && (
        <>
          <span className="card-sub">입고 사진(눌러서 크게 보기)</span>
          <ImageViewer images={s.photos} alt="입고 사진" max={30} />
        </>
      )}
      {s.status === "arrived" && s.photos.length === 0 && (
        <span className="card-sub">입고 사진은 에이셉 신청 내역에서 볼 수 있어요.</span>
      )}

      {s.status === "payment_wait" && (
        <div className="notice warn" role="note">
          <p>
            <strong>배송비 {s.shipping_fee_text || ""}를 에이셉에서 결제해 주세요.</strong>
          </p>
          {s.storage_deadline && <p>{shortDate(s.storage_deadline)}쯤 지나면 보관료가 붙어요.</p>}
          <p>결제는 앱이 하지 않아요. 에이셉 신청 내역에서 직접 해 주세요.</p>
        </div>
      )}
      {s.status !== "payment_wait" && s.shipping_fee_text && <span className="card-sub">배송비 {s.shipping_fee_text}</span>}

      {s.kr_tracking.length > 0 && (
        <span className="card-sub">
          {s.kr_carrier || "한국 택배"}{" "}
          {s.kr_tracking.map((t) =>
            t.url ? (
              <a key={t.number} className="mono" href={t.url} target="_blank" rel="noreferrer">
                {t.number}{" "}
              </a>
            ) : (
              <span key={t.number} className="mono">
                {t.number}{" "}
              </span>
            ),
          )}
        </span>
      )}

      <div className="actions">
        {s.status === "shipped" && (
          <button type="button" className="btn grow" disabled={busy} onClick={() => onReceived(s.id)}>
            받았어요
          </button>
        )}
        <Link href={`/bundles/${s.id}`} className="btn ghost small">
          묶음 보기
        </Link>
      </div>
    </div>
  );
}

export default function ShipmentsPage() {
  const [data, setData] = useState<ShipmentList | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    shipmentApi.list().then(setData, (e) => setError(e instanceof Error ? e.message : "불러오지 못했어요."));
  }, []);
  useEffect(load, [load]);

  const jobStatus = data?.status_job?.status;
  const checking = jobStatus === "queued" || jobStatus === "running";
  useEffect(() => {
    if (!checking) return;
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [checking, load]);

  async function run(action: () => Promise<ShipmentList>, fallback: string) {
    setBusy(true);
    setError("");
    try {
      setData(await action());
    } catch (e) {
      setError(e instanceof Error ? e.message : fallback);
    } finally {
      setBusy(false);
    }
  }

  const received = (id: number) => {
    if (!window.confirm("이 묶음을 받았나요? '받은 것'으로 옮겨요.")) return;
    run(() => shipmentApi.received(id), "바꾸지 못했어요.");
  };

  return (
    <main>
      <div className="page-head">
        <h1>배송내역</h1>
        <button
          type="button"
          className="btn ghost small"
          disabled={busy || checking || !data || data.active.length === 0}
          onClick={() => run(shipmentApi.refresh, "확인을 시작하지 못했어요.")}
        >
          지금 확인하기
        </button>
      </div>
      <p className="muted">
        에이셉에 신청한 묶음이에요. 하루 3번({data?.check_times.join("·") ?? "09:00·13:00·18:00"}) 에이셉에서 확인해요.
        {data?.status_job?.finished_at && ` 마지막 확인 ${timeOf(data.status_job.finished_at)}.`}
      </p>

      {checking && (
        <p className="notice">
          에이셉에서 확인하는 중이에요. 화면을 닫아도 돼요. 바뀐 것이 있으면 알림이 와요.
          {data && !data.agent_online && " PC가 꺼져 있어요. 관리자(아들)에게 알렸어요."}
        </p>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {!data && !error && <p className="muted">불러오는 중…</p>}
      {data && data.active.length === 0 && (
        <p className="muted">
          오는 중인 묶음이 없어요. <Link href="/bundles">배송신청</Link>에서 묶음을 신청해요.
        </p>
      )}

      <div className="stack">
        {data?.active.map((s) => <ShipmentCard key={s.id} s={s} busy={busy} onReceived={received} />)}
      </div>

      {data && data.received.length > 0 && (
        <section className="section">
          <details className="more">
            <summary>받은 것 {data.received.length}개</summary>
            <div className="stack">
              {data.received.map((s) => (
                <div key={s.id} className="card">
                  <div className="row">
                    <strong className="mono">{s.bundle_no}</strong>
                    <span className="badge ok">받음</span>
                    <FoundBadge s={s} />
                    <span className="muted">{shortDate(s.received_at)}</span>
                  </div>
                  <span className="card-sub">
                    물건 {s.item_count}개{s.shipping_fee_text && ` · 배송비 ${s.shipping_fee_text}`}
                    {s.shipped_at && ` · ${shortDate(s.shipped_at)} 출고`}
                  </span>
                  {s.asap_request_no && s.asap_request_no !== s.bundle_no && (
                    <span className="card-sub">
                      신청서 <span className="mono">{s.asap_request_no}</span>
                    </span>
                  )}
                  <div className="actions">
                    <button
                      type="button"
                      className="btn ghost small"
                      disabled={busy}
                      onClick={() => run(() => shipmentApi.undoReceived(s.id), "되돌리지 못했어요.")}
                    >
                      아직 안 받았어요(되돌리기)
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </details>
        </section>
      )}
    </main>
  );
}
