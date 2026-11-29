"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import InstallButton from "./InstallButton";

// 맨 위 막대와 아래 탭. 탭을 늘리려면 메인에 요청한다. 로그아웃은 잘못 누르지 않게 홈 맨 아래에 있다(2026-11-29).
const TABS = [
  { href: "/", label: "홈" },
  { href: "/pick", label: "고르기" },
  { href: "/orders", label: "구매 목록" },
  { href: "/bundles", label: "배송신청" },
  { href: "/shipments", label: "배송내역" },
];

export default function AppBar() {
  const pathname = usePathname();
  if (pathname === "/login") return null;
  const active = (href: string) => (href === "/" ? pathname === "/" : pathname.startsWith(href));

  return (
    <>
      <header className="appbar">
        <Link href="/" className="appbar-title">
          루다
        </Link>
        <div className="appbar-actions">
          <InstallButton />
        </div>
      </header>
      <nav className="tabbar" aria-label="메뉴">
        {TABS.map((tab) => (
          <Link key={tab.href} href={tab.href} className={active(tab.href) ? "tab active" : "tab"}>
            {tab.label}
          </Link>
        ))}
      </nav>
    </>
  );
}
