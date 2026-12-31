"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { api } from "../lib/api";
import InstallButton from "./InstallButton";

// 맨 위 막대와 아래 탭. 탭을 늘리려면 메인에 요청한다.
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

  async function logout() {
    // 사진 [닫기]를 두 번 누르면 두 번째가 여기 떨어진다. 한 번 묻는다.
    if (!window.confirm("로그아웃할까요?")) return;
    await api.logout().catch(() => {});
    window.location.replace("/login");
  }

  return (
    <>
      <header className="appbar">
        <Link href="/" className="appbar-title">
          루다
        </Link>
        <div className="appbar-actions">
          <InstallButton />
          <button type="button" className="btn ghost small" onClick={logout}>
            로그아웃
          </button>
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
