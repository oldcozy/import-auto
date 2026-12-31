"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { api, pddApi, type PddSettings } from "../../../lib/api";
import { Working } from "../../../components/Spinner";

// 고르기 설정(관리자): 고르기 기본 기준. 결제는 사람이 핀둬둬 앱에서 하므로 자동 결제 스위치는 없다(2026-12-02에 뺌).

export default function PickSettingsPage() {
  const [saved, setSaved] = useState<PddSettings | null>(null);
  const [adminOnly, setAdminOnly] = useState(false); // 관리자가 아닌 사람이 주소로 바로 열었을 때
  const [criteria, setCriteria] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  function load(s: PddSettings) {
    setSaved(s);
    setCriteria(s.pick_criteria || s.default_pick_criteria);
  }

  useEffect(() => {
    const fail = (e: unknown) => setError(e instanceof Error ? e.message : "설정을 불러오지 못했어요.");
    api.me().then((me) => (me.is_admin ? pddApi.pddSettings().then(load, fail) : setAdminOnly(true)), fail);
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!saved) return;
    setError("");
    setDone("");
    setBusy(true);
    try {
      const text = criteria.trim();
      const s = await pddApi.savePddSettings({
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
      {!saved && !error && !adminOnly && <Working>불러오는 중…</Working>}
      {adminOnly && (
        <div className="notice" role="note">
          <p>관리자용 화면이에요. 고르기는 그대로 쓰면 돼요.</p>
        </div>
      )}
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
