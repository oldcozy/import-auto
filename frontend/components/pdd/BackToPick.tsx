"use client";

import { useState } from "react";
import { pddApi } from "../../lib/api";

// 예전 방식(루다가 결제하던 때)에 결제하지 않고 멈춘 주문(서버 can_back_to_pick)에만 보이는 단추.
// [고르기로 되돌리기]: 물건을 고르기 목록으로 돌려놓는다. 결제는 앱에서 찜으로 한다.
// 결제됐을 수도 있는 주문(확인 필요)에는 서버가 can_back_to_pick을 주지 않는다.

export default function BackToPick({ orderId, onDone }: { orderId: number; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run() {
    if (!window.confirm("고르기 목록으로 되돌릴까요? 되돌린 뒤 앱에서 찜해서 살 수 있어요.")) return;
    setBusy(true);
    setError("");
    try {
      await pddApi.backToPick(orderId);
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "되돌리지 못했어요.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="actions">
        <button type="button" className="btn small grow" disabled={busy} onClick={() => void run()}>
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
