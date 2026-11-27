"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { asapApi, BUNDLE_STATUS_LABEL, PURPOSE_LABEL, type BundleSummary, type Purpose } from "../../lib/api";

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

  return (
    <main>
      <h1>묶음·신청</h1>
      <p className="muted">한 묶음이 에이셉 신청서 한 장이에요. 주문을 묶어서 엑셀을 받아요.</p>

      <div className="actions">
        <button type="button" className="btn primary grow" disabled={busy} onClick={() => create("personal")}>
          새 묶음(개인용)
        </button>
      </div>
      <div className="actions">
        <Link href="/asap/settings" className="btn ghost grow">
          신청 정보(받는 사람·통관번호)
        </Link>
      </div>

      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {bundles === null && !error && <p className="muted">불러오는 중…</p>}
      {bundles !== null && bundles.length === 0 && <p className="muted">아직 묶음이 없어요.</p>}

      <div className="stack">
        {bundles?.map((b) => (
          <Link key={b.id} href={`/bundles/${b.id}`} className="card link-card">
            <div className="row">
              <strong>{b.bundle_no}</strong>
              <span className={`badge ${b.purpose}`}>{PURPOSE_LABEL[b.purpose]}</span>
            </div>
            <span className="card-sub">
              주문 {b.order_count}건 · ¥{b.total_cny} (약 {b.approx_usd}달러)
            </span>
            <span className="card-sub">{BUNDLE_STATUS_LABEL[b.status] ?? b.status}</span>
          </Link>
        ))}
      </div>
    </main>
  );
}
