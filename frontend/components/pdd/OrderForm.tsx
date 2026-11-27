"use client";

import { useState, type FormEvent } from "react";
import { hsCodeSearchUrl, type Order, type OrderInput, type Purpose } from "../../lib/api";

// 주문 적기·고치기 화면의 입력 칸. 숫자 칸도 입력 중에는 글자로 들고 있다가 저장할 때 바꾼다.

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
    })),
  };
}

const MONEY = /^\d+(\.\d{1,2})?$/;

/** 입력값을 API 모양으로 바꾼다. 틀린 칸이 있으면 알릴 문구를 준다. */
function toInput(order: OrderDraft, items: ItemDraft[]): OrderInput | string {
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
    const n = items.length > 1 ? `${index + 1}번 물건: ` : "";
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
};

export default function OrderForm({ initial, submitLabel, onSubmit, onDelete }: Props) {
  const start = draftFrom(initial);
  const [order, setOrder] = useState<OrderDraft>(start.order);
  const [items, setItems] = useState<ItemDraft[]>(start.items);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const bundled = initial?.bundle_id != null;

  const setField = (key: keyof OrderDraft, value: string) => setOrder((o) => ({ ...o, [key]: value }));
  const setItem = (index: number, key: keyof ItemDraft, value: string) =>
    setItems((list) => list.map((item, i) => (i === index ? { ...item, [key]: value } : item)));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body = toInput(order, items);
    if (typeof body === "string") {
      setError(body);
      return;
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
    if (!onDelete) return;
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
    <form className="form" onSubmit={submit}>
      <label htmlFor="purpose">용도</label>
      <select
        id="purpose"
        value={order.purpose}
        disabled={bundled}
        onChange={(e) => setField("purpose", e.target.value)}
      >
        <option value="personal">개인용(어머니가 쓰는 물건)</option>
        <option value="business">판매용(가게에서 팔 물건)</option>
      </select>
      {bundled && <span className="hint">묶음 {initial?.bundle_no}에 들어 있어서 용도를 바꿀 수 없어요.</span>}
      {order.purpose === "business" && (
        <div className="notice warn" role="note">
          <p>판매용 에이셉 신청은 사업자 통관 준비 뒤에 열려요. 지금은 적어 두기만 해요.</p>
        </div>
      )}

      <label htmlFor="pdd_order_no">핀둬둬 주문번호</label>
      <input
        id="pdd_order_no"
        inputMode="numeric"
        value={order.pdd_order_no}
        onChange={(e) => setField("pdd_order_no", e.target.value)}
      />

      <label htmlFor="carrier">택배사</label>
      <input id="carrier" value={order.carrier} onChange={(e) => setField("carrier", e.target.value)} />

      <label htmlFor="tracking_no">운송장 번호</label>
      <input id="tracking_no" value={order.tracking_no} onChange={(e) => setField("tracking_no", e.target.value)} />
      <span className="hint">아직 없으면 비워 두고 나중에 적어요.</span>

      <label htmlFor="local_shipping_cny">중국 내 배송비(위안)</label>
      <input
        id="local_shipping_cny"
        inputMode="decimal"
        placeholder="0"
        value={order.local_shipping_cny}
        onChange={(e) => setField("local_shipping_cny", e.target.value)}
      />

      <label htmlFor="note">메모</label>
      <textarea id="note" value={order.note} onChange={(e) => setField("note", e.target.value)} />

      <h2>물건</h2>
      <div className="stack">
        {items.map((item, index) => (
          <ItemFields
            key={index}
            index={index}
            item={item}
            count={items.length}
            onChange={(key, value) => setItem(index, key, value)}
            onRemove={() => setItems((list) => list.filter((_, i) => i !== index))}
          />
        ))}
      </div>
      <div className="actions">
        <button type="button" className="btn grow" onClick={() => setItems((list) => [...list, { ...EMPTY_ITEM }])}>
          물건 더 적기
        </button>
      </div>

      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}

      <div className="actions">
        <button type="submit" className="btn primary grow" disabled={busy}>
          {busy ? "저장하는 중…" : submitLabel}
        </button>
      </div>
      {onDelete && (
        <div className="actions">
          {bundled ? (
            <span className="hint">묶음에 들어간 주문은 묶음에서 먼저 빼야 지울 수 있어요.</span>
          ) : (
            <DeleteButton busy={busy} onConfirm={remove} />
          )}
        </div>
      )}
    </form>
  );
}

function ItemFields({
  index,
  item,
  count,
  onChange,
  onRemove,
}: {
  index: number;
  item: ItemDraft;
  count: number;
  onChange: (key: keyof ItemDraft, value: string) => void;
  onRemove: () => void;
}) {
  const id = (key: string) => `item-${index}-${key}`;
  const keyword = item.name_en.trim() || item.title.trim();
  return (
    <div className="card form" role="group" aria-label={`${index + 1}번 물건`}>
      <div className="row">
        <strong>{index + 1}번 물건</strong>
        {count > 1 && (
          <button type="button" className="btn ghost small" onClick={onRemove}>
            이 물건 빼기
          </button>
        )}
      </div>

      <label htmlFor={id("title")}>상품명(핀둬둬 원문)</label>
      <input id={id("title")} value={item.title} onChange={(e) => onChange("title", e.target.value)} />

      <label htmlFor={id("name_en")}>영문상품명</label>
      <input
        id={id("name_en")}
        placeholder="Cotton T-shirt"
        value={item.name_en}
        onChange={(e) => onChange("name_en", e.target.value)}
      />
      <span className="hint">통관에 쓰여요. 영어로 짧게(예: Cotton T-shirt)</span>

      <label htmlFor={id("hs_no")}>품목번호</label>
      <input
        id={id("hs_no")}
        inputMode="numeric"
        value={item.hs_no}
        onChange={(e) => onChange("hs_no", e.target.value)}
      />
      <span className="hint">
        에이셉 품목번호 조회에서 찾아 적어요.{" "}
        <a href={hsCodeSearchUrl(keyword)} target="_blank" rel="noopener noreferrer">
          품목번호 찾기(새 창)
        </a>
      </span>

      <label htmlFor={id("unit_price_cny")}>단가(위안)</label>
      <input
        id={id("unit_price_cny")}
        inputMode="decimal"
        required
        value={item.unit_price_cny}
        onChange={(e) => onChange("unit_price_cny", e.target.value)}
      />
      <span className="hint">핀둬둬에서 실제로 낸 단가를 적어요</span>

      <label htmlFor={id("qty")}>수량</label>
      <input
        id={id("qty")}
        type="number"
        inputMode="numeric"
        min={1}
        step={1}
        required
        value={item.qty}
        onChange={(e) => onChange("qty", e.target.value)}
      />

      <label htmlFor={id("color")}>색상</label>
      <input id={id("color")} value={item.color} onChange={(e) => onChange("color", e.target.value)} />

      <label htmlFor={id("size")}>사이즈</label>
      <input id={id("size")} value={item.size} onChange={(e) => onChange("size", e.target.value)} />

      <label htmlFor={id("url")}>상품 링크</label>
      <input id={id("url")} type="url" inputMode="url" value={item.url} onChange={(e) => onChange("url", e.target.value)} />

      <label htmlFor={id("image_url")}>사진 링크</label>
      <input
        id={id("image_url")}
        type="url"
        inputMode="url"
        value={item.image_url}
        onChange={(e) => onChange("image_url", e.target.value)}
      />

      <label htmlFor={id("memo")}>입고메모</label>
      <input id={id("memo")} value={item.memo} onChange={(e) => onChange("memo", e.target.value)} />
      <span className="hint">에이셉 창고에 남길 말이 있으면 적어요.</span>
    </div>
  );
}

/** 브라우저 확인창 대신 한 번 더 누르게 한다. */
function DeleteButton({ busy, onConfirm }: { busy: boolean; onConfirm: () => void }) {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <button type="button" className="btn danger grow" disabled={busy} onClick={() => setAsking(true)}>
        이 주문 지우기
      </button>
    );
  }
  return (
    <>
      <button type="button" className="btn danger grow" disabled={busy} onClick={onConfirm}>
        정말 지우기
      </button>
      <button type="button" className="btn grow" disabled={busy} onClick={() => setAsking(false)}>
        그만두기
      </button>
    </>
  );
}
