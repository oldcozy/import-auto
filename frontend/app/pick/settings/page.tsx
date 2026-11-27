"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { pddApi, type PddSettings } from "../../../lib/api";

const MONEY = /^\d+(\.\d{1,2})?$/;

export default function PickSettingsPage() {
  const [saved, setSaved] = useState<PddSettings | null>(null);
  const [autoPay, setAutoPay] = useState(false);
  const [askingOn, setAskingOn] = useState(false);
  const [confirmedOn, setConfirmedOn] = useState(false);
  const [limits, setLimits] = useState({ order: "", day: "", month: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  function load(s: PddSettings) {
    setSaved(s);
    setAutoPay(s.auto_pay);
    setConfirmedOn(false);
    setAskingOn(false);
    setLimits({ order: s.limit_per_order_cny, day: s.limit_per_day_cny, month: s.limit_per_month_cny });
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
    setError("");
    setDone("");
    for (const [label, v] of [
      ["한 건 한도", limits.order],
      ["하루 한도", limits.day],
      ["한 달 한도", limits.month],
    ] as const) {
      if (!MONEY.test(v.trim()) || Number(v) <= 0) {
        setError(`${label}를 0보다 큰 숫자로 적어 주세요.`);
        return;
      }
    }
    setBusy(true);
    try {
      const s = await pddApi.savePddSettings({
        auto_pay: autoPay,
        confirm_auto_pay: autoPay && confirmedOn,
        limit_per_order_cny: limits.order.trim(),
        limit_per_day_cny: limits.day.trim(),
        limit_per_month_cny: limits.month.trim(),
      });
      load(s);
      setDone("저장했어요.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "저장하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <Link href="/pick" className="back">
        고르기
      </Link>
      <h1>결제 설정</h1>
      {!saved && !error && <p className="muted">불러오는 중…</p>}
      {saved && (
        <form onSubmit={submit} noValidate>
          <section className="section">
            <h2>Aside 결제</h2>
            <label className="check-row">
              <input type="checkbox" checked={autoPay} onChange={(e) => toggle(e.target.checked)} />
              <span>
                <strong>Aside가 Pay Now까지 누르기</strong>
                <span className="card-sub">
                  끄면 결제 화면까지 가서 맞는지 확인만 하고 멈춰요. 결제는 사람이 해요.
                </span>
              </span>
            </label>
            {askingOn && (
              <div className="notice warn" role="alert">
                <p>켜면 [결제하기]를 누른 뒤 Aside가 핀둬둬 Pay Now를 눌러요. 핀둬둬는 누르면 바로 결제돼요.</p>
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
          </section>

          <section className="section">
            <h2>결제 한도(위안)</h2>
            <div className="section-card">
              <p className="muted">넘으면 [결제하기]를 막아요.</p>
              <div className="field required">
                <label htmlFor="limit_order">한 건</label>
                <input
                  id="limit_order"
                  inputMode="decimal"
                  value={limits.order}
                  onChange={(e) => setLimits((l) => ({ ...l, order: e.target.value }))}
                />
              </div>
              <div className="grid-2">
                <div className="field required">
                  <label htmlFor="limit_day">하루</label>
                  <input
                    id="limit_day"
                    inputMode="decimal"
                    value={limits.day}
                    onChange={(e) => setLimits((l) => ({ ...l, day: e.target.value }))}
                  />
                </div>
                <div className="field required">
                  <label htmlFor="limit_month">한 달</label>
                  <input
                    id="limit_month"
                    inputMode="decimal"
                    value={limits.month}
                    onChange={(e) => setLimits((l) => ({ ...l, month: e.target.value }))}
                  />
                </div>
              </div>
            </div>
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
