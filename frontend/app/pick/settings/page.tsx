"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { pddApi, type PddSettings } from "../../../lib/api";
import { Working } from "../../../components/Spinner";

// 고르기 설정: Aside 결제 스위치, 고르기 기본 기준. 결제 금액 한도는 없다(2026-11-27 사용자).
// 남는 안전장치: 사람의 [결제하기] 승인, 개인용 한 번 결제 150달러 미만, 결제 화면 대조, 한 번만 결제.

export default function PickSettingsPage() {
  const [saved, setSaved] = useState<PddSettings | null>(null);
  const [autoPay, setAutoPay] = useState(false);
  const [askingOn, setAskingOn] = useState(false);
  const [confirmedOn, setConfirmedOn] = useState(false);
  const [criteria, setCriteria] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  function load(s: PddSettings) {
    setSaved(s);
    setAutoPay(s.auto_pay);
    setConfirmedOn(false);
    setAskingOn(false);
    setCriteria(s.pick_criteria || s.default_pick_criteria);
  }

  useEffect(() => {
    pddApi.pddSettings().then(load, (e) => setError(e instanceof Error ? e.message : "설정을 불러오지 못했어요."));
  }, []);

  function toggle(next: boolean) {
    setDone("");
    if (next && !saved?.auto_pay && !confirmedOn) {
      setAskingOn(true); // 켤 때는 한 번 더 확인한다
      return;
    }
    setAutoPay(next);
    setAskingOn(false);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!saved) return;
    setError("");
    setDone("");
    setBusy(true);
    try {
      const text = criteria.trim();
      const s = await pddApi.savePddSettings({
        auto_pay: autoPay,
        confirm_auto_pay: autoPay && confirmedOn,
        // 기본 기준과 같으면 빈 글자로 보내 '기본 사용'으로 둔다
        pick_criteria: text === saved.default_pick_criteria.trim() ? "" : text,
      });
      load(s);
      setDone("저장했어요.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "저장하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }

  const isDefault = saved ? criteria.trim() === saved.default_pick_criteria.trim() : true;

  return (
    <main>
      <Link href="/pick" className="back">
        고르기
      </Link>
      <h1>고르기 설정</h1>
      {!saved && !error && <Working>불러오는 중…</Working>}
      {saved && (
        <form onSubmit={submit} noValidate>
          <section className="section">
            <h2>고르기 기본 기준</h2>
            <div className="section-card">
              <div className="field">
                <label htmlFor="criteria">자동 도우미가 고를 때마다 늘 지키는 기준</label>
                <textarea
                  id="criteria"
                  rows={9}
                  maxLength={4000}
                  value={criteria}
                  onChange={(e) => {
                    setCriteria(e.target.value);
                    setDone("");
                  }}
                />
                <span className="hint">요청사항보다 먼저 지켜요. 판매점·후기·가격 비교 기준을 적어요.</span>
              </div>
              <div className="actions">
                <button
                  type="button"
                  className="btn small"
                  disabled={isDefault}
                  onClick={() => {
                    setCriteria(saved.default_pick_criteria);
                    setDone("");
                  }}
                >
                  기본으로 되돌리기
                </button>
                {!isDefault && <span className="muted">기본과 달라요</span>}
              </div>
            </div>
          </section>

          <section className="section">
            <h2>자동 도우미 결제</h2>
            <label className="check-row">
              <input type="checkbox" checked={autoPay} onChange={(e) => toggle(e.target.checked)} />
              <span>
                <strong>자동 도우미가 Pay Now까지 누르기</strong>
                <span className="card-sub">
                  끄면 결제 화면까지 가서 맞는지 확인만 하고 멈춰요. 결제는 사람이 해요.
                </span>
              </span>
            </label>
            {askingOn && (
              <div className="notice warn" role="alert">
                <p>켜면 [결제하기]를 누른 뒤 자동 도우미가 핀둬둬 Pay Now를 눌러요. 핀둬둬는 누르면 바로 결제돼요.</p>
                <p>결제 화면이 승인한 내용과 하나라도 다르면 누르지 않고 멈춰요.</p>
                <div className="actions">
                  <button
                    type="button"
                    className="btn danger grow"
                    onClick={() => {
                      setConfirmedOn(true);
                      setAutoPay(true);
                      setAskingOn(false);
                    }}
                  >
                    네, 켤게요
                  </button>
                  <button type="button" className="btn grow" onClick={() => setAskingOn(false)}>
                    그만두기
                  </button>
                </div>
              </div>
            )}
            {autoPay && !saved.auto_pay && <p className="muted">저장해야 켜져요.</p>}
            <p className="muted">개인용은 한 번 결제가 150달러 미만일 때만 결제해요.</p>
          </section>

          {error && (
            <div className="notice error" role="alert">
              <p>{error}</p>
            </div>
          )}
          {done && (
            <div className="notice" role="status">
              <p>{done}</p>
            </div>
          )}
          <div className="sticky-actions">
            <div className="inner">
              <button type="submit" className="btn primary grow" disabled={busy}>
                {busy ? "저장하는 중…" : "저장하기"}
              </button>
            </div>
          </div>
        </form>
      )}
      {!saved && error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}
    </main>
  );
}
