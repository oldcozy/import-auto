"use client";

import { useState } from "react";
import { pddApi } from "../../lib/api";

// 결제를 누르지 않고 멈춘 주문(서버 can_retry)에만 보이는 단추 두 개.
// [다시 결제하기]: 같은 승인 내용으로 다시(150달러·설정은 서버가 다시 본다). [고르기로 되돌리기]: 색상·사이즈·수량을 바꿔 다시 고른다.
// 눌렀을 수 있는 주문(확인 필요)에는 서버가 can_retry를 주지 않는다.

export default function RetryPay({ orderId, onDone }: { orderId: number; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(action: "retry" | "back") {
    const ask =
      action === "retry"
        ? "처음 고른 그대로 다시 결제할까요? 도우미가 결제 화면을 다시 확인해요."
        : "고르기 목록으로 되돌릴까요? 색상·사이즈·수량을 바꿔 다시 고를 수 있어요.";
    if (!window.confirm(ask)) return;
    setBusy(true);
    setError("");
    try {
      if (action === "retry") await pddApi.retryPay(orderId);
      else await pddApi.backToPick(orderId);
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="actions">
        <button type="button" className="btn small grow" disabled={busy} onClick={() => void run("retry")}>
          다시 결제하기
        </button>
        <button type="button" className="btn small ghost grow" disabled={busy} onClick={() => void run("back")}>
          고르기로 되돌리기
        </button>
      </div>
      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}
    </>
  );
}
