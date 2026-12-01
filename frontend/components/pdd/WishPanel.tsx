"use client";

import type { Candidate, PickState } from "../../lib/api";
import { JobStopped, WAIT_HINT } from "./AgentNotice";
import { displayName } from "./names";
import { Working } from "../Spinner";

// 앱 찜(Wishlist)으로 사기(docs/tasks/pdd-wishlist.md): 찜하러 가는 중인 상품 안내와 찜 확인 결과.

/** 찜하러 가기 목록(화면 아래 칸): 체크한 물건마다 [열기]. 어느 물건이든 바로 앱으로 열 수 있다(2026-11-30 사용자).
 * 다음에 열 물건(아직 안 연 첫 물건)의 단추만 진하게. 앱에 다녀와도 목록은 남는다(pick 화면이 저장). */
export function WishSheet({
  queue,
  candidates,
  onOpen,
}: {
  queue: number[];
  candidates: Candidate[];
  onOpen: (id: number) => void;
}) {
  const rows = queue.map((id) => candidates.find((c) => c.id === id)).filter((c): c is Candidate => Boolean(c));
  const opened = rows.filter((c) => c.wish_status !== "").length;
  const next = rows.find((c) => c.wish_status === "");
  return (
    <div className="wish-sheet" role="region" aria-label="찜하러 가기">
      <div className="wish-head">
        <strong>앱에서 열어 하트(찜)를 눌러요</strong>
        <span className="muted">
          {rows.length}개 중 {opened}개 열어 봄
        </span>
      </div>
      <ol className="wish-list">
        {rows.map((c) => (
          <li key={c.id} className={c.id === next?.id ? "next" : ""}>
            {c.image_url ? <img className="wish-thumb" src={c.image_url} alt="" /> : <span className="wish-thumb" />}
            <span className="wish-name">{displayName(c, c.goods_id)}</span>
            {c.wish_status === "wished" && <span className="badge ok">찜됨</span>}
            {c.wish_status === "missing" && <span className="badge warn">찜 안 됨</span>}
            {c.wish_status === "opened" && <span className="badge">열어 봄</span>}
            <button
              type="button"
              className={`btn small ${c.id === next?.id ? "primary" : ""}`}
              onClick={() => onOpen(c.id)}
            >
              {c.wish_status === "" ? "열기" : "다시 열기"}
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** 찜 확인 결과(마지막 pdd_wish_check) */
export function WishResult({ state, candidates }: { state: PickState; candidates: Candidate[] }) {
  const job = state.wish_job;
  if (!job) return null;
  // 끝난 결과는 지금 목록에 찜 확인한 물건이 남아 있을 때만 보인다(목록을 비우거나 다시 고르면 옛 결과를 숨김, 2026-12-01 사용자)
  // 멈춘 결과는 찜하러 가기를 한 물건(열어 봄 포함)이 남아 있을 때만
  if (job.status === "done" && !candidates.some((c) => c.wish_status === "wished" || c.wish_status === "missing")) return null;
  if (job.status !== "done" && job.status !== "queued" && job.status !== "running" && !candidates.some((c) => c.wish_status !== "")) {
    return null;
  }
  if (job.status === "queued" || job.status === "running") {
    return (
      <div className="notice" role="status">
        <Working className="">{job.status === "queued" ? "도우미 차례를 기다려요." : "찜했는지 확인하는 중이에요."}</Working>
        <p>{WAIT_HINT}</p>
      </div>
    );
  }
  if (job.status !== "done") return <JobStopped job={job} what="찜 확인하기" isAdmin={state.is_admin} />;
  const r = job.result ?? {};
  if (r.stage !== "wish_checked") return null;
  const usd = r.total_usd != null ? Number(r.total_usd) : null;
  return (
    <section className="section">
      <div className={`notice ${r.over_limit ? "warn" : ""}`} role="status">
        <p>
          <strong>
            {r.checked}개 중 {r.wished}개 찜됨
          </strong>
          {r.wished ? ` · 합계 ¥${r.total_cny}${usd != null ? ` ≈ ${usd.toFixed(0)}달러` : ""}` : ""}
        </p>
        {r.wished > 0 && (
          <p className="muted">찜 목록 가격으로 센 대략값이에요. 색상·사이즈·배송비로 달라질 수 있고, 정확한 금액은 앱 결제 화면에 나와요.</p>
        )}
        {r.no_price > 0 && <p className="muted">가격을 못 읽은 {r.no_price}개는 합계에 없어요.</p>}
        {r.over_limit && <p>한 번에 결제하면 세금이 붙어요. 나눠서 결제하세요.</p>}
        {r.missing > 0 && (
          <p>
            찜이 안 된 것: {(r.missing_names ?? []).join(", ")}
            {r.missing > (r.missing_names ?? []).length ? ` 외 ${r.missing - (r.missing_names ?? []).length}개` : ""}
          </p>
        )}
        {r.wished > 0 && <p>핀둬둬 앱 찜 목록에서 이 상품들만 체크하고 결제해요.</p>}
      </div>
    </section>
  );
}
