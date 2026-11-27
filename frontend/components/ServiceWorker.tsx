"use client";

import { useEffect } from "react";

// 알림(웹 푸시)을 받으려고 서비스 워커를 등록한다. 화면 캐시는 하지 않는다.
export default function ServiceWorker() {
  useEffect(() => {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
  }, []);
  return null;
}
