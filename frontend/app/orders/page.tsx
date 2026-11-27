"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { PURPOSE_LABEL, pddApi, type Order } from "../../lib/api";

function orderTitle(order: Order): string {
  const first = order.items[0];
  const name = first ? first.title || first.name_en || "이름 없는 물건" : "물건 없음";
  return order.items.length > 1 ? `${name} 외 ${order.items.length - 1}개` : name;
}

export default function OrdersPage() {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    pddApi.orders().then(setOrders, (e) => setError(e instanceof Error ? e.message : "목록을 불러오지 못했어요."));
  }, []);

  return (
    <main>
      <h1>구매 목록</h1>
      <div className="actions">
        <Link href="/orders/new" className="btn primary grow">
          주문 적기
        </Link>
      </div>

      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}
      {orders === null && !error && <p className="muted">불러오는 중…</p>}
      {orders?.length === 0 && <p className="muted">아직 적은 주문이 없어요. [주문 적기]를 눌러 시작해요.</p>}

      <div className="stack">
        {orders?.map((order) => (
          <Link key={order.id} href={`/orders/${order.id}`} className="card link-card">
            <div className="row">
              <span className={`badge ${order.purpose}`}>{PURPOSE_LABEL[order.purpose]}</span>
              <strong>¥{order.total_cny}</strong>
            </div>
            <span className="card-sub">{orderTitle(order)}</span>
            <span className="card-sub">
              {order.tracking_no ? "운송장 있음" : "운송장 없음"}
              {" · "}
              {order.bundle_no ? `묶음 ${order.bundle_no}` : "묶음 전"}
            </span>
            {order.excel_missing.length > 0 && (
              <div className="notice warn">
                <p>엑셀에 필요한 칸이 비었어요({order.excel_missing.join(", ")})</p>
              </div>
            )}
          </Link>
        ))}
      </div>
    </main>
  );
}
