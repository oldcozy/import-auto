// 백엔드 API 부르기. 공용 부분(request, 로그인)은 메인 담당이고,
// 기능 부분은 아래 표시한 자리에 각 에이전트가 자기 것만 더한다(.claude/agent-rules.md).

export class ApiError extends Error {
  /** fields: 틀린 입력 칸 이름 → 그 칸 아래에 보일 말 */
  constructor(message: string, public status: number, public fields?: Record<string, string>) {
    super(message);
  }
}

const OFFLINE = "연결이 끊겼어요. 잠시 뒤 다시 해 주세요.";

/** 끊기면 브라우저의 영어 오류("Failed to fetch") 대신 우리말로. status 0 */
function online<T>(promise: Promise<T>): Promise<T> {
  return promise.catch(() => {
    throw new ApiError(OFFLINE, 0);
  });
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await online(fetch(path, { ...init, headers, credentials: "same-origin", cache: "no-store" }));
  if (response.status === 401 && typeof window !== "undefined" && !path.startsWith("/api/login")) {
    window.location.replace(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`);
  }
  if (!response.ok) {
    let message = "요청을 처리하지 못했어요. 잠시 후 다시 해 주세요.";
    let fields: Record<string, string> | undefined;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
      else if (Array.isArray(body.detail)) message = "입력한 값을 다시 확인해 주세요.";
      fields = body.fields;
    } catch {
      /* 본문이 JSON이 아니면 기본 문구 */
    }
    throw new ApiError(message, response.status, fields);
  }
  if (response.status === 204) return undefined as T;
  const type = response.headers.get("Content-Type") ?? "";
  return online(type.includes("application/json") ? response.json() : response.blob()) as Promise<T>;
}

/** 파일 받기(엑셀 등). 서버가 준 파일 이름을 쓴다. */
export async function download(path: string, init: RequestInit = {}, fallbackName = "download") {
  const response = await online(fetch(path, { ...init, credentials: "same-origin", cache: "no-store" }));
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
  const url = URL.createObjectURL(await online(response.blob()));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return response;
}

/** 로그인 뒤 돌아갈 주소. 브라우저가 실제로 갈 주소로 풀어 보고 이 앱 안일 때만 쓴다(proxy.ts와 같은 기준). */
export function returnDestination(next: string | null): string {
  if (!next || !next.startsWith("/")) return "/";
  try {
    const url = new URL(next, window.location.href);
    if (url.origin !== window.location.origin || url.pathname.startsWith("/login")) return "/";
  } catch {
    return "/";
  }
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
  pushKey: () => request<{ enabled: boolean; public_key: string }>("/api/push/key"),
  pushSubscribe: (sub: { endpoint: string; keys: { p256dh: string; auth: string } }) =>
    request<{ ok: boolean }>("/api/push/subscribe", { method: "POST", body: JSON.stringify(sub) }),
  pushTest: () => request<{ sent: number }>("/api/push/test", { method: "POST" }),
  home: () => request<HomeState>("/api/home"),
};

/** 처음 화면 할 일 한 줄. level: action(할 일) / warn(문제) / wait(기다림) */
export type HomeItem = {
  source: string;
  title: string;
  detail?: string;
  url?: string;
  level?: "action" | "warn" | "wait";
  /** 같은 level 안 순서(서버가 이미 줄 세움) */
  priority?: number;
  /** 카드 단추 글(예: "사진 보기") */
  button?: string;
};
export type HomeState = {
  user: { display_name: string; is_admin: boolean };
  items: HomeItem[];
  /** 에이셉에 신청한 뒤 아직 안 받은 상자 수 */
  /** 홈 '배송 중인 상자': 상자마다 이름과 단계 말('9개 중 8개 창고 도착') */
  shipping: { waiting: number; in_warehouse: number; to_korea: number; boxes?: { id: number; name: string; text: string }[] };
  agent: { online: boolean; last_seen_seconds_ago: number | null };
  /** 로그인 풀림·보안 확인으로 이 계정이 지금 못 쓰는 사이트 */
  blocked_sites: ("pdd" | "asap")[];
  /** 에이셉에 저절로 로그인하기를 그만두고 관리자에게 알렸다 */
  asap_told: boolean;
  has_profile: boolean;
  push_enabled: boolean;
};

/** 용도. 주문서와 묶음이 같이 쓴다(공용). */
export type Purpose = "personal" | "business";
export const PURPOSE_LABEL: Record<Purpose, string> = { personal: "개인용", business: "판매용" };

// ---------------------------------------------------------------- 핀둬둬(pdd 에이전트)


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
  /** 짧은 한국어 이름(어머니 화면용, 도우미가 채우고 사람이 고칠 수 있다) */
  name_ko: string;
};

export type OrderItem = OrderItemInput & {
  id: number;
  line_total_cny: string;
  /** AI가 채워 사람 확인이 필요한 칸(예: ["name_en", "hs_no"]) */
  ai_filled: string[];
};

export type OrderInput = {
  purpose: Purpose;
  pdd_order_no: string;
  carrier: string;
  tracking_no: string;
  local_shipping_cny: string;
  service_fee_cny: string;
  paid_total_cny: string | null;
  note: string;
  items: (OrderItemInput & { id?: number; changed?: string[] })[];
  /** 고칠 때: 사람이 바꾼 주문 칸(물건 칸은 items[].changed). 서버는 바꾼 칸만 적용한다 */
  changed?: string[];
};

export type Order = Omit<OrderInput, "items" | "changed"> & {
  id: number;
  status: string;
  bundle_id: number | null;
  bundle_no: string | null;
  /** 묶음 상태(draft → … → applied → … → received). 묶음이 없으면 null */
  bundle_status: string | null;
  /** 묶음의 에이셉 신청서 번호(GR…, 여러 개면 쉼표). 없으면 "" */
  asap_request_no: string;
  /** 에이셉에 신청한 묶음(applied 이후)에 든 주문. '묶음 안 됨'·'영문 이름·품목 확인'에서 빠진다 */
  applied: boolean;
  /** 트래킹 번호가 비었다(에이셉이 물건을 못 찾는다) */
  tracking_missing: boolean;
  /** 결제하고 5일이 지나도 운송장 번호가 없음(그 전에는 '운송장 기다림' = 정상) */
  tracking_late: boolean;
  items: OrderItem[];
  items_total_cny: string;
  total_cny: string;
  /** '약 ○원'(10원 단위). 환율 설정이 없으면 null */
  total_krw: number | null;
  /** 에이셉 엑셀에 필요한데 빈 칸(예: "영문상품명", "품목번호") */
  excel_missing: string[];
  /** 비어 있지 않으면 고치기·지우기를 막는다(예전 방식의 결제가 안 끝났거나 결과를 모르는 주문). 서버가 준 이유 문구 */
  locked_reason: string;
  /** 예전 방식(루다가 결제하던 때)에 결제하지 않고 멈춘 고르기 주문: [고르기로 되돌리기]를 보인다 */
  can_back_to_pick: boolean;
  /** 배송 완료인데 트래킹 넘버를 끝내 못 읽음(관리자에게만 온다): '트래킹 없음, 확인 필요' */
  no_tracking?: boolean;
  /** manual(사람이 적음) / pick(예전 방식: 루다가 결제하려던 주문) / import(핀둬둬에서 가져옴) */
  source: "manual" | "pick" | "import";
  /** 핀둬둬 Track order 배송 상태 글 */
  delivery_status: string;
  synced_at: string | null;
  /** 자동으로 채운 칸이 있다(사람 확인은 필요 없음, 2026-11-29 사용자) */
  needs_review: boolean;
  /** 영문 이름·품목이 비어 채워야 신청할 수 있다(자동 채우기 대상이 된 뒤에만 true) */
  needs_fields: boolean;
  created_at: string | null;
  updated_at: string | null;
};

export type OrderCounts = { all: number; tracking: number; missing: number; unbundled: number; applied: number; received: number };

export type OrderFilter = {
  purpose?: Purpose;
  status?: string;
  unbundled?: boolean;
  tracking?: "missing";
  /** 영문 이름·품목이 비어 채워야 신청할 수 있는 주문만 */
  missing?: "fields";
  /** 에이셉에 신청함(받기 전) / 받음 */
  sent?: "applied" | "received";
  /** 화면 '더 보기': 거른 뒤 offset부터 limit건 */
  limit?: number;
  offset?: number;
};

export const pddApi = {
  orders: (filter: OrderFilter = {}) => {
    const params = new URLSearchParams();
    if (filter.purpose) params.set("purpose", filter.purpose);
    if (filter.status) params.set("status", filter.status);
    if (filter.unbundled) params.set("unbundled", "true");
    if (filter.tracking) params.set("tracking", filter.tracking);
    if (filter.missing) params.set("missing", filter.missing);
    if (filter.sent) params.set("sent", filter.sent);
    if (filter.limit) params.set("limit", String(filter.limit));
    if (filter.offset) params.set("offset", String(filter.offset));
    const query = params.toString();
    return request<Order[]>(`/api/orders${query ? `?${query}` : ""}`);
  },
  order: (id: number) => request<Order>(`/api/orders/${id}`),
  /** 거르기 단추 건수(목록 거르기와 같은 기준) */
  orderCounts: () => request<OrderCounts>("/api/orders/counts"),
  updateOrder: (id: number, body: OrderInput) =>
    request<Order>(`/api/orders/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteOrder: (id: number) => request<void>(`/api/orders/${id}`, { method: "DELETE" }),
  /** 예전 방식에서 결제하지 않고 멈춘 주문: 후보를 고르기 목록으로 되돌리고 주문서는 취소 */
  backToPick: (id: number) => request<{ ok: boolean }>(`/api/orders/${id}/back-to-pick`, { method: "POST" }),

  // 핀둬둬에서 가져오기(docs/tasks/pdd-import.md)
  importState: () => request<ImportState>("/api/pdd/import"),
  startImport: () => request<ImportState>("/api/pdd/import", { method: "POST" }),

  // 고르기 → 목록 → 앱 찜(docs/tasks/pdd-pick-pay.md, pdd-wishlist.md). 결제는 사람이 핀둬둬 앱에서 한다
  pickState: () => request<PickState>("/api/picks/current"),
  startPick: (body: { prompt: string; max_count: number }) =>
    request<PickState>("/api/picks", { method: "POST", body: JSON.stringify(body) }),
  patchCandidate: (id: number, body: { status?: "new" | "removed"; chosen_option?: string; chosen_qty?: number }) =>
    request<Candidate>(`/api/picks/candidates/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  /** [장바구니 불러오기]: 자동 도우미가 핀둬둬 장바구니를 읽기만 해서 후보로 넣는다(화면 단추는 숨김, 코드는 남김) */
  importCart: () => request<PickState>("/api/picks/cart", { method: "POST" }),
  /** [찜하러 가기]·[다음 상품]: 앱으로 연 후보 표시(opened) */
  wishOpen: (candidateId: number) =>
    request<Candidate>("/api/picks/wish/open", { method: "POST", body: JSON.stringify({ candidate_id: candidateId }) }),
  /** [찜 다 했어요]: 자동 도우미가 웹 찜 목록을 읽기만 해서 찜됐는지 본다 */
  wishCheck: (candidateIds: number[]) =>
    request<PickState>("/api/picks/wish/check", { method: "POST", body: JSON.stringify({ candidate_ids: candidateIds }) }),
  /** [다시 고르기]: 체크한 후보는 남기고 나머지는 빼고, 이미 본 상품을 빼고 새로 고른다 */
  repick: (body: { prompt: string; max_count: number; keep_candidate_ids: number[] }) =>
    request<PickState>("/api/picks/repick", { method: "POST", body: JSON.stringify(body) }),
  deleteCandidate: (id: number) => request<void>(`/api/candidates/${id}`, { method: "DELETE" }),
  deleteCandidates: (ids: number[]) =>
    request<{ deleted: number }>("/api/candidates/delete", { method: "POST", body: JSON.stringify({ ids }) }),
  clearPicks: () => request<{ deleted: number }>("/api/picks/clear", { method: "POST" }),
  /** [사진 더 가져오기]: 사진 1장 이하 후보의 상품 페이지에서 큰 사진을 최대 10장 읽는다 */
  moreImages: (pickId: number) => request<PickState>(`/api/picks/${pickId}/images`, { method: "POST" }),
  pddSettings: () => request<PddSettings>("/api/pdd/settings"),
  savePddSettings: (body: PddSettingsInput) =>
    request<PddSettings>("/api/pdd/settings", { method: "PUT", body: JSON.stringify(body) }),

  // 핀둬둬 로그인 QR(/pdd-login. 보통 계정은 자기 프로필만). QR은 서버 메모리에만 있고 화면도 저장해 두지 않는다
  qrLogin: () => request<QrLoginState>("/api/pdd-login"),
  startQrLogin: () => request<QrLoginState>("/api/pdd-login", { method: "POST" }),
  qrLoginImage: () => request<Blob>("/api/pdd-login/image"),
};

export type QrLoginState = {
  state: "idle" | "loading" | "qr" | "expired" | "ok" | "manual" | "failed";
  /** 화면에 보인 것: qr / sms / puzzle / password / unknown */
  seen: string;
  /** 새 QR이 올 때마다 커진다 */
  image_no: number;
  /** 작업까지 넣은 그림 번호(저장한 그림이 지금 그림인지 견줌). 빈 글자면 앞의 그림은 시간이 지났고 새 그림을 기다리는 중 */
  image_id: string;
  /** 이 그림을 쓸 수 있는 시간(55초에서 줄어듦), 기다리기가 끝날 때까지(초) */
  image_left: number;
  left: number;
  /** 앞 작업이 끝나기를 기다리는 중 */
  queued: boolean;
  /** 고르기가 QR 확인을 기다리는 중(확인되면 이어서 고른다) */
  for_pick: boolean;
  /** 만료됐는데 자동으로 새로 고칠 수 없어 노트북에서 직접 해야 함 */
  by_hand: boolean;
  /** 로그인된 뒤 다시 시작한 일(가져오기·찜 확인·고르기) */
  resumed: string;
  message: string;
  /** 연결기가 쓰는 핀둬둬 주소(서버가 정해진 두 주소일 때만 준다. 모르면 빈 글자) */
  home: string;
  agent_online: boolean;
  /** 아래 셋은 보통 계정에게만 온다. 보통 계정에게는 관리자용 글(message, home, seen의 종류)이 비어 온다 */
  /** [QR 보기]를 누를 수 있다(핀둬둬가 막혔거나 이미 QR을 기다리는 중) */
  can_start?: boolean;
  /** QR이 안 나와서 관리자에게 알렸다 */
  told?: boolean;
  /** 승인한 것 같은데 로그인됐는지 확인하지 못했다 */
  unsure?: boolean;
};

export type PddSettings = {
  pick_prompt: string;
  /** 사람이 고친 고르기 기본 기준. 비었으면 default_pick_criteria를 쓴다 */
  pick_criteria: string;
  default_pick_criteria: string;
};

export type PddSettingsInput = {
  /** 빈 글자면 기본으로 되돌림. 빼면 그대로 */
  pick_criteria?: string;
};

export type ImportSummary = {
  stage?: string;
  created?: number;
  filled?: number;
  tracking_new?: number;
  tracking_diff?: string[];
  skipped?: { pending?: number; cancelled?: number };
  invalid?: number;
  /** 이번 작업이 마지막으로 본 주문, 더 읽을 것이 없는지(여러 작업에 나눠 읽음) */
  last_order_no?: string;
  reached_end?: boolean;
  /** 관리자용: 실제로 쓴 핀둬둬 호스트, 설정한 PDD_HOME */
  host?: string;
  pdd_home?: string;
  /** 마지막 작업에만: 여러 작업을 합친 수와 작업 수 */
  totals?: { created?: number; filled?: number; tracking_new?: number };
  pages?: number;
};

export type ImportState = AgentNotice & {
  /** 마지막으로 가져오기를 끝낸 시각(서버 시각 ISO), 다음 자동 가져오기 시각(하루 3번) */
  last_synced_at: string | null;
  next_auto_at: string;
  auto_times: string[];
  job: (AgentJob & { result: ImportSummary }) | null;
  agent_online: boolean;
  has_aside_profile: boolean;
  /** [핀둬둬에서 가져오기]를 막는 이유. 비었으면 됨 */
  block: string;
  /** 전체 가져오기(계정마다 처음 한 번, 내 주문 전체)를 끝냈는가 */
  full_done: boolean;
  /** 지금(또는 마지막) 작업: full(전체) / update(새 주문·배송 중), 몇 번째 묶음인지 */
  mode: "full" | "update" | "";
  page: number;
};

export type AgentJob = {
  id: number;
  kind: string;
  status: "queued" | "running" | "done" | "failed" | "needs_check" | "cancelled";
  message: string;
  result: Record<string, unknown>;
  created_at: string | null;
  finished_at: string | null;
  /** 관리자에게만: 로그인·보안 확인으로 멈춘 원래 이유 */
  admin_detail?: string;
};

/** 로그인이 풀려 시작하지 않고 기다리는 작업(status는 queued)의 result. 로그인되면 저절로 시작한다 */
export type LoginWait = { stage: "login_wait"; service: "pdd" | "asap"; since: string };

/** PC(연결기)·자동 도우미 상태를 어머니 말로(비었으면 문제 없음). 관리자에게는 기술 설명(admin_detail)을 더한다 */
export type AgentNotice = { agent_notice: string; admin_detail?: string; is_admin: boolean };

export type Candidate = {
  id: number;
  pick_id: number;
  url: string;
  goods_id: string;
  title: string;
  /** 짧은 한국어 이름(도우미가 지음). 화면 이름은 name_ko → title 순서 */
  name_ko: string;
  image_url: string;
  /** 사진 주소 최대 10장(첫 장 = image_url). 사진은 서버에 저장하지 않고 주소만 둔다 */
  images: string[];
  price_cny: string | null;
  options: string[];
  sales_text: string;
  rating_text: string;
  seller: string;
  reason: string;
  /** 판매점 정보(이름·주문량·평점 등 화면 글) */
  shop_text: string;
  /** 가격 비교 한 줄(예: 비슷한 상품 ¥35~¥48 중 ¥39) */
  price_note: string;
  status: "new" | "removed" | "ordered";
  /** 어디서 왔나: 고르기 / 장바구니. source_text는 카드에 작게 보일 글(예: "고르기: 흰 티셔츠") */
  source: "pick" | "cart";
  source_text: string;
  chosen_option: string;
  chosen_qty: number;
  order_id: number | null;
  /** 앱 찜: ''(아직) / opened(앱에서 열어 봄) / wished(찜됨) / missing(찜 안 됨) */
  wish_status: "" | "opened" | "wished" | "missing";
  wish_price_cny: string | null;
  wish_checked_at: string | null;
};

export type Pick = {
  id: number;
  prompt: string;
  max_count: number;
  purpose: Purpose;
  created_at: string | null;
  job: AgentJob | null;
  candidates: Candidate[];
  /** 고른 물건과 이어진 주문서(산 물건). 화면은 있는지만 본다 */
  orders?: { order_id: number }[];
};

export type SpendInfo = {
  /** 아직 에이셉에 신청하지 않은 개인용 주문 합계(알림용, 막지 않음) */
  unsent_personal_cny: string;
  usd_per_cny: string;
  duty_free_usd: string;
  /** 원화 환산(화면 '약 ○원'용). 없거나 "0"이면 원화를 보이지 않는다 */
  krw_per_cny?: string;
};

/** 찜 확인 요약(서버 wish.summary_of). 합계는 찜 목록 가격 기준 대략값 */
export type WishSummary = {
  stage?: string;
  checked: number;
  wished: number;
  missing: number;
  missing_names?: string[];
  no_price: number;
  total_cny: string;
  total_usd: string | null;
  duty_free_usd: string;
  over_limit: boolean;
};

export type PickState = AgentNotice & {
  pick: Pick | null;
  agent_online: boolean;
  has_aside_profile: boolean;
  /** [Aside에게 고르게 하기]를 막는 이유. 비었으면 됨 */
  pick_block: string;
  settings: PddSettings;
  spend?: SpendInfo;
  /** 상품 페이지에서 사진을 더 가져오는 중인 후보 id */
  images_pending?: number[];
  images_job_active?: boolean;
  /** 마지막 찜 확인(pdd_wish_check) 작업과 요약 */
  wish_job?: (AgentJob & { result: WishSummary }) | null;
};

/** 에이셉 품목번호 조회 창 주소. 사람이 직접 찾는다. */
export function hsCodeSearchUrl(keyword: string): string {
  return `https://asap-china.com/service/hs_code_pop.php?value=${encodeURIComponent(keyword)}`;
}

// ---------------------------------------------------------------- 에이셉(asap 에이전트)

export type BundleStatus =
  | "draft"
  | "excel_made"
  | "applied"
  | "arrived"
  | "payment_wait"
  | "shipping_paid"
  | "shipped"
  | "received";

/** 배송신청(/bundles)에서 다루는 상태. 그 뒤는 배송내역(/shipments)에서 본다. */
export const APPLY_STATUSES: BundleStatus[] = ["draft", "excel_made", "applied"];

/** 신청 정보. 통관번호는 가린 값만 온다. */
export type AsapSettings = {
  recipient_name: string;
  recipient_name_en: string;
  zipcode: string;
  address: string;
  address_detail: string;
  address_en: string;
  address_detail_en: string;
  phone: string;
  personal_customs_no_masked: string;
  has_personal_customs_no: boolean;
  business_no_masked: string;
  has_business_no: boolean;
  last_ship_method: number | null;
  /** 에이셉 올리기에서 [신청하기]까지 누를지(처음엔 끔) */
  auto_submit: boolean;
};

/** 보내는 값. 통관번호는 비워 보내면 그대로 둔다. */
export type AsapSettingsInput = Partial<
  Omit<
    AsapSettings,
    | "personal_customs_no_masked"
    | "has_personal_customs_no"
    | "business_no_masked"
    | "has_business_no"
    | "last_ship_method"
  >
> & { personal_customs_no?: string };

export type BundleItem = {
  id: number;
  title: string;
  /** 짧은 한국어 이름(도우미가 채움). 화면 이름은 name_ko → name_en → title 순서 */
  name_ko: string;
  name_en: string;
  hs_no: number | null;
  hs_name: string;
  unit_price_cny: string;
  unit_price_krw: string;
  qty: number;
  color: string;
  size: string;
  image_url: string;
};

export type BundleOrder = {
  id: number;
  purpose: Purpose;
  status: string;
  pdd_order_no: string;
  carrier: string;
  tracking_no: string;
  /** 트래킹 번호가 없으면 "missing", 형식이 틀리면 "invalid". 있으면 엑셀을 받을 수 없다. */
  tracking_problem: "missing" | "invalid" | null;
  local_shipping_cny: string;
  total_cny: string;
  /** 화면용 원화(대략, '12,300') */
  approx_krw: string;
  note: string;
  items: BundleItem[];
};

export type BundleSummary = {
  id: number;
  /** 목록에서만: 에이셉에 신청됐는지 확인하는 중 */
  checking?: boolean;
  /** 묶음번호(261129-1). 관리자에게만 보인다 */
  bundle_no: string;
  /** 화면 이름: '11월 29일 상자 · 물건 5개' */
  box_name: string;
  purpose: Purpose;
  status: BundleStatus;
  ship_method: number | null;
  note: string;
  order_count: number;
  item_count: number;
  tracking_problem_count: number;
  total_cny: string;
  approx_usd: string;
  /** 화면용 원화(대략, '12,300') */
  approx_krw: string;
  created_at: string | null;
};

/** 관리자가 보는 다른 사람 상자 한 줄. help: 신청됐는지 모름 / 올리기가 멈춤 / 막힌 것 없음 */
export type OtherBundle = BundleSummary & { owner_name: string; help: "unknown" | "stuck" | "" };

export type BundleCheck = {
  errors: string[];
  warnings: string[];
  missing: string[];
  can_download: boolean;
};

/** 상자에 아직 안 넣은 주문. blocked는 서버가 주는 '아직 못 보내는 까닭'(보낼 수 있으면 빈 글자) */
export type AvailableOrder = BundleOrder & { blocked: string };

export type BundleDetail = BundleSummary & {
  /** 내 상자인가. 관리자가 연 남의 상자면 false */
  mine: boolean;
  owner_name: string;
  /** 남의 상자에서 관리자가 지금 [에이셉에 올렸어요]·엑셀 받기를 할 수 있는가 */
  can_help: boolean;
  orders: BundleOrder[];
  available_orders: AvailableOrder[];
  effective_ship_method: number;
  ship_method_name: string;
  ship_method_auto: boolean;
  /** 실제로 신청된 가장 최근 상자의 항구(없으면 null)와 이름, '자동'일 때 고를 항구 이름 */
  last_ship_method: number | null;
  previous_ship_method_name: string;
  auto_ship_method_name: string;
  check: BundleCheck;
  /** 에이셉 신청서 번호(GR…) */
  asap_request_no: string;
  /** 가장 최근 에이셉 올리기 작업 */
  upload: UploadJob | null;
  /** [에이셉에 올리기]를 누를 수 없는 이유. 비면 누를 수 있다 */
  upload_block: string;
  /** 시험 올리기 뒤 [에이셉에 신청하기]를 누를 수 없는 이유. 비면 누를 수 있다. 시험이 없으면 null */
  submit_block: string | null;
  /** 관리자에게만 보이는 기술 설명(PC 꺼짐·프로필 없음 등). 어머니 계정이면 빈 목록 */
  is_admin: boolean;
  admin_notes: string[];
  agent_online: boolean;
  has_aside_profile: boolean;
  auto_submit: boolean;
  /** 신청한 뒤에만: 배송내역과 같은 창고 도착 정보 */
  arrival: Arrival | null;
};

/** [물건 보기] 한 줄: 물건 사진·한국어 이름·옵션·창고 도착 여부, 도착했으면 그 물건(운송장)의 입고 사진 */
export type ArrivalItem = {
  order_id: number;
  name: string;
  image_url: string;
  option: string;
  arrived: boolean;
  arrived_at: string | null;
  photos: string[];
};

/** 상자의 창고 도착: 주문(운송장) N개 중 M개 도착, 물건 줄, 어느 물건에도 안 붙은 입고 사진 */
export type Arrival = {
  order_count: number;
  arrived_count: number;
  items: ArrivalItem[];
  photos: string[];
};

/** 올리기 작업 상태. view: 기다림/진행 중/신청 직전에서 멈춤/신청됨/이미 신청됨/확인 필요/실패/멈춤 */
export type UploadJob = {
  id: number;
  status: "queued" | "running" | "done" | "failed" | "needs_check" | "cancelled";
  view:
    | "waiting"
    | "running"
    | "ready"
    | "submitted"
    | "already_applied"
    | "rejected"
    | "needs_check"
    | "failed"
    | "cancelled";
  submit: boolean;
  message: string;
  /** [신청하기]를 누른 뒤 기록(창 글·주소·화면 글). 관리자에게만 오고 어머니에게는 빈 글자 */
  admin_detail: string;
  request_no: string;
  created_at: string | null;
  finished_at: string | null;
};

export type BundleUpdate = { ship_method?: number | null; note?: string; status?: BundleStatus };

export const SHIP_PORTS = [
  { value: 29, label: "해운인천" },
  { value: 31, label: "평택해운" },
] as const;

export const BUNDLE_STATUS_LABEL: Record<BundleStatus, string> = {
  draft: "모으는 중",
  excel_made: "신청 준비 끝",
  applied: "신청함",
  arrived: "중국 창고 도착",
  payment_wait: "배송비 결제 대기",
  shipping_paid: "배송비 냄",
  shipped: "한국으로 오는 중",
  received: "집에 받음",
};

/** 배송내역 한 묶음(에이셉에 신청한 뒤). 입고 사진·배송비·한국 운송장 */
export type Shipment = {
  id: number;
  bundle_no: string;
  /** 카드 제목: '골프 핸드백 외 6개'처럼 물건 이름(영문 이름이 있으면 그것) */
  title: string;
  /** 화면 이름: '11월 29일 상자 · 물건 5개' */
  box_name: string;
  /** [물건 보기]: 물건마다 사진·이름·옵션·도착 여부·입고 사진 */
  items: ArrivalItem[];
  /** 물건 사진 주소(최대 12장)와 전체 장수 */
  item_images: string[];
  item_image_count: number;
  purpose: Purpose;
  status: BundleStatus;
  asap_state: string;
  /** 에이셉이 무게를 재는 중(창고에 다 도착, 곧 배송비가 나옴) */
  weighing: boolean;
  asap_request_no: string;
  /** 앱에서 올리지 않고, 이미 신청한 신청서를 에이셉에서 찾아 만든 묶음 */
  found_in_asap: boolean;
  order_count: number;
  item_count: number;
  /** 화면용 원화(대략, '12,300') */
  approx_krw: string;
  arrived_count: number;
  /** 어느 물건에도 안 붙은 입고 사진(물건별 사진은 items[].photos) */
  photos: string[];
  weight_text: string;
  shipping_fee_text: string;
  /** 보관료가 붙기 전 기한(대략, YYYY-MM-DD). 배송비 결제 대기일 때만 */
  storage_deadline: string | null;
  kr_carrier: string;
  kr_tracking: { number: string; url: string }[];
  /** 주문일 범위(YYYY-MM-DD). 하루면 둘이 같다 */
  ordered_from: string | null;
  ordered_to: string | null;
  applied_at: string | null;
  arrived_at: string | null;
  shipped_at: string | null;
  received_at: string | null;
  asap_synced_at: string | null;
};

export type ShipmentList = {
  active: Shipment[];
  received: Shipment[];
  status_job: {
    id: number;
    status: string;
    message: string;
    /** 에이셉 로그인이 풀려 시작하지 않고 기다리는 중 */
    login_wait: boolean;
    created_at: string | null;
    finished_at: string | null;
  } | null;
  check_times: string[];
  agent_online: boolean;
  has_aside_profile: boolean;
  is_admin: boolean;
};

/** 이미 에이셉에 신청한 주문 찾기(asap_match) */
export type AsapMatchState = {
  unchecked_count: number;
  job: { id: number; status: string; message: string; created_at: string | null; finished_at: string | null } | null;
};

export const asapMatchApi = {
  get: () => request<AsapMatchState>("/api/asap/match"),
  /** [다시 찾기]: 못 찾았던 주문(orderIds를 주면 그것만)을 다시 찾는다(읽기만) */
  retry: (orderIds?: number[]) =>
    request<AsapMatchState>("/api/asap/match/retry", {
      method: "POST",
      body: JSON.stringify(orderIds ? { order_ids: orderIds } : {}),
    }),
};

export const shipmentApi = {
  list: () => request<ShipmentList>("/api/shipments"),
  /** [지금 확인하기]: 에이셉 신청 내역을 읽는 작업(읽기만) */
  refresh: () => request<ShipmentList>("/api/shipments/refresh", { method: "POST" }),
  received: (id: number) => request<ShipmentList>(`/api/shipments/${id}/received`, { method: "POST" }),
  undoReceived: (id: number) => request<ShipmentList>(`/api/shipments/${id}/received`, { method: "DELETE" }),
};

export const asapApi = {
  settings: () => request<AsapSettings>("/api/asap/settings"),
  saveSettings: (input: AsapSettingsInput) =>
    request<AsapSettings>("/api/asap/settings", { method: "PUT", body: JSON.stringify(input) }),
  bundles: () => request<BundleSummary[]>("/api/bundles"),
  /** 관리자만: 다른 사람의 아직 신청 안 한 상자(확인이 필요한 것부터) */
  otherBundles: () => request<OtherBundle[]>("/api/bundles/others"),
  /** 상자에 넣을 수 있는(아직 안 보낸) 개인용 결제 주문·물건 수 */
  available: () =>
    request<{ order_count: number; item_count: number; is_admin: boolean; settings_missing: boolean }>(
      "/api/asap/available",
    ),
  createBundle: (purpose: Purpose) =>
    request<BundleSummary>("/api/bundles", { method: "POST", body: JSON.stringify({ purpose }) }),
  bundle: (id: number) => request<BundleDetail>(`/api/bundles/${id}`),
  updateBundle: (id: number, input: BundleUpdate) =>
    request<BundleDetail>(`/api/bundles/${id}`, { method: "PUT", body: JSON.stringify(input) }),
  deleteBundle: (id: number) => request<{ ok: boolean }>(`/api/bundles/${id}`, { method: "DELETE" }),
  addOrders: (id: number, orderIds: number[]) =>
    request<BundleDetail>(`/api/bundles/${id}/orders`, {
      method: "POST",
      body: JSON.stringify({ order_ids: orderIds }),
    }),
  removeOrder: (id: number, orderId: number) =>
    request<BundleDetail>(`/api/bundles/${id}/orders/${orderId}`, { method: "DELETE" }),
  /** 엑셀(.xls) 받기. 막히면 ApiError(문구는 줄바꿈으로 이어짐). */
  /** 사람의 승인: 연결기(Aside)가 에이셉 엑셀등록 화면에 올린다. */
  upload: (id: number) => request<BundleDetail>(`/api/bundles/${id}/upload`, { method: "POST" }),
  /** 시험 올리기가 잘 된 뒤 사람의 신청 승인: 같은 엑셀로 [신청하기]까지 하는 작업을 만든다. */
  submitUpload: (id: number) => request<BundleDetail>(`/api/bundles/${id}/submit`, { method: "POST" }),
  cancelUpload: (jobId: number) => request<unknown>(`/api/jobs/${jobId}/cancel`, { method: "POST" }),
  /** 관리자 전용 [에이셉에 없음 확인]: '확인 필요' 올리기를 실패로 바꿔 다시 할 수 있게 한다 */
  confirmNotInAsap: (id: number) =>
    request<BundleDetail>(`/api/bundles/${id}/upload/not-in-asap`, { method: "POST" }),
  downloadExcel: (id: number, bundleNo: string) =>
    download(`/api/bundles/${id}/excel`, { method: "POST" }, `asap_${bundleNo}.xls`),
};
