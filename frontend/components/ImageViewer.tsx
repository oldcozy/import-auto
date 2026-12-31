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
  const opener = useRef<HTMLButtonElement | null>(null); // 누른 작은 사진. 닫으면 포커스를 돌려준다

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
              opener.current = e.currentTarget;
              setOpen(i);
            }}
            aria-label={`${alt} ${i + 1}/${list.length} 크게 보기`}
          >
            <img className="thumb" src={src} alt="" loading="lazy" referrerPolicy="no-referrer" />
          </button>
        ))}
      </div>
      {open !== null && (
        <Lightbox
          images={list}
          start={open}
          alt={alt}
          onClose={() => {
            setOpen(null);
            opener.current?.focus({ preventScroll: true });
          }}
        />
      )}
    </>
  );
}

function Lightbox({ images, start, alt, onClose }: { images: string[]; start: number; alt: string; onClose: () => void }) {
  const track = useRef<HTMLDivElement>(null);
  const [index, setIndex] = useState(start);

  const closeButton = useRef<HTMLButtonElement>(null);
  const [mark] = useState(() => Math.random()); // 이 화면이 넣은 기록을 알아보는 값
  const closing = useRef(false); // 뒤로 가기를 이미 불렀다
  const shown = useRef(false);

  const go = useCallback((i: number) => {
    const el = track.current;
    if (!el) return;
    const next = Math.max(0, Math.min(images.length - 1, i));
    el.scrollTo({ left: next * el.clientWidth, behavior: "smooth" });
  }, [images.length]);

  // 닫기는 넣어 둔 기록을 뒤로 가는 것. 빨리 두 번 눌러도 한 번만 간다
  function close() {
    if (closing.current) return;
    if (history.state?.lightbox !== mark) return onClose();
    closing.current = true;
    history.back();
  }

  useEffect(() => {
    shown.current = true;
    const el = track.current;
    if (el) el.scrollLeft = start * el.clientWidth;
    closeButton.current?.focus({ preventScroll: true });
    // 휴대폰 뒤로 가기로 닫히게 기록을 하나 넣는다(개발 모드는 효과를 두 번 돌리므로 있으면 그대로 둔다)
    if (history.state?.lightbox !== mark) history.pushState({ lightbox: mark }, "");
    const onPop = () => onClose();
    window.addEventListener("popstate", onPop);
    document.body.style.overflow = "hidden";
    return () => {
      shown.current = false;
      window.removeEventListener("popstate", onPop);
      document.body.style.overflow = "";
      // 닫기·뒤로 가기가 아닌 방법으로 사라졌으면 넣은 기록을 뺀다.
      // 잠깐 미뤄서, 효과가 곧바로 다시 돌거나 다른 화면으로 옮겨 간 경우에는 건드리지 않는다.
      setTimeout(() => {
        if (!shown.current && !closing.current && history.state?.lightbox === mark) history.back();
      });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      e.preventDefault(); // 사진 줄에 포커스가 있을 때 브라우저가 따로 넘기지 않게
      go(e.key === "ArrowRight" ? index + 1 : index - 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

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
        <button type="button" className="btn small" ref={closeButton} onClick={close}>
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
