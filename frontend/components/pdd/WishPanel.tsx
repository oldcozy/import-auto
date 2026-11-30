"use client";

import type { Candidate, PickState } from "../../lib/api";
import { JobStopped, WAIT_HINT } from "./AgentNotice";
import { displayName } from "./names";
import { Working } from "../Spinner";

// 앱 찜(Wishlist)으로 사기(docs/tasks/pdd-wishlist.md): 찜하러 가는 중인 상품 안내와 찜 확인 결과.

/** 찜하러 가는 중: 지금 연 상품과 어디까지 했는지 */
export function WishProgress({ queue, index, candidates }: { queue: number[]; index: number; candidates: Candidate[] }) {
  const current = candidates.find((c) => c.id === queue[index]);
  return (
    <div className="notice" role="status">
      <p>
        <strong>
          찜하러 가기 {index + 1}/{queue.length}
        </strong>
        {current ? `: ${displayName(current, current.goods_id)}` : ""}
      </p>
      <p>핀둬둬 앱에서 하트(찜)를 누르고 이 화면으로 돌아와요.</p>
    </div>
  );
}

/** 찜 확인 결과(마지막 pdd_wish_check) */
export function WishResult({ state }: { state: PickState }) {
  const job = state.wish_job;
  if (!job) return null;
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
