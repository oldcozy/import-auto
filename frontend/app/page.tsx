"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import PushSetup from "../components/PushSetup";
import { api, type HomeItem, type HomeState } from "../lib/api";

// 처음 화면(2026-11-29 사용자: 어머니가 알아보기 쉽게 필요한 것만).
// 위에서부터 인사·할 일 수 → 막힘 알림 → 지금 할 일(서버가 순서를 정함) → 도우미가 하는 중(접힘) → 오는 중 → 고르기 → 알림·로그아웃.
// 기능별 할 일은 각 담당이 /api/home에 등록한다.

function TodoCard({ item }: { item: HomeItem }) {
  const warn = item.level === "warn";
  return (
    <Link href={item.url ?? "/"} className="card link-card">
      <div className="row">
        <span className={warn ? "badge warn" : "badge business"}>{warn ? "살펴봐 주세요" : "할 일"}</span>
        <strong>{item.title}</strong>
      </div>
      {item.detail && <span className="card-sub">{item.detail}</span>}
      {item.button && <span className="btn small">{item.button}</span>}
    </Link>
  );
}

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

  async function logout() {
    await api.logout().catch(() => {});
    window.location.replace("/login");
  }

  const todos = home?.items.filter((i) => i.level !== "wait") ?? [];
  const waiting = home?.items.filter((i) => i.level === "wait") ?? [];
  const shipping = home?.shipping;
  const coming = shipping ? shipping.in_china + shipping.to_korea : 0;

  return (
    <main>
      <h1>{home ? `${home.user.display_name}님, 안녕하세요` : "안녕하세요"}</h1>
      {home && <p className="muted">{todos.length > 0 ? `오늘 할 일 ${todos.length}개` : "지금 할 일은 없어요."}</p>}
      {error && <p className="notice error">{error}</p>}
      {home && !home.agent.online && (
        <p className="notice warn">
          자동 도우미가 잠시 쉬고 있어요. 아들에게 알렸어요.
          {home.user.is_admin && " 서버 노트북의 연결기와 Aside를 확인해 주세요."}
        </p>
      )}

      {todos.length > 0 && (
        <section className="section">
          <h2>지금 할 일</h2>
          <div className="stack">
            {todos.map((item, i) => (
              <TodoCard key={`${item.source}-${i}`} item={item} />
            ))}
          </div>
        </section>
      )}

      {waiting.length > 0 && (
        <section className="section">
          <details className="more">
            <summary>도우미가 하는 중 {waiting.length}건</summary>
            <div className="stack">
              {waiting.map((item, i) => (
                <Link key={`${item.source}-${i}`} href={item.url ?? "/"} className="card link-card">
                  <strong>{item.title}</strong>
                  {item.detail && <span className="card-sub">{item.detail}</span>}
                </Link>
              ))}
            </div>
          </details>
        </section>
      )}

      {shipping && coming > 0 && (
        <section className="section">
          <Link href="/shipments" className="card link-card">
            <strong>오는 중인 상자 {coming}개</strong>
            <span className="card-sub">
              {[
                shipping.in_china > 0 && `중국 창고 쪽 ${shipping.in_china}개`,
                shipping.to_korea > 0 && `한국으로 오는 중 ${shipping.to_korea}개`,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </Link>
        </section>
      )}

      <section className="section">
        <Link href="/pick" className={todos.length > 0 ? "btn" : "btn primary"}>
          물건 고르러 가기
        </Link>
      </section>

      <section className="section">
        <PushSetup />
        <div className="actions">
          <button type="button" className="btn ghost small" onClick={logout}>
            로그아웃
          </button>
        </div>
      </section>
    </main>
  );
}
