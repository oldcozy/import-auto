"use client";

import { useState } from "react";
import { pddApi, type Candidate, type Pick, type PickState } from "../../lib/api";
import { checkoutBlocks, checkoutNotices, estimate, lineTotal, type Choice } from "./checkout";

// [결제하기]를 누른 뒤 한 번 더 보는 확인 단계. [네, 결제할게요]가 사람의 승인이다.

type Props = {
  pick: Pick;
  state: PickState;
  chosen: Candidate[];
  choices: Record<number, Choice>;
  onBack: () => void;
  onDone: (next: PickState) => void;
};

export default function CheckoutConfirm({ pick, state, chosen, choices, onBack, onDone }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const est = estimate(chosen, choices, state);
  const blocks = checkoutBlocks(chosen, choices, state, pick.purpose);
  const notices = checkoutNotices(est, state, pick.purpose);
  const s = state.settings;

  async function approve() {
    setBusy(true);
    setError("");
    try {
      const options: Record<string, string> = {};
      const qtys: Record<string, number> = {};
      for (const c of chosen) {
        options[String(c.id)] = choices[c.id]?.option ?? "";
        qtys[String(c.id)] = Number(choices[c.id]?.qty ?? 1);
      }
      onDone(await pddApi.checkout(pick.id, { candidate_ids: chosen.map((c) => c.id), options, qtys }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "승인하지 못했어요.");
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" className="back btn ghost small" onClick={onBack} disabled={busy}>
        목록으로
      </button>
      <h1>이대로 결제할까요?</h1>

      <section className="section">
        <div className="section-card">
          {s.auto_pay ? (
            <div className="notice warn" role="note">
              <p>
                <strong>Aside가 Pay Now를 눌러요.</strong> 결제 화면이 아래 내용과 하나라도 다르면 누르지 않고 멈춰요.
              </p>
            </div>
          ) : (
            <div className="notice" role="note">
              <p>
                <strong>결제 화면까지 가서 맞는지 확인만 해요.</strong> Pay Now는 누르지 않아요(설정: 결제 직전까지).
              </p>
              <p>핀둬둬에 결제 대기 주문이 생길 수 있어요. 직접 결제하거나 두면 취소돼요.</p>
            </div>
          )}
          <div className="stack">
            {chosen.map((c) => (
              <div key={c.id} className="row">
                <span className="title-line">{c.title || c.goods_id}</span>
                <span className="card-sub">
                  {choices[c.id]?.option ? `${choices[c.id].option} · ` : ""}
                  {choices[c.id]?.qty ?? 1}개 · ¥{lineTotal(c, choices[c.id]).toFixed(2)}
                </span>
              </div>
            ))}
          </div>
          <p>
            <strong>
              {chosen.length}건 · 총 ¥{est.cny.toFixed(2)}
            </strong>
            {est.usdPerCny > 0 && <span className="muted"> (약 ${est.usd.toFixed(2)}, 추정)</span>}
          </p>
          <p className="muted">
            결제 한도: 한 건 ¥{s.limit_per_order_cny} · 하루 ¥{s.limit_per_day_cny} · 한 달 ¥{s.limit_per_month_cny}
          </p>
          <p className="muted">물건마다 핀둬둬 주문이 하나씩 생겨요. 결제 화면 금액이 위 금액보다 크면 멈춰요.</p>
        </div>
      </section>

      {blocks.length > 0 && (
        <div className="notice error" role="alert">
          {blocks.map((b) => (
            <p key={b}>{b}</p>
          ))}
        </div>
      )}
      {notices.length > 0 && (
        <div className="notice" role="note">
          {notices.map((n) => (
            <p key={n}>{n}</p>
          ))}
        </div>
      )}
      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}

      <div className="sticky-actions">
        <div className="inner">
          <button type="button" className="btn grow" onClick={onBack} disabled={busy}>
            돌아가기
          </button>
          <button
            type="button"
            className="btn primary grow"
            onClick={() => void approve()}
            disabled={busy || blocks.length > 0 || chosen.length === 0}
          >
            {busy ? "보내는 중…" : "네, 결제할게요"}
          </button>
        </div>
      </div>
    </>
  );
}
