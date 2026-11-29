"use client";

import { useState } from "react";
import { pddApi, type Candidate, type Pick, type PickState } from "../../lib/api";
import { checkoutBlocks, checkoutNotices, estimate, krwText, lineTotal, type Choice } from "./checkout";
import { displayName } from "./names";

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
  const blocks = checkoutBlocks(chosen, choices, state, "personal");
  const notices = checkoutNotices(est, state, "personal");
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
          {state.is_admin &&
            (s.auto_pay ? (
              <div className="notice warn" role="note">
                <p>
                  <strong>관리자용: 자동 도우미가 Pay Now를 눌러요.</strong> 결제 화면이 아래 내용과 하나라도 다르면 누르지
                  않고 멈춰요.
                </p>
              </div>
            ) : (
              <div className="notice" role="note">
                <p>
                  <strong>관리자용: 결제 화면까지 가서 맞는지 확인만 해요.</strong> Pay Now는 누르지 않아요(설정: 결제
                  직전까지). 핀둬둬에 결제 대기 주문이 생기고, 두면 취소돼요.
                </p>
              </div>
            ))}
          <div className="stack">
            {chosen.map((c) => (
              <div key={c.id} className="row">
                <span className="title-wrap">{displayName(c, c.goods_id)}</span>
                <span className="card-sub">
                  {choices[c.id]?.option ? `${choices[c.id].option} · ` : ""}
                  {choices[c.id]?.qty ?? 1}개 · ¥{lineTotal(c, choices[c.id]).toFixed(2)}
                  {krwText(lineTotal(c, choices[c.id]), state) && ` (${krwText(lineTotal(c, choices[c.id]), state)})`}
                </span>
              </div>
            ))}
          </div>
          <p>
            <strong>
              {chosen.length}건 · 총 ¥{est.cny.toFixed(2)}
              {krwText(est.cny, state) && ` (${krwText(est.cny, state)})`}
            </strong>
            {est.usdPerCny > 0 && <span className="muted"> 약 {est.usd.toFixed(0)}달러</span>}
          </p>
          <p className="muted">
            개인용은 한 번 결제가 {est.dutyFreeUsd}달러 미만이어야 하고, 결제 화면 금액이 위보다 크면 멈춰요.
          </p>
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
