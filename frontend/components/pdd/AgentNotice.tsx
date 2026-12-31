"use client";

import Link from "next/link";
import type { AgentJob, AgentNotice as Notice } from "../../lib/api";

// PC·자동 도우미 상태와 멈춘 이유를 어머니 말로 보인다. 기술 설명은 관리자(is_admin)에게만.

export const WAIT_HINT = "화면을 닫아도 돼요. 끝나면 알림이 와요.";

export function AgentStatus({ state }: { state: Notice }) {
  if (!state.agent_notice) return null;
  return (
    <div className="notice warn" role="note">
      <p>{state.agent_notice}</p>
      {state.is_admin && state.admin_detail && <p className="muted">관리자용: {state.admin_detail}</p>}
    </div>
  );
}

/** 어머니에게 보이는 멈춤 말. 작업 원문(예: '연결기를 다시 켜는 사이에 끊김')은 관리자에게만 보인다. */
export const STOPPED_TEXT = "잠시 멈췄어요.";

export function JobStopped({ job, what, isAdmin }: { job: AgentJob | null | undefined; what: string; isAdmin: boolean }) {
  if (!job || !["failed", "needs_check"].includes(job.status)) return null;
  // 고르기가 보안 확인 등으로 멈췄어도 그 전에 고른 물건은 목록에 남는다(서버가 result.kept에 수를 적음)
  const kept = typeof job.result?.kept === "number" && job.result.kept > 0 ? job.result.kept : 0;
  return (
    <div className="notice error" role="alert">
      <p>
        {what}가 {STOPPED_TEXT}
        {kept > 0 && ` 그 전에 고른 ${kept}개는 아래에 있어요.`}
      </p>
      {isAdmin && <p className="muted">관리자용: {job.admin_detail || job.message}</p>}
      {isAdmin && job.result?.need_admin === true && (
        <p>
          <Link href="/pdd-login">핀둬둬 로그인 QR 보기</Link>
        </p>
      )}
    </div>
  );
}
