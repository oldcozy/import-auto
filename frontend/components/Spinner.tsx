// 도는 표시: 자동 도우미가 일하는 중이거나 화면을 불러오는 중일 때 글 앞에 붙인다(2026-11-30 사용자: 로딩 상태가 보이게).
// <Spinner />는 단추·글 안에 넣는 작은 원, <Working>…</Working>은 원 + 글 한 줄(화면 읽기 프로그램에도 '진행 중'으로 읽힘).

import type { ReactNode } from "react";

export default function Spinner() {
  return <span className="spinner" aria-hidden="true" />;
}

export function Working({ children, className = "muted" }: { children: ReactNode; className?: string }) {
  return (
    <p className={`working ${className}`} role="status">
      <Spinner />
      <span>{children}</span>
    </p>
  );
}
