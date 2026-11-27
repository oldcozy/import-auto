"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { pddApi, type ImportState } from "../../lib/api";
import { AgentStatus, JobStopped, WAIT_HINT } from "./AgentNotice";

// [핀둬둬에서 가져오기]: Aside가 내 주문·Track order를 읽기만 해서 구매 목록을 만들거나 채운다.

const POLL_MS = 5000;

function summaryText(state: ImportState): { cls: string; text: string } | null {
  const job = state.job;
  if (!job) return null;
  if (job.status === "queued") return { cls: "", text: `자동 도우미 차례를 기다려요. ${WAIT_HINT}` };
  if (job.status === "running") return { cls: "", text: `자동 도우미가 핀둬둬 주문을 읽는 중이에요. 몇 분 걸려요. ${WAIT_HINT}` };
  if (job.status === "done") {
    const r = job.result ?? {};
    const parts = [`새로 ${r.created ?? 0}건`, `채움 ${r.filled ?? 0}건`, `운송장 번호 ${r.tracking_new ?? 0}건`];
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
      <p className="muted">핀둬둬 내 주문과 운송장을 읽기만 해서 목록을 채워요. 누르거나 바꾸지 않아요.</p>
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
