"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import PushSetup from "../components/PushSetup";
import { api, type HomeItem, type HomeState } from "../lib/api";

// 처음 화면(2026-11-29 사용자: 어머니가 알아보기 쉽게 필요한 것만).
// 위에서부터 인사 → 막힘 알림 → 할 일(서버가 순서를 정함) → 도우미가 하는 중(접힘) → 알림 켜기(2026-12-01 사용자: '오늘 할 일 N개'·[물건 고르러 가기]·'배송 중인 상자' 칸 뺌, '지금 할 일'→'할 일'. 상자 소식은 할 일 카드와 [배송내역] 탭). 로그아웃은 맨 위 오른쪽(AppBar, 2026-11-29 사용자).
// 막힘 알림은 하나만: 도우미가 꺼져 있으면 그것만, 켜져 있으면 연결이 안 되는 사이트(이슈 #74).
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

const SITE_NAME = { pdd: "핀둬둬", asap: "에이셉" };
const SITE_WORK = { pdd: "고르기, 찜 확인, 핀둬둬에서 가져오기", asap: "에이셉에 올리기, 배송 상태 확인" };
const WORK_JOSA = { pdd: "를", asap: "을" }; // 목록의 마지막 말(가져오기를 / 확인을)

// 로그인 풀림인지 보안 확인인지는 가리지 않고 '연결이 안 돼서'라고만 한다. 핀둬둬 로그인은 어머니도 자기 휴대폰으로 하므로
// 단추를 모두에게 보인다(2026-12-31 사용자, 이슈 #81). 에이셉은 저절로 로그인하므로 단추가 없고, 그만뒀을 때만 한마디 한다.
function BlockedNotice({ sites, sonTold }: { sites: HomeState["blocked_sites"]; sonTold: boolean }) {
  return (
    <div className="notice warn" role="status">
      <p>
        지금은 {sites.map((s) => SITE_NAME[s]).join("와 ")}에 연결이 안 돼서 {sites.map((s) => SITE_WORK[s]).join(", ")}{WORK_JOSA[sites[sites.length - 1]]} 할 수 없어요.
      </p>
      <p>주문 적기와 상자 담기는 돼요.</p>
      {sonTold && <p>{sites.includes("pdd") && "에이셉은 "}아들에게 알렸어요.</p>}
      {sites.includes("pdd") && (
        <p>
          <Link href="/pdd-login" className="btn small">핀둬둬 로그인 QR 보기</Link>
        </p>
      )}
    </div>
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

  const blocked = home?.blocked_sites ?? [];
  const todos = home?.items.filter((i) => i.level !== "wait") ?? [];
  const waiting = home?.items.filter((i) => i.level === "wait") ?? [];

  return (
    <main>
      <h1>{home ? `${home.user.display_name}님, 안녕하세요` : "안녕하세요"}</h1>
      {error && <p className="notice error">{error}</p>}
      {home && !home.agent.online && (
        <p className="notice warn">
          자동 도우미가 잠시 쉬고 있어요.
          {home.user.is_admin && " 서버 노트북의 연결기와 Aside를 확인해 주세요."}
        </p>
      )}

      {home?.agent.online && blocked.length > 0 && <BlockedNotice sites={blocked} sonTold={!home.user.is_admin && home.asap_told} />}

      {todos.length > 0 && (
        <section className="section">
          <h2>할 일</h2>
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

      <section className="section">
        <PushSetup />
      </section>
    </main>
  );
}
