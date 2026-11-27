"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import PushSetup from "../components/PushSetup";
import { api, type HomeState } from "../lib/api";

// 처음 화면: 지금 할 일을 먼저 보인다. 기능별 할 일은 각 담당이 /api/home에 등록한다.
const LEVEL_BADGE = { action: "할 일", warn: "확인", wait: "진행 중" } as const;
const LEVEL_CLASS = { action: "badge business", warn: "badge error", wait: "badge" } as const;

export default function Home() {
  const [home, setHome] = useState<HomeState | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    const load = () =>
      api.home().then(
        (h) => alive && (setHome(h), setError("")),
        (e) => alive && setError(e instanceof Error ? e.message : "불러오지 못했어요."),
      );
    load();
    const timer = setInterval(load, 15000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  return (
    <main>
      <h1>{home ? `${home.user.display_name}님, 안녕하세요` : "안녕하세요"}</h1>
      <PushSetup />
      {error && <p className="notice error">{error}</p>}
      {home && !home.agent.online && (
        <p className="notice warn">
          자동 도우미 PC가 꺼져 있어요. 고르기·결제·신청이 잠시 멈춰요.
          {home.user.is_admin ? " 서버 노트북의 연결기와 Aside를 확인해 주세요." : " 관리자(아들)에게 알렸어요."}
        </p>
      )}

      {home && home.items.length > 0 && (
        <section className="section">
          <h2>지금 할 일</h2>
          <div className="stack">
            {home.items.map((item, i) => {
              const level = item.level ?? "wait";
              return (
                <Link key={i} href={item.url ?? "/"} className="card link-card">
                  <div className="row">
                    <span className={LEVEL_CLASS[level]}>{LEVEL_BADGE[level]}</span>
                    <strong>{item.title}</strong>
                  </div>
                  {item.detail && <span className="card-sub">{item.detail}</span>}
                </Link>
              );
            })}
          </div>
        </section>
      )}

      <section className="section">
        {home && home.items.length === 0 && <p className="muted">지금 할 일은 없어요.</p>}
        <div className="stack">
          <Link href="/pick" className="btn primary">
            고르기 시작
          </Link>
          <Link href="/orders" className="card link-card">
            <strong>구매 목록</strong>
            <span className="card-sub">산 물건과 운송장 번호를 봐요.</span>
          </Link>
          <Link href="/bundles" className="card link-card">
            <strong>배송신청</strong>
            <span className="card-sub">한 번에 보낼 물건을 묶어 에이셉에 신청해요.</span>
          </Link>
          <Link href="/shipments" className="card link-card">
            <strong>배송내역</strong>
            <span className="card-sub">신청한 물건이 어디까지 왔는지 보고, 받은 것은 넘겨요.</span>
          </Link>
        </div>
      </section>
    </main>
  );
}
