"use client";

import { useEffect, useState, type FormEvent } from "react";
import { api, returnDestination } from "../../lib/api";

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [setupRequired, setSetupRequired] = useState(false);

  useEffect(() => {
    api.session().then(
      (session) => setSetupRequired(session.setup_required),
      () => {},
    );
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.login(username.trim().toLowerCase(), password);
      window.location.replace(returnDestination(new URLSearchParams(window.location.search).get("next")));
    } catch (e) {
      setError(e instanceof Error ? e.message : "로그인하지 못했어요.");
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <div className="card">
        <h1>로그인</h1>
        {setupRequired && (
          <div className="notice warn" role="note">
            <p>아직 계정이 없어요. 아들에게 계정을 받아 주세요.</p>
            <details className="more">
              <summary>관리자용</summary>
              <p>
                <code>python -m app.users create --username 아이디 --display-name 이름 --admin</code>
              </p>
            </details>
          </div>
        )}
        <form onSubmit={submit} className="form">
          <label htmlFor="username">아이디</label>
          <input
            id="username"
            type="text"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            autoFocus
            required
            maxLength={50}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
          <label htmlFor="password">비밀번호</label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {error && (
            <p className="notice error" role="alert">
              {error}
            </p>
          )}
          <div className="actions">
            <button className="btn primary grow" disabled={busy}>
              {busy ? "확인 중…" : "로그인"}
            </button>
          </div>
        </form>
      </div>
    </main>
  );
}
