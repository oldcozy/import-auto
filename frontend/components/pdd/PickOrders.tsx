"use client";

import Link from "next/link";
import type { PickOrder } from "../../lib/api";

// 승인해서 만든 주문서와 Aside 결제 작업 상태.

function payState(o: PickOrder): { badge: string; cls: string; text: string } {
  const job = o.pay_job;
  if (o.status === "paid") {
    return {
      badge: "결제됨",
      cls: "ok",
      text: `주문번호 ${o.pdd_order_no || "?"} · ¥${o.paid_total_cny ?? "?"}`,
    };
  }
  if (!job) return { badge: "대기", cls: "", text: "" };
  if (job.status === "queued") return { badge: "기다리는 중", cls: "", text: "자동 도우미 차례를 기다려요. 화면을 닫아도 돼요. 끝나면 알림이 와요." };
  if (job.status === "running") return { badge: "진행 중", cls: "", text: "자동 도우미가 결제 화면으로 가는 중이에요. 화면을 닫아도 돼요. 끝나면 알림이 와요." };
  if (job.status === "done" && job.stage === "ready") {
    return {
      badge: "대조 맞음",
      cls: "ok",
      text: "결제 화면이 승인한 내용과 맞아요. Pay Now는 누르지 않았어요. 핀둬둬에 결제 대기 주문이 생겼어요. 직접 결제하거나 두면 취소돼요.",
    };
  }
  if (job.status === "needs_check" || o.status === "needs_check") {
    return { badge: "확인 필요", cls: "warn", text: `${job.message} 핀둬둬 주문 목록에서 결제됐는지 확인해 주세요.` };
  }
  if (job.status === "failed" || o.status === "failed") {
    return { badge: "멈춤", cls: "error", text: job.message || "결제하지 않고 멈췄어요." };
  }
  if (job.status === "cancelled") return { badge: "취소", cls: "", text: "" };
  return { badge: o.status, cls: "", text: job.message };
}

export default function PickOrders({ orders, isAdmin = false }: { orders: PickOrder[]; isAdmin?: boolean }) {
  return (
    <section className="section">
      <h2>결제한 것·결제 중</h2>
      <div className="stack">
        {orders.map((o) => {
          const s = payState(o);
          return (
            <Link key={o.order_id} href={`/orders/${o.order_id}`} className="card link-card">
              <div className="title-wrap">{o.title}</div>
              <span className="card-sub">
                {o.option ? `${o.option} · ` : ""}
                {o.qty}개 · 승인 ¥{o.approved_total_cny ?? "?"}
              </span>
              <div className="card-sub row">
                <span className={`badge ${s.cls}`}>{s.badge}</span>
                {o.pay_job && !o.pay_job.pay && o.status !== "paid" && <span className="badge">결제 직전까지</span>}
              </div>
              {s.text && <span className="card-sub">{s.text}</span>}
              {isAdmin && o.pay_job?.tab_left && (
                <span className="card-sub muted">관리자용: 결제 화면 탭은 Aside 브라우저에 남아 있어요.</span>
              )}
            </Link>
          );
        })}
      </div>
    </section>
  );
}
