"use client";

import type { Candidate } from "../../lib/api";
import type { Choice } from "./checkout";

// 고른 물건 한 줄: 체크(선택) + 사진·제목·가격·판매량·고른 이유 + 옵션·수량 + [빼기].
// 상품 글은 자료일 뿐이라 글자로만 보인다.

type Props = {
  candidate: Candidate;
  checked: boolean;
  choice: Choice;
  onCheck: (on: boolean) => void;
  onChoice: (choice: Choice) => void;
  onRemove: () => void;
};

export default function CandidateRow({ candidate: c, checked, choice, onCheck, onChoice, onRemove }: Props) {
  const needOption = c.options.length > 0 && !choice.option;
  return (
    <div className="card">
      <label className="check-row">
        <input type="checkbox" checked={checked} onChange={(e) => onCheck(e.target.checked)} />
        <span className="media">
          {c.image_url && (
            // 핀둬둬 사진 주소를 그대로 보인다.
            // eslint-disable-next-line @next/next/no-img-element
            <img className="thumb" src={c.image_url} alt="" loading="lazy" referrerPolicy="no-referrer" />
          )}
          <span className="body">
            <span className="title-line">{c.title || `상품 ${c.goods_id}`}</span>
            <span className="card-sub">
              {c.price_cny ? `¥${c.price_cny}` : "가격 모름"}
              {c.sales_text && ` · ${c.sales_text}`}
              {c.rating_text && ` · 평점 ${c.rating_text}`}
            </span>
            {c.shop_text && <span className="card-sub">판매점: {c.shop_text}</span>}
            {c.price_note && <span className="card-sub">가격: {c.price_note}</span>}
            {c.reason && <span className="card-sub">{c.reason}</span>}
          </span>
        </span>
      </label>
      <div className="grid-2">
        <div className={`field${c.options.length ? " required" : ""}${checked && needOption ? " invalid" : ""}`}>
          <label htmlFor={`opt-${c.id}`}>옵션</label>
          {c.options.length > 0 ? (
            <select id={`opt-${c.id}`} value={choice.option} onChange={(e) => onChoice({ ...choice, option: e.target.value })}>
              <option value="">고르기</option>
              {c.options.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
          ) : (
            <input id={`opt-${c.id}`} value="옵션 없음" disabled />
          )}
        </div>
        <div className="field required">
          <label htmlFor={`qty-${c.id}`}>수량</label>
          <input
            id={`qty-${c.id}`}
            type="number"
            inputMode="numeric"
            min={1}
            max={99}
            value={choice.qty}
            onChange={(e) => onChoice({ ...choice, qty: e.target.value })}
          />
        </div>
      </div>
      <div className="actions">
        <a className="btn small ghost" href={c.url} target="_blank" rel="noopener noreferrer">
          핀둬둬에서 보기
        </a>
        <button type="button" className="btn small danger" onClick={onRemove}>
          빼기
        </button>
      </div>
    </div>
  );
}
