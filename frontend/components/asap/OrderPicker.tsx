// 상자에 넣을 주문 고르기. 보낼 수 있는 것은 위에(모두 선택), 아직 못 보내는 것은 아래에 까닭과 함께.
// 보낼 수 있는지는 서버가 준 blocked만 본다. [선택한 주문 넣기]는 상자 화면의 아래 고정 줄에 있다.

import Link from "next/link";
import type { ReactNode } from "react";
import type { AvailableOrder } from "../../lib/api";

export default function OrderPicker({
  orders,
  picked,
  onChange,
  disabled,
  renderOrder,
}: {
  orders: AvailableOrder[];
  picked: number[];
  onChange: (picked: number[]) => void;
  disabled: boolean;
  renderOrder: (order: AvailableOrder) => ReactNode;
}) {
  const sendable = orders.filter((o) => !o.blocked);
  const blocked = orders.filter((o) => o.blocked);
  const all = sendable.length > 0 && sendable.every((o) => picked.includes(o.id));

  return (
    <section className="section">
      <h2>넣을 수 있는 주문</h2>
      <p className="muted">아직 안 보낸 주문이에요. 골라서 이 상자에 넣어요.</p>
      {orders.length === 0 && <p className="muted">넣을 주문이 없어요. 구매 목록에 결제한 주문이 생기면 여기에 보여요.</p>}
      {sendable.length > 0 && (
        <div>
          <div className="list-tools">
            <label className="select-all">
              <input
                type="checkbox"
                checked={all}
                disabled={disabled}
                onChange={() => onChange(all ? [] : sendable.map((o) => o.id))}
              />
              모두 선택 ({picked.length}/{sendable.length})
            </label>
          </div>
          <div className="stack">
            {sendable.map((order) => {
              const on = picked.includes(order.id);
              return (
                <label key={order.id} className="check-row">
                  <input
                    type="checkbox"
                    checked={on}
                    disabled={disabled}
                    onChange={() => onChange(on ? picked.filter((x) => x !== order.id) : [...picked, order.id])}
                  />
                  <div className="stack">{renderOrder(order)}</div>
                </label>
              );
            })}
          </div>
        </div>
      )}
      {blocked.length > 0 && (
        <>
          <h2>아직 못 보내는 주문 ({blocked.length}건)</h2>
          <div className="stack">
            {blocked.map((order) => (
              <div key={order.id} className="card muted">
                <p>{order.blocked}</p>
                {renderOrder(order)}
                <div className="actions">
                  <Link href={`/orders/${order.id}`} className="btn ghost small">
                    트래킹 넘버 적기
                  </Link>
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
