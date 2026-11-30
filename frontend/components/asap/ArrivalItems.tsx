"use client";

// [물건 보기]: 배송내역 카드와 상자 보기(신청한 뒤)가 같이 쓴다. 처음부터 펼쳐 둔다.
// 물건마다 사진·한국어 이름·옵션·'11월 30일 도착'(초록)/'아직'(회색), 도착한 물건은 그 칸 안에 중국 창고 사진 줄(누르면 크게).
// 어느 물건에도 안 붙은 창고 사진이 있을 때만 아래에 따로 보인다. 할 일: docs/tasks/asap-arrival.md

import ImageViewer from "../ImageViewer";
import type { Arrival } from "../../lib/api";

/** 카드 요약: '9개 중 2개 창고 도착'. 아직 하나도 없으면 빈 글자 */
export function arrivalSummary(a: Pick<Arrival, "order_count" | "arrived_count">): string {
  if (!a.arrived_count) return "";
  return `${Math.max(a.order_count, a.arrived_count)}개 중 ${a.arrived_count}개 창고 도착`;
}

/** '11월 30일 도착'(물건별 창고 도착 날) */
function arrivedText(iso: string | null): string {
  if (!iso) return "도착";
  const d = new Date(iso);
  return `${d.getMonth() + 1}월 ${d.getDate()}일 도착`;
}

export default function ArrivalItems({ arrival, showPending = true }: { arrival: Arrival; showPending?: boolean }) {
  const { items, photos } = arrival;
  if (items.length === 0 && photos.length === 0) return null;
  return (
    <>
      {items.length > 0 && (
        <details className="more" open>
          <summary>물건 보기({items.length}개)</summary>
          <div className="stack">
            {items.map((item, i) => (
              <div key={i} className="media">
                {item.image_url && <ImageViewer images={[item.image_url]} alt={item.name || "물건 사진"} max={1} />}
                <div className="body">
                  <span className="row">
                    <span className="title-wrap">{item.name || "이름 없음"}</span>
                    {item.arrived ? (
                      <span className="badge ok">{arrivedText(item.arrived_at)}</span>
                    ) : (
                      showPending && <span className="badge">아직</span>
                    )}
                  </span>
                  {item.option && <span className="muted">{item.option}</span>}
                  {item.arrived && item.photos.length > 0 && (
                    <>
                      <span className="card-sub">창고에서 찍은 사진(눌러서 크게 보기)</span>
                      <ImageViewer images={item.photos} alt={`${item.name || "물건"} 창고 사진`} max={20} />
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        </details>
      )}
      {photos.length > 0 && (
        <>
          <span className="card-sub">중국 창고에서 찍은 다른 사진(눌러서 크게 보기)</span>
          <ImageViewer images={photos} alt="중국 창고 사진" max={30} />
        </>
      )}
    </>
  );
}
