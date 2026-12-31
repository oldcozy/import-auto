import { NextResponse, type NextRequest } from "next/server";
import { WAIT_PAGE } from "./lib/waitPage";

export async function proxy(request: NextRequest) {
  try {
    // 비밀번호와 서명 키를 프런트에 복제하지 않고 백엔드에 판단을 맡긴다.
    const response = await fetch(`${process.env.BACKEND_URL ?? "http://localhost:8000"}/api/session`, {
      headers: { cookie: request.headers.get("cookie") ?? "" },
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) throw new Error("세션 확인 실패");
    const session = await response.json();
    const isLogin = request.nextUrl.pathname === "/login";
    if (!session.authenticated && !isLogin) {
      const url = new URL("/login", request.url);
      url.searchParams.set("next", request.nextUrl.pathname + request.nextUrl.search);
      return NextResponse.redirect(url);
    }
    if (session.authenticated && isLogin) {
      const target = request.nextUrl.searchParams.get("next") ?? "/";
      let url = new URL("/", request.url);
      try { url = new URL(target, request.url); } catch { /* 잘못된 복귀 주소는 홈으로 보낸다. */ }
      return NextResponse.redirect(
        url.origin === request.nextUrl.origin && !url.pathname.startsWith("/login") ? url : new URL("/", request.url),
      );
    }
    return NextResponse.next();
  } catch {
    // 로그인했는지 모르므로 화면을 열어 주지도, 로그인으로 보내지도 않는다. 살아나면 이 화면이 같은 주소를 다시 연다.
    return new NextResponse(WAIT_PAGE, {
      status: 503,
      headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" },
    });
  }
}

export const config = {
  matcher: ["/((?!api(?:/|$)|_next/static|_next/image|favicon.ico|manifest.webmanifest|sw.js|icon-).*)"],
};
