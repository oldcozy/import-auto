"use client";

// 배송신청: 구매 목록의 물건을 상자 하나로 모아 에이셉에 신청한다. 그 뒤(창고 도착·배송비·출고·받음)는 배송내역(/shipments).
// 화면 말은 docs/ui-guide.md '화면 말'(묶음 → 상자, 묶음번호는 관리자에게만).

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
  const [available, setAvailable] = useState<{
    order_count: number;
    item_count: number;
    settings_missing: boolean;
  } | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    asapApi.bundles().then(setBundles, (e) => setError(e instanceof Error ? e.message : "상자를 불러오지 못했어요."));
    asapApi.available().then(
      (a) => {
        setAvailable(a);
        setIsAdmin(a.is_admin);
      },
      () => setAvailable(null),
    );
  }, []);

  async function create(purpose: Purpose) {
    setBusy(true);
    setError("");
    try {
      const bundle = await asapApi.createBundle(purpose);
      router.push(`/bundles/${bundle.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "상자를 만들지 못했어요.");
      setBusy(false);
    }
  }

  const applying = bundles?.filter((b) => APPLY_STATUSES.includes(b.status)) ?? [];
  // 비어 있는 모으는 중 상자가 있으면 새로 만들지 않고 그것을 연다(빈 상자가 계속 생기지 않게)
  const emptyDraft = bundles?.find((b) => b.status === "draft" && b.order_count === 0) ?? null;
  // 배송내역 카드: 신청한 뒤 아직 안 받은 상자(오는 중)와 받은 상자를 따로 센다
  const coming = bundles?.filter((b) => b.status !== "draft" && b.status !== "excel_made" && b.status !== "received").length ?? 0;
  const receivedCount = bundles?.filter((b) => b.status === "received").length ?? 0;
  // 넣을 물건이 없으면 새 상자를 만들 수 없게 흐리게 한다(모르면 막지 않음)
  const nothingToAdd = available !== null && available.item_count === 0;

  return (
    <main>
      <div className="page-head">
        <h1>배송신청</h1>
        <Link href="/asap/settings" className="btn small">
          신청 정보
        </Link>
      </div>
      <p className="muted">구매 목록의 물건을 상자 하나로 모아 에이셉에 보내 달라고 신청해요.</p>
      {available?.settings_missing && (
        <div className="notice warn" role="note">
          <p>
            <strong>받는 사람 정보를 먼저 적어 주세요.</strong>
          </p>
          <p>
            <Link href="/asap/settings" className="btn ghost small">
              받는 사람 정보 적기
            </Link>
          </p>
        </div>
      )}
      {available && (
        <p>
          {available.item_count > 0 ? (
            <>
              상자에 넣을 수 있는 물건 <strong>{available.item_count}개</strong>
            </>
          ) : (
            <span className="muted">상자에 넣을 물건이 아직 없어요. 구매 목록에 트래킹 넘버가 들어온 물건이 생기면 여기서 모아요.</span>
          )}
        </p>
      )}

      <div className="actions">
        {emptyDraft ? (
          <Link href={`/bundles/${emptyDraft.id}`} className="btn primary grow">
            모으는 중인 상자 열기
          </Link>
        ) : (
          <button
            type="button"
            className="btn primary grow"
            disabled={busy || nothingToAdd}
            onClick={() => create("personal")}
          >
            새 상자 만들기
          </button>
        )}
      </div>

      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      <section className="section">
        {bundles === null && !error && <p className="muted">불러오는 중…</p>}
        {bundles !== null && applying.length === 0 && (
          <p className="muted">
            {nothingToAdd ? "신청할 상자가 없어요." : "신청할 상자가 없어요. [새 상자 만들기]를 눌러 아직 안 보낸 물건을 모아요."}
          </p>
        )}
        <div className="stack">
          {applying.map((b) => (
            <Link key={b.id} href={`/bundles/${b.id}`} className="card link-card">
              <div className="row">
                <strong>{b.box_name}</strong>
                {b.purpose !== "personal" && <span className={`badge ${b.purpose}`}>{PURPOSE_LABEL[b.purpose]}</span>}
                <span className={`badge ${STATUS_TONE[b.status] ?? ""}`}>{BUNDLE_STATUS_LABEL[b.status] ?? b.status}</span>
              </div>
              <span className="card-sub">
                약 {b.approx_krw}원
                {isAdmin && (
                  <>
                    {" · "}
                    <span className="mono">{b.bundle_no}</span>
                  </>
                )}
              </span>
              {b.tracking_problem_count > 0 && (
                <div className="row">
                  <span className="badge error">트래킹 넘버 없는 주문 {b.tracking_problem_count}건</span>
                </div>
              )}
              {b.status === "applied" && <span className="card-sub">신청했어요. 배송내역에서 따라가요.</span>}
            </Link>
          ))}
        </div>
      </section>

      {(coming > 0 || receivedCount > 0) && (
        <section className="section">
          <Link href="/shipments" className="card link-card">
            <strong>배송내역에서 보기</strong>
            <span className="card-sub">
              {[coming > 0 && `오는 중 ${coming}개`, receivedCount > 0 && `받은 상자 ${receivedCount}개`].filter(Boolean).join(" · ")}
            </span>
          </Link>
        </section>
      )}
    </main>
  );
}
