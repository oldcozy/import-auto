"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { pddApi, type Candidate, type ImportState, type PickState } from "../../lib/api";
import { JobStopped, LoginWaiting, loginWait, WAIT_HINT } from "./AgentNotice";
import type { Choice } from "./estimate";
import { displayName } from "./names";
import Spinner, { Working } from "../Spinner";

const POLL_MS = 5000;

// 앱 찜(Wishlist)으로 사기(docs/tasks/pdd-wishlist.md): 찜하러 가는 중인 상품 안내와 찜 확인 결과.

/** 앱에서 고를 색상·사이즈와 수량 */
function choiceText(c: Candidate, choice: Choice | undefined): string {
  const option = choice ? choice.option : c.chosen_option;
  const qty = choice ? choice.qty : String(c.chosen_qty || 1);
  const name = option || (c.options.length ? "색상·사이즈 안 고름" : "");
  // 한 줄이 잘려도 수량은 보이게 앞에 둔다
  return `${qty}개${name ? ` · ${name}` : ""}`;
}

/** 찜하러 가기 목록(화면 아래 칸): 체크한 물건마다 [열기]. 어느 물건이든 바로 앱으로 열 수 있다(2026-11-30 사용자).
 * 다음에 열 물건(아직 안 연 첫 물건)의 단추만 진하게. 앱에 다녀와도 목록은 남는다(pick 화면이 저장). */
export function WishSheet({
  queue,
  candidates,
  choices,
  onOpen,
}: {
  queue: number[];
  candidates: Candidate[];
  choices: Record<number, Choice>;
  onOpen: (id: number) => void;
}) {
  const rows = queue.map((id) => candidates.find((c) => c.id === id)).filter((c): c is Candidate => Boolean(c));
  const opened = rows.filter((c) => c.wish_status !== "").length;
  const next = rows.find((c) => c.wish_status === "");
  return (
    <div className="wish-sheet" role="region" aria-label="찜하러 가기">
      <div className="wish-head">
        <strong>앱에서 열어 하트(찜)를 눌러요</strong>
        <span className="muted">
          {rows.length}개 중 {opened}개 열어 봄
        </span>
      </div>
      <ol className="wish-list">
        {rows.map((c) => (
          <li key={c.id} className={c.id === next?.id ? "next" : ""}>
            {c.image_url ? <img className="wish-thumb" src={c.image_url} alt="" /> : <span className="wish-thumb" />}
            <span className="wish-name">
              {displayName(c, c.goods_id)}
              <span className="card-sub">{choiceText(c, choices[c.id])}</span>
            </span>
            {c.wish_status === "wished" && <span className="badge ok">찜됨</span>}
            {c.wish_status === "missing" && <span className="badge warn">찜 안 됨</span>}
            {c.wish_status === "opened" && <span className="badge">열어 봄</span>}
            <button
              type="button"
              className={`btn small ${c.id === next?.id ? "primary" : ""}`}
              onClick={() => onOpen(c.id)}
            >
              {c.wish_status === "" ? "열기" : "다시 열기"}
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** [앱에서 결제했어요](2026-12-02, docs/REVIEW.md 1-5): 앱에서 결제한 직후 핀둬둬 주문 가져오기를 바로 시작한다.
 * 다음 자동 가져오기(하루 3번)까지 산 물건이 '찜됨'으로 남아 같은 물건을 또 사는 일을 막는다.
 * 가져오기는 구매 목록의 [지금 가져오기]와 같은 작업이다(읽기만). 끝나면 onDone으로 고르기 목록을 새로 읽는다. */
export function PaidInApp({
  isAdmin,
  onDone,
  onPending,
}: {
  isAdmin: boolean;
  onDone: () => void;
  /** 산 물건 확인 결과를 아직 모른다(그동안 결제하라는 말을 숨긴다) */
  onPending: (pending: boolean) => void;
}) {
  const [imp, setImp] = useState<ImportState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // 이 화면에서 지켜본 가져오기가 어떻게 끝났나(옛 작업의 결과는 보이지 않는다)
  const [outcome, setOutcome] = useState<"" | "done" | "stopped">("");
  const wasActive = useRef(false);

  const take = useCallback(
    (s: ImportState) => {
      setImp(s);
      const active = s.job?.status === "queued" || s.job?.status === "running";
      if (wasActive.current && !active) {
        // 가져오기가 끝났다(여러 번에 나눠 읽으면 마지막 것까지). 산 물건은 목록에서 빠지고 [산 물건]으로 간다
        setOutcome(s.job?.status === "done" ? "done" : "stopped");
        onDone();
      }
      wasActive.current = active;
    },
    [onDone],
  );

  // 이미 가져오는 중(자동 가져오기 등)이면 그 상태를 이어서 보인다
  useEffect(() => {
    pddApi.importState().then(take, () => {});
  }, [take]);

  const active = imp?.job?.status === "queued" || imp?.job?.status === "running";
  const wait = loginWait(imp?.job);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => void pddApi.importState().then(take, () => {}), POLL_MS);
    return () => clearInterval(timer);
  }, [active, take]);

  const pending = busy || active || outcome === "stopped" || error !== "";
  useEffect(() => onPending(pending), [pending, onPending]);

  async function start() {
    setBusy(true);
    setError("");
    setOutcome("");
    try {
      const s = await pddApi.startImport();
      wasActive.current = s.job?.status === "queued" || s.job?.status === "running";
      setImp(s);
    } catch (e) {
      setError(e instanceof Error ? e.message : "시작하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="actions">
        <button type="button" className="btn grow" disabled={busy || active} onClick={() => void start()}>
          {busy ? (
            <>
              <Spinner />
              보내는 중…
            </>
          ) : (
            "앱에서 결제했어요"
          )}
        </button>
      </div>
      {active && imp && (
        <>
          {/* PC가 꺼져 있으면 그 안내를(켜지면 바로 시작), 로그인을 기다리면 그 안내를, 아니면 도는 중 표시 */}
          {imp.agent_notice ? (
            <p>{imp.agent_notice}</p>
          ) : wait ? (
            <LoginWaiting service={wait} isAdmin={isAdmin} />
          ) : (
            <Working className="">
              {imp.job?.status === "queued" ? "도우미 차례를 기다려요." : "산 물건을 확인하는 중이에요."}
            </Working>
          )}
          <p className="muted">{WAIT_HINT}</p>
        </>
      )}
      {!active && outcome === "" && <p className="muted">결제한 뒤 누르면 산 물건을 바로 확인해서 이 목록에서 빼요.</p>}
      {!active && outcome === "done" && (
        <p>산 물건을 확인했어요. 산 물건은 이 목록에서 빠지고 구매 목록에 모여요. 아직 남아 있으면 조금 뒤에 다시 눌러 주세요.</p>
      )}
      {!active && outcome === "stopped" && imp && (
        <JobStopped job={imp.job} what="산 물건 확인하기" isAdmin={isAdmin} />
      )}
      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}
    </>
  );
}

/** 찜 확인 결과(마지막 pdd_wish_check). onBought: [앱에서 결제했어요]로 산 물건 확인이 끝났을 때 */
export function WishResult({
  state,
  candidates,
  onBought,
}: {
  state: PickState;
  candidates: Candidate[];
  onBought: () => void;
}) {
  const [paying, setPaying] = useState(false); // [앱에서 결제했어요] 뒤 결과를 기다리는 중
  const job = state.wish_job;
  if (!job) return null;
  // 끝난 결과는 지금 목록에 찜 확인한 물건이 남아 있을 때만 보인다(목록을 비우거나 다시 고르면 옛 결과를 숨김, 2026-12-01 사용자)
  // 멈춘 결과는 찜하러 가기를 한 물건(열어 봄 포함)이 남아 있을 때만
  if (job.status === "done" && !candidates.some((c) => c.wish_status === "wished" || c.wish_status === "missing")) return null;
  if (job.status !== "done" && job.status !== "queued" && job.status !== "running" && !candidates.some((c) => c.wish_status !== "")) {
    return null;
  }
  if (job.status === "queued" || job.status === "running") {
    const wait = loginWait(job);
    return (
      <div className={`notice ${wait ? "warn" : ""}`} role="status">
        {wait ? (
          <LoginWaiting service={wait} isAdmin={state.is_admin} />
        ) : (
          <Working className="">{job.status === "queued" ? "도우미 차례를 기다려요." : "찜했는지 확인하는 중이에요."}</Working>
        )}
        <p>{WAIT_HINT}</p>
      </div>
    );
  }
  if (job.status !== "done") return <JobStopped job={job} what="찜 확인하기" isAdmin={state.is_admin} />;
  const r = job.result ?? {};
  if (r.stage !== "wish_checked") return null;
  const usd = r.total_usd != null ? Number(r.total_usd) : null;
  return (
    <section className="section">
      <div className={`notice ${r.over_limit ? "warn" : ""}`} role="status">
        <p>
          <strong>
            {r.checked}개 중 {r.wished}개 찜됨
          </strong>
          {r.wished ? ` · 합계 ¥${r.total_cny}${usd != null ? ` ≈ ${usd.toFixed(0)}달러` : ""}` : ""}
        </p>
        {r.wished > 0 && (
          <p className="muted">찜 목록 가격으로 센 대략값이에요. 색상·사이즈·배송비로 달라질 수 있고, 정확한 금액은 앱 결제 화면에 나와요.</p>
        )}
        {r.no_price > 0 && <p className="muted">가격을 못 읽은 {r.no_price}개는 합계에 없어요.</p>}
        {r.over_limit && <p>한 번에 결제하면 세금이 붙어요. 나눠서 결제하세요.</p>}
        {r.missing > 0 && (
          <p>
            찜이 안 된 것: {(r.missing_names ?? []).join(", ")}
            {r.missing > (r.missing_names ?? []).length ? ` 외 ${r.missing - (r.missing_names ?? []).length}개` : ""}
          </p>
        )}
        {r.wished > 0 && !paying && <p>핀둬둬 앱 찜 목록에서 이 상품들만 체크하고 결제해요.</p>}
        {r.wished > 0 && <PaidInApp isAdmin={state.is_admin} onDone={onBought} onPending={setPaying} />}
      </div>
    </section>
  );
}
