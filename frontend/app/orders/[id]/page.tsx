"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import OrderForm from "../../../components/pdd/OrderForm";
import { pddApi, type Order } from "../../../lib/api";

export default function EditOrderPage() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const id = Number(params.id);
  const [order, setOrder] = useState<Order | null>(null);
  const [error, setError] = useState("");
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    if (!Number.isInteger(id) || id <= 0) {
      setError("주문을 찾지 못했어요");
      return;
    }
    pddApi.order(id).then(setOrder, (e) => setError(e instanceof Error ? e.message : "주문을 불러오지 못했어요."));
  }, [id]);

  return (
    <main>
      <Link href="/orders" className="back">
        구매 목록
      </Link>
      <h1>주문 고치기</h1>
      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
          <p>
            <Link href="/orders">구매 목록으로</Link>
          </p>
        </div>
      )}
      {!order && !error && <p className="muted">불러오는 중…</p>}
      {order && (
        <>
          {order.locked_reason && (
            <div className="notice error" role="note">
              <p>{order.locked_reason}. 결제가 끝나거나 멈춘 뒤에 고칠 수 있어요.</p>
            </div>
          )}
          {order.needs_review && !order.locked_reason && (
            <div className="notice warn" role="note">
              <p>자동 도우미가 채운 세관용 정보(영문 이름·품목번호)가 있어요(&apos;확인 필요&apos; 표시). 맞으면 [확인했어요]를 눌러요.</p>
              <div className="actions">
                <button
                  type="button"
                  className="btn small"
                  disabled={confirming}
                  onClick={async () => {
                    setConfirming(true);
                    try {
                      setOrder(await pddApi.confirmAi(order.id));
                    } catch (e) {
                      setError(e instanceof Error ? e.message : "확인하지 못했어요.");
                    } finally {
                      setConfirming(false);
                    }
                  }}
                >
                  확인했어요
                </button>
              </div>
            </div>
          )}
          {order.excel_missing.length > 0 && (
            <div className="notice warn" role="note">
              <p>엑셀에 필요한 칸이 비었어요({order.excel_missing.join(", ")}). 채워야 에이셉 엑셀을 만들 수 있어요.</p>
            </div>
          )}
          <OrderForm
            key={order.id}
            initial={order}
            submitLabel="고친 내용 저장"
            onSubmit={async (body) => {
              await pddApi.updateOrder(order.id, body);
              router.push("/orders");
            }}
            onDelete={async () => {
              await pddApi.deleteOrder(order.id);
              router.push("/orders");
            }}
          />
        </>
      )}
    </main>
  );
}
