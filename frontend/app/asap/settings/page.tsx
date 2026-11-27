"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { asapApi, type AsapSettings, type AsapSettingsInput } from "../../../lib/api";

type TextField = Exclude<keyof AsapSettingsInput, "personal_customs_no">;

const FIELDS: { name: TextField; label: string; hint?: string; type?: string; required?: boolean }[] = [
  { name: "recipient_name", label: "받는 사람", required: true },
  { name: "recipient_name_en", label: "받는 사람 영문", hint: "여권처럼 영어로 (예: HONG GILDONG)", required: true },
  { name: "zipcode", label: "우편번호", type: "text", required: true },
  { name: "address", label: "주소", required: true },
  { name: "address_detail", label: "상세주소", required: true },
  { name: "address_en", label: "영문 주소", hint: "없으면 비워 두세요" },
  { name: "address_detail_en", label: "영문 상세주소", hint: "없으면 비워 두세요" },
  { name: "phone", label: "휴대폰 번호", type: "tel", required: true },
];

export default function AsapSettingsPage() {
  const [saved, setSaved] = useState<AsapSettings | null>(null);
  const [form, setForm] = useState<Record<TextField, string> | null>(null);
  const [editingNo, setEditingNo] = useState(false);
  const [customsNo, setCustomsNo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);

  function fill(s: AsapSettings) {
    setSaved(s);
    setForm(Object.fromEntries(FIELDS.map((f) => [f.name, s[f.name] ?? ""])) as Record<TextField, string>);
  }

  useEffect(() => {
    asapApi.settings().then(fill, (e) => setError(e instanceof Error ? e.message : "불러오지 못했어요."));
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form) return;
    setBusy(true);
    setError("");
    setDone(false);
    try {
      const input: AsapSettingsInput = { ...form };
      if (editingNo && customsNo.trim()) input.personal_customs_no = customsNo;
      fill(await asapApi.saveSettings(input));
      setCustomsNo("");
      setEditingNo(false);
      setDone(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "저장하지 못했어요.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <p>
        <Link href="/bundles" className="muted">
          ← 묶음·신청
        </Link>
      </p>
      <h1>신청 정보</h1>
      <p className="muted">에이셉 신청 엑셀의 모든 줄에 들어가요.</p>

      {!form && !error && <p className="muted">불러오는 중…</p>}

      {form && saved && (
        <form className="form" onSubmit={submit}>
          {FIELDS.map((f) => (
            <div key={f.name}>
              <label htmlFor={f.name}>{f.label}</label>
              {f.hint && <p className="hint">{f.hint}</p>}
              <input
                id={f.name}
                type={f.type ?? "text"}
                inputMode={f.name === "zipcode" ? "numeric" : undefined}
                required={f.required}
                value={form[f.name]}
                onChange={(e) => setForm({ ...form, [f.name]: e.target.value })}
              />
            </div>
          ))}

          <label htmlFor="customs">개인통관고유부호</label>
          {!editingNo ? (
            <div className="row">
              <span>{saved.has_personal_customs_no ? saved.personal_customs_no_masked : "아직 없어요"}</span>
              <button type="button" className="btn ghost small" onClick={() => setEditingNo(true)}>
                바꾸기
              </button>
            </div>
          ) : (
            <>
              <p className="hint">P로 시작하는 13자리예요. 비워 두면 그대로 둬요.</p>
              <input
                id="customs"
                type="text"
                autoComplete="off"
                autoCapitalize="characters"
                spellCheck={false}
                maxLength={20}
                value={customsNo}
                onChange={(e) => setCustomsNo(e.target.value)}
              />
              <div className="actions">
                <button
                  type="button"
                  className="btn ghost small"
                  onClick={() => {
                    setEditingNo(false);
                    setCustomsNo("");
                  }}
                >
                  그만두기
                </button>
              </div>
            </>
          )}

          {error && (
            <p className="notice error" role="alert">
              {error}
            </p>
          )}
          {done && <p className="notice">저장했어요.</p>}

          <div className="actions">
            <button className="btn primary grow" disabled={busy}>
              {busy ? "저장 중…" : "저장"}
            </button>
          </div>
        </form>
      )}
      {!form && error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
    </main>
  );
}
