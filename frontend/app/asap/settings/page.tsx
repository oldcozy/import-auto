"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useIsAdmin } from "../../../components/asap/useIsAdmin";
import { ApiError, asapApi, type AsapSettings, type AsapSettingsInput } from "../../../lib/api";
import { Working } from "../../../components/Spinner";
import { useReload } from "../../../lib/useReload";

type TextField = Exclude<keyof AsapSettingsInput, "personal_customs_no" | "auto_submit">;
type FieldDef = {
  name: TextField;
  label: string;
  hint?: string;
  type?: string;
  inputMode?: "numeric" | "tel";
  autoComplete?: string;
  required?: boolean;
};

const ALL_FIELDS: TextField[] = [
  "recipient_name",
  "recipient_name_en",
  "zipcode",
  "phone",
  "address",
  "address_detail",
  "address_en",
  "address_detail_en",
];

const NAME_FIELDS: FieldDef[] = [
  { name: "recipient_name", label: "이름", autoComplete: "name", required: true },
  {
    name: "recipient_name_en",
    label: "영문 이름",
    hint: "여권처럼 영어로 적어요. 예: HONG GILDONG",
    autoComplete: "off",
    required: true,
  },
];
const ZIP: FieldDef = { name: "zipcode", label: "우편번호", inputMode: "numeric", autoComplete: "postal-code", required: true };
const PHONE: FieldDef = { name: "phone", label: "휴대폰", type: "tel", inputMode: "tel", autoComplete: "tel", required: true };
const ADDRESS_FIELDS: FieldDef[] = [
  { name: "address", label: "주소", autoComplete: "street-address", required: true },
  { name: "address_detail", label: "상세주소", hint: "동·호수 등", required: true },
];
const ADDRESS_EN_FIELDS: FieldDef[] = [
  { name: "address_en", label: "영문 주소" },
  { name: "address_detail_en", label: "영문 상세주소" },
];

export default function AsapSettingsPage() {
  const [saved, setSaved] = useState<AsapSettings | null>(null);
  const [form, setForm] = useState<Record<TextField, string> | null>(null);
  const [editingNo, setEditingNo] = useState(false);
  const [customsNo, setCustomsNo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [wrong, setWrong] = useState<Record<string, string>>({}); // 서버가 틀렸다고 한 칸 → 그 칸 아래에 보일 말
  const [goTo, setGoTo] = useState(""); // 저장이 막히면 옮겨 갈 칸
  // 우편번호·휴대폰이 틀리면 안내가 읽히게 한 줄에 하나씩. 고치는 동안 화면이 움직이지 않게 저장될 때까지 둔다
  const [wide, setWide] = useState(false);
  const isAdmin = useIsAdmin(); // '자동으로 신청까지' 스위치는 관리자에게만

  const loaded = useRef<Record<TextField, string> | null>(null); // 마지막으로 서버에서 받은 칸

  const fieldsOf = (s: AsapSettings) =>
    Object.fromEntries(ALL_FIELDS.map((name) => [name, s[name] ?? ""])) as Record<TextField, string>;

  function fill(s: AsapSettings) {
    setSaved(s);
    loaded.current = fieldsOf(s);
    setForm(loaded.current);
  }

  // 다시 읽을 때 적던 칸은 덮지 않는다
  const fetchSettings = useCallback(() => asapApi.settings(), []);
  const { loadError, load, discard } = useReload(
    fetchSettings,
    (s) => {
      const before = loaded.current;
      const next = fieldsOf(s);
      loaded.current = next;
      setSaved(s);
      setForm((now) => (!now || !before || ALL_FIELDS.every((n) => now[n] === before[n]) ? next : now));
    },
    "불러오지 못했어요.",
  );

  // 첫 번째 틀린 칸으로 옮겨 간다(접힌 영문 주소 칸이면 펼친다)
  useEffect(() => {
    if (!goTo) return;
    const input = document.getElementById(goTo);
    const fold = input?.closest("details");
    if (fold) fold.open = true;
    input?.focus({ preventScroll: true });
    input?.closest(".field")?.scrollIntoView({ block: "center" });
    setGoTo("");
  }, [goTo]);

  /** 고치기 시작한 칸의 말은 지운다 */
  function clearWrong(name: string) {
    setWrong((now) => Object.fromEntries(Object.entries(now).filter(([key]) => key !== name)));
  }

  function wrongProps(name: string) {
    return wrong[name] ? { "aria-invalid": true, "aria-describedby": `${name}-wrong` } : {};
  }

  function wrongNote(name: string) {
    return (
      wrong[name] && (
        <p id={`${name}-wrong`} className="notice error" role="alert">
          {wrong[name]}
        </p>
      )
    );
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form) return;
    setBusy(true);
    setError("");
    setDone(false);
    setWrong({});
    try {
      const input: AsapSettingsInput = { ...form };
      if (editingNo && customsNo.trim()) input.personal_customs_no = customsNo;
      const next = await asapApi.saveSettings(input);
      discard();
      fill(next);
      setCustomsNo("");
      setEditingNo(false);
      setWide(false);
      setDone(true);
    } catch (e) {
      const fields = e instanceof ApiError ? e.fields : undefined;
      if (fields) {
        setWrong(fields); // 저장되지 않았다. 적던 값은 그대로 둔다
        if (fields.zipcode || fields.phone) setWide(true);
        const first = [...ALL_FIELDS, "personal_customs_no"].find((name) => fields[name]);
        setGoTo(first === "personal_customs_no" ? "customs" : (first ?? ""));
      } else {
        setError(e instanceof Error ? e.message : "저장하지 못했어요.");
        await load(true); // 답만 못 받았을 수 있다
      }
    } finally {
      setBusy(false);
    }
  }

  async function toggleAutoSubmit(on: boolean) {
    if (
      on &&
      !window.confirm(
        "에이셉 [신청하기]까지 한 번에 누를까요? 신청서 미리 채워 보기 뒤 승인하는 방식으로 몇 번 문제없이 올린 뒤에 켜 주세요.",
      )
    )
      return;
    setBusy(true);
    setError("");
    setDone(false);
    try {
      const next = await asapApi.saveSettings({ auto_submit: on });
      discard();
      setSaved(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : "저장하지 못했어요.");
      await load(true);
    } finally {
      setBusy(false);
    }
  }

  function renderField(f: FieldDef) {
    if (!form) return null;
    return (
      <div key={f.name} className={`field${f.required ? " required" : ""}${wrong[f.name] ? " invalid" : ""}`}>
        <label htmlFor={f.name}>{f.label}</label>
        <input
          id={f.name}
          type={f.type ?? "text"}
          inputMode={f.inputMode}
          autoComplete={f.autoComplete}
          required={f.required}
          value={form[f.name]}
          onChange={(e) => {
            clearWrong(f.name);
            setForm({ ...form, [f.name]: e.target.value });
          }}
          {...wrongProps(f.name)}
        />
        {wrongNote(f.name)}
        {f.hint && <p className="hint">{f.hint}</p>}
      </div>
    );
  }

  return (
    <main>
      <Link href="/bundles" className="btn small">
        ‹ 배송신청
      </Link>
      <div className="page-head">
        <h1>신청 정보</h1>
      </div>
      <p className="muted">에이셉에 보낼 받는 사람 정보예요. 한 번만 적어 두면 돼요.</p>

      {!form && !loadError && <Working>불러오는 중…</Working>}
      {loadError && (
        <div className="notice error" role="alert">
          <p>{loadError}</p>
          <p>
            <button type="button" className="btn small" onClick={() => void load(true)}>
              다시 불러오기
            </button>
          </p>
        </div>
      )}

      {form && saved && (
        <form
          className="form"
          onSubmit={submit}
          onChange={() => {
            setDone(false);
            setError("");
          }}
        >
          <section className="section">
            <h2>받는 사람</h2>
            {NAME_FIELDS.map(renderField)}
            <div className={wide ? undefined : "grid-2"}>
              {renderField(ZIP)}
              {renderField(PHONE)}
            </div>
          </section>

          <section className="section">
            <h2>주소</h2>
            {ADDRESS_FIELDS.map(renderField)}
            <details className="more">
              <summary>영문 주소 적기(없어도 돼요)</summary>
              {ADDRESS_EN_FIELDS.map(renderField)}
            </details>
          </section>

          <section className="section">
            <h2>개인통관고유부호</h2>
            <p className="hint">세관에 내는 개인 번호(P로 시작)예요.</p>
            {!editingNo ? (
              <div className="row">
                <span className="mono">
                  {saved.has_personal_customs_no ? saved.personal_customs_no_masked : "아직 없어요"}
                </span>
                <button type="button" className="btn ghost small" onClick={() => setEditingNo(true)}>
                  바꾸기
                </button>
              </div>
            ) : (
              <div className={wrong.personal_customs_no ? "field invalid" : "field"}>
                <label htmlFor="customs">새 개인통관고유부호</label>
                <input
                  id="customs"
                  type="text"
                  autoComplete="off"
                  autoCapitalize="characters"
                  spellCheck={false}
                  maxLength={20}
                  value={customsNo}
                  onChange={(e) => {
                    clearWrong("personal_customs_no");
                    setCustomsNo(e.target.value);
                  }}
                  {...(wrong.personal_customs_no ? wrongProps("personal_customs_no") : {})}
                />
                {wrongNote("personal_customs_no")}
                <p className="hint">P로 시작하는 13자리예요. 비워 두면 그대로 둬요.</p>
                <div className="actions">
                  <button
                    type="button"
                    className="btn ghost small"
                    onClick={() => {
                      setEditingNo(false);
                      setCustomsNo("");
                      clearWrong("personal_customs_no");
                    }}
                  >
                    그만두기
                  </button>
                </div>
              </div>
            )}
          </section>

          {isAdmin && (
          <section className="section">
            <h2>에이셉에 자동으로 올리기(관리자)</h2>
            <label className="check-row">
              <input
                type="checkbox"
                checked={saved.auto_submit}
                disabled={busy}
                onChange={(e) => toggleAutoSubmit(e.target.checked)}
              />
              <div>
                <strong>에이셉 신청까지 자동으로(처음엔 끄고 쓰세요)</strong>
                <p className="hint muted">
                  끄면 먼저 신청서 미리 채워 보기(끝까지 채워 보고 확인만)를 하고, 앱에서 [에이셉에 신청하기]를 눌러야 신청해요.
                  켜면 한 번에 [신청하기]까지 눌러요. 예치금 자동결제[배송비]는 어느 쪽이든 끄고 올려요.
                </p>
              </div>
            </label>
          </section>
          )}

          <div className="sticky-actions">
            {error && (
              <p className="notice error" role="alert">
                {error}
              </p>
            )}
            {Object.keys(wrong).length > 0 && (
              <p className="notice error" role="status">
                저장하지 않았어요. 빨간 칸을 고쳐 주세요.
              </p>
            )}
            {done && (
              <p className="notice" role="status">
                저장했어요.
              </p>
            )}
            <div className="inner">
              <button className="btn primary grow" disabled={busy}>
                {busy ? "저장 중…" : "저장"}
              </button>
            </div>
          </div>
        </form>
      )}
    </main>
  );
}
