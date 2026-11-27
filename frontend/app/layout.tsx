import type { Metadata, Viewport } from "next";
import AppBar from "../components/AppBar";
import ServiceWorker from "../components/ServiceWorker";
import "./globals.css";

export const metadata: Metadata = {
  title: "들여오기",
  description: "핀둬둬에서 고르고, 에이셉으로 들여오기",
  manifest: "/manifest.webmanifest",
  icons: { icon: "/icon-192.png", apple: "/icon-180.png" },
  // 아이폰 홈 화면에 추가했을 때 앱처럼(주소창 없이) 열리게
  appleWebApp: { capable: true, title: "들여오기", statusBarStyle: "default" },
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
      <body>
        <ServiceWorker />
        <AppBar />
        <div className="page">{children}</div>
      </body>
    </html>
  );
}
