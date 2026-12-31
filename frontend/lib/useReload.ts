"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/** 읽기가 이보다 오래 걸리면(신호가 끊긴 채 매달린 것) 새로 읽는다 */
const STUCK_MS = 10_000;

/** 앱을 접었다 다시 열거나, 뒤로 가기로 되살아나거나, 인터넷이 다시 붙으면 부른다 */
export function useOnReturn(callback: () => void) {
  const latest = useRef(callback);
  useEffect(() => {
    latest.current = callback;
  });
  useEffect(() => {
    const run = () => {
      if (document.visibilityState === "visible") latest.current();
    };
    const onShow = (e: PageTransitionEvent) => {
      if (e.persisted) run();
    };
    document.addEventListener("visibilitychange", run);
    window.addEventListener("pageshow", onShow);
    window.addEventListener("online", run);
    return () => {
      document.removeEventListener("visibilitychange", run);
      window.removeEventListener("pageshow", onShow);
      window.removeEventListener("online", run);
    };
  }, []);
}

/**
 * 화면 불러오기. 처음(과 fetcher가 바뀔 때), 화면이 다시 보일 때 읽고, 성공하면 앞의 불러오기 오류를 지운다.
 * - load(): 읽는 중이면 그 읽기를 같이 기다린다(5초 새로 고침과 겹쳐도 한 번).
 * - load(true): 누른 일 뒤처럼 꼭 새로 읽어야 할 때.
 * - discard(): 누른 일의 답을 화면에 넣기 전에, 먼저 떠난 읽기의 옛 답은 버린다.
 */
export function useReload<T>(
  fetcher: () => Promise<T>,
  apply: (data: T) => void,
  fallback: string,
  onReturned?: () => void,
) {
  const [loadError, setLoadError] = useState("");
  const seq = useRef(0);
  const running = useRef<{ promise: Promise<boolean>; at: number } | null>(null);
  const applyRef = useRef(apply);
  useEffect(() => {
    applyRef.current = apply;
  });

  const discard = useCallback(() => {
    seq.current += 1;
    running.current = null;
    setLoadError("");
  }, []);

  const load = useCallback(
    (fresh = false): Promise<boolean> => {
      const now = running.current;
      if (!fresh && now && Date.now() - now.at < STUCK_MS) return now.promise;
      const mine = ++seq.current;
      const promise = fetcher().then(
        (data) => {
          if (mine !== seq.current) return false;
          running.current = null;
          setLoadError("");
          applyRef.current(data);
          return true;
        },
        (e) => {
          if (mine !== seq.current) return false;
          running.current = null;
          setLoadError(e instanceof Error ? e.message : fallback);
          return false;
        },
      );
      running.current = { promise, at: Date.now() };
      return promise;
    },
    [fetcher, fallback],
  );

  useEffect(() => {
    void load(true);
    return () => {
      seq.current += 1; // 화면을 떠났거나 거르기를 바꿨으면 늦게 온 답은 버린다
      running.current = null;
    };
  }, [load]);

  useOnReturn(() => {
    void load().then((ok) => ok && onReturned?.());
  });

  return { loadError, load, discard };
}
