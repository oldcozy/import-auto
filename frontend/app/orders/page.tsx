"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import ImportPanel from "../../components/pdd/ImportPanel";
import { displayName, wonText } from "../../components/pdd/names";
import { useReload } from "../../lib/useReload";
import { PURPOSE_LABEL, pddApi, type ImportState, type Order, type OrderCounts, type OrderFilter } from "../../lib/api";
import { Working } from "../../components/Spinner";

type FilterKey = "all" | "tracking" | "missing" | "unbundled" | "applied" | "received";

const FILTERS: { key: FilterKey; label: string; filter: OrderFilter }[] = [
  { key: "all", label: "전체", filter: {} },
  { key: "tracking", label: "트래킹 넘버 기다림", filter: { tracking: "missing" } },
  { key: "missing", label: "영문 이름·품목 비었음", filter: { missing: "fields" } },
  { key: "unbundled", label: "아직 안 보낸 것", filter: { unbundled: true } },
  { key: "applied", label: "신청함", filter: { sent: "applied" } },
  { key: "received", label: "받음", filter: { sent: "received" } },
];

/** 한 번에 보이는 주문 수. 더 있으면 [더 보기]로 이어 붙인다 */
const PAGE_SIZE = 30;

// 주문 하나를 보고 뒤로 올 때 쓰는 기억. 이 탭의 그 history 칸에만 두므로 아래 탭·주소로 새로 들어오면 없다.
// 주문 내용은 두지 않고 거르기·개수·위치만 둔다. FROM_LIST_KEY는 [id]/page.tsx와 같은 값
const VIEW_KEY = "ordersView";
const FROM_LIST_KEY = "ordersFromList";
/** 서버가 한 번에 주는 최대 개수 */
const MAX_LIMIT = 200;

type SavedView = { filterKey: FilterKey; count: number; scrollY: number };

// 같은 주소로 문서를 새로 연 것(알림 누르기 등)에는 브라우저가 옛 칸의 기억을 남길 수 있다. 새로 들어온 것이니 버린다
if (typeof window !== "undefined") {
  const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
  if (nav?.type !== "back_forward" && nav?.name === window.location.href && window.history.state?.[VIEW_KEY]) {
    window.history.replaceState({ ...window.history.state, [VIEW_KEY]: undefined }, "");
  }
}

function savedView(): SavedView | null {
  if (typeof window === "undefined") return null;
  const view = window.history.state?.[VIEW_KEY] as SavedView | undefined;
  return view && FILTERS.some((f) => f.key === view.filterKey) ? view : null;
}

/** 거른 목록을 처음부터 count건까지 읽는다 */
async function fetchOrders(filter: OrderFilter, count: number): Promise<{ list: Order[]; hasMore: boolean }> {
  const list: Order[] = [];
  let offset = 0;
  let hasMore = true;
  while (hasMore && offset < count) {
    const limit = Math.min(MAX_LIMIT, count - offset);
    const part = await pddApi.orders({ ...filter, limit, offset });
    const seen = new Set(list.map((o) => o.id));
    list.push(...part.filter((o) => !seen.has(o.id)));
    offset += limit;
    hasMore = part.length === limit;
  }
  return { list, hasMore };
}

// 빈 목록 문구는 다음에 할 일을 알려 준다(docs/tasks/flow-check.md)
const EMPTY_TEXT: Record<FilterKey, string> = {
  all: "아직 산 물건이 없어요. [고르기]에서 고르거나 핀둬둬에서 사면 여기에 저절로 모여요.",
  missing: "영문 이름·품목이 빈 물건이 없어요.",
  tracking: "트래킹 넘버를 기다리는 물건이 없어요.",
  unbundled: "아직 안 보낸 물건이 없어요. 보낸 물건은 [배송내역]에서 봐요.",
  applied: "에이셉에 신청하고 아직 안 받은 물건이 없어요.",
  received: "받은 물건이 없어요.",
};

/** 카드 제목: 한국어 이름 → 영문 이름 → 원문 순서(names.ts). 물건이 여럿이면 '외 N개'. */
function orderTitle(order: Order): string {
  const first = order.items[0];
  const name = first ? displayName(first) : "물건 없음";
  return order.items.length > 1 ? `${name} 외 ${order.items.length - 1}개` : name;
}

/** 상자 배지: 받은 물건은 '받음', 에이셉에 신청한 물건은 '신청함'(GR 번호는 관리자만), 그 전은 '상자에 넣음'. */
function bundleBadge(order: Order, isAdmin: boolean): { text: string; className: string } | null {
  if (order.bundle_status === "received") return { text: "받음", className: "badge ok" };
  if (order.applied) {
    const no = isAdmin && order.asap_request_no ? `(${order.asap_request_no})` : "";
    return { text: `신청함${no}`, className: "badge ok" };
  }
  return order.bundle_id ? { text: "상자에 넣음", className: "badge" } : null;
}

function itemCount(order: Order): number {
  return order.items.reduce((sum, item) => sum + item.qty, 0);
}

// useSearchParams는 Suspense 안에서 써야 한다(Next 빌드 규칙)
export default function OrdersPage() {
  return (
    <Suspense fallback={null}>
      <Orders />
    </Suspense>
  );
}

function Orders() {
  // 뒤로 왔으면 보던 거르기·개수·위치를 되살린다. 거르기를 바꾸면 버린다
  const [saved] = useState(savedView);
  const restore = useRef(saved);
  const [importReady, setImportReady] = useState(false);
  // 기본은 '신청함'(2026-12-01 사용자, 0건이면 아래에서 '전체'로 돌아간다)
  const [filterKey, setFilterKey] = useState<FilterKey>(saved?.filterKey ?? "applied");
  const [counts, setCounts] = useState<OrderCounts | null>(null);
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState("");
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);

  const [isAdmin, setIsAdmin] = useState(false);

  // 처음 화면 할 일·알림에서 /orders?filter=missing 처럼 들어오면 그 거르기로 연다.
  // 이미 구매 목록을 보는 중에 알림으로 들어와도 바뀌게 주소가 바뀔 때마다 본다(2026-12-02)
  const wanted = useSearchParams().get("filter");
  // 뒤로 온 것이면 처음 주소는 건너뛴다(그 뒤에 고른 거르기가 기억에 있다)
  const seenWanted = useRef(saved ? wanted : null);
  useEffect(() => {
    if (wanted === seenWanted.current) return;
    seenWanted.current = wanted;
    if (wanted && FILTERS.some((f) => f.key === wanted)) {
      restore.current = null;
      setError("");
      setOrders(null);
      setFilterKey(wanted as FilterKey);
    }
  }, [wanted]);
  // ImportPanel이 상태를 읽을 때마다 부른다. 바뀌지 않는 함수여야 ImportPanel이 다시 읽기를 반복하지 않는다
  const handleImportState = useCallback((s: ImportState) => {
    setIsAdmin(s.is_admin);
    setImportReady(true);
  }, []);

  // 다시 읽을 때는 지금 보이는 개수만큼 읽어서 [더 보기]로 펼친 목록이 줄지 않게 한다
  const shownCount = useRef(0);
  useEffect(() => {
    shownCount.current = orders?.length ?? 0;
  }, [orders]);
  // 거르기 단추 건수(서버가 한 번에 준다)도 같이 읽는다
  const fetchView = useCallback(() => {
    const filter = FILTERS.find((f) => f.key === filterKey)?.filter ?? {};
    const count = restore.current?.count ?? Math.max(shownCount.current, PAGE_SIZE);
    return Promise.all([fetchOrders(filter, count), pddApi.orderCounts().catch(() => null)]);
  }, [filterKey]);
  const { loadError, load, discard } = useReload(
    fetchView,
    ([{ list, hasMore }, counts]) => {
      setOrders(list);
      setHasMore(hasMore);
      setCounts(counts);
    },
    "목록을 불러오지 못했어요.",
    () => setError(""),
  );
  const refresh = useCallback(() => void load(true), [load]);

  async function loadMore() {
    if (!orders) return;
    setLoadingMore(true);
    setError("");
    try {
      const filter = FILTERS.find((f) => f.key === filterKey)?.filter ?? {};
      const more = await pddApi.orders({ ...filter, limit: PAGE_SIZE, offset: orders.length });
      discard();
      const seen = new Set(orders.map((o) => o.id));
      setOrders([...orders, ...more.filter((o) => !seen.has(o.id))]);
      setHasMore(more.length === PAGE_SIZE);
    } catch (e) {
      setError(e instanceof Error ? e.message : "더 불러오지 못했어요.");
    } finally {
      setLoadingMore(false);
    }
  }

  // 목록 위의 것(건수 단추·가져오기 칸)까지 그려진 뒤에 보던 위치로 옮긴다. 줄었으면 브라우저가 끝에서 멈춘다
  useEffect(() => {
    const view = restore.current;
    if (!view || !orders || !counts || !importReady) return;
    restore.current = null;
    window.scrollTo(0, view.scrollY);
  }, [orders, counts, importReady]);

  function selectFilter(key: FilterKey) {
    restore.current = null;
    setError("");
    setOrders(null);
    setFilterKey(key);
  }

  function rememberView() {
    if (!orders) return;
    const view: SavedView = { filterKey, count: Math.max(orders.length, PAGE_SIZE), scrollY: window.scrollY };
    window.history.replaceState({ ...window.history.state, [VIEW_KEY]: view }, "");
  }

  // 지금 고른 단추가 0건이 되면 '전체'로 돌아간다
  useEffect(() => {
    if (counts && filterKey !== "all" && counts[filterKey] === 0) {
      restore.current = null;
      setOrders(null);
      setFilterKey("all");
    }
  }, [counts, filterKey]);

  // '전체'를 뺀 단추는 0건이면 숨긴다(건수를 모르면 다 보인다)
  const shownFilters = FILTERS.filter((f) => f.key === "all" || !counts || counts[f.key] > 0);

  return (
    <main>
      <h1>구매 목록</h1>
      <p className="muted">핀둬둬에서 산 물건이 저절로 모여요. 다 모이면 [배송신청]에서 상자로 묶어 보내요.</p>
      {counts && counts.unbundled > 0 && (
        <div className="actions">
          <Link href="/bundles" className="btn primary grow">
            상자에 담기 ({counts.unbundled}개)
          </Link>
        </div>
      )}
      <ImportPanel onFinished={refresh} onState={handleImportState} />
      {/* 트래킹 넘버를 아직 못 받은 물건은 첫 화면에 한 줄로 드러낸다(0건이면 숨김). 누르면 그 거르기로 */}
      {counts && counts.tracking > 0 && filterKey !== "tracking" && (
        <button
          type="button"
          className="btn ghost small"
          onClick={() => selectFilter("tracking")}
        >
          트래킹 넘버를 기다리는 물건 {counts.tracking}개 보기
        </button>
      )}

      <div className="chips" role="group" aria-label="걸러 보기">
        {shownFilters.map((f) => (
          <button
            key={f.key}
            type="button"
            className={f.key === filterKey ? "chip active" : "chip"}
            aria-pressed={f.key === filterKey}
            onClick={() => selectFilter(f.key)}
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
      {orders === null && !loadError && <Working>불러오는 중…</Working>}
      {orders?.length === 0 && <p className="muted">{EMPTY_TEXT[filterKey]}</p>}

      <div className="stack">
        {orders?.map((order) => {
          const image = order.items.find((i) => i.image_url)?.image_url;
          const bundle = bundleBadge(order, isAdmin);
          return (
            <Link
              key={order.id}
              href={`/orders/${order.id}`}
              className="card link-card"
              onNavigate={() => {
                rememberView();
                sessionStorage.setItem(FROM_LIST_KEY, String(order.id));
              }}
            >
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
                    {wonText(order.total_krw) && ` (${wonText(order.total_krw)})`}
                  </span>
                  {/* 트래킹 넘버는 상세 화면에만. 5일이 지나도 없으면 알린다 */}
                  <div className="card-sub row">
                    {order.purpose === "business" && (
                      <span className={`badge ${order.purpose}`}>{PURPOSE_LABEL[order.purpose]}</span>
                    )}
                    {bundle && <span className={bundle.className}>{bundle.text}</span>}
                    {order.no_tracking ? (
                      // 서버가 관리자에게만 주는 주문(어머니 목록에는 오지 않는다)
                      <span className="badge error">관리자용: 트래킹 없음, 확인 필요</span>
                    ) : (
                      order.tracking_late && <span className="badge error">트래킹 넘버가 아직 없어요(5일 지남)</span>
                    )}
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
