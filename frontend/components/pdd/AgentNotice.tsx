"use client";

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

export function JobStopped({ job, what, isAdmin }: { job: AgentJob | null | undefined; what: string; isAdmin: boolean }) {
  if (!job || !["failed", "needs_check"].includes(job.status)) return null;
  return (
    <div className="notice error" role="alert">
      <p>
        {what}가 멈췄어요. {job.message}
      </p>
      {isAdmin && job.admin_detail && <p className="muted">관리자용: {job.admin_detail}</p>}
    </div>
  );
}
