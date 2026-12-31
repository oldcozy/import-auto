"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { pddApi, type ImportState } from "../../lib/api";
import { AgentStatus, JobStopped, LoginWaiting, loginWait, WAIT_HINT } from "./AgentNotice";
import Spinner, { Working } from "../Spinner";

// [핀둬둬에서 가져오기]: Aside가 내 주문·Track order를 읽기만 해서 구매 목록을 만들거나 채운다.

const POLL_MS = 5000;

/** "11월 28일 12:30" 또는 오늘이면 "오늘 12:30" */
function when(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const now = new Date();
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  if (d.toDateString() === now.toDateString()) return `오늘 ${hm}`;
  if (d.toDateString() === tomorrow.toDateString()) return `내일 ${hm}`;
  return `${d.getMonth() + 1}월 ${d.getDate()}일 ${hm}`;
}

function summaryText(state: ImportState): { cls: string; text: string } | null {
  const job = state.job;
  if (!job) return null;
  if (job.status === "queued") return { cls: "", text: `도우미 차례를 기다려요. ${WAIT_HINT}` };
  if (job.status === "running") {
    const part = state.page > 1 ? ` (${state.page}번째)` : "";
    return { cls: "", text: `핀둬둬에서 산 물건을 확인하는 중이에요${part}. ${WAIT_HINT}` };
  }
  if (job.status === "done") {
    const r = job.result ?? {};
    const t = r.totals ?? r; // 여러 번에 나눠 읽었으면 합친 수
    return { cls: "", text: `새 주문 ${t.created ?? 0}건을 가져왔어요.` };
  }
  return null; // 멈춤은 JobStopped가 보인다
}

/** 자세한 건수(관리자에게만): 새로·채움·트래킹 넘버·다른 트래킹 넘버·묶음 수 */
function adminDetail(state: ImportState): string {
  const job = state.job;
  if (!job || job.status !== "done") return "";
  const r = job.result ?? {};
  const t = r.totals ?? r;
  const diff = r.tracking_diff?.length ?? 0;
  return (
    `관리자용: 새로 ${t.created ?? 0}건, 채움 ${t.filled ?? 0}건, 트래킹 넘버 ${t.tracking_new ?? 0}건` +
    (diff ? `, 트래킹 넘버가 다른 주문 ${diff}건(메모 확인)` : "") +
    (r.pages ? `, ${r.pages}번에 나눠 읽음` : "") +
    (r.host || r.pdd_home ? `, 주소 ${r.host || "모름"}(설정 ${r.pdd_home ?? "?"})` : "") +
    ` · 다음 자동 확인 ${when(state.next_auto_at)}(하루 ${state.auto_times.join(", ")})`
  );
}

type Props = {
  onFinished: () => void;
  /** 상태를 읽을 때마다 알려 준다(목록 화면이 관리자 여부를 쓴다) */
  onState?: (state: ImportState) => void;
};

export default function ImportPanel({ onFinished, onState }: Props) {
  const [state, setState] = useState<ImportState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lastStatus = useRef<string | null>(null);

  const load = useCallback(async () => {
    try {
      const s = await pddApi.importState();
      setState(s);
      onState?.(s);
      const status = s.job?.status ?? null;
      // 진행 중이던 작업이 끝나면 목록을 새로 읽는다
      if (lastStatus.current && ["queued", "running"].includes(lastStatus.current) && status === "done") onFinished();
      lastStatus.current = status;
    } catch (e) {
      setError(e instanceof Error ? e.message : "가져오기 상태를 읽지 못했어요.");
    }
  }, [onFinished, onState]);

  useEffect(() => {
    void load();
  }, [load]);

  const active = state?.job?.status === "queued" || state?.job?.status === "running";
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [active, load]);

  async function start() {
    setBusy(true);
    setError("");
    try {
      const s = await pddApi.startImport();
      setState(s);
      lastStatus.current = s.job?.status ?? null;
    } catch (e) {
      setError(e instanceof Error ? e.message : "시작하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }

  const wait = loginWait(state?.job);
  const waiting = wait && (
    <div className="notice warn" role="status">
      <LoginWaiting service={wait} isAdmin={state?.is_admin ?? false} />
      <p>{WAIT_HINT}</p>
    </div>
  );
  const block = state && !active ? state.block : "";
  const summary = state ? summaryText(state) : null;
  const detail = state?.is_admin ? adminDetail(state) : "";
  // 값이 이상해 빠진 주문(서버가 관리자에게만 준다)
  const dropped = (state as (ImportState & { dropped?: string[] }) | null)?.dropped ?? [];

  const lastLine = state
    ? state.last_synced_at
      ? `마지막 확인 ${when(state.last_synced_at)}`
      : active && !wait
        ? "핀둬둬에서 산 물건을 확인하는 중이에요"
        : "아직 확인한 적이 없어요"
    : "";

  // 어머니에게는 '마지막 확인 오늘 12:30' 한 줄만(가져오기는 하루 3번 저절로 돈다). 단추·안내·결과는 관리자에게만.
  // 다만 처음 한 번(전체 가져오기가 안 끝났을 때)은 어머니 계정에도 단추를 보인다. 하루 3번 자동은 배송이 안 끝난
  // 주문이 있는 계정만 돌아서, 처음은 누가 눌러야 시작된다(2026-11-30 서버 첫 가져오기).
  if (!state?.is_admin && (!state || state.full_done)) {
    if (waiting) return waiting;
    if (active) return <Working>핀둬둬에서 산 물건을 확인하는 중이에요. 화면을 닫아도 돼요.</Working>;
    return lastLine ? <p className="muted">{lastLine}</p> : null;
  }
  if (!state) return null;

  return (
    <div className="section-card">
      <p className="muted">
        {lastLine}
        {!state.full_done && " · 처음 한 번은 주문 전체를 읽어서 오래 걸려요"}
      </p>
      <div className="actions">
        <button
          type="button"
          className="btn grow"
          disabled={busy || active || !state || Boolean(block)}
          onClick={() => void start()}
        >
          {active || busy ? (
            <>
              <Spinner />
              {active ? "확인하는 중…" : "보내는 중…"}
            </>
          ) : (
            "핀둬둬에서 지금 가져오기"
          )}
        </button>
      </div>
      {state && <AgentStatus state={state} />}
      {state && <JobStopped job={state.job} what="가져오기" isAdmin={state.is_admin} />}
      {block && block !== state.agent_notice && (
        <div className="notice warn" role="note">
          <p>{block}</p>
        </div>
      )}
      {waiting}
      {summary && !waiting && (
        <div className={`notice ${summary.cls}`} role="status">
          {active ? <Working className="">{summary.text}</Working> : <p>{summary.text}</p>}
          {detail && <p className="muted">{detail}</p>}
        </div>
      )}
      {dropped.length > 0 && (
        <div className="notice warn" role="note">
          {dropped.map((line) => (
            <p key={line} style={{ overflowWrap: "anywhere" }}>
              관리자용: 가져오기에서 빠진 주문, {line}
            </p>
          ))}
        </div>
      )}
      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}
    </div>
  );
}
