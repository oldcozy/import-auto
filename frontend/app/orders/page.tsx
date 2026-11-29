"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ImportPanel from "../../components/pdd/ImportPanel";
import { PURPOSE_LABEL, pddApi, type Order, type OrderCounts, type OrderFilter } from "../../lib/api";

type FilterKey = "all" | "tracking" | "missing" | "unbundled";

const FILTERS: { key: FilterKey; label: string; filter: OrderFilter }[] = [
  { key: "all", label: "전체", filter: {} },
  { key: "tracking", label: "운송장 기다림", filter: { tracking: "missing" } },
  { key: "missing", label: "영문 이름·품목 비었음", filter: { missing: "fields" } },
  { key: "unbundled", label: "묶음 안 됨", filter: { unbundled: true } },
];

/** 한 번에 보이는 주문 수. 더 있으면 [더 보기]로 이어 붙인다 */
const PAGE_SIZE = 30;

const EMPTY_TEXT: Record<FilterKey, string> = {
  all: "아직 주문이 없어요. [핀둬둬에서 가져오기]를 눌러 시작해요.",
  missing: "영문 이름·품목이 빈 주문이 없어요.",
  tracking: "운송장 번호를 기다리는 주문이 없어요.",
  unbundled: "묶음에 안 넣은 주문이 없어요.",
};

/** 카드 제목: 영문상품명이 있으면 그것, 없으면 원문. 물건이 여럿이면 '외 N개'. */
function orderTitle(order: Order): string {
  const first = order.items[0];
  const name = first ? first.name_en.trim() || first.title.trim() || "이름 없는 물건" : "물건 없음";
  return order.items.length > 1 ? `${name} 외 ${order.items.length - 1}개` : name;
}

/** 묶음 배지: 받은 주문은 '받음', 에이셉에 신청한 주문은 '신청함(GR…)', 그 전은 '묶음 번호'. */
function bundleBadge(order: Order): { text: string; className: string } | null {
  if (order.bundle_status === "received") return { text: "받음", className: "badge ok" };
  if (order.applied) {
    return { text: `신청함(${order.asap_request_no || order.bundle_no || ""})`, className: "badge ok" };
  }
  return order.bundle_no ? { text: `묶음 ${order.bundle_no}`, className: "badge" } : null;
}

function itemCount(order: Order): number {
  return order.items.reduce((sum, item) => sum + item.qty, 0);
}

export default function OrdersPage() {
  const [filterKey, setFilterKey] = useState<FilterKey>("all");
  const [counts, setCounts] = useState<OrderCounts | null>(null);
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState("");
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);

  const [reload, setReload] = useState(0);

  // 처음 화면 할 일에서 /orders?filter=missing 처럼 들어오면 그 거르기로 연다
  useEffect(() => {
    const wanted = new URLSearchParams(window.location.search).get("filter");
    if (wanted && FILTERS.some((f) => f.key === wanted)) {
      setOrders(null);
      setFilterKey(wanted as FilterKey);
    }
  }, []);
  const refresh = useCallback(() => setReload((n) => n + 1), []);

  useEffect(() => {
    let alive = true;
    setError("");
    const filter = FILTERS.find((f) => f.key === filterKey)?.filter ?? {};
    pddApi.orders({ ...filter, limit: PAGE_SIZE }).then(
      (list) => {
        if (!alive) return;
        setOrders(list);
        setHasMore(list.length === PAGE_SIZE);
      },
      (e) => alive && setError(e instanceof Error ? e.message : "목록을 불러오지 못했어요."),
    );
    return () => {
      alive = false;
    };
  }, [filterKey, reload]);

  async function loadMore() {
    if (!orders) return;
    setLoadingMore(true);
    setError("");
    try {
      const filter = FILTERS.find((f) => f.key === filterKey)?.filter ?? {};
      const more = await pddApi.orders({ ...filter, limit: PAGE_SIZE, offset: orders.length });
      const seen = new Set(orders.map((o) => o.id));
      setOrders([...orders, ...more.filter((o) => !seen.has(o.id))]);
      setHasMore(more.length === PAGE_SIZE);
    } catch (e) {
      setError(e instanceof Error ? e.message : "더 불러오지 못했어요.");
    } finally {
      setLoadingMore(false);
    }
  }

  // 거르기 단추 건수(서버가 한 번에 준다)
  useEffect(() => {
    pddApi.orderCounts().then(setCounts, () => setCounts(null));
  }, [reload]);

  // 지금 고른 단추가 0건이 되면 '전체'로 돌아간다
  useEffect(() => {
    if (counts && filterKey !== "all" && counts[filterKey] === 0) {
      setOrders(null);
      setFilterKey("all");
    }
  }, [counts, filterKey]);

  // '전체'를 뺀 단추는 0건이면 숨긴다(건수를 모르면 다 보인다)
  const shownFilters = FILTERS.filter((f) => f.key === "all" || !counts || counts[f.key] > 0);

  return (
    <main>
      <h1>구매 목록</h1>
      <ImportPanel onFinished={refresh} />

      <div className="chips" role="group" aria-label="걸러 보기">
        {shownFilters.map((f) => (
          <button
            key={f.key}
            type="button"
            className={f.key === filterKey ? "chip active" : "chip"}
            aria-pressed={f.key === filterKey}
            onClick={() => {
              setOrders(null);
              setFilterKey(f.key);
            }}
          >
            {f.label}
            {counts ? ` ${counts[f.key]}` : ""}
          </button>
        ))}
      </div>

      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}
      {orders === null && !error && <p className="muted">불러오는 중…</p>}
      {orders?.length === 0 && <p className="muted">{EMPTY_TEXT[filterKey]}</p>}

      <div className="stack">
        {orders?.map((order) => {
          const image = order.items.find((i) => i.image_url)?.image_url;
          const bundle = bundleBadge(order);
          return (
            <Link key={order.id} href={`/orders/${order.id}`} className="card link-card">
              <div className="media">
                {image && (
                  // 핀둬둬 사진 주소를 그대로 보인다(Next 이미지 최적화 대상이 아님).
                  // eslint-disable-next-line @next/next/no-img-element
                  <img className="thumb" src={image} alt="" loading="lazy" referrerPolicy="no-referrer" />
                )}
                <div className="body">
                  <div className="title-wrap">{orderTitle(order)}</div>
                  <span className="card-sub">
                    물건 {itemCount(order)}개 · ¥{order.total_cny}
                  </span>
                  <span className="card-sub">
                    {order.tracking_late ? (
                      <span className="badge error">운송장이 아직 없어요(5일 지남)</span>
                    ) : order.tracking_missing ? (
                      <span className="badge warn">운송장 기다림</span>
                    ) : (
                      <span className="mono">{order.tracking_no}</span>
                    )}
                  </span>
                  {order.delivery_status && <span className="card-sub">배송: {order.delivery_status}</span>}
                  <div className="card-sub row">
                    <span className={`badge ${order.purpose}`}>{PURPOSE_LABEL[order.purpose]}</span>
                    {bundle && <span className={bundle.className}>{bundle.text}</span>}
                    {order.locked_reason && <span className="badge warn">결제 중·확인 필요</span>}
                    {order.needs_fields && <span className="badge warn">영문 이름·품목이 비었어요</span>}
                  </div>
                </div>
              </div>
            </Link>
          );
        })}
      </div>

      {orders && orders.length > 0 && (
        <div className="actions">
          {hasMore ? (
            <button type="button" className="btn grow" disabled={loadingMore} onClick={() => void loadMore()}>
              {loadingMore ? "불러오는 중…" : `더 보기 (${orders.length}/${counts ? counts[filterKey] : "?"})`}
            </button>
          ) : (
            counts && counts[filterKey] > PAGE_SIZE && <p className="muted">모두 {counts[filterKey]}건을 봤어요.</p>
          )}
        </div>
      )}

    </main>
  );
}
