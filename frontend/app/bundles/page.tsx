"use client";

// 배송신청: 모으는 중 ~ 에이셉 신청까지에 집중한다. 그 뒤(창고 도착·배송비·출고·받음)는 배송내역(/shipments)에서 본다.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  APPLY_STATUSES,
  asapApi,
  BUNDLE_STATUS_LABEL,
  PURPOSE_LABEL,
  type BundleStatus,
  type BundleSummary,
  type Purpose,
} from "../../lib/api";

// 상태 배지 색: 사람이 할 일이 남았으면 warn, 끝났으면 ok
const STATUS_TONE: Partial<Record<BundleStatus, string>> = {
  excel_made: "warn",
  applied: "ok",
};

export default function BundlesPage() {
  const router = useRouter();
  const [bundles, setBundles] = useState<BundleSummary[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    asapApi.bundles().then(setBundles, (e) => setError(e instanceof Error ? e.message : "묶음을 불러오지 못했어요."));
  }, []);

  async function create(purpose: Purpose) {
    setBusy(true);
    setError("");
    try {
      const bundle = await asapApi.createBundle(purpose);
      router.push(`/bundles/${bundle.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "묶음을 만들지 못했어요.");
      setBusy(false);
    }
  }

  const applying = bundles?.filter((b) => APPLY_STATUSES.includes(b.status)) ?? [];
  const later = bundles?.filter((b) => !APPLY_STATUSES.includes(b.status)) ?? [];

  return (
    <main>
      <div className="page-head">
        <h1>배송신청</h1>
        <Link href="/asap/settings" className="btn ghost small">
          신청 정보
        </Link>
      </div>
      <p className="muted">한 번에 보낼 묶음을 만들어 에이셉에 신청해요. 한 묶음이 신청서 한 장이에요.</p>

      <div className="actions">
        <button type="button" className="btn primary grow" disabled={busy} onClick={() => create("personal")}>
          새 묶음 만들기(개인용)
        </button>
      </div>

      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      <section className="section">
        {bundles === null && !error && <p className="muted">불러오는 중…</p>}
        {bundles !== null && applying.length === 0 && <p className="muted">신청할 묶음이 없어요.</p>}
        <div className="stack">
          {applying.map((b) => (
            <Link key={b.id} href={`/bundles/${b.id}`} className="card link-card">
              <div className="row">
                <strong className="mono">{b.bundle_no}</strong>
                <span className={`badge ${b.purpose}`}>{PURPOSE_LABEL[b.purpose]}</span>
                <span className={`badge ${STATUS_TONE[b.status] ?? ""}`}>{BUNDLE_STATUS_LABEL[b.status] ?? b.status}</span>
              </div>
              <span className="card-sub">
                주문 {b.order_count}건 · ¥{b.total_cny} (약 {b.approx_usd}달러)
              </span>
              {b.tracking_problem_count > 0 && (
                <div className="row">
                  <span className="badge error">운송장 번호 없는 주문 {b.tracking_problem_count}건</span>
                </div>
              )}
              {b.status === "applied" && <span className="card-sub">신청했어요. 배송내역에서 따라가요.</span>}
            </Link>
          ))}
        </div>
      </section>

      {later.length > 0 && (
        <section className="section">
          <Link href="/shipments" className="card link-card">
            <strong>배송내역에서 보기</strong>
            <span className="card-sub">창고 도착 뒤의 묶음 {later.length}개(입고 사진·배송비·한국 운송장)</span>
          </Link>
        </section>
      )}
    </main>
  );
}
