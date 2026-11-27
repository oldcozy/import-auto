import type { Metadata, Viewport } from "next";
import AppBar from "../components/AppBar";
import "./globals.css";

export const metadata: Metadata = {
  title: "들여오기",
  description: "핀둬둬에서 산 물건을 에이셉으로 들여오는 일을 돕는다",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#ffffff",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko">
      <body>
        <AppBar />
        <div className="page">{children}</div>
      </body>
    </html>
  );
}
