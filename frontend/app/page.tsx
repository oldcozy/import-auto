"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import PushSetup from "../components/PushSetup";
import { api, type HomeItem, type HomeState } from "../lib/api";

// 처음 화면(2026-11-29 사용자: 어머니가 알아보기 쉽게 필요한 것만).
// 위에서부터 인사·할 일 수 → 막힘 알림 → 지금 할 일(서버가 순서를 정함) → 도우미가 하는 중(접힘) → 오는 중 → 고르기 → 알림 켜기. 로그아웃은 맨 위 오른쪽(AppBar, 2026-11-29 사용자).
// 기능별 할 일은 각 담당이 /api/home에 등록한다.

// 맨 위(가장 먼저 할) 카드만 주 단추. '할 일' 배지는 제목 앞에 붙이지 않는다(디자인 점검: 모든 카드에 같은 배지라 뜻이 없음).
function TodoCard({ item, first }: { item: HomeItem; first: boolean }) {
  const warn = item.level === "warn";
  return (
    <Link href={item.url ?? "/"} className="card link-card">
      <div className="row">
        {warn && <span className="badge warn">살펴봐 주세요</span>}
        <strong>{item.title}</strong>
      </div>
      {item.detail && <span className="card-sub">{item.detail}</span>}
      {item.button && <span className={first ? "btn primary small" : "btn small"}>{item.button}</span>}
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

  const todos = home?.items.filter((i) => i.level !== "wait") ?? [];
  const waiting = home?.items.filter((i) => i.level === "wait") ?? [];
  const shipping = home?.shipping;
  const coming = shipping ? shipping.waiting + shipping.in_warehouse + shipping.to_korea : 0;

  return (
    <main>
      <h1>{home ? `${home.user.display_name}님, 안녕하세요` : "안녕하세요"}</h1>
      {home && <p className="muted">{todos.length > 0 ? `오늘 할 일 ${todos.length}개` : "지금 할 일은 없어요."}</p>}
      {error && <p className="notice error">{error}</p>}
      {home && !home.agent.online && (
        <p className="notice warn">
          자동 도우미가 잠시 쉬고 있어요.
          {home.user.is_admin && " 서버 노트북의 연결기와 Aside를 확인해 주세요."}
        </p>
      )}

      {todos.length > 0 && (
        <section className="section">
          <h2>지금 할 일</h2>
          <div className="stack">
            {todos.map((item, i) => (
              <TodoCard key={`${item.source}-${i}`} item={item} first={i === 0} />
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
            <strong>배송 중인 상자 {coming}개</strong>
            {shipping.boxes && shipping.boxes.length > 0 ? (
              shipping.boxes.map((box) => (
                <span key={box.id} className="card-sub">
                  {box.name} — {box.text}
                </span>
              ))
            ) : (
              <span className="card-sub">
                {[
                  shipping.waiting > 0 && `창고 도착 기다림 ${shipping.waiting}개`,
                  shipping.in_warehouse > 0 && `창고에 있음 ${shipping.in_warehouse}개`,
                  shipping.to_korea > 0 && `한국으로 오는 중 ${shipping.to_korea}개`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            )}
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
      </section>
    </main>
  );
}
