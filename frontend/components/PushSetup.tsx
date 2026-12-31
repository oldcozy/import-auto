"use client";

import { useEffect, useState } from "react";
import { api } from "../lib/api";

type State = "loading" | "unsupported" | "need-install" | "off" | "on" | "denied" | "server-off";

function isIos() {
  return /iPhone|iPad|iPod/.test(navigator.userAgent);
}

function isStandalone() {
  return (
    window.matchMedia("(display-mode: standalone)").matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  );
}

function keyToBytes(base64: string) {
  const padded = (base64 + "=".repeat((4 - (base64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(padded);
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

/** 등록을 만들 때 쓴 키가 서버의 지금 공개 키와 같은지. 브라우저가 키를 알려 주지 않으면 같다고 본다. */
function sameKey(sub: PushSubscription, publicKey: string) {
  const used = sub.options?.applicationServerKey;
  if (!used) return true;
  const a = new Uint8Array(used);
  const b = keyToBytes(publicKey);
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

function sendToServer(sub: PushSubscription) {
  return api.pushSubscribe(sub.toJSON() as { endpoint: string; keys: { p256dh: string; auth: string } });
}

/** 처음 화면의 '알림 켜기'와 '홈 화면에 추가' 안내. 켜져 있으면 아무것도 보이지 않는다. */
export default function PushSetup() {
  const [state, setState] = useState<State>("loading");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    (async () => {
      if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
        setState(isIos() && !isStandalone() ? "need-install" : "unsupported");
        return;
      }
      try {
        const key = await api.pushKey();
        if (!key.enabled) return setState("server-off");
        if (Notification.permission === "denied") return setState("denied");
        const reg = await navigator.serviceWorker.ready;
        const sub = await reg.pushManager.getSubscription();
        if (!sub || !sameKey(sub, key.public_key)) return setState("off");
        setState("on");
        // 서버가 등록을 잃었을 수 있어 열 때마다 조용히 다시 보낸다. 실패하면 다음에 열 때 다시 한다.
        if (Notification.permission === "granted") await sendToServer(sub).catch(() => {});
      } catch {
        setState("unsupported");
      }
    })();
  }, []);

  async function turnOn() {
    setBusy(true);
    setMessage("");
    try {
      const key = await api.pushKey();
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setState("denied");
        return;
      }
      const reg = await navigator.serviceWorker.ready;
      let sub = await reg.pushManager.getSubscription();
      if (sub && !sameKey(sub, key.public_key)) {
        await sub.unsubscribe();
        sub = null;
      }
      sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyToBytes(key.public_key) });
      await sendToServer(sub);
      await api.pushTest().catch(() => {});
      setState("on");
      setMessage("알림을 켰어요. 시험 알림이 곧 와요.");
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "알림을 켜지 못했어요.");
    } finally {
      setBusy(false);
    }
  }

  if (state === "loading" || state === "unsupported" || state === "server-off") return null;
  if (state === "on") return message ? <p className="notice">{message}</p> : null;

  if (state === "need-install") {
    return (
      <div className="notice warn" role="note">
        <p>
          <strong>홈 화면에 추가해 주세요.</strong> 그래야 알림을 받을 수 있어요.
        </p>
        <p>사파리 아래 [공유] 단추 → [홈 화면에 추가]를 누른 뒤, 홈 화면의 &lsquo;루다&rsquo;로 열어 주세요.</p>
      </div>
    );
  }
  if (state === "denied") {
    return (
      <div className="notice warn" role="note">
        <p>알림이 꺼져 있어요. 휴대폰 설정 → 알림에서 &lsquo;루다&rsquo;(또는 브라우저) 알림을 켜 주세요.</p>
      </div>
    );
  }
  return (
    <div className="notice" role="note">
      <p>고르기·결제·신청이 끝나면 휴대폰으로 알려 드릴게요.</p>
      <div className="actions">
        <button type="button" className="btn grow" onClick={turnOn} disabled={busy}>
          {busy ? "켜는 중…" : "알림 켜기"}
        </button>
      </div>
      {message && <p className="notice error">{message}</p>}
    </div>
  );
}
