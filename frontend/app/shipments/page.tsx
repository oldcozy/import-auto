"use client";

// 배송내역: 에이셉에 신청한 뒤 창고 도착 → 창고 사진 → 배송비 → 출고 → 한국 트래킹 넘버 → 받음.
// 화면 말은 docs/ui-guide.md '화면 말'. '에이셉에서 찾음', 에이셉 상태 원문, 신청서 번호는 관리자에게만 보인다.
// 상태는 자동 도우미가 에이셉 신청 내역을 읽기만 해서 하루 3번 가져온다. 배송비 결제는 사람이 에이셉에서 한다.

import Link from "next/link";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { useReload } from "../../lib/useReload";
import ArrivalItems, { arrivalSummary } from "../../components/asap/ArrivalItems";
import Steps from "../../components/asap/Steps";
import { BUNDLE_STATUS_LABEL, shipmentApi, type Shipment, type ShipmentList } from "../../lib/api";
import { LoginWaiting } from "../../components/pdd/AgentNotice";
import Spinner, { Working } from "../../components/Spinner";

function shortDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return `${d.getMonth() + 1}월 ${d.getDate()}일`;
}

/** "11월 28일 12:30" 또는 오늘이면 "오늘 12:30"(구매 목록과 같은 모양) */
function timeOf(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  if (d.toDateString() === new Date().toDateString()) return `오늘 ${hm}`;
  return `${d.getMonth() + 1}월 ${d.getDate()}일 ${hm}`;
}

const ASAP_LIST_URL = "https://asap-china.com/mypage/service_list.php"; // 에이셉 신청 내역(배송비 결제는 사람이 여기서)

// 앱에서 올리지 않고 에이셉 신청 내역에서 찾아 만든 상자(관리자에게만)
function FoundBadge({ s, isAdmin }: { s: Shipment; isAdmin: boolean }) {
  return isAdmin && s.found_in_asap ? <span className="badge">에이셉에서 찾음</span> : null;
}

/** 주문일: '11월 27일 주문' 또는 '11월 25일~28일 주문' */
function orderedText(s: Shipment): string {
  if (!s.ordered_from) return "";
  const from = shortDate(s.ordered_from);
  if (!s.ordered_to || s.ordered_to === s.ordered_from) return `${from} 주문`;
  const a = new Date(s.ordered_from);
  const b = new Date(s.ordered_to);
  const to = a.getMonth() === b.getMonth() ? `${b.getDate()}일` : shortDate(s.ordered_to);
  return `${from}~${to} 주문`;
}

// 카드 머리: 물건 이름(제목), 주문일·대략 금액. 물건 사진은 [물건 보기]에 있다. 신청서 번호는 관리자에게만 작은 글씨로
function ShipmentHead({ s, badge, isAdmin }: { s: Shipment; badge: ReactNode; isAdmin: boolean }) {
  return (
    <>
      <div className="row">
        <strong className="title-wrap">{s.title}</strong>
        {badge}
        <FoundBadge s={s} isAdmin={isAdmin} />
      </div>
      <span className="card-sub">
        {[orderedText(s), `물건 ${s.item_count}개`, `약 ${s.approx_krw}원`].filter(Boolean).join(" · ")}
        {isAdmin && (
          <>
            {" · 신청서 "}
            <span className="mono">{s.asap_request_no || s.bundle_no}</span>
          </>
        )}
      </span>
    </>
  );
}

function ShipmentCard({
  s,
  busy,
  isAdmin,
  onReceived,
}: {
  s: Shipment;
  busy: boolean;
  isAdmin: boolean;
  onReceived: (id: number) => void;
}) {
  return (
    <div id={`box-${s.id}`} className="card">
      <ShipmentHead
        s={s}
        badge={
          <span className={`badge ${s.status === "payment_wait" || s.status === "arrived" ? "warn" : "ok"}`}>
            {s.weighing
              ? "무게 재는 중"
              : s.status === "arrived" && s.arrived_count > 0 && s.arrived_count < s.order_count
              ? `창고 도착 ${s.arrived_count}/${s.order_count}`
              : BUNDLE_STATUS_LABEL[s.status] ?? s.status}
          </span>
        }
        isAdmin={isAdmin}
      />
      <Steps status={s.status} waitingText={s.weighing ? "무게 재는 중" : undefined} />
      {s.weighing && <span className="card-sub">물건이 다 도착해서 무게를 재고 있어요. 곧 배송비가 나와요. 나오면 알림이 와요.</span>}
      {(s.arrived_count > 0 || s.weight_text || (isAdmin && s.asap_state)) && (
        <span className="card-sub">
          {[
            arrivalSummary(s),
            s.weight_text,
            isAdmin && s.asap_state && `에이셉: ${s.asap_state}`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
      )}

      {s.status === "arrived" && s.photos.length === 0 && !s.items.some((i) => i.photos.length > 0) && (
        <span className="card-sub">중국 창고에서 찍은 사진은 에이셉 신청 내역에서 볼 수 있어요.</span>
      )}

      {s.status === "payment_wait" && (
        <div className="notice warn" role="note">
          <p>
            <strong>배송비 {s.shipping_fee_text || ""}를 에이셉에서 결제해 주세요.</strong>
          </p>
          {s.storage_deadline && <p>{shortDate(s.storage_deadline)}쯤 지나면 보관료가 붙어요.</p>}
          <p>
            결제는 앱이 하지 않아요.{" "}
            <a href={ASAP_LIST_URL} target="_blank" rel="noreferrer">
              에이셉 열기 ›
            </a>
          </p>
        </div>
      )}
      {s.status !== "payment_wait" && s.shipping_fee_text && <span className="card-sub">배송비 {s.shipping_fee_text}</span>}

      {s.kr_tracking.length > 0 && (
        <span className="card-sub">
          한국 트래킹 넘버{s.kr_carrier && `(${s.kr_carrier})`}{" "}
          {s.kr_tracking.map((t) =>
            t.url ? (
              <a key={t.number} className="mono" href={t.url} target="_blank" rel="noreferrer">
                {t.number}{" "}
              </a>
            ) : (
              <span key={t.number} className="mono">
                {t.number}{" "}
              </span>
            ),
          )}
        </span>
      )}

      <div className="actions">
        {s.status === "shipped" && (
          <button type="button" className="btn grow" disabled={busy} onClick={() => onReceived(s.id)}>
            받았어요
          </button>
        )}
        {isAdmin && (
          <Link href={`/bundles/${s.id}`} className="btn ghost small">
            상자 보기(관리자)
          </Link>
        )}
      </div>
      <ArrivalItems arrival={s} showPending={s.status === "applied" || s.status === "arrived"} />
    </div>
  );
}

export default function ShipmentsPage() {
  const [data, setData] = useState<ShipmentList | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false); // [지금 확인하기]를 보내는 중

  const fetchList = useCallback(() => shipmentApi.list(), []);
  const { loadError, load, discard } = useReload(fetchList, setData, "불러오지 못했어요.", () => setError(""));

  const jobStatus = data?.status_job?.status;
  const checking = jobStatus === "queued" || jobStatus === "running";
  // '마지막 확인'은 마지막으로 성공한 시각만 보인다
  const lastSuccess = (data?.status_job as { last_success_at?: string | null } | null | undefined)?.last_success_at ?? null;
  const failed = jobStatus === "failed" || jobStatus === "needs_check";
  useEffect(() => {
    if (!checking) return;
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, [checking, load]);

  // 홈 카드·알림의 '#box-12'로 그 상자를 보여 준다. 자료가 온 뒤 한 번만 옮겨서, 저절로 다시 불러올 때는 가만히 둔다.
  const [arrivals, setArrivals] = useState(0); // 화면을 띄운 채 알림을 또 누른 횟수
  const movedFor = useRef(-1);
  useEffect(() => {
    const onHash = () => void load(true).then(() => setArrivals((n) => n + 1));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [load]);
  useEffect(() => {
    if (!data || movedFor.current === arrivals) return;
    movedFor.current = arrivals;
    const id = /^#(box-\d+)$/.exec(window.location.hash)?.[1];
    if (!id) return;
    // 주소에서 표시를 지운다: 같은 알림을 다시 눌러도 hashchange가 나서 또 옮긴다
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    const card = document.getElementById(id);
    if (!card) return window.scrollTo(0, 0);
    card.closest("details")?.setAttribute("open", "");
    card.scrollIntoView({ block: "start" });
  }, [data, arrivals]);

  async function run(action: () => Promise<ShipmentList>, fallback: string) {
    setBusy(true);
    setError("");
    try {
      const next = await action();
      discard();
      setData(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : fallback);
      await load(true); // 답만 못 받았으면 바뀐 모습이 보인다
    } finally {
      setBusy(false);
    }
  }

  const received = (id: number) => {
    if (!window.confirm("이 상자를 받았나요? '받은 것'으로 옮겨요.")) return;
    run(() => shipmentApi.received(id), "바꾸지 못했어요.");
  };

  return (
    <main>
      <div className="page-head">
        <h1>배송내역</h1>
        <button
          type="button"
          className="btn small"
          disabled={busy || checking || !data || data.active.length === 0}
          onClick={() => {
            setStarting(true);
            void run(shipmentApi.refresh, "확인을 시작하지 못했어요.").finally(() => setStarting(false));
          }}
        >
          {checking || starting ? (
            <>
              <Spinner />
              확인하는 중…
            </>
          ) : (
            "지금 확인하기"
          )}
        </button>
      </div>
      <p className="muted">에이셉에 신청한 물건이 우리 집에 올 때까지 어디쯤 왔는지 보여 줘요.</p>
      {failed ? (
        <p className="notice warn" role="status">
          이번에는 확인하지 못했어요.{lastSuccess && ` 아래는 ${timeOf(lastSuccess)} 기준이에요.`}
        </p>
      ) : (
        lastSuccess && <p className="muted">마지막 확인 {timeOf(lastSuccess)}</p>
      )}

      {checking && data?.status_job?.login_wait && (
        <div className="notice warn" role="status">
          <LoginWaiting service="asap" isAdmin={data.is_admin} />
          <p>화면을 닫아도 돼요. 바뀐 것이 있으면 알림이 와요.{!data.agent_online && " PC가 꺼져 있어요."}</p>
        </div>
      )}
      {checking && !data?.status_job?.login_wait && (
        <Working className="notice">
          {data?.status_job?.status === "queued" ? "도우미 차례를 기다려요. " : "에이셉에서 확인하는 중이에요. "}
          화면을 닫아도 돼요. 바뀐 것이 있으면 알림이 와요.
          {data && !data.agent_online && " PC가 꺼져 있어요."}
        </Working>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {loadError && (
        <div className="notice error" role="alert">
          <p>{loadError}</p>
          <p>
            <button type="button" className="btn small" onClick={() => void load(true)}>
              다시 불러오기
            </button>
          </p>
        </div>
      )}

      {!data && !loadError && <Working>불러오는 중…</Working>}
      {data && data.active.length === 0 && (
        <p className="muted">
          오는 중인 물건이 없어요. <Link href="/bundles">배송신청</Link>에서 상자를 신청해요.
        </p>
      )}

      <div className="stack">
        {data?.active.map((s) => <ShipmentCard key={s.id} s={s} busy={busy} isAdmin={data.is_admin} onReceived={received} />)}
      </div>

      {data && data.received.length > 0 && (
        <section className="section">
          <details className="more">
            <summary>받은 것 {data.received.length}개</summary>
            <div className="stack">
              {data.received.map((s) => (
                <div key={s.id} id={`box-${s.id}`} className="card">
                  <ShipmentHead s={s} badge={<span className="badge ok">집에 받음</span>} isAdmin={data.is_admin} />
                  {(s.shipped_at || s.received_at || s.shipping_fee_text) && (
                    <span className="card-sub">
                      {[
                        s.shipped_at && `${shortDate(s.shipped_at)} 한국으로 출발`,
                        s.received_at && `${shortDate(s.received_at)} 받음 표시`,
                        s.shipping_fee_text && `배송비 ${s.shipping_fee_text}`,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  )}
                  {/* 2026-11-29 실수로 눌려 상자 3개가 되돌아갔다: 관리자에게만, 확인 창 */}
                  {data.is_admin && (
                    <div className="actions">
                      <button
                        type="button"
                        className="btn ghost small"
                        disabled={busy}
                        onClick={() => {
                          if (!window.confirm("이 상자를 '아직 안 받음'으로 되돌릴까요?")) return;
                          run(() => shipmentApi.undoReceived(s.id), "되돌리지 못했어요.");
                        }}
                      >
                        아직 안 받았어요(되돌리기)
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </details>
        </section>
      )}
    </main>
  );
}
