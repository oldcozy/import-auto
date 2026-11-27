// [결제하기] 전에 화면에서 미리 보는 계산. 최종 판단은 서버(checkout)가 한다.

import type { Candidate, PickState, Purpose } from "../../lib/api";

export type Choice = { option: string; qty: string };

export type Estimate = {
  cny: number;
  usd: number;
  usdPerCny: number;
  dutyFreeUsd: number;
  unsentUsd: number;
};

const DEFAULT_DUTY_FREE_USD = 150;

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
  const shown = list.slice(0, 3).map((c) => c.title || c.goods_id);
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
  if (noOption.length) out.push(`옵션을 골라 주세요: ${names(noOption)}`);
  const badQty = chosen.filter((c) => {
    const q = Number(choices[c.id]?.qty ?? 1);
    return !Number.isInteger(q) || q < 1 || q > 99;
  });
  if (badQty.length) out.push(`수량을 1~99로 적어 주세요: ${names(badQty)}`);
  const noPrice = chosen.filter((c) => !c.price_cny || Number(c.price_cny) <= 0);
  if (noPrice.length) out.push(`가격을 모르는 물건은 결제할 수 없어요: ${names(noPrice)}`);

  const s = state.settings;
  const perOrder = Number(s.limit_per_order_cny);
  const over = chosen.filter((c) => lineTotal(c, choices[c.id]) > perOrder);
  if (over.length) out.push(`한 건 한도(¥${s.limit_per_order_cny})를 넘어요: ${names(over)}`);
  const est = estimate(chosen, choices, state);
  if (state.spend) {
    const today = Number(state.spend.spent_today_cny);
    const month = Number(state.spend.spent_month_cny);
    if (today + est.cny > Number(s.limit_per_day_cny) + 1e-9) {
      out.push(`하루 한도(¥${s.limit_per_day_cny})를 넘어요. 오늘 이미 ¥${today.toFixed(2)}를 승인했어요.`);
    }
    if (month + est.cny > Number(s.limit_per_month_cny) + 1e-9) {
      out.push(`한 달 한도(¥${s.limit_per_month_cny})를 넘어요. 이번 달 이미 ¥${month.toFixed(2)}를 승인했어요.`);
    }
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
    `아직 안 보낸 개인용과 합치면 약 $${total.toFixed(2)}예요. 한 묶음에 같이 보내면 ${est.dutyFreeUsd}달러가 넘어 세금이 붙어요.`,
  ];
}
