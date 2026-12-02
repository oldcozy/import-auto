"use client";

// 상자 진행 단계(상자 화면·배송내역 같은 기준). 끝난 단계는 칠하고, 지금 기다리는 단계는 테두리 + '기다리는 중'.
// 신청 전(모으는 중·신청 준비 끝)에는 기다리는 단계 표시가 없다(사람이 할 차례라서).

import type { BundleStatus } from "../../lib/api";
import styles from "./asap.module.css";

// 칩이 좁아 짧게 쓰고, 두 낱말은 줄바꿈 안 되는 빈칸( )으로 잇는다
const STEPS = ["신청함", "창고 도착", "배송비", "출발", "받음"];

/** 끝난 단계 수. payment_wait는 창고 도착까지 끝나고 배송비를 기다린다. */
const DONE: Record<BundleStatus, number> = {
  draft: 0,
  excel_made: 0,
  applied: 1,
  arrived: 2,
  payment_wait: 2,
  shipping_paid: 3,
  shipped: 4,
  received: 5,
};

/** waitingText: 기다리는 단계 아래 글을 바꿀 때(예: 무게 재는 중) */
export default function Steps({ status, waitingText }: { status: BundleStatus; waitingText?: string }) {
  const done = DONE[status] ?? 0;
  const waiting = done > 0 && done < STEPS.length ? done : -1;
  return (
    <ol className={`steps ${styles.steps}`} aria-label="진행 단계">
      {STEPS.map((label, i) => (
        <li
          key={label}
          className={i < done ? styles.done : i === waiting ? styles.waiting : undefined}
          aria-current={i === waiting ? "step" : undefined}
        >
          {label}
          {i === waiting && <span className={styles.sub}>{waitingText ?? "기다리는 중"}</span>}
        </li>
      ))}
    </ol>
  );
}

export { styles as asapStyles };
