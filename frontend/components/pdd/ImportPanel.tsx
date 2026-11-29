"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { pddApi, type ImportState } from "../../lib/api";
import { AgentStatus, JobStopped, WAIT_HINT } from "./AgentNotice";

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
  if (job.status === "queued") return { cls: "", text: `자동 도우미 차례를 기다려요. ${WAIT_HINT}` };
  if (job.status === "running") {
    const part = state.page > 1 ? ` (${state.page}번째 묶음)` : "";
    return { cls: "", text: `자동 도우미가 핀둬둬 주문을 읽는 중이에요${part}. 몇 분 걸려요. ${WAIT_HINT}` };
  }
  if (job.status === "done") {
    const r = job.result ?? {};
    const t = r.totals ?? r; // 여러 묶음에 나눠 읽었으면 합친 수
    const parts = [`새로 ${t.created ?? 0}건`, `채움 ${t.filled ?? 0}건`, `운송장 번호 ${t.tracking_new ?? 0}건`];
    const diff = r.tracking_diff?.length ?? 0;
    return {
      cls: diff ? "warn" : "",
      text: `다 읽었어요: ${parts.join(", ")}.` + (diff ? ` 운송장 번호가 다른 주문 ${diff}건이 있어요(메모 확인).` : ""),
    };
  }
  return null; // 멈춤은 JobStopped가 보인다
}

export default function ImportPanel({ onFinished }: { onFinished: () => void }) {
  const [state, setState] = useState<ImportState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lastStatus = useRef<string | null>(null);

  const load = useCallback(async () => {
    try {
      const s = await pddApi.importState();
      setState(s);
      const status = s.job?.status ?? null;
      // 진행 중이던 작업이 끝나면 목록을 새로 읽는다
      if (lastStatus.current && ["queued", "running"].includes(lastStatus.current) && status === "done") onFinished();
      lastStatus.current = status;
    } catch (e) {
      setError(e instanceof Error ? e.message : "가져오기 상태를 읽지 못했어요.");
    }
  }, [onFinished]);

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

  const block = state && !active ? state.block : "";
  const summary = state ? summaryText(state) : null;

  return (
    <div className="section-card">
      <div className="actions">
        <button
          type="button"
          className="btn primary grow"
          disabled={busy || active || !state || Boolean(block)}
          onClick={() => void start()}
        >
          {active ? "가져오는 중…" : busy ? "보내는 중…" : "핀둬둬에서 가져오기"}
        </button>
      </div>
      <p className="muted">핀둬둬 내 주문과 운송장 번호를 읽기만 해서 목록을 채워요. 누르거나 바꾸지 않아요.</p>
      {state && !state.full_done && (
        <p className="muted">
          처음 한 번은 핀둬둬 주문 전체를 읽어요. 주문이 많으면 여러 번에 나눠 이어 읽어서 오래 걸려요. 그 뒤에는 새 주문과
          배송 중인 주문만 읽어요.
        </p>
      )}
      {state && (
        <p className="muted">
          {state.last_synced_at ? `마지막으로 가져온 시각: ${when(state.last_synced_at)}` : "아직 가져온 적이 없어요"}
          {" · "}다음 자동 가져오기: {when(state.next_auto_at)}
          <span className="card-sub">운송장 번호는 하루 3번({state.auto_times.join(", ")}) 저절로 채워요.</span>
        </p>
      )}
      {state && <AgentStatus state={state} />}
      {state && <JobStopped job={state.job} what="가져오기" isAdmin={state.is_admin} />}
      {block && (
        <div className="notice warn" role="note">
          <p>{block}</p>
        </div>
      )}
      {summary && (
        <div className={`notice ${summary.cls}`} role="status">
          <p>{summary.text}</p>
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
