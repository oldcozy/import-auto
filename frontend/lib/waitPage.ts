// 서버가 답하지 않을 때 proxy.ts가 돌려주는 화면(2026-12-31, #58). 앱이 다시 켜지는 몇 초에 휴대폰 앱을 열어도 저절로 이어지게 한다.
// - 이때는 다른 파일을 못 받을 수 있어 모양과 스크립트를 모두 이 안에 둔다. 색과 단추는 app/globals.css의 값과 같아야 한다
//   (backend/tests/test_wait_page.py가 맞춰 본다).
// - 주소는 화면에 적지 않는다. 지금 주소는 브라우저가 알고 있어서 그대로 다시 열면 ?와 #이 남는다.

const STYLE = `
:root { --bg: #f6f6f4; --surface: #ffffff; --text: #1d1d1b; --muted: #57574f; --line: #e3e2dd; --accent: #c2421a; --accent-text: #ffffff; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #161615; --surface: #222220; --text: #f1f0ec; --muted: #a3a29c; --line: #3a3936; --accent: #f07a4f; --accent-text: #1b1b1a; }
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0; background: var(--bg); color: var(--text); font-size: 17px; line-height: 1.55;
  font-family: system-ui, -apple-system, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif;
}
main {
  max-width: 640px; min-height: 70vh; margin: 0 auto; display: flex; align-items: center;
  padding: calc(12px + env(safe-area-inset-top)) 16px calc(12px + env(safe-area-inset-bottom));
}
.card { width: 100%; padding: 16px; background: var(--surface); border: 1px solid var(--line); border-radius: 12px; word-break: keep-all; overflow-wrap: anywhere; }
h1 { font-size: 1.4rem; margin: 8px 0 16px; }
p { margin: 0; display: flex; align-items: baseline; gap: 8px; }
.spinner {
  flex: none; width: 1em; height: 1em; position: relative; top: 0.15em; color: var(--accent);
  border: 2px solid currentColor; border-right-color: transparent; border-radius: 50%; animation: spin 0.8s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spinner { animation-duration: 2.4s; } }
.btn {
  min-height: 48px; margin: 16px 0 0; padding: 0 18px; border-radius: 10px; border: 1px solid var(--accent);
  background: var(--accent); color: var(--accent-text); font-weight: 700; text-decoration: none;
  display: flex; align-items: center; justify-content: center;
}
`;

// 지금 주소를 뒤에서 조용히 불러 보고, 열릴 때만 한 번 다시 연다(그 전에는 화면을 새로 고치지 않는다).
// - 로그인 화면으로 보내는 답(redirect)도 살아난 것이다. 500번대와 연결 안 됨은 더 기다린다.
// - 단추도 먼저 불러 본다. 앱 화면 쪽까지 꺼진 때에 바로 옮기면 브라우저 오류 화면에 갇힌다.
// - location.replace(같은 주소)는 #이 있으면 다시 열지 않으므로 reload를 쓴다.
const SCRIPT = `
(function () {
  var started = Date.now(), busy = false, timer = 0;
  var text = document.getElementById("text"), again = document.getElementById("again");
  function later() {
    var slow = Date.now() - started > 60000;
    if (slow) text.textContent = "조금 오래 걸리네요. 관리자에게 알려 주세요.";
    clearTimeout(timer);
    timer = setTimeout(check, slow ? 15000 : 3000);
  }
  function check() {
    if (busy) return;
    busy = true;
    clearTimeout(timer);
    var stop = new AbortController();
    var limit = setTimeout(function () { stop.abort(); }, 8000);
    fetch(location.href, { cache: "no-store", redirect: "manual", signal: stop.signal })
      .then(function (r) { return r.status < 500; }, function () { return false; })
      .then(function (alive) {
        clearTimeout(limit);
        if (alive) { location.reload(); return; }
        busy = false;
        setTimeout(function () { if (!busy) again.textContent = "다시 열기"; }, 600);
        later();
      });
  }
  again.addEventListener("click", function (event) {
    event.preventDefault();
    again.textContent = "확인 중…";
    check();
  });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) check(); });
  later();
})();
`;

export const WAIT_PAGE = `<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" media="(prefers-color-scheme: light)" content="#ffffff">
<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#222220">
<title>루다</title>
<style>${STYLE}</style>
</head>
<body>
<main>
<div class="card">
<h1>잠시만 기다려 주세요</h1>
<p><span class="spinner" aria-hidden="true"></span><span id="text" role="status">앱을 다시 켜는 중이에요. 저절로 열려요.</span></p>
<a class="btn" id="again" href="">다시 열기</a>
</div>
</main>
<script>${SCRIPT}</script>
</body>
</html>
`;
