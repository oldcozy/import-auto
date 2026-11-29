// [결제하기] 전에 화면에서 미리 보는 계산. 최종 판단은 서버(checkout)가 한다.

import type { Candidate, PickState, Purpose } from "../../lib/api";
import { displayName } from "./names";

export type Choice = { option: string; qty: string };

export type Estimate = {
  cny: number;
  usd: number;
  usdPerCny: number;
  dutyFreeUsd: number;
  unsentUsd: number;
};

const DEFAULT_DUTY_FREE_USD = 150;

/** 위안 → '약 2,500원'(10원 단위). 환율 설정이 없으면 빈 글자(보이지 않음). 막는 데는 쓰지 않는다. */
export function krwText(cny: number, state: PickState): string {
  const rate = Number(state.spend?.krw_per_cny ?? 0);
  if (!(rate > 0) || !(cny > 0)) return "";
  const won = Math.round((cny * rate) / 10) * 10;
  return `약 ${won.toLocaleString("ko-KR")}원`;
}

export function lineTotal(c: Candidate, choice: Choice | undefined): number {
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

function names(list: Candidate[]): string {
  const shown = list.slice(0, 3).map((c) => displayName(c, c.goods_id));
  return list.length > 3 ? `${shown.join(", ")} 외 ${list.length - 3}개` : shown.join(", ");
}

/** [결제하기]를 막는 이유들. 비었으면 결제할 수 있다. */
export function checkoutBlocks(
  chosen: Candidate[],
  choices: Record<number, Choice>,
  state: PickState,
  purpose: Purpose,
): string[] {
  const out: string[] = [];
  const noOption = chosen.filter((c) => c.options.length > 0 && !choices[c.id]?.option);
  if (noOption.length) out.push(`색상·사이즈를 골라 주세요: ${names(noOption)}`);
  const badQty = chosen.filter((c) => {
    const q = Number(choices[c.id]?.qty ?? 1);
    return !Number.isInteger(q) || q < 1 || q > 99;
  });
  if (badQty.length) out.push(`수량을 1~99로 적어 주세요: ${names(badQty)}`);
  const noPrice = chosen.filter((c) => !c.price_cny || Number(c.price_cny) <= 0);
  if (noPrice.length) out.push(`가격을 모르는 물건은 결제할 수 없어요: ${names(noPrice)}`);

  // 결제 금액 한도(한 건·하루·한 달)는 없다(2026-11-27 사용자). 개인용 한 번 결제 150달러 미만만 본다.
  const est = estimate(chosen, choices, state);
  if (purpose === "personal" && est.usdPerCny <= 0) {
    out.push("환율 설정이 없어 150달러 한도를 확인할 수 없어요. 관리자에게 알려 주세요.");
  }
  if (purpose === "personal" && est.usdPerCny > 0 && est.usd >= est.dutyFreeUsd) {
    const by = est.usd - est.dutyFreeUsd;
    out.push(
      `개인용은 한 번 결제가 ${est.dutyFreeUsd}달러 미만이어야 해요. 이번 결제는 약 $${est.usd.toFixed(2)}` +
        (by >= 0.005 ? `로 약 $${by.toFixed(2)} 넘어요.` : `예요.`),
    );
  }
  return out;
}

/** 막지는 않고 알리기만 하는 것(아직 안 보낸 개인용과 합친 금액). */
export function checkoutNotices(est: Estimate, state: PickState, purpose: Purpose): string[] {
  if (purpose !== "personal" || est.usdPerCny <= 0 || est.unsentUsd <= 0) return [];
  const total = est.usd + est.unsentUsd;
  if (total < est.dutyFreeUsd) return [];
  return [
    `아직 안 보낸 개인용과 합치면 약 $${total.toFixed(2)}예요. 한 상자에 같이 보내면 ${est.dutyFreeUsd}달러가 넘어 세금이 붙어요.`,
  ];
}
