import type { Metadata, Viewport } from "next";
import AppBar from "../components/AppBar";
import ServiceWorker from "../components/ServiceWorker";
import "./globals.css";

export const metadata: Metadata = {
  title: "루다",
  description: "핀둬둬에서 고르고, 에이셉으로 들여오는 루다",
  icons: { icon: "/icon-192.png", apple: "/icon-180.png" },
  // 아이폰 홈 화면에 추가했을 때 앱처럼(주소창 없이) 열리게
  appleWebApp: { capable: true, title: "루다", statusBarStyle: "default" },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#222220" },
  ],
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <head>
        {/* 앱 정보 파일은 로그인 쿠키를 같이 보내야 받는다. 기본(쿠키 없이)으로 받으면 Cloudflare Access가 입구 화면으로
            돌려보내서, 안드로이드 크롬이 '홈 화면에 추가(설치)'를 내주지 않았다(2026-12-01). */}
        <link rel="manifest" href="/manifest.webmanifest" crossOrigin="use-credentials" />
      </head>
      <body>
        <ServiceWorker />
        <AppBar />
        <div className="page">{children}</div>
      </body>
    </html>
  );
}
