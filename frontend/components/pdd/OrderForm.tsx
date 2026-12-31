"use client";

import { useState, type FormEvent } from "react";
import { hsCodeSearchUrl, type Order, type OrderInput, type Purpose } from "../../lib/api";

// 주문 화면의 '고치기'(접어 둠). 숫자 칸도 입력 중에는 글자로 들고 있다가 저장할 때 바꾼다.
// 영문 이름·품목을 위에, 덜 쓰는 칸은 '더 고치기'에 한 번 더 접어 둔다(docs/ui-guide.md 화면 원칙·화면 말).

type ItemDraft = {
  title: string;
  name_en: string;
  hs_no: string;
  hs_name: string;
  unit_price_cny: string;
  qty: string;
  url: string;
  image_url: string;
  color: string;
  size: string;
  option3: string;
  option4: string;
  memo: string;
  name_ko: string;
  /** 화면을 열 때의 물건 줄. 화면 칸은 아니다 */
  id?: number;
};

type OrderDraft = {
  purpose: Purpose;
  pdd_order_no: string;
  carrier: string;
  tracking_no: string;
  local_shipping_cny: string;
  service_fee_cny: string;
  paid_total_cny: string;
  note: string;
};

const EMPTY_ITEM: ItemDraft = {
  title: "",
  name_en: "",
  hs_no: "",
  hs_name: "",
  unit_price_cny: "",
  qty: "1",
  url: "",
  image_url: "",
  color: "",
  size: "",
  option3: "",
  option4: "",
  memo: "",
  name_ko: "",
};

function draftFrom(order?: Order): { order: OrderDraft; items: ItemDraft[] } {
  if (!order) {
    return {
      order: {
        purpose: "personal",
        pdd_order_no: "",
        carrier: "",
        tracking_no: "",
        local_shipping_cny: "",
        service_fee_cny: "",
        paid_total_cny: "",
        note: "",
      },
      items: [{ ...EMPTY_ITEM }],
    };
  }
  const zeroBlank = (v: string) => (Number(v) === 0 ? "" : v);
  return {
    order: {
      purpose: order.purpose,
      pdd_order_no: order.pdd_order_no,
      carrier: order.carrier,
      tracking_no: order.tracking_no,
      local_shipping_cny: zeroBlank(order.local_shipping_cny),
      service_fee_cny: zeroBlank(order.service_fee_cny),
      paid_total_cny: order.paid_total_cny ?? "",
      note: order.note,
    },
    items: order.items.map((i) => ({
      id: i.id,
      title: i.title,
      name_en: i.name_en,
      hs_no: i.hs_no === null ? "" : String(i.hs_no),
      hs_name: i.hs_name,
      unit_price_cny: i.unit_price_cny,
      qty: String(i.qty),
      url: i.url,
      image_url: i.image_url,
      color: i.color,
      size: i.size,
      option3: i.option3,
      option4: i.option4,
      memo: i.memo,
      name_ko: i.name_ko ?? "",
    })),
  };
}

const MONEY = /^\d+(\.\d{1,2})?$/;
// 백엔드와 같은 규칙(backend/app/pdd/routes.py TRACKING_RE). 공백은 지우고 본다.
const TRACKING = /^[A-Za-z0-9-]{8,40}$/;
const TRACKING_MESSAGE = "트래킹 넘버는 영문과 숫자로 적어요(예: SF1234567890)";

function cleanTracking(value: string): string {
  return value.replace(/\s+/g, "");
}

function trackingOk(value: string): boolean {
  const v = cleanTracking(value);
  return v === "" || TRACKING.test(v);
}

const MONEY_KEYS = ["local_shipping_cny", "service_fee_cny", "paid_total_cny", "unit_price_cny"];

/** 화면을 열 때와 견주어 사람이 바꾼 칸 이름 */
function changedKeys<T extends object>(before: T, after: T): string[] {
  const norm = (key: string, value: unknown) => {
    const text = String(value ?? "");
    if (key === "tracking_no") return cleanTracking(text);
    return MONEY_KEYS.includes(key) ? text.trim().replace(/,/g, "") : text.trim();
  };
  return (Object.keys(after) as (keyof T & string)[]).filter((k) => norm(k, before[k]) !== norm(k, after[k]));
}

/** 입력값을 API 모양으로 바꾼다. 틀린 칸이 있으면 알릴 문구를 준다. */
function toInput(order: OrderDraft, items: ItemDraft[]): OrderInput | string {
  if (!trackingOk(order.tracking_no)) return TRACKING_MESSAGE;
  if (items.length === 0) return "물건을 하나 이상 적어 주세요.";
  const money = (v: string) => v.trim().replace(/,/g, "");
  for (const [label, value] of [
    ["중국 내 배송비", order.local_shipping_cny],
    ["服务费", order.service_fee_cny],
    ["실제 낸 돈", order.paid_total_cny],
  ] as const) {
    if (money(value) && !MONEY.test(money(value))) return `${label}은 숫자로 적어 주세요(소수 둘째 자리까지).`;
  }
  const out: OrderInput["items"] = [];
  for (const [index, item] of items.entries()) {
    const n = items.length > 1 ? `물건 ${index + 1}: ` : "";
    const price = money(item.unit_price_cny);
    if (!MONEY.test(price) || Number(price) <= 0) return `${n}단가를 0보다 큰 숫자로 적어 주세요.`;
    const qty = Number(item.qty);
    if (!Number.isInteger(qty) || qty < 1) return `${n}수량은 1 이상으로 적어 주세요.`;
    const hs = item.hs_no.trim();
    if (hs && !/^\d+$/.test(hs)) return `${n}품목번호는 숫자로 적어 주세요.`;
    out.push({
      ...item,
      hs_no: hs ? Number(hs) : null,
      unit_price_cny: price,
      qty,
    });
  }
  return {
    ...order,
    tracking_no: cleanTracking(order.tracking_no),
    local_shipping_cny: money(order.local_shipping_cny) || "0",
    service_fee_cny: money(order.service_fee_cny) || "0",
    paid_total_cny: money(order.paid_total_cny) || null,
    items: out,
  };
}

type Props = {
  initial?: Order;
  submitLabel: string;
  onSubmit: (body: OrderInput) => Promise<void>;
  onDelete?: () => Promise<void>;
  /** '고치기'를 펼친 채 연다(영문 이름·품목이 비었을 때) */
  startOpen?: boolean;
};

export default function OrderForm({ initial, submitLabel, onSubmit, onDelete, startOpen = false }: Props) {
  const [editing, setEditing] = useState(startOpen);
  const [start] = useState(() => draftFrom(initial));
  const [order, setOrder] = useState<OrderDraft>(start.order);
  const [items, setItems] = useState<ItemDraft[]>(start.items);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const bundled = initial?.bundle_id != null;
  // 결제 진행 중이거나 결과 확인이 필요한 주문은 고치기·지우기를 막는다(서버도 409로 막는다).
  const locked = initial?.locked_reason ?? "";
  const trackingInvalid = !trackingOk(order.tracking_no);
  const orderMoreOpen = Boolean(start.order.carrier || start.order.pdd_order_no || start.order.note);

  // 자동으로 채운 칸 중 아직 그대로인 칸(작은 '자동' 표시만 한다. 바꾸면 저장할 때 서버가 ai_filled에서 뺀다)
  const aiLeft = (index: number, item: ItemDraft): string[] => {
    const original = start.items[index];
    const filled = initial?.items[index]?.ai_filled ?? [];
    if (!original) return [];
    return filled.filter((f) => f in item && item[f as keyof ItemDraft] === original[f as keyof ItemDraft]);
  };

  const setField = (key: keyof OrderDraft, value: string) => setOrder((o) => ({ ...o, [key]: value }));
  const setItem = (index: number, key: keyof ItemDraft, value: string) =>
    setItems((list) => list.map((item, i) => (i === index ? { ...item, [key]: value } : item)));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (locked) return;
    const body = toInput(order, items);
    if (typeof body === "string") {
      setError(body);
      return;
    }
    if (initial) {
      // 바꾼 칸만 알려 준다. 화면을 열어 둔 사이 저절로 채워진 값이 지워지지 않게 한다
      body.changed = changedKeys(start.order, order);
      body.items = body.items.map((out, index) => {
        const before = start.items.find((i) => i.id === items[index].id);
        return { ...out, changed: before ? changedKeys(before, items[index]) : [] };
      });
    }
    setBusy(true);
    setError("");
    try {
      await onSubmit(body);
    } catch (e) {
      setError(e instanceof Error ? e.message : "저장하지 못했어요.");
      setBusy(false);
    }
  }

  async function remove() {
    if (!onDelete || locked) return;
    setBusy(true);
    setError("");
    try {
      await onDelete();
    } catch (e) {
      setError(e instanceof Error ? e.message : "지우지 못했어요.");
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate>
      <details className="more" open={editing || undefined} onToggle={(e) => setEditing(e.currentTarget.open)}>
        <summary>고치기</summary>
      {items.map((item, index) => (
        <ItemSection
          key={index}
          index={index}
          item={item}
          count={items.length}
          ai={aiLeft(index, item)}
          onChange={(key, value) => setItem(index, key, value)}
          onRemove={() => setItems((list) => list.filter((_, i) => i !== index))}
        />
      ))}

      <section className="section">
        <h2>주문</h2>
        <div className="section-card">
          <div className={`field${trackingInvalid ? " invalid" : ""}`}>
            <label htmlFor="tracking_no">트래킹 넘버</label>
            <input
              id="tracking_no"
              className="mono"
              autoCapitalize="characters"
              autoCorrect="off"
              spellCheck={false}
              placeholder="SF1234567890"
              aria-invalid={trackingInvalid}
              value={order.tracking_no}
              onChange={(e) => setField("tracking_no", e.target.value)}
            />
            <span className="hint">
              {trackingInvalid ? TRACKING_MESSAGE : "보통 저절로 채워져요. 에이셉이 이 번호로 물건을 찾아요."}
            </span>
          </div>

          {/* 용도 고르기는 판매용 준비 전까지 숨긴다(docs/ui-guide.md 화면 말). 값은 그대로 저장한다 */}

          <details className="more" open={orderMoreOpen || undefined}>
            <summary>더 고치기(중국 내 배송비, 택배사, 주문번호, 메모)</summary>
            <div className="field">
              <label htmlFor="local_shipping_cny">중국 내 배송비(위안)</label>
              <input
                id="local_shipping_cny"
                inputMode="decimal"
                placeholder="0"
                value={order.local_shipping_cny}
                onChange={(e) => setField("local_shipping_cny", e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="carrier">택배사</label>
              <input id="carrier" value={order.carrier} onChange={(e) => setField("carrier", e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="pdd_order_no">핀둬둬 주문번호</label>
              <input
                id="pdd_order_no"
                className="mono"
                inputMode="numeric"
                value={order.pdd_order_no}
                onChange={(e) => setField("pdd_order_no", e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="note">메모</label>
              <textarea id="note" value={order.note} onChange={(e) => setField("note", e.target.value)} />
            </div>
          </details>
        </div>
      </section>

      {onDelete && (
        <section className="section">
          {locked ? (
            <p className="muted">{locked}</p>
          ) : bundled ? (
            <p className="muted">상자에 들어간 물건은 상자에서 먼저 빼야 지울 수 있어요.</p>
          ) : (
            <DeleteButton busy={busy} restorable={Boolean(initial?.pdd_order_no)} onConfirm={remove} />
          )}
        </section>
      )}
      </details>

      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}

      {editing && (
        <div className="sticky-actions">
          <div className="inner">
            <button type="submit" className="btn primary grow" disabled={busy || Boolean(locked)}>
              {locked ? "고칠 수 없어요" : busy ? "저장하는 중…" : submitLabel}
            </button>
          </div>
        </div>
      )}
    </form>
  );
}

function ItemSection({
  index,
  item,
  count,
  ai,
  onChange,
  onRemove,
}: {
  index: number;
  item: ItemDraft;
  count: number;
  /** AI가 채워 확인이 필요한 칸 */
  ai: string[];
  onChange: (key: keyof ItemDraft, value: string) => void;
  onRemove: () => void;
}) {
  const id = (key: string) => `item-${index}-${key}`;
  const keyword = item.name_en.trim() || item.title.trim();
  return (
    <section className="section" aria-label={`물건 ${index + 1}`}>
      <div className="row">
        <h2>{count > 1 ? `물건 ${index + 1}` : "물건"}</h2>
        {count > 1 && (
          <button type="button" className="btn ghost small" onClick={onRemove}>
            이 물건 빼기
          </button>
        )}
      </div>
      <div className="section-card">
        <div className="field">
          <label htmlFor={id("name_ko")}>
            이름 {ai.includes("name_ko") && <span className="badge">자동</span>}
          </label>
          <input
            id={id("name_ko")}
            placeholder="골프 가방"
            value={item.name_ko}
            onChange={(e) => onChange("name_ko", e.target.value)}
          />
          <span className="hint">앱 화면에 보이는 짧은 이름이에요.</span>
        </div>

        <div className="field required">
          <label htmlFor={id("name_en")}>
            영문 이름 {ai.includes("name_en") && <span className="badge">자동</span>}
          </label>
          <input
            id={id("name_en")}
            placeholder="golf bag"
            autoCorrect="off"
            value={item.name_en}
            onChange={(e) => onChange("name_en", e.target.value)}
          />
          <span className="hint">에이셉 신청서에 들어가요. 영어로 짧게(예: golf bag, baseball cap)</span>
        </div>

        <div className="field required">
          <label htmlFor={id("hs_no")}>
            품목 {ai.includes("hs_no") && <span className="badge">자동</span>}
          </label>
          <input
            id={id("hs_no")}
            className="mono"
            inputMode="numeric"
            value={item.hs_no}
            onChange={(e) => onChange("hs_no", e.target.value)}
          />
          <span className="hint">
            에이셉 품목번호예요.{" "}
            <a href={hsCodeSearchUrl(keyword)} target="_blank" rel="noopener noreferrer">
              품목번호 찾기(새 창)
            </a>
          </span>
        </div>

        <div className="grid-2">
          <div className="field required">
            <label htmlFor={id("unit_price_cny")}>단가(위안)</label>
            <input
              id={id("unit_price_cny")}
              inputMode="decimal"
              value={item.unit_price_cny}
              onChange={(e) => onChange("unit_price_cny", e.target.value)}
            />
            <span className="hint">핀둬둬에서 실제로 낸 단가를 적어요</span>
          </div>
          <div className="field required">
            <label htmlFor={id("qty")}>수량</label>
            <input
              id={id("qty")}
              type="number"
              inputMode="numeric"
              min={1}
              step={1}
              value={item.qty}
              onChange={(e) => onChange("qty", e.target.value)}
            />
          </div>
        </div>

        <div className="grid-2">
          <div className="field">
            <label htmlFor={id("color")}>색상</label>
            <input id={id("color")} value={item.color} onChange={(e) => onChange("color", e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor={id("size")}>사이즈</label>
            <input id={id("size")} value={item.size} onChange={(e) => onChange("size", e.target.value)} />
          </div>
        </div>

        <details className="more">
          <summary>더 고치기(상품명, 품목 이름, 사진 링크, 옵션3·4, 입고메모)</summary>
          <div className="field">
            <label htmlFor={id("title")}>상품명(핀둬둬 원문)</label>
            <input id={id("title")} value={item.title} onChange={(e) => onChange("title", e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor={id("memo")}>입고메모</label>
            <input id={id("memo")} value={item.memo} onChange={(e) => onChange("memo", e.target.value)} />
            <span className="hint">에이셉 창고에 남길 말이 있으면 적어요.</span>
          </div>
          <div className="field">
            <label htmlFor={id("url")}>상품 링크</label>
            <input
              id={id("url")}
              type="url"
              inputMode="url"
              value={item.url}
              onChange={(e) => onChange("url", e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={id("image_url")}>사진 링크</label>
            <input
              id={id("image_url")}
              type="url"
              inputMode="url"
              value={item.image_url}
              onChange={(e) => onChange("image_url", e.target.value)}
            />
          </div>
          <div className="grid-2">
            <div className="field">
              <label htmlFor={id("option3")}>옵션3</label>
              <input id={id("option3")} value={item.option3} onChange={(e) => onChange("option3", e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor={id("option4")}>옵션4</label>
              <input id={id("option4")} value={item.option4} onChange={(e) => onChange("option4", e.target.value)} />
            </div>
          </div>
          <div className="field">
            <label htmlFor={id("hs_name")}>품목 이름</label>
            <input id={id("hs_name")} value={item.hs_name} onChange={(e) => onChange("hs_name", e.target.value)} />
          </div>
        </details>
      </div>
    </section>
  );
}

/** 브라우저 확인창 대신 한 번 더 누르게 한다. */
function DeleteButton({ busy, restorable, onConfirm }: { busy: boolean; restorable: boolean; onConfirm: () => void }) {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <div className="actions">
        <button type="button" className="btn danger grow" disabled={busy} onClick={() => setAsking(true)}>
          이 주문 지우기
        </button>
      </div>
    );
  }
  return (
    <>
      <p className="muted" role="status">
        지우면 다시 들어오지 않아요.
        {/* 주문번호가 없는 주문은 행째 지워져 되돌릴 수 없다 */}
        {restorable && (
          <>
            <br />
            잘못 지우면 관리자에게 말해 주세요.
          </>
        )}
      </p>
      <div className="actions fold">
        <button type="button" className="btn danger grow" disabled={busy} onClick={onConfirm}>
          정말 지우기
        </button>
        <button type="button" className="btn grow" disabled={busy} onClick={() => setAsking(false)}>
          그만두기
        </button>
      </div>
    </>
  );
}
