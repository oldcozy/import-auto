"use client";

import Link from "next/link";
import type { PickOrder } from "../../lib/api";
import { STOPPED_TEXT } from "./AgentNotice";
import { displayName } from "./names";
import RetryPay from "./RetryPay";

// 승인해서 만든 주문서와 Aside 결제 작업 상태.

function payState(o: PickOrder): { badge: string; cls: string; text: string } {
  const job = o.pay_job;
  if (o.status === "paid") {
    return { badge: "결제됨", cls: "ok", text: `¥${o.paid_total_cny ?? "?"} · 구매 목록에 모여요` };
  }
  if (!job) return { badge: "대기", cls: "", text: "" };
  if (job.status === "queued") return { badge: "기다리는 중", cls: "", text: "도우미 차례를 기다려요. 끝나면 알림이 와요." };
  if (job.status === "running") return { badge: "진행 중", cls: "", text: "도우미가 결제 화면으로 가는 중이에요. 끝나면 알림이 와요." };
  if (job.status === "done" && job.stage === "ready") {
    return {
      badge: "결제 준비됨",
      cls: "ok",
      text: "핀둬둬 앱의 내 주문에서 결제해 주세요. 두면 하루쯤 뒤 저절로 취소돼요.",
    };
  }
  if (job.status === "needs_check" || o.status === "needs_check") {
    return { badge: "확인 필요", cls: "warn", text: "결제됐는지 몰라요. 핀둬둬 내 주문에서 확인해 주세요. 아들에게도 알렸어요." };
  }
  if (job.status === "failed" || o.status === "failed") {
    // 원문(job.message)은 관리자에게만(아래 '관리자용' 줄). 어머니에게는 '아들에게 알렸어요'까지만
    return { badge: "멈춤", cls: "error", text: `결제하지 않고 ${STOPPED_TEXT}` };
  }
  if (job.status === "cancelled") return { badge: "취소", cls: "", text: "" };
  return { badge: "진행 중", cls: "", text: "" };
}

type Props = {
  orders: PickOrder[];
  isAdmin?: boolean;
  /** [다시 결제하기]·[고르기로 되돌리기] 뒤에 화면을 새로 읽는다 */
  onChanged?: () => void;
};

export default function PickOrders({ orders, isAdmin = false, onChanged }: Props) {
  return (
    <section className="section">
      <h2>결제한 것·결제 중</h2>
      <div className="stack">
        {orders.map((o) => {
          const s = payState(o);
          return (
            <div key={o.order_id} className="stack">
            <Link href={`/orders/${o.order_id}`} className="card link-card">
              <div className="title-wrap">{displayName(o)}</div>
              <span className="card-sub">
                {o.option ? `${o.option} · ` : ""}
                {o.qty}개 · ¥{o.approved_total_cny ?? "?"}
              </span>
              <div className="card-sub row">
                <span className={`badge ${s.cls}`}>{s.badge}</span>
                {isAdmin && o.pay_job && !o.pay_job.pay && o.status !== "paid" && (
                  <span className="badge">Pay Now 결제 직전까지</span>
                )}
              </div>
              {s.text && <span className="card-sub">{s.text}</span>}
              {isAdmin && (o.pay_job?.admin_detail || o.pay_job?.message) && (
                <span className="card-sub muted">관리자용: {o.pay_job?.admin_detail || o.pay_job?.message}</span>
              )}
              {isAdmin && o.pdd_order_no && <span className="card-sub muted mono">주문번호 {o.pdd_order_no}</span>}
              {isAdmin && o.pay_job?.tab_left && (
                <span className="card-sub muted">관리자용: 결제 화면 탭은 Aside 브라우저에 남아 있어요.</span>
              )}
            </Link>
            {o.can_retry && <RetryPay orderId={o.order_id} onDone={() => onChanged?.()} />}
            </div>
          );
        })}
      </div>
    </section>
  );
}
