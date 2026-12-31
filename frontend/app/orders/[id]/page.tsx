"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type MouseEvent } from "react";
import { useReload } from "../../../lib/useReload";
import ImageViewer from "../../../components/ImageViewer";
import OrderForm from "../../../components/pdd/OrderForm";
import BackToPick from "../../../components/pdd/BackToPick";
import { displayName, wonText } from "../../../components/pdd/names";
import { PURPOSE_LABEL, pddApi, type Order } from "../../../lib/api";
import { Working } from "../../../components/Spinner";

// 구매 목록에서 눌러 들어왔는지(page.tsx와 같은 값). 그때만 뒤로 단추가 브라우저 뒤로 가기가 되어 보던 자리로 간다
const FROM_LIST_KEY = "ordersFromList";

/** 맨 위 보기: 사진·이름·가격, 상자 상태, 트래킹 넘버. 고치는 칸은 아래 '고치기'에 접어 둔다. */
function OrderView({ order }: { order: Order }) {
  const images = order.items.map((i) => i.image_url).filter(Boolean);
  const state =
    order.bundle_status === "received"
      ? { text: "받음", cls: "badge ok" }
      : order.applied
        ? { text: "신청함", cls: "badge ok" }
        : order.bundle_id
          ? { text: "상자에 넣음", cls: "badge" }
          : { text: "아직 안 보낸 것", cls: "badge" };
  return (
    <section className="section">
      <div className="section-card">
        {images.length > 0 && <ImageViewer images={images} alt="상품 사진" />}
        <div className="stack">
          {order.items.map((item) => (
            <div key={item.id}>
              <div className="title-wrap">{displayName(item)}</div>
              <span className="card-sub">
                {[item.color, item.size].filter(Boolean).join(" / ")}
                {item.color || item.size ? " · " : ""}
                {item.qty}개 · ¥{item.line_total_cny}
              </span>
            </div>
          ))}
        </div>
        <p>
          <strong>
            합계 ¥{order.total_cny}
            {wonText(order.total_krw) && ` (${wonText(order.total_krw)})`}
          </strong>
        </p>
        <div className="card-sub row">
          {order.purpose === "business" && <span className={`badge ${order.purpose}`}>{PURPOSE_LABEL[order.purpose]}</span>}
          <span className={state.cls}>{state.text}</span>
        </div>
        <span className="card-sub">
          트래킹 넘버:{" "}
          {order.tracking_no ? (
            <span className="mono">{order.tracking_no}</span>
          ) : order.tracking_late ? (
            <span className="badge error">아직 없어요(5일 지남)</span>
          ) : (
            "기다리는 중(저절로 채워져요)"
          )}
        </span>
        {order.items.some((i) => i.title.trim()) && (
          <details className="more">
            <summary>더 보기(핀둬둬 원래 이름)</summary>
            {order.items.map((item) => (
              <p key={item.id} className="card-sub">
                {item.title}
              </p>
            ))}
          </details>
        )}
      </div>
    </section>
  );
}

export default function EditOrderPage() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const id = Number(params.id);
  const [order, setOrder] = useState<Order | null>(null);

  useEffect(() => {
    const from = sessionStorage.getItem(FROM_LIST_KEY);
    if (from === null) return;
    sessionStorage.removeItem(FROM_LIST_KEY);
    if (from === String(id)) window.history.replaceState({ ...window.history.state, [FROM_LIST_KEY]: true }, "");
  }, [id]);

  function backToList(e: MouseEvent) {
    // 새 탭으로 열기 같은 누르기는 그대로 둔다
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || !window.history.state?.[FROM_LIST_KEY]) return;
    e.preventDefault();
    router.back();
  }

  const badId = !Number.isInteger(id) || id <= 0;
  const fetchOrder = useCallback(
    () => (badId ? Promise.reject(new Error("주문을 찾지 못했어요")) : pddApi.order(id)),
    [id, badId],
  );
  // 고치기 칸(OrderForm)은 처음 값으로만 시작하므로 다시 읽어도 적던 것이 덮이지 않는다
  const { loadError, load } = useReload(fetchOrder, setOrder, "주문을 불러오지 못했어요.");

  return (
    <main>
      <Link href="/orders" className="back" onClick={backToList}>
        구매 목록
      </Link>
      <h1>산 물건</h1>
      <p className="muted">산 물건을 보는 곳이에요. 영문 이름·품목이 틀리면 [고치기]에서 바꿔요.</p>
      {loadError && (
        <div className="notice error" role="alert">
          <p>{loadError}</p>
          {!badId && (
            <p>
              <button type="button" className="btn small" onClick={() => void load(true)}>
                다시 불러오기
              </button>
            </p>
          )}
          <p>
            <Link href="/orders" onClick={backToList}>
              구매 목록으로
            </Link>
          </p>
        </div>
      )}
      {!order && !loadError && <Working>불러오는 중…</Working>}
      {order && (
        <>
          {order.locked_reason && (
            <div className="notice error" role="note">
              <p>{order.locked_reason}. 핀둬둬 내 주문에서 결제됐는지 확인해 주세요.</p>
            </div>
          )}
          <OrderView order={order} />
          {order.can_back_to_pick && (
            <div className="notice warn" role="note">
              <p>결제하지 않고 멈췄어요. 고르기로 되돌려 앱에서 찜해요.</p>
              <BackToPick
                orderId={order.id}
                onDone={() => {
                  router.push("/pick");
                }}
              />
            </div>
          )}
          {order.excel_missing.length > 0 && !order.applied && (
            <div className="notice warn" role="note">
              <p>영문 이름·품목이 비었어요. [고치기]를 눌러 채워 주세요. 채워야 배송신청을 할 수 있어요.</p>
            </div>
          )}
          <OrderForm
            key={order.id}
            initial={order}
            startOpen={order.excel_missing.length > 0 && !order.applied && !order.locked_reason}
            submitLabel="고친 내용 저장"
            onSubmit={async (body) => {
              await pddApi.updateOrder(order.id, body);
              router.push("/orders");
            }}
            onDelete={async () => {
              await pddApi.deleteOrder(order.id);
              router.push("/orders");
            }}
          />
        </>
      )}
    </main>
  );
}
