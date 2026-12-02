"use client";

import Link from "next/link";
import type { PickOrder } from "../../lib/api";
import BackToPick from "./BackToPick";
import { displayName } from "./names";

// 고른 물건 중 주문서와 이어진 것: 앱에서 사서 가져오기가 이은 주문(결제됨)과, 예전 방식(루다가 결제하던 때)이 남긴 주문.
// 여기서 결제를 시작하는 단추는 없다. 결제는 사람이 핀둬둬 앱에서 한다.

function orderState(o: PickOrder): { badge: string; cls: string; text: string } {
  if (o.status === "paid") {
    return { badge: "결제됨", cls: "ok", text: "구매 목록에 모여요" };
  }
  if (o.status === "failed") {
    return { badge: "멈춤", cls: "error", text: "결제하지 않고 멈췄어요. 고르기로 되돌려 앱에서 찜해요." };
  }
  if (["approved", "paying", "needs_check"].includes(o.status)) {
    return { badge: "확인 필요", cls: "warn", text: "결제됐는지 몰라요. 핀둬둬 내 주문에서 확인해 주세요." };
  }
  return { badge: "", cls: "", text: "" };
}

type Props = {
  orders: PickOrder[];
  isAdmin?: boolean;
  /** [고르기로 되돌리기] 뒤에 화면을 새로 읽는다 */
  onChanged?: () => void;
};

export default function PickOrders({ orders, isAdmin = false, onChanged }: Props) {
  return (
    <section className="section">
      <h2>산 물건</h2>
      <div className="stack">
        {orders.map((o) => {
          const s = orderState(o);
          const total = o.paid_total_cny ?? o.approved_total_cny;
          return (
            <div key={o.order_id} className="stack">
              <Link href={`/orders/${o.order_id}`} className="card link-card">
                <div className="title-wrap">{displayName(o)}</div>
                <span className="card-sub">
                  {o.option ? `${o.option} · ` : ""}
                  {o.qty}개{total ? ` · ¥${total}` : ""}
                </span>
                {s.badge && (
                  <div className="card-sub row">
                    <span className={`badge ${s.cls}`}>{s.badge}</span>
                  </div>
                )}
                {s.text && <span className="card-sub">{s.text}</span>}
                {isAdmin && o.pdd_order_no && <span className="card-sub muted mono">주문번호 {o.pdd_order_no}</span>}
              </Link>
              {o.can_back_to_pick && <BackToPick orderId={o.order_id} onDone={() => onChanged?.()} />}
            </div>
          );
        })}
      </div>
    </section>
  );
}
