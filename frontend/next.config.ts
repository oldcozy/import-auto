import type { NextConfig } from "next";

// 브라우저는 프런트 주소만 알면 된다. /api 요청은 프런트가 백엔드로 넘긴다(휴대폰도 같은 주소로 접속).
const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // 휴대폰 시험용 Tailscale 주소(*.ts.net)를 개발 서버에서 허용한다. 다른 주소는 DEV_ALLOWED_ORIGINS에 쉼표로.
  allowedDevOrigins: (process.env.DEV_ALLOWED_ORIGINS ?? "**.ts.net").split(",").map((s) => s.trim()).filter(Boolean),
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backendUrl}/api/:path*` }];
  },
};

export default nextConfig;
