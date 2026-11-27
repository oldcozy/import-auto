"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import OrderForm from "../../../components/pdd/OrderForm";
import { pddApi } from "../../../lib/api";

export default function NewOrderPage() {
  const router = useRouter();
  return (
    <main>
      <Link href="/orders" className="back">
        구매 목록
      </Link>
      <h1>주문 적기</h1>
      <p className="muted">핀둬둬에서 이미 결제한 주문을 적어요.</p>
      <OrderForm
        submitLabel="저장하기"
        onSubmit={async (body) => {
          await pddApi.createOrder(body);
          router.push("/orders");
        }}
      />
    </main>
  );
}
