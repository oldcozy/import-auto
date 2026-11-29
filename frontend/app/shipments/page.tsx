"use client";

// 배송내역: 에이셉에 신청한 뒤 창고 도착 → 창고 사진 → 배송비 → 출고 → 한국 트래킹 넘버 → 받음.
// 화면 말은 docs/ui-guide.md '화면 말'. '에이셉에서 찾음', 에이셉 상태 원문, 신청서 번호는 관리자에게만 보인다.
// 상태는 자동 도우미가 에이셉 신청 내역을 읽기만 해서 하루 3번 가져온다. 배송비 결제는 사람이 에이셉에서 한다.

import Link from "next/link";
import { type ReactNode, useCallback, useEffect, useState } from "react";
import ImageViewer from "../../components/ImageViewer";
import { BUNDLE_STATUS_LABEL, shipmentApi, type BundleStatus, type Shipment, type ShipmentList } from "../../lib/api";

// 칩이 좁아 짧게 쓰고, 두 낱말은 줄바꿈 안 되는 빈칸(\u00a0)으로 잇는다('중국 창/고 도착'처럼 끊기지 않게)
const STEPS = ["신청", "창고\u00a0도착", "배송비", "출발", "받음"];
const THUMBS = 4; // 카드에 보이는 물건 사진 수(나머지는 +N)
// 지금 하고 있는 단계(이전은 끝남). received는 모두 끝남.
const CURRENT: Partial<Record<BundleStatus, number>> = {
  applied: 1,
  arrived: 2,
  payment_wait: 2,
  shipping_paid: 3,
  shipped: 4,
  received: 5,
};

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

function Steps({ status }: { status: BundleStatus }) {
  const current = CURRENT[status] ?? 0;
  return (
    <ol className="steps" aria-label="배송 단계">
      {STEPS.map((label, i) => (
        <li
          key={label}
          className={i < current ? "done" : i === current ? "current" : undefined}
          aria-current={i === current ? "step" : undefined}
        >
          {label}
        </li>
      ))}
    </ol>
  );
}

const ASAP_LIST_URL = "https://asap-china.com/mypage/service_list.php"; // 에이셉 신청 내역(배송비 결제는 사람이 여기서)

// 앱에서 올리지 않고 에이셉 신청 내역에서 찾아 만든 상자(관리자에게만)
function FoundBadge({ s, isAdmin }: { s: Shipment; isAdmin: boolean }) {
  return isAdmin && s.found_in_asap ? <span className="badge">에이셉에서 찾음</span> : null;
}

// [물건 보기]: 물건 사진과 이름만
function Items({ s }: { s: Shipment }) {
  if (s.items.length === 0) return null;
  return (
    <details className="more">
      <summary>물건 보기({s.items.length}개)</summary>
      <div className="stack">
        {s.items.map((item, i) => (
          <div key={i} className="media">
            {item.image_url && <ImageViewer images={[item.image_url]} alt={item.name || "물건 사진"} max={1} />}
            <div className="body">
              <span className="title-wrap">{item.name || "이름 없음"}</span>
            </div>
          </div>
        ))}
      </div>
    </details>
  );
}

// 카드 머리: 물건 이름(제목), 물건 사진 몇 장. 신청서 번호는 관리자에게만 작은 글씨로
function ShipmentHead({ s, badge, isAdmin }: { s: Shipment; badge: ReactNode; isAdmin: boolean }) {
  const more = s.item_image_count - Math.min(THUMBS, s.item_images.length);
  return (
    <>
      <div className="row">
        <strong className="title-wrap">{s.title}</strong>
        {badge}
        <FoundBadge s={s} isAdmin={isAdmin} />
      </div>
      {s.item_images.length > 0 && (
        <div className="row">
          <ImageViewer images={s.item_images} alt="물건 사진" max={THUMBS} />
          {more > 0 && <span className="muted">+{more}</span>}
        </div>
      )}
      <span className="card-sub">
        {s.box_name} · 약 {s.approx_krw}원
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
    <div className="card">
      <ShipmentHead
        s={s}
        badge={
          <span className={`badge ${s.status === "payment_wait" || s.status === "arrived" ? "warn" : "ok"}`}>
            {BUNDLE_STATUS_LABEL[s.status] ?? s.status}
          </span>
        }
        isAdmin={isAdmin}
      />
      <Steps status={s.status} />
      {(s.arrived_count > 0 || s.weight_text || (isAdmin && s.asap_state)) && (
        <span className="card-sub">
          {[
            s.arrived_count > 0 && `중국 창고에 ${s.arrived_count}개 도착`,
            s.weight_text,
            isAdmin && s.asap_state && `에이셉: ${s.asap_state}`,
          ]
            .filter(Boolean)
            .join(" · ")}
        </span>
      )}

      {s.photos.length > 0 && (
        <>
          <span className="card-sub">중국 창고에서 찍은 사진(눌러서 크게 보기)</span>
          <ImageViewer images={s.photos} alt="중국 창고 사진" max={30} />
        </>
      )}
      {s.status === "arrived" && s.photos.length === 0 && (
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
      <Items s={s} />
    </div>
  );
}

export default function ShipmentsPage() {
  const [data, setData] = useState<ShipmentList | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    shipmentApi.list().then(setData, (e) => setError(e instanceof Error ? e.message : "불러오지 못했어요."));
  }, []);
  useEffect(load, [load]);

  const jobStatus = data?.status_job?.status;
  const checking = jobStatus === "queued" || jobStatus === "running";
  useEffect(() => {
    if (!checking) return;
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [checking, load]);

  async function run(action: () => Promise<ShipmentList>, fallback: string) {
    setBusy(true);
    setError("");
    try {
      setData(await action());
    } catch (e) {
      setError(e instanceof Error ? e.message : fallback);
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
          className="btn ghost small"
          disabled={busy || checking || !data || data.active.length === 0}
          onClick={() => run(shipmentApi.refresh, "확인을 시작하지 못했어요.")}
        >
          지금 확인하기
        </button>
      </div>
      <p className="muted">에이셉에 신청한 물건이 우리 집에 올 때까지 어디쯤 왔는지 보여 줘요.</p>
      {data?.status_job?.finished_at && <p className="muted">마지막 확인 {timeOf(data.status_job.finished_at)}</p>}

      {checking && (
        <p className="notice">
          에이셉에서 확인하는 중이에요. 화면을 닫아도 돼요. 바뀐 것이 있으면 알림이 와요.
          {data && !data.agent_online && " PC가 꺼져 있어요. 관리자(아들)에게 알렸어요."}
        </p>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {!data && !error && <p className="muted">불러오는 중…</p>}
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
                <div key={s.id} className="card">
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
