"use client";

import Link from "next/link";
import type { AgentJob, AgentNotice as Notice, LoginWait } from "../../lib/api";

// PC·자동 도우미 상태와 멈춘 이유를 어머니 말로 보인다. 기술 설명은 관리자(is_admin)에게만.

export const WAIT_HINT = "화면을 닫아도 돼요. 끝나면 알림이 와요.";

type MaybeJob = AgentJob | null | undefined;

/** 로그인을 기다리느라 아직 시작하지 않은 작업이면 그 사이트, 아니면 null */
function loginWait(job: MaybeJob): LoginWait["service"] | null {
  if (job?.status !== "queued" || job.result?.stage !== "login_wait") return null;
  return (job.result as LoginWait).service;
}

/** 로그인 기다림 안내. 같은 사이트를 기다리는 작업이 여럿이어도 한 번만 보인다 */
export function LoginWaiting({ jobs, isAdmin }: { jobs: MaybeJob[]; isAdmin: boolean }) {
  const services = [...new Set(jobs.map(loginWait).filter((s) => s !== null))];
  return services.map((service) => (
    <div key={service} className="notice warn" role="status">
      <p>{service === "pdd" ? "핀둬둬" : "에이셉"} 로그인을 기다려요. 로그인되면 저절로 시작해요.</p>
      {isAdmin && service === "pdd" && <QrLink />}
    </div>
  ));
}

function QrLink() {
  return (
    <p>
      <Link href="/pdd-login">핀둬둬 로그인 QR 보기</Link>
    </p>
  );
}

/** 이 화면의 작업(가져오기 상태의 job, 고르기 상태의 pick.job·wish_job)이 로그인을 기다리면 그것도 알린다 */
type Status = Notice & { job?: MaybeJob; pick?: { job: MaybeJob } | null; wish_job?: MaybeJob };

export function AgentStatus({ state }: { state: Status }) {
  return (
    <>
      {state.agent_notice && (
        <div className="notice warn" role="note">
          <p>{state.agent_notice}</p>
          {state.is_admin && state.admin_detail && <p className="muted">관리자용: {state.admin_detail}</p>}
        </div>
      )}
      <LoginWaiting jobs={[state.job, state.pick?.job, state.wish_job]} isAdmin={state.is_admin} />
    </>
  );
}

/** 어머니에게 보이는 멈춤 말. 작업 원문(예: '연결기를 다시 켜는 사이에 끊김')은 관리자에게만 보인다. */
export const STOPPED_TEXT = "잠시 멈췄어요.";

export function JobStopped({ job, what, isAdmin }: { job: AgentJob | null | undefined; what: string; isAdmin: boolean }) {
  if (!job || !["failed", "needs_check"].includes(job.status)) return null;
  if (job.result?.stage === "login_wait_expired") {
    return (
      <div className="notice warn" role="status">
        <p>{what}: 오래 기다려서 시작하지 않았어요. 필요하면 다시 눌러 주세요.</p>
      </div>
    );
  }
  // 고르기가 보안 확인 등으로 멈췄어도 그 전에 고른 물건은 목록에 남는다(서버가 result.kept에 수를 적음)
  const kept = typeof job.result?.kept === "number" && job.result.kept > 0 ? job.result.kept : 0;
  return (
    <div className="notice error" role="alert">
      <p>
        {what}가 {STOPPED_TEXT}
        {kept > 0 && ` 그 전에 고른 ${kept}개는 아래에 있어요.`}
      </p>
      {isAdmin && <p className="muted">관리자용: {job.admin_detail || job.message}</p>}
      {isAdmin && job.result?.need_admin === true && <QrLink />}
    </div>
  );
}
