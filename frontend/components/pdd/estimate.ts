// 고르기 화면에서 체크한 물건의 합계와 150달러 알림. 알리기만 하고 막지 않는다(결제는 사람이 핀둬둬 앱에서 한다).

import type { Candidate, PickState } from "../../lib/api";

export type Choice = { option: string; qty: string };

export type Estimate = {
  cny: number;
  usd: number;
  usdPerCny: number;
  dutyFreeUsd: number;
  unsentUsd: number;
};

const DEFAULT_DUTY_FREE_USD = 150;

/** 위안 → '약 2,500원'(10원 단위). 환율 설정이 없으면 빈 글자(보이지 않음). */
export function krwText(cny: number, state: PickState): string {
  const rate = Number(state.spend?.krw_per_cny ?? 0);
  if (!(rate > 0) || !(cny > 0)) return "";
  const won = Math.round((cny * rate) / 10) * 10;
  return `약 ${won.toLocaleString("ko-KR")}원`;
}

function lineTotal(c: Candidate, choice: Choice | undefined): number {
  const qty = Number(choice?.qty ?? 1);
  const price = Number(c.price_cny ?? 0);
  return Number.isFinite(price) && Number.isInteger(qty) && qty > 0 ? price * qty : 0;
}

export function estimate(chosen: Candidate[], choices: Record<number, Choice>, state: PickState): Estimate {
  const cny = chosen.reduce((sum, c) => sum + lineTotal(c, choices[c.id]), 0);
  const usdPerCny = Number(state.spend?.usd_per_cny ?? 0);
  const dutyFreeUsd = Number(state.spend?.duty_free_usd ?? DEFAULT_DUTY_FREE_USD);
  return {
    cny,
    usd: cny * usdPerCny,
    usdPerCny,
    dutyFreeUsd,
    unsentUsd: Number(state.spend?.unsent_personal_cny ?? 0) * usdPerCny,
  };
}

/** 알리기만 하는 것: 아직 안 보낸 개인용과 합친 금액이 150달러 이상일 때. 고르기는 항상 개인용이다(2026-11-27 사용자). */
export function spendNotices(est: Estimate): string[] {
  if (est.usdPerCny <= 0 || est.unsentUsd <= 0) return [];
  const total = est.usd + est.unsentUsd;
  if (total < est.dutyFreeUsd) return [];
  return [
    `아직 안 보낸 개인용과 합치면 약 $${total.toFixed(2)}예요. 한 상자에 같이 보내면 ${est.dutyFreeUsd}달러가 넘어 세금이 붙어요.`,
  ];
}
