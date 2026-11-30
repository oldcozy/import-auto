"use client";

import ImageViewer from "../ImageViewer";
import type { Candidate } from "../../lib/api";
import type { Choice } from "./checkout";
import { displayName } from "./names";

// 고른 물건 한 줄: 체크(선택) + 사진·제목·가격·판매량·고른 이유 + 색상·사이즈·수량 + [삭제].
// 상품 글은 자료일 뿐이라 글자로만 보인다.

type Props = {
  candidate: Candidate;
  checked: boolean;
  choice: Choice;
  onCheck: (on: boolean) => void;
  onChoice: (choice: Choice) => void;
  /** [삭제]: 목록에서 완전히 지운다(다시 고르기에서도 빠짐) */
  onDelete: () => void;
  /** 상품 페이지에서 사진을 더 가져오는 중 */
  loadingImages?: boolean;
};

export default function CandidateRow({ candidate: c, checked, choice, onCheck, onChoice, onDelete, loadingImages }: Props) {
  const needOption = c.options.length > 0 && !choice.option;
  return (
    <div className="card">
      <label className="check-row">
        <input type="checkbox" checked={checked} onChange={(e) => onCheck(e.target.checked)} />
        <span className="body">
          {/* 이름은 짧은 한국어 이름 먼저(원문 제목은 [핀둬둬에서 보기]에서 본다) */}
          <span className="title-wrap">{displayName(c, `상품 ${c.goods_id}`)}</span>
          {c.wish_status === "wished" && <span className="badge ok">찜됨</span>}
          {c.wish_status === "missing" && <span className="badge warn">찜 안 됨</span>}
          {c.wish_status === "opened" && <span className="badge">앱에서 열어 봄</span>}
          {/* 사진을 눌러도 체크가 바뀌지 않는다(ImageViewer가 preventDefault·stopPropagation) */}
          <ImageViewer images={c.images.length ? c.images : c.image_url ? [c.image_url] : []} alt={displayName(c, "상품 사진")} />
          {loadingImages && <span className="card-sub">사진 가져오는 중…</span>}
          <span className="body">
            <span className="card-sub">
              {c.price_cny ? `¥${c.price_cny}` : "가격 모름"}
              {c.sales_text && ` · ${c.sales_text}`}
              {c.rating_text && ` · 평점 ${c.rating_text}`}
            </span>
            {c.source_text && <span className="card-sub">{c.source_text}</span>}
            {c.shop_text && <span className="card-sub">판매점: {c.shop_text}</span>}
            {c.price_note && <span className="card-sub">가격: {c.price_note}</span>}
            {c.reason && <span className="card-sub">{c.reason}</span>}
          </span>
        </span>
      </label>
      <div className="grid-2">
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
        <button type="button" className="btn small danger" onClick={onDelete}>
          삭제
        </button>
      </div>
    </div>
  );
}
