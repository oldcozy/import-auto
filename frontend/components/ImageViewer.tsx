"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * 사진 여러 장 보기(공용, 메인 담당). 작은 사진 줄을 보이고, 누르면 전체 화면으로 크게 열어 옆으로 밀어 넘긴다.
 * 고르기 후보 사진, 나중에 에이셉 입고 사진에 쓴다. 라이브러리 없이 CSS scroll-snap으로 만든다.
 *
 *   <ImageViewer images={["https://...", ...]} alt="상품 사진" />
 *
 * - 바깥 사진(핀둬둬 등)은 referrerPolicy="no-referrer"로 불러온다(다른 사이트에서 막는 경우가 있어서).
 * - 큰 화면에서: 옆으로 밀기, 좌우 단추, 키보드 ←/→, Esc 또는 [닫기]로 닫기, 뒤로 가기로도 닫힌다.
 */
export default function ImageViewer({ images, alt = "사진", max = 10 }: { images: string[]; alt?: string; max?: number }) {
  const list = images.filter(Boolean).slice(0, max);
  const [open, setOpen] = useState<number | null>(null);

  if (list.length === 0) return null;
  return (
    <>
      <div className="thumbs" role="list">
        {list.map((src, i) => (
          <button
            key={src + i}
            type="button"
            className="thumb-btn"
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setOpen(i);
            }}
            aria-label={`${alt} ${i + 1}/${list.length} 크게 보기`}
          >
            <img className="thumb" src={src} alt="" loading="lazy" referrerPolicy="no-referrer" />
          </button>
        ))}
      </div>
      {open !== null && <Lightbox images={list} start={open} alt={alt} onClose={() => setOpen(null)} />}
    </>
  );
}

function Lightbox({ images, start, alt, onClose }: { images: string[]; start: number; alt: string; onClose: () => void }) {
  const track = useRef<HTMLDivElement>(null);
  const [index, setIndex] = useState(start);

  const go = useCallback((i: number) => {
    const el = track.current;
    if (!el) return;
    const next = Math.max(0, Math.min(images.length - 1, i));
    el.scrollTo({ left: next * el.clientWidth, behavior: "smooth" });
  }, [images.length]);

  useEffect(() => {
    const el = track.current;
    if (el) el.scrollLeft = start * el.clientWidth;
    // 휴대폰 뒤로 가기로 닫히게 기록을 하나 넣는다
    history.pushState({ lightbox: true }, "");
    const onPop = () => onClose();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") history.back();
      if (e.key === "ArrowRight") go(index + 1);
      if (e.key === "ArrowLeft") go(index - 1);
    };
    window.addEventListener("popstate", onPop);
    window.addEventListener("keydown", onKey);
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("popstate", onPop);
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = "";
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "ArrowRight") go(index + 1);
      if (e.key === "ArrowLeft") go(index - 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, index]);

  function onScroll() {
    const el = track.current;
    if (el && el.clientWidth) setIndex(Math.round(el.scrollLeft / el.clientWidth));
  }

  return (
    <div className="lightbox" role="dialog" aria-modal="true" aria-label={`${alt} 크게 보기`}>
      <div className="lightbox-bar">
        <span>
          {index + 1} / {images.length}
        </span>
        <button type="button" className="btn small" onClick={() => history.back()}>
          닫기
        </button>
      </div>
      <div className="lightbox-track" ref={track} onScroll={onScroll}>
        {images.map((src, i) => (
          <div className="lightbox-slide" key={src + i}>
            <img src={src} alt={`${alt} ${i + 1}`} referrerPolicy="no-referrer" />
          </div>
        ))}
      </div>
      {images.length > 1 && (
        <>
          <button type="button" className="lightbox-nav prev" onClick={() => go(index - 1)} disabled={index === 0} aria-label="이전 사진">
            ‹
          </button>
          <button
            type="button"
            className="lightbox-nav next"
            onClick={() => go(index + 1)}
            disabled={index === images.length - 1}
            aria-label="다음 사진"
          >
            ›
          </button>
          <div className="lightbox-dots" aria-hidden="true">
            {images.map((_, i) => (
              <span key={i} className={i === index ? "on" : ""} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
