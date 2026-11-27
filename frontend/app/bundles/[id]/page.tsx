"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  asapApi,
  BUNDLE_STATUS_LABEL,
  PURPOSE_LABEL,
  SHIP_PORTS,
  type BundleDetail,
  type BundleOrder,
} from "../../../lib/api";

function message(e: unknown, fallback: string) {
  return e instanceof Error ? e.message : fallback;
}

function OrderLines({ order }: { order: BundleOrder }) {
  return (
    <>
      <strong>주문 {order.pdd_order_no || `#${order.id}`}</strong>
      <span className="card-sub">
        운송장 {order.tracking_no || "없음"} · ¥{order.total_cny}
      </span>
      {order.items.map((item) => (
        <span key={item.id} className="card-sub">
          {item.name_en || item.title || "이름 없음"} · ¥{item.unit_price_cny} × {item.qty}
          {[item.color, item.size].filter(Boolean).length > 0 && ` (${[item.color, item.size].filter(Boolean).join(", ")})`}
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
  const [excelDone, setExcelDone] = useState(false);

  const load = useCallback(() => {
    asapApi.bundle(id).then(setBundle, (e) => setError(message(e, "묶음을 불러오지 못했어요.")));
  }, [id]);

  useEffect(load, [load]);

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

  const addPicked = () =>
    run(async () => {
      const next = await asapApi.addOrders(id, picked);
      setPicked([]);
      setExcelDone(false);
      return next;
    }, "주문을 넣지 못했어요.");

  const downloadExcel = () =>
    run(async () => {
      await asapApi.downloadExcel(id, bundle.bundle_no);
      setExcelDone(true);
      return asapApi.bundle(id);
    }, "엑셀을 만들지 못했어요.");

  const remove = () =>
    run(async () => {
      if (!window.confirm("이 묶음을 지울까요? 들어 있던 주문은 구매 목록에 그대로 남아요.")) return;
      await asapApi.deleteBundle(id);
      router.replace("/bundles");
    }, "묶음을 지우지 못했어요.");

  return (
    <main>
      <p>
        <Link href="/bundles" className="muted">
          ← 묶음 목록
        </Link>
      </p>
      <div className="row">
        <h1>묶음 {bundle.bundle_no}</h1>
        <span className={`badge ${bundle.purpose}`}>{PURPOSE_LABEL[bundle.purpose]}</span>
      </div>
      <p className="muted">
        {BUNDLE_STATUS_LABEL[bundle.status] ?? bundle.status} · 주문 {bundle.order_count}건 · ¥{bundle.total_cny} (약{" "}
        {bundle.approx_usd}달러)
      </p>

      {error && (
        <div className="notice error" role="alert">
          {error.split("\n").map((line, i) => (
            <p key={i}>{line}</p>
          ))}
        </div>
      )}

      {/* 막힘과 알림 */}
      {(check.errors.length > 0 || check.missing.length > 0) && (
        <div className="notice error" role="note">
          <p>
            <strong>엑셀을 받으려면 고쳐 주세요</strong>
          </p>
          {check.missing.map((m, i) => (
            <p key={`m${i}`}>{m}</p>
          ))}
          {check.missing.length > 0 && (
            <p>
              <Link href="/asap/settings">신청 정보 고치러 가기</Link>
            </p>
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

      <h2>들어간 주문</h2>
      {bundle.orders.length === 0 && <p className="muted">아직 없어요. 아래에서 골라 넣어 주세요.</p>}
      <div className="stack">
        {bundle.orders.map((order) => (
          <div key={order.id} className="card">
            <OrderLines order={order} />
            {editable && (
              <div className="actions">
                <button
                  type="button"
                  className="btn ghost small"
                  disabled={busy}
                  onClick={() =>
                    run(async () => {
                      const next = await asapApi.removeOrder(id, order.id);
                      setExcelDone(false);
                      return next;
                    }, "주문을 빼지 못했어요.")
                  }
                >
                  빼기
                </button>
              </div>
            )}
          </div>
        ))}
      </div>

      {editable && (
        <>
          <h2>넣을 수 있는 주문</h2>
          <p className="hint muted">같은 용도({PURPOSE_LABEL[bundle.purpose]})이고 아직 묶음에 안 든 주문이에요.</p>
          {bundle.available_orders.length === 0 && <p className="muted">넣을 주문이 없어요.</p>}
          <div className="stack">
            {bundle.available_orders.map((order) => {
              const on = picked.includes(order.id);
              return (
                <label key={order.id} className="card">
                  <div className="row">
                    <input
                      type="checkbox"
                      checked={on}
                      onChange={() => setPicked(on ? picked.filter((x) => x !== order.id) : [...picked, order.id])}
                    />
                    <OrderLines order={order} />
                  </div>
                </label>
              );
            })}
          </div>
          {bundle.available_orders.length > 0 && (
            <div className="actions">
              <button type="button" className="btn grow" disabled={busy || picked.length === 0} onClick={addPicked}>
                고른 주문 {picked.length}건 넣기
              </button>
            </div>
          )}

          <h2>항구</h2>
          <form className="form" onSubmit={(e) => e.preventDefault()}>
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
          </form>
        </>
      )}

      <h2>에이셉에 올리기</h2>
      <div className="notice warn" role="note">
        <p>
          <strong>예치금 자동결제[배송비]는 꺼 주세요.</strong> 입고 사진을 보고 나서 배송비를 내요.
        </p>
        <p>1. [엑셀 받기]를 눌러 파일을 받아요.</p>
        <p>2. 에이셉 마이페이지 → 엑셀대량등록 → 배송대행신청에서 받은 파일을 올려요.</p>
        <p>3. 다 올렸으면 아래 [에이셉에 올렸어요]를 눌러요.</p>
      </div>

      {editable && (
        <div className="actions">
          <button
            type="button"
            className="btn primary grow"
            disabled={busy || !check.can_download}
            onClick={downloadExcel}
          >
            {bundle.status === "excel_made" ? "엑셀 다시 받기" : "엑셀 받기"}
          </button>
        </div>
      )}
      {excelDone && bundle.status === "excel_made" && (
        <p className="muted">엑셀을 받았어요. 에이셉에 올린 뒤 아래 버튼을 눌러 주세요.</p>
      )}
      {bundle.status === "excel_made" && (
        <div className="actions">
          <button
            type="button"
            className="btn grow"
            disabled={busy}
            onClick={() => run(() => asapApi.updateBundle(id, { status: "applied" }), "상태를 바꾸지 못했어요.")}
          >
            에이셉에 올렸어요
          </button>
        </div>
      )}
      {bundle.status === "applied" && (
        <>
          <p className="muted">에이셉에 올린 묶음이에요. 입고되면 사진을 확인하고 배송비를 내요.</p>
          <div className="actions">
            <button
              type="button"
              className="btn ghost small"
              disabled={busy}
              onClick={() =>
                run(() => asapApi.updateBundle(id, { status: "excel_made" }), "상태를 바꾸지 못했어요.")
              }
            >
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
    </main>
  );
}
