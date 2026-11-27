// 백엔드 API 부르기. 공용 부분(request, 로그인)은 메인 담당이고,
// 기능 부분은 아래 표시한 자리에 각 에이전트가 자기 것만 더한다(.claude/agent-rules.md).

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...init, headers, credentials: "same-origin", cache: "no-store" });
  if (response.status === 401 && typeof window !== "undefined" && !path.startsWith("/api/login")) {
    window.location.replace(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`);
  }
  if (!response.ok) {
    let message = "요청을 처리하지 못했어요. 잠시 후 다시 해 주세요.";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
      else if (Array.isArray(body.detail)) message = "입력한 값을 다시 확인해 주세요.";
    } catch {
      /* 본문이 JSON이 아니면 기본 문구 */
    }
    throw new ApiError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  const type = response.headers.get("Content-Type") ?? "";
  return (type.includes("application/json") ? response.json() : response.blob()) as Promise<T>;
}

/** 파일 받기(엑셀 등). 서버가 준 파일 이름을 쓴다. */
export async function download(path: string, init: RequestInit = {}, fallbackName = "download") {
  const response = await fetch(path, { ...init, credentials: "same-origin", cache: "no-store" });
  if (!response.ok) {
    let message = "파일을 만들지 못했어요.";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* 기본 문구 */
    }
    throw new ApiError(message, response.status);
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i.exec(disposition);
  const name = match ? decodeURIComponent(match[1] ?? match[2]) : fallbackName;
  const url = URL.createObjectURL(await response.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return response;
}

export function returnDestination(next: string | null): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/login")) return "/";
  return next;
}

// ---------------------------------------------------------------- 공용(메인)

export type User = { id: number; username: string; display_name: string; is_admin: boolean };
export type SessionState = { authenticated: boolean; setup_required: boolean; user: User | null };

export const api = {
  session: () => request<SessionState>("/api/session"),
  login: (username: string, password: string) =>
    request<{ user: User }>("/api/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  logout: () => request<{ ok: boolean }>("/api/logout", { method: "POST" }),
  me: () => request<User>("/api/me"),
};

// ---------------------------------------------------------------- 핀둬둬(pdd 에이전트)

export type Purpose = "personal" | "business";

/** 주문서의 물건 한 줄(에이셉 엑셀 한 줄). 돈은 "12.50" 같은 문자열이다. */
export type OrderItemInput = {
  title: string;
  name_en: string;
  hs_no: number | null;
  hs_name: string;
  unit_price_cny: string;
  qty: number;
  url: string;
  image_url: string;
  color: string;
  size: string;
  option3: string;
  option4: string;
  memo: string;
};

export type OrderItem = OrderItemInput & { id: number; line_total_cny: string };

export type OrderInput = {
  purpose: Purpose;
  pdd_order_no: string;
  carrier: string;
  tracking_no: string;
  local_shipping_cny: string;
  service_fee_cny: string;
  paid_total_cny: string | null;
  note: string;
  items: OrderItemInput[];
};

export type Order = Omit<OrderInput, "items"> & {
  id: number;
  status: string;
  bundle_id: number | null;
  bundle_no: string | null;
  items: OrderItem[];
  items_total_cny: string;
  total_cny: string;
  /** 에이셉 엑셀에 필요한데 빈 칸(예: "영문상품명", "품목번호") */
  excel_missing: string[];
  created_at: string | null;
  updated_at: string | null;
};

export type OrderFilter = { purpose?: Purpose; status?: string; unbundled?: boolean };

export const pddApi = {
  orders: (filter: OrderFilter = {}) => {
    const params = new URLSearchParams();
    if (filter.purpose) params.set("purpose", filter.purpose);
    if (filter.status) params.set("status", filter.status);
    if (filter.unbundled) params.set("unbundled", "true");
    const query = params.toString();
    return request<Order[]>(`/api/orders${query ? `?${query}` : ""}`);
  },
  order: (id: number) => request<Order>(`/api/orders/${id}`),
  createOrder: (body: OrderInput) =>
    request<Order>("/api/orders", { method: "POST", body: JSON.stringify(body) }),
  updateOrder: (id: number, body: OrderInput) =>
    request<Order>(`/api/orders/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteOrder: (id: number) => request<void>(`/api/orders/${id}`, { method: "DELETE" }),
};

export const PURPOSE_LABEL: Record<Purpose, string> = { personal: "개인용", business: "판매용" };

/** 에이셉 품목번호 조회 창 주소. 사람이 직접 찾는다. */
export function hsCodeSearchUrl(keyword: string): string {
  return `https://asap-china.com/service/hs_code_pop.php?value=${encodeURIComponent(keyword)}`;
}

// ---------------------------------------------------------------- 에이셉(asap 에이전트)
