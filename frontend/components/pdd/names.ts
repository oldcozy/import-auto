// 어머니 화면에 보일 물건 이름과 돈(2026-11-29 사용자): 이름은 짧은 한국어 이름(name_ko)을 먼저,
// 비면 영문 이름(name_en), 그다음 핀둬둬 원문(title). 원문은 주문 화면 '더 보기'에 남긴다.

type Named = { name_ko?: string | null; name_en?: string | null; title?: string | null };

export function displayName(item: Named | null | undefined, fallback = "이름 없는 물건"): string {
  if (!item) return fallback;
  return item.name_ko?.trim() || item.name_en?.trim() || item.title?.trim() || fallback;
}

/** '약 2,500원'. 값이 없으면 빈 글자(보이지 않음). */
export function wonText(krw: number | null | undefined): string {
  return krw && krw > 0 ? `약 ${krw.toLocaleString("ko-KR")}원` : "";
}
