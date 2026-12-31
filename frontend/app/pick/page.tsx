"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import CandidateRow from "../../components/pdd/CandidateRow";
import { AgentStatus, JobStopped, LoginWaiting, loginWait, WAIT_HINT } from "../../components/pdd/AgentNotice";
import { WishResult, WishSheet } from "../../components/pdd/WishPanel";
import { ApiError, pddApi, type Candidate, type PickState } from "../../lib/api";
import { estimate, krwText, spendNotices, type Choice } from "../../components/pdd/estimate";
import { displayName } from "../../components/pdd/names";
import Spinner, { Working } from "../../components/Spinner";
import { useOnReturn } from "../../lib/useReload";

const POLL_MS = 5000;
const WISH_KEY = "ruda.wishQueue"; // 찜하러 가기 목록(이 브라우저에만)

export default function PickPage() {
  const [state, setState] = useState<PickState | null>(null);
  const [error, setError] = useState("");
  const [loadFailed, setLoadFailed] = useState(false);
  const [prompt, setPrompt] = useState<string | null>(null);
  const [maxCount, setMaxCount] = useState("10");
  const [sendingWish, setSendingWish] = useState(false); // [찜 다 했어요]를 보내는 중
  const [starting, setStarting] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [choices, setChoices] = useState<Record<number, Choice>>({});
  const [editingPrompt, setEditingPrompt] = useState(false); // 목록이 있을 때 접힌 요청 칸을 편 상태
  const [deleting, setDeleting] = useState<"selected" | "all" | null>(null); // 선택삭제·전체삭제 확인
  // 찜하러 가는 중: 체크한 후보 차례(앱으로 하나씩 연다). null이면 찜하러 가는 중이 아님
  // 찜하러 가기 목록(체크한 후보 id). 앱에 다녀오면 휴대폰 브라우저가 화면을 새로 띄울 수 있어서 저장해 둔다
  const [wishQueue, setWishQueueState] = useState<number[] | null>(null);
  const setWishQueue = useCallback((queue: number[] | null) => {
    setWishQueueState(queue);
    try {
      if (queue) localStorage.setItem(WISH_KEY, JSON.stringify(queue));
      else localStorage.removeItem(WISH_KEY);
    } catch {
      // 저장이 막힌 브라우저면 이 화면에서만 기억한다
    }
  }, []);

  // 색상·사이즈·수량 저장: 물건마다 한 번에 하나씩 보내고, 그사이 바꾼 것은 마지막 값만 이어 보낸다
  const savedRef = useRef<Record<number, Choice>>({}); // 서버에 저장된 값
  const nextRef = useRef<Record<number, Choice | undefined>>({}); // 아직 안 보낸 마지막 값
  const savingRef = useRef(new Set<number>());

  const load = useCallback(async () => {
    try {
      const s = await pddApi.pickState();
      setState(s);
      setPrompt((p) => (p === null ? s.pick?.prompt ?? s.settings.pick_prompt : p));
      setError("");
      setLoadFailed(false);
      return s;
    } catch (e) {
      setError(e instanceof Error ? e.message : "불러오지 못했어요.");
      setLoadFailed(true);
      return null;
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // 새로 고침과 다시 열기가 겹치면 한 번만 읽는다(10초 넘게 매달린 읽기는 기다리지 않는다)
  const refreshedAt = useRef(0);
  const refresh = useCallback(() => {
    if (Date.now() - refreshedAt.current < 10_000) return;
    refreshedAt.current = Date.now();
    void load().finally(() => {
      refreshedAt.current = 0;
    });
  }, [load]);
  useOnReturn(refresh);

  /** 실패를 알린다. 다른 휴대폰에서 바뀐 물건(404·409)이면 목록을 새로 읽는다 */
  const fail = useCallback(
    async (e: unknown, fallback: string) => {
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) await load();
      setError(e instanceof Error ? e.message : fallback);
    },
    [load],
  );

  const pick = state?.pick ?? null;
  const picking = pick?.job?.status === "queued" || pick?.job?.status === "running";
  const pickWait = loginWait(pick?.job);
  const loadingImages = Boolean(state?.images_job_active);
  const checkingWish = state?.wish_job?.status === "queued" || state?.wish_job?.status === "running";

  // 진행 중이면 몇 초마다 새로 읽는다
  useEffect(() => {
    if (!picking && !loadingImages && !checkingWish) return;
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [picking, loadingImages, checkingWish, refresh]);

  // 후보마다 고른 옵션·수량(서버에 기억된 값에서 시작)
  useEffect(() => {
    if (!pick) return;
    setChoices((old) => {
      const next: Record<number, Choice> = {};
      for (const c of pick.candidates) {
        next[c.id] = old[c.id] ?? { option: c.chosen_option, qty: String(c.chosen_qty || 1) };
      }
      return next;
    });
    setSelected((old) => new Set([...old].filter((id) => pick.candidates.some((c) => c.id === id && c.status === "new"))));
  }, [pick]);

  const live = useMemo(() => (pick?.candidates ?? []).filter((c) => c.status === "new"), [pick]);
  // 저장해 둔 찜하러 가기 목록을 되살린다(앱에 다녀오며 화면이 새로 떴을 때)
  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(WISH_KEY) ?? "null");
      if (Array.isArray(saved) && saved.length && saved.every((x) => typeof x === "number")) {
        setWishQueueState(saved);
        setSelected(new Set(saved)); // 체크도 같이 되살린다(칸은 체크한 것을 따라간다)
      }
    } catch {
      // 못 읽으면 없는 것으로
    }
  }, []);
  // 찜하러 가기 칸이 열려 있는 동안 체크를 바꾸면 칸도 따라간다. 체크를 다 풀면 칸을 닫는다(2026-12-01 사용자)
  useEffect(() => {
    if (wishQueue === null) return;
    const ids = [...selected];
    if (ids.length === 0) {
      setWishQueue(null);
      return;
    }
    const next = [...wishQueue.filter((id) => selected.has(id)), ...ids.filter((id) => !wishQueue.includes(id))];
    if (next.length !== wishQueue.length || next.some((id, i) => id !== wishQueue[i])) setWishQueue(next);
  }, [selected, wishQueue, setWishQueue]);
  // 목록에 남은(아직 고른 물건인) 것만. 하나도 없으면 칸을 닫는다
  const activeQueue = useMemo(() => {
    const ids = (wishQueue ?? []).filter((id) => live.some((c) => c.id === id));
    return ids.length ? ids : null;
  }, [wishQueue, live]);
  const removed = useMemo(() => (pick?.candidates ?? []).filter((c) => c.status === "removed"), [pick]);
  const chosen = live.filter((c) => selected.has(c.id));
  const est = state ? estimate(chosen, choices, state) : null;
  // 고르기는 항상 개인용이다(2026-11-27 사용자). 150달러는 알리기만 한다(결제는 사람이 앱에서 한다)
  const notices = pick && est ? spendNotices(est) : [];

  async function saveChoice(c: Candidate, choice: Choice) {
    setChoices((old) => ({ ...old, [c.id]: choice }));
    nextRef.current[c.id] = choice;
    if (savingRef.current.has(c.id)) return; // 보내는 중이면 끝난 뒤에 마지막 값을 보낸다
    savingRef.current.add(c.id);
    savedRef.current[c.id] = { option: c.chosen_option, qty: String(c.chosen_qty || 1) };
    // 목록을 다시 읽는 동안 바꾼 값도 여기서 이어 보낸다. 마지막 확인 뒤에는 await 없이 savingRef를 푼다
    for (;;) {
      try {
        for (let next = nextRef.current[c.id]; next; next = nextRef.current[c.id]) {
          delete nextRef.current[c.id];
          const saved = await pddApi.patchCandidate(c.id, { chosen_option: next.option, chosen_qty: Number(next.qty) });
          savedRef.current[c.id] = next;
          setState(
            (s) =>
              s?.pick
                ? { ...s, pick: { ...s.pick, candidates: s.pick.candidates.map((x) => (x.id === saved.id ? saved : x)) } }
                : s,
          );
        }
        if (state?.wish_job) await load(); // 찜 결과의 합계도 새 수량으로
        if (!nextRef.current[c.id]) break;
      } catch (e) {
        delete nextRef.current[c.id];
        const s = await load();
        if (nextRef.current[c.id]) continue; // 읽는 동안 또 바꿨으면 되돌리지 않고 그 값을 보낸다
        // 화면을 저장된 값으로 되돌린다(새로 읽히면 서버 값)
        const now = s?.pick?.candidates.find((x) => x.id === c.id);
        const back = now ? { option: now.chosen_option, qty: String(now.chosen_qty || 1) } : savedRef.current[c.id];
        setChoices((old) => ({ ...old, [c.id]: back }));
        setError(`색상·사이즈·수량을 저장하지 못했어요. ${e instanceof Error ? e.message : ""}`);
        break;
      }
    }
    savingRef.current.delete(c.id);
  }

  async function startPick(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const count = Number(maxCount);
    if (!prompt?.trim()) return setError("요청사항을 적어 주세요.");
    if (!Number.isInteger(count) || count < 1 || count > 30) return setError("최대 개수는 1~30으로 적어 주세요.");
    setStarting(true);
    setError("");
    try {
      if (live.length) {
        // 다시 고르기: 체크한 것은 남기고(체크된 채로 위에), 나머지는 빼고 새로 고른다
        const keep = live.filter((c) => selected.has(c.id)).map((c) => c.id);
        setState(await pddApi.repick({ prompt: prompt.trim(), max_count: count, keep_candidate_ids: keep }));
        setSelected(new Set(keep));
      } else {
        setState(await pddApi.startPick({ prompt: prompt.trim(), max_count: count }));
        setSelected(new Set());
      }
      setEditingPrompt(false);
    } catch (e) {
      await fail(e, "시작하지 못했어요.");
    } finally {
      setStarting(false);
    }
  }

  async function moreImages() {
    if (!pick) return;
    setError("");
    try {
      setState(await pddApi.moreImages(pick.id));
    } catch (e) {
      await fail(e, "시작하지 못했어요.");
    }
  }

  async function deleteMany(ids: number[]) {
    setError("");
    try {
      if (ids.length === 1) await pddApi.deleteCandidate(ids[0]);
      else await pddApi.deleteCandidates(ids);
      setSelected((old) => new Set([...old].filter((id) => !ids.includes(id))));
      await load();
    } catch (e) {
      await fail(e, "지우지 못했어요.");
    }
  }

  async function clearAll() {
    setError("");
    try {
      await pddApi.clearPicks();
      setSelected(new Set());
      setDeleting(null);
      await load();
    } catch (e) {
      await fail(e, "지우지 못했어요.");
    }
  }

  async function setStatus(c: Candidate, status: "new" | "removed") {
    try {
      await pddApi.patchCandidate(c.id, { status });
      await load();
    } catch (e) {
      await fail(e, "바꾸지 못했어요.");
    }
  }

  // 앱 찜(docs/tasks/pdd-wishlist.md). 결제는 사람이 핀둬둬 앱에서 한다. 루다가 결제하던 [결제하기]는 2026-12-02에 지웠다.
  function openInApp(id: number) {
    const c = live.find((x) => x.id === id);
    if (!c) return;
    // 누른 순간 새 창으로 연다(휴대폰은 '핀둬둬에서 여시겠습니까?' → 앱 상품 페이지)
    window.open(c.url, "_blank", "noopener");
    // 실패해도(다른 휴대폰에서 바뀜 등) 목록은 새로 읽는다
    pddApi.wishOpen(id).then(() => void load(), () => void load());
  }

  // [찜하러 가기]: 체크한 물건 목록 칸을 연다. 앱으로 여는 것은 목록의 [열기]로 하나씩(아무 순서나)
  function startWish() {
    const queue = chosen.map((c) => c.id);
    if (!queue.length) return;
    setWishQueue(queue);
  }

  async function finishWish() {
    const ids = activeQueue ?? chosen.map((c) => c.id).filter((id) => live.some((c) => c.id === id));
    if (!ids.length) return;
    setError("");
    setSendingWish(true);
    try {
      setState(await pddApi.wishCheck(ids));
      setWishQueue(null);
    } catch (e) {
      await fail(e, "확인을 시작하지 못했어요.");
    } finally {
      setSendingWish(false);
    }
  }

  function toggle(id: number, on: boolean) {
    setSelected((old) => {
      const next = new Set(old);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  const pickBlock = state?.pick_block && !picking ? state.pick_block : "";

  return (
    <main>
      <div className="page-head">
        <h1>고르기</h1>
        {state?.is_admin && (
          <Link href="/pick/settings" className="btn small">
            설정
          </Link>
        )}
      </div>
      <p className="muted">원하는 물건을 적으면 도우미가 골라 와요.</p>

      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
          {loadFailed && (
            <p>
              <button type="button" className="btn small" onClick={() => void load()}>
                다시 불러오기
              </button>
            </p>
          )}
        </div>
      )}
      {!state && !error && <Working>불러오는 중…</Working>}
      {state && <AgentStatus state={state} />}

      {state && (
        <form className="section" onSubmit={startPick} noValidate>
          {/* 요청 칸(2026-12-01 사용자: 고른 물건 목록과 같은 모양으로). 목록이 있으면 한 줄로 접어 목록이 먼저 보이게 하고,
              [요청 바꾸기]로 편다. 개수는 −/+ 단추, 장바구니 불러오기는 아래 글자 링크 */}
          {live.length > 0 && !editingPrompt ? (
            <div className="section-card req-summary">
              <div className="req-line">
                <span className="req-label">요청</span>
                <span className="req-text">{prompt || pick?.prompt || "요청 없음"}</span>
                <button type="button" className="text-btn" onClick={() => setEditingPrompt(true)}>
                  바꾸기
                </button>
              </div>
            </div>
          ) : (
            <div className="section-card req-card">
              <div className="field required">
                <label htmlFor="prompt">무엇을 찾을까요?</label>
                <textarea
                  id="prompt"
                  rows={3}
                  placeholder="예: 흰색 면 반팔 티셔츠, 여성 L, 50위안 이하, 판매량 많은 것"
                  value={prompt ?? ""}
                  onChange={(e) => setPrompt(e.target.value)}
                />
              </div>
              <div className="req-count">
                <span className="field-label" id="max-count-label">
                  몇 개까지 고를까요
                </span>
                <div className="stepper" role="group" aria-labelledby="max-count-label">
                  <button
                    type="button"
                    aria-label="하나 줄이기"
                    disabled={(Number(maxCount) || 10) <= 1}
                    onClick={() => setMaxCount(String(Math.max(1, (Number(maxCount) || 10) - 1)))}
                  >
                    −
                  </button>
                  <output aria-live="polite">{Number(maxCount) || 10}</output>
                  <button
                    type="button"
                    aria-label="하나 늘리기"
                    disabled={(Number(maxCount) || 10) >= 30}
                    onClick={() => setMaxCount(String(Math.min(30, (Number(maxCount) || 10) + 1)))}
                  >
                    +
                  </button>
                </div>
              </div>
            </div>
          )}
          {pickBlock && (
            <div className="notice warn" role="note">
              <p>{pickBlock}</p>
            </div>
          )}
          <div className="actions">
            <button
              type="submit"
              className={live.length ? "btn grow" : "btn primary grow"}
              disabled={starting || picking || Boolean(pickBlock)}
            >
              {starting || picking ? (
                <>
                  <Spinner />
                  {starting ? "보내는 중…" : "고르는 중…"}
                </>
              ) : live.length ? (
                chosen.length > 0 ? (
                  `다시 고르기(체크한 ${chosen.length}개는 남겨요)`
                ) : (
                  "다시 고르기"
                )
              ) : (
                "도우미에게 고르게 하기"
              )}
            </button>
          </div>
          {/* [핀둬둬 장바구니에서 불러오기]는 숨김(2026-12-01): 핀둬둬 웹에 장바구니 메뉴가 없어져 읽을 수 없다(11-27에는 됐음).
              결제는 앱 찜으로 한다. 서버(/api/picks/cart)·연결기(pdd_cart_import)·pddApi.importCart는 남겨 둔다(웹 장바구니가 돌아오면 다시 켬). */}
        </form>
      )}

      {pick && picking && (
        <div className={`notice ${pickWait ? "warn" : ""}`} role="status">
          {pickWait ? (
            <LoginWaiting service={pickWait} isAdmin={state?.is_admin ?? false} />
          ) : (
            <Working className="">
              {pick.job?.status === "queued"
                ? "도우미 차례를 기다려요."
                : pick.prompt === "장바구니에서 불러옴"
                  ? "자동 도우미가 핀둬둬 장바구니를 읽는 중이에요."
                  : "자동 도우미가 핀둬둬에서 고르는 중이에요. 몇 분 걸려요."}
            </Working>
          )}
          <p>{WAIT_HINT}</p>
        </div>
      )}
      {pick && (
        <JobStopped
          job={pick.job}
          what={pick.prompt === "장바구니에서 불러옴" ? "장바구니 불러오기" : "고르기"}
          isAdmin={state?.is_admin ?? false}
        />
      )}

      {state && <WishResult state={state} candidates={live} onBought={load} />}

      {pick && (pick.orders?.length ?? 0) > 0 && (
        <section className="section">
          <Link href="/orders?filter=all" className="card link-card">
            산 물건은 구매 목록에 있어요
          </Link>
        </section>
      )}

      {pick && live.length > 0 && (
        <section className="section">
          <div className="page-head">
            <h2>
              고른 물건
            </h2>
          </div>
          {/* 목록 위 고정 줄(휴대폰 장바구니 모양, 2026-12-01 사용자): 전체선택(N/M) · 선택삭제 · 전체삭제.
              목록을 내려도 위에 붙어 있다. 지우기는 한 번 묻는다(지운 것은 되살릴 수 없음) */}
          <div className="list-tools">
            <label className="select-all">
              <input
                type="checkbox"
                checked={chosen.length > 0 && chosen.length === live.length}
                ref={(el) => {
                  if (el) el.indeterminate = chosen.length > 0 && chosen.length < live.length;
                }}
                onChange={(e) => setSelected(e.target.checked ? new Set(live.map((c) => c.id)) : new Set())}
              />
              전체선택 ({chosen.length}/{live.length})
            </label>
            <span className="list-tools-actions">
              <button
                type="button"
                className="text-btn"
                disabled={chosen.length === 0}
                onClick={() => setDeleting("selected")}
              >
                선택삭제
              </button>
              <span className="divider" aria-hidden="true" />
              <button type="button" className="text-btn" onClick={() => setDeleting("all")}>
                전체삭제
              </button>
            </span>
          </div>
          {deleting && (
            <div className="notice warn" role="alert">
              <p>
                {deleting === "selected"
                  ? `고른 ${chosen.length}개를 지울까요?`
                  : `목록의 ${live.length + removed.length}개를 모두 지울까요?`}{" "}
                지운 물건은 되살릴 수 없어요. 결제한 주문은 지워지지 않아요.
              </p>
              <div className="actions">
                <button
                  type="button"
                  className="btn danger grow"
                  onClick={() => {
                    const what = deleting;
                    setDeleting(null);
                    if (what === "selected") void deleteMany(chosen.map((c) => c.id));
                    else void clearAll();
                  }}
                >
                  네, 지울게요
                </button>
                <button type="button" className="btn grow" onClick={() => setDeleting(null)}>
                  그만두기
                </button>
              </div>
            </div>
          )}
          <div className="stack pick-list">
            {live.map((c) => (
              <CandidateRow
                key={c.id}
                candidate={c}
                checked={selected.has(c.id)}
                choice={choices[c.id] ?? { option: "", qty: "1" }}
                onCheck={(on) => toggle(c.id, on)}
                onChoice={(choice) => void saveChoice(c, choice)}
                onDelete={() => void deleteMany([c.id])}
                loadingImages={(state?.images_pending ?? []).includes(c.id)}
              />
            ))}
          </div>
          {/* 목록 아래: 덜 쓰는 일(사진 더 가져오기) */}
          {(loadingImages || live.some((c) => c.images.length <= 1)) && (
            <div className="list-foot">
              {loadingImages ? (
                <Working>상품 사진을 더 가져오는 중이에요. 화면을 닫아도 돼요.</Working>
              ) : (
                <button type="button" className="btn small ghost" onClick={() => void moreImages()}>
                  사진 더 가져오기
                </button>
              )}
            </div>
          )}
        </section>
      )}
      {pick && pick.job?.status === "done" && live.length === 0 && removed.length === 0 && !(pick.orders?.length) && (
        <p className="muted">조건에 맞는 물건을 찾지 못했어요. 요청사항을 바꿔 다시 해 보세요.</p>
      )}

      {removed.length > 0 && (
        <details className="more">
          <summary>뺀 물건 {removed.length}개</summary>
          <div className="stack">
            {removed.map((c) => (
              <div key={c.id} className="card row">
                <span className="title-wrap">{displayName(c, c.goods_id)}</span>
                <button type="button" className="btn small" onClick={() => void setStatus(c, "new")}>
                  되살리기
                </button>
              </div>
            ))}
          </div>
        </details>
      )}

      {chosen.length > 0 && notices.length > 0 && (
        <div className="notice" role="note">
          {notices.map((n) => (
            <p key={n}>{n}</p>
          ))}
        </div>
      )}

      {pick && live.length > 0 && est && (
        <div className="sticky-actions">
          {activeQueue && <WishSheet queue={activeQueue} candidates={live} choices={choices} onOpen={openInApp} />}
          <div className="inner">
            <span>
              {chosen.length === 0 ? "살 물건을 체크해요" : `${chosen.length}개 · ¥${est.cny.toFixed(2)}`}
              {chosen.length > 0 && state && krwText(est.cny, state) && (
                <span className="card-sub">{krwText(est.cny, state)}</span>
              )}
              <span className="card-sub">
                이번 결제 약 {est.usd.toFixed(0)}달러 / {est.dutyFreeUsd}달러 미만
              </span>
            </span>
            {activeQueue ? (
              <>
                <button type="button" className="btn ghost" disabled={sendingWish} onClick={() => setWishQueue(null)}>
                  닫기
                </button>
                <button type="button" className="btn primary" disabled={sendingWish} onClick={() => void finishWish()}>
                  {sendingWish ? (
                    <>
                      <Spinner />
                      보내는 중…
                    </>
                  ) : (
                    "찜 다 했어요"
                  )}
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn primary"
                disabled={chosen.length === 0 || checkingWish}
                onClick={startWish}
              >
                {checkingWish ? (
                  <>
                    <Spinner />
                    찜 확인하는 중…
                  </>
                ) : (
                  "찜하러 가기"
                )}
              </button>
            )}
          </div>
        </div>
      )}
    </main>
  );
}
