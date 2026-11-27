"use client";

import { useEffect, useState } from "react";

// 맨 위 막대의 [홈 화면에 추가] 단추(공용, 메인 담당).
// - 안드로이드 크롬: 브라우저가 주는 설치 창(beforeinstallprompt)을 띄운다. 어머니는 [설치]만 누르면 된다.
// - 아이폰(사파리): 웹에서 자동으로 추가할 수 없어, 누르면 방법을 짧게 보여 준다.
// - 안드로이드 카카오톡·네이버 앱 안 브라우저: 설치 기능이 없어 [크롬으로 열기](intent 주소)로 바꿔 보인다.
// - 이미 홈 화면 앱으로 열었거나 설치할 수 없는 브라우저면 단추를 숨긴다.

type InstallPrompt = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: "accepted" | "dismissed" }> };

function isStandalone() {
  return (
    window.matchMedia("(display-mode: standalone)").matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  );
}

function isIos() {
  return /iPhone|iPad|iPod/.test(navigator.userAgent);
}

/** 카카오톡·네이버·인스타그램·페이스북·밴드 앱 안의 브라우저(설치 기능이 없다) */
function isInAppAndroid() {
  const ua = navigator.userAgent;
  return /Android/i.test(ua) && /KAKAOTALK|NAVER|Instagram|FBAN|FBAV|BAND|Line\//i.test(ua);
}

/** 같은 주소를 안드로이드 크롬으로 여는 주소(intent). 크롬이 없으면 플레이 스토어로 간다. */
function chromeIntentUrl() {
  const { host, pathname, search } = window.location;
  return `intent://${host}${pathname}${search}#Intent;scheme=https;package=com.android.chrome;end`;
}

export default function InstallButton() {
  const [prompt, setPrompt] = useState<InstallPrompt | null>(null);
  const [ios, setIos] = useState(false);
  const [inApp, setInApp] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    if (isStandalone()) {
      setDone(true);
      return;
    }
    setIos(isIos());
    setInApp(isInAppAndroid());
    const onPrompt = (e: Event) => {
      e.preventDefault(); // 크롬이 스스로 띄우는 작은 안내 대신 우리 단추로 띄운다
      setPrompt(e as InstallPrompt);
    };
    const onInstalled = () => {
      setDone(true);
      setPrompt(null);
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  if (done) return null;
  if (inApp) {
    // 카톡 등 앱 안에서 열렸으면 먼저 크롬으로 연다(거기서 [홈 화면에 추가])
    return (
      <a className="btn small" href={chromeIntentUrl()}>
        크롬으로 열기
      </a>
    );
  }
  if (!prompt && !ios) return null;

  async function install() {
    if (prompt) {
      await prompt.prompt();
      const choice = await prompt.userChoice.catch(() => null);
      if (choice?.outcome === "accepted") setDone(true);
      setPrompt(null); // 설치 창은 한 번만 쓸 수 있다
      return;
    }
    setShowHelp(true);
  }

  return (
    <>
      <button type="button" className="btn small" onClick={install}>
        홈 화면에 추가
      </button>
      {showHelp && (
        <div className="install-help" role="dialog" aria-modal="true" aria-label="홈 화면에 추가하는 방법">
          <div className="card">
            <strong>홈 화면에 추가하는 방법(아이폰)</strong>
            <ol>
              <li>화면 아래 가운데 [공유] 단추(네모에 위쪽 화살표)를 눌러요.</li>
              <li>목록을 위로 올려 [홈 화면에 추가]를 눌러요.</li>
              <li>오른쪽 위 [추가]를 눌러요.</li>
              <li>이제 홈 화면의 &lsquo;루다&rsquo;로 열어 주세요.</li>
            </ol>
            <div className="actions">
              <button type="button" className="btn primary grow" onClick={() => setShowHelp(false)}>
                알겠어요
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
