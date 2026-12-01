"use client";

import ImageViewer from "../ImageViewer";
import type { Candidate } from "../../lib/api";
import type { Choice } from "./checkout";
import { displayName } from "./names";

// 고른 물건 카드(휴대폰 장바구니 모양, 2026-12-01 사용자):
//   [체크] 이름(두 줄까지)                      [✕]
//          가격 · 판매량 · 평점
//          사진 줄(옆으로 넘겨 보기, 누르면 크게)
//          색상·사이즈 [고르기]   수량 [−] 1 [+]
//          고른 이유 · 판매점 · 핀둬둬에서 보기 ›
// 이름·가격 줄을 눌러도 체크가 바뀐다. ✕는 이 물건 하나만 지운다(되살릴 수 없음).
// 상품 글은 자료일 뿐이라 글자로만 보인다.

type Props = {
  candidate: Candidate;
  checked: boolean;
  choice: Choice;
  onCheck: (on: boolean) => void;
  onChoice: (choice: Choice) => void;
  /** ✕: 목록에서 지운다(다시 고르기에서도 빠짐) */
  onDelete: () => void;
  /** 상품 페이지에서 사진을 더 가져오는 중 */
  loadingImages?: boolean;
};

const MAX_QTY = 99;

export default function CandidateRow({ candidate: c, checked, choice, onCheck, onChoice, onDelete, loadingImages }: Props) {
  const needOption = c.options.length > 0 && !choice.option;
  const qty = Math.min(MAX_QTY, Math.max(1, Number(choice.qty) || 1));
  const name = displayName(c, `상품 ${c.goods_id}`);
  const images = c.images.length ? c.images : c.image_url ? [c.image_url] : [];
  const setQty = (n: number) => onChoice({ ...choice, qty: String(Math.min(MAX_QTY, Math.max(1, n))) });

  return (
    <div className={`card cand${checked ? " checked" : ""}`}>
      <div className="cand-head">
        <label className="cand-check">
          <input type="checkbox" checked={checked} onChange={(e) => onCheck(e.target.checked)} aria-label={`${name} 고르기`} />
          <span className="cand-title">
            <span className="cand-name">{name}</span>
            <span className="cand-price">
              <strong>{c.price_cny ? `¥${c.price_cny}` : "가격 모름"}</strong>
              {c.sales_text && <span className="muted"> · {c.sales_text}</span>}
              {c.rating_text && <span className="muted"> · 평점 {c.rating_text}</span>}
            </span>
            {(c.wish_status === "wished" || c.wish_status === "missing" || c.wish_status === "opened") && (
              <span className="row">
                {c.wish_status === "wished" && <span className="badge ok">찜됨</span>}
                {c.wish_status === "missing" && <span className="badge warn">찜 안 됨</span>}
                {c.wish_status === "opened" && <span className="badge">앱에서 열어 봄</span>}
              </span>
            )}
          </span>
        </label>
        <button type="button" className="cand-remove" onClick={onDelete} aria-label={`${name} 지우기`}>
          ✕
        </button>
      </div>

      {/* 사진을 눌러도 체크가 바뀌지 않는다(ImageViewer가 preventDefault·stopPropagation) */}
      <div className="cand-photos">
        <ImageViewer images={images} alt={name} />
        {loadingImages && <span className="card-sub">사진 가져오는 중…</span>}
      </div>

      <div className="cand-choice">
        <div className={`field${c.options.length ? " required" : ""}${checked && needOption ? " invalid" : ""}`}>
          <label htmlFor={`opt-${c.id}`}>색상·사이즈</label>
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
            <input id={`opt-${c.id}`} value="고를 것 없음" disabled />
          )}
        </div>
        <div className="field">
          <span className="field-label" id={`qty-${c.id}`}>
            수량
          </span>
          <div className="stepper" role="group" aria-labelledby={`qty-${c.id}`}>
            <button type="button" onClick={() => setQty(qty - 1)} disabled={qty <= 1} aria-label="하나 빼기">
              −
            </button>
            <output aria-live="polite">{qty}</output>
            <button type="button" onClick={() => setQty(qty + 1)} disabled={qty >= MAX_QTY} aria-label="하나 더하기">
              +
            </button>
          </div>
        </div>
      </div>

      <div className="cand-foot">
        {c.reason && <span className="card-sub">{c.reason}</span>}
        {c.source_text && <span className="card-sub">{c.source_text}</span>}
        {c.shop_text && <span className="card-sub">판매점: {c.shop_text}</span>}
        {c.price_note && <span className="card-sub">가격: {c.price_note}</span>}
        <a className="cand-link" href={c.url} target="_blank" rel="noopener noreferrer">
          핀둬둬에서 보기 ›
        </a>
      </div>
    </div>
  );
}
