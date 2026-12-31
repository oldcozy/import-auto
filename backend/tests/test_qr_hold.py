"""로그인 QR을 몇 분 동안 붙잡기와, 보낼 그림 고르기(scripts/agent.py AsideMcp, scripts/pdd_jobs.py QrTab·QrRelay, 이슈 #83).

`aside mcp`는 시험용 프로세스(FAKE_MCP)를 정말로 띄워 본다. 실제 Aside·핀둬둬는 쓰지 않는다. QR의 글은 example.com의 가짜 주소다.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time

import pytest

from app.agent import qr_login
from tests.conftest import login, make_user
from tests.test_pdd_jobs import SCRIPTS, agent, pdd_jobs
from tests.test_pdd_pick import AGENT, set_profile
from tests.test_qr_login import (GUIDE, HOME, LOGIN, LOGO, NODE, PNG, QR, QR_VIEW, Browser, Laptop, ServerApi, Session, add_job,
                                 aside_out, b64, chooser, context, el, failed_view, fake_clock, go, needs_node, tab)
from tests.test_qr_login import fresh  # noqa: F401  (모든 시험에 저절로 쓰인다)

# ---------------------------------------------------------------- 진짜 프로세스로: 붙잡기가 이어지고 꼭 끝나는가

FAKE_MCP = r"""
import json, os, re, sys, time
modes, args = sys.argv[1].split("+"), sys.argv[2:]  # "a+b"는 처음 켜면 a, 그다음부터 b
assert args == ["mcp", "--profile", "p1"], args
log = open(os.environ["FAKE_MCP_LOG"], "a+")
log.seek(0)
mode = modes[min(log.read().count('"pid"'), len(modes) - 1)]
def note(**line):
    log.write(json.dumps(line) + "\n"); log.flush()
def reply(id, **more):
    print(json.dumps({"jsonrpc": "2.0", "id": id, **more}), flush=True)
def said(id, text, bad=False):
    reply(id, result={"content": [{"type": "text", "text": "opened\n" + text}], "isError": bad})
note(pid=os.getpid())
if mode == "no_start":
    sys.exit(2)
holds = 0
print("not json", flush=True)
for line in sys.stdin:
    ask = json.loads(line)
    if "id" not in ask or "method" not in ask:
        continue
    if ask["method"] == "initialize":
        reply(77, method="ping")  # Aside가 묻는 것에도 답한다
        if mode != "mute":
            reply(ask["id"], result={"protocolVersion": "2025-03-26"})
        continue
    if ask["method"] == "tools/list":
        reply(ask["id"], result={"tools": [{"name": "other" if mode == "no_tool" else "repl"}]})
        continue
    assert ask["method"] == "tools/call" and ask["params"]["name"] == "repl"
    code = ask["params"]["arguments"]["code"]
    step = re.search(r"// step: (\w+)", code).group(1)
    note(step=step)
    if step == "qr_open":
        said(ask["id"], json.dumps({"stage": step, "own": "T1"}), mode == "open_fails")
        continue
    holds += 1
    if mode == "silent" and holds == 2:
        continue
    if (mode == "dies" and holds == 2) or mode == "dies_first":
        os._exit(1)
    if mode == "all_fail" or (mode == "one_fails" and holds == 2):
        said(ask["id"], "Error: SECRET https://x/?token=1", True)
        continue
    state = {"gone": "tab_gone", "in": "clear"}.get(mode, "timeout") if holds >= 3 else "timeout"
    said(ask["id"], json.dumps({"stage": step, "state": state, "refreshes": 0, "switch": "pressed", "expiry": "",
                                "was": {"clear": 0, "chooser": 0, "puzzle": False, "idle": 5}}))
note(end=True)
while mode == "stubborn":  # stdin이 닫혀도 안 끝난다
    time.sleep(1)
"""


@pytest.fixture
def mcp(tmp_path, monkeypatch):
    """mcp(mode)는 가짜 `aside mcp`로 붙잡은 결과. 부른 것과 띄운 프로세스를 본다."""
    path, log = tmp_path / "fake_mcp.py", tmp_path / "mcp.log"
    path.write_text(FAKE_MCP, encoding="utf-8")
    monkeypatch.setenv("FAKE_MCP_LOG", str(log))
    monkeypatch.setattr(agent, "MCP_CLOSE_S", 3)
    clock = fake_clock(monkeypatch)
    procs, real_popen, real_repl = [], subprocess.Popen, agent.AsideMcp.repl

    def popen(*a, **k):
        if a[0][0] == "taskkill":  # Windows에서 안 끝나는 세션을 끄는 것(agent.AsideMcp._kill)
            return real_popen(*a, **k)
        assert all(p.poll() is not None for p in procs)  # 앞의 세션을 닫은 뒤에 새로 켠다
        procs.append(real_popen(*a, **k))
        return procs[-1]

    def repl(self, code, timeout_s, title="ruda"):  # 붙잡은 만큼 가짜 시계가 흐른다
        did = real_repl(self, code, timeout_s, title)
        held = re.search(r'"holdMs": (\d+)', code)
        clock[0] += int(held.group(1)) / 1000 if held else 0
        return did

    monkeypatch.setattr(agent.subprocess, "Popen", popen)
    monkeypatch.setattr(agent.AsideMcp, "repl", repl)

    class Mcp:
        def __init__(self):
            self.clock, self.procs, self.fallback = clock, procs, []

        def __call__(self, mode: str, hold_s: float = 420, bin: str = "") -> dict:
            ctx = agent.Context(None, {"id": 1, "aside_profile": "p1"}, tmp_path, bin or f"{sys.executable} {path} {mode}")

            def aside_repl(code, timeout_s=120):
                self.fallback.append(code)
                assert all(p.poll() is not None for p in procs)  # 앞의 세션을 닫은 뒤에 새로 연다
                return aside_out({"stage": "qr_hold", "state": "timeout", "refreshes": 1, "switch": "", "was": {}})

            ctx.aside_repl = aside_repl
            self.tab = pdd_jobs.QrTab(ctx, hold_s, 3)
            out = self.tab.wait()
            assert all(p.poll() is not None for p in procs)  # 어느 때든 프로세스가 남지 않는다
            return out

        def steps(self) -> list:
            lines = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            return [line["step"] for line in lines if "step" in line]

    return Mcp()


def test_one_session_holds_tab_for_whole_time(mcp):
    """탭은 한 번만 열고, 120초를 넘겨 420초까지 같은 세션이 이어진다."""
    out = mcp("ok")
    assert out == {"state": "timeout", "refreshes": 0, "switch": "pressed", "hold": "ok", "expiry": ""}
    assert len(mcp.procs) == 1 and mcp.steps() == ["qr_open"] + ["qr_hold"] * 14 and mcp.clock[0] == 420 and not mcp.fallback


def test_one_failed_call_does_not_end_it(mcp):
    out = mcp("one_fails", 150)
    assert (out["state"], out["hold"]) == ("timeout", "ok") and mcp.steps().count("qr_open") == 1 and mcp.clock[0] >= 150


@pytest.mark.parametrize("mode,state,hold", [("in", "clear", "ok"), ("gone", "error", "tab_gone")])
def test_ends_when_logged_in_or_tab_is_gone(mcp, mode, state, hold):
    out = mcp(mode)
    assert (out["state"], out["hold"]) == (state, hold) and mcp.steps().count("qr_hold") == 3 and not mcp.fallback


@pytest.mark.parametrize("mode,hold,spent", [
    ("no_start", "start_failed", False), ("no_tool", "start_failed", False), ("mute", "start_failed", False),
    ("open_fails", "call_error", False), ("all_fail", "call_error", False), ("silent", "timeout", True), ("dies", "died", True)])
def test_falls_back_to_single_repl(mcp, monkeypatch, mode, hold, spent):
    """두 번 켜도 세션을 못 쓰면 까닭을 남기고 `aside repl` 한 번으로 새로 연다(120초 안에). 단추를 이미 눌렀으면 다시 켜지 않는다."""
    monkeypatch.setattr(agent, "MCP_START_S", 0.5 if mode == "mute" else 20)
    monkeypatch.setattr(pdd_jobs, "QR_CALL_S", 1 if mode == "silent" else 20)
    out = mcp(mode)
    assert (out["state"], out["hold"], out["refreshes"]) == ("timeout", hold, 1) and mcp.tab.opened_no == (2 if spent else 3)
    assert len(mcp.procs) == (1 if spent else 2) and out.get("hold_first") == (None if spent else hold)
    [code] = mcp.fallback
    params = json.loads(code[len("const P = "):code.index(";\n")])
    assert (params["open"], params["may"], params["spent"], params["maxRefresh"]) == (True, "all", spent, 3)
    assert params["holdMs"] <= 100_000 and params["switched"] == ("pressed" if spent else "")


def test_missing_aside_falls_back(mcp):
    assert mcp("", bin="no-such-aside-anywhere")["hold"] == "start_failed" and len(mcp.fallback) == 1


@pytest.mark.parametrize("mode,first,opens", [
    ("open_fails+ok", "call_error", 2), ("no_start+ok", "start_failed", 1), ("no_tool+ok", "start_failed", 1), ("dies_first+ok", "died", 2)])
def test_second_session_holds_for_the_rest(mcp, mode, first, opens):
    """단추를 누르기 전에 세션이 안 되면 한 번만 더 켜서 420초를 채운다(2026-12-31: 바쁠 때 처음 여는 것이 실패해 90초로 떨어졌다)."""
    out = mcp(mode)
    assert out == {"state": "timeout", "refreshes": 0, "switch": "pressed", "hold": "ok", "hold_first": first, "expiry": ""}
    assert len(mcp.procs) == 2 and mcp.steps().count("qr_open") == opens and not mcp.fallback
    assert mcp.clock[0] == 420 and (mcp.tab.own, mcp.tab.opened_no) == ("T1", 2)


@pytest.mark.parametrize("when", ["첫 세션을 닫을 때", "두 번째를 켤 때"])
def test_not_opened_again_while_stopping(mcp, tmp_path, monkeypatch, when):
    """작업이 그만두는 중이면 세션을 다시 켜지 않고, 켜는 사이에 그만두었으면 탭을 열지 않고 닫는다."""
    ctx = agent.Context(None, {"id": 1, "aside_profile": "p1"}, tmp_path, f"{sys.executable} {tmp_path / 'fake_mcp.py'} open_fails+ok")
    ctx.aside_repl = lambda *a, **k: pytest.fail("새로 열면 안 된다")
    real_start, real_close, made, held = ctx.aside_mcp, agent.AsideMcp.close, [], []
    ready = threading.Event()

    def start():
        made.append(real_start())
        if len(made) == 2:
            held[0].stop()
        return made[-1]

    def close(self):
        ready.wait(5)
        real_close(self)
        if when == "첫 세션을 닫을 때" and len(made) == 1:
            held[0]._stop.set()

    ctx.aside_mcp = start
    monkeypatch.setattr(agent.AsideMcp, "close", close)
    held.append(pdd_jobs.QrTab(ctx, 420, 3))
    ready.set()
    held[0].wait()
    assert len(made) == (1 if when == "첫 세션을 닫을 때" else 2) and mcp.steps() == ["qr_open"]
    assert all(p.poll() is not None for p in mcp.procs)


def test_process_that_ignores_closed_stdin_is_killed(mcp, monkeypatch):
    monkeypatch.setattr(agent, "MCP_CLOSE_S", 0.3)
    assert mcp("stubborn", 60)["hold"] == "ok"


def test_stop_ends_running_call(mcp, tmp_path, monkeypatch):
    """작업이 도중에 끝나면 대답을 기다리지 않고 닫는다. 새로 열지도 않는다."""
    ctx = agent.Context(None, {"id": 1, "aside_profile": "p1"}, tmp_path, f"{sys.executable} {tmp_path / 'fake_mcp.py'} silent")
    ctx.aside_repl = lambda *a, **k: pytest.fail("새로 열면 안 된다")
    held = pdd_jobs.QrTab(ctx, 420, 3)
    while mcp.steps().count("qr_hold") < 2:
        time.sleep(0.02)
    began = time.monotonic()
    held.stop()
    held.wait()
    assert time.monotonic() - began < 5 and all(p.poll() is not None for p in mcp.procs)


def test_killed_connector_leaves_no_process(tmp_path):
    """연결기가 강제로 꺼지면(배포) stdin이 닫히고, `aside mcp`가 그것을 보고 끝난다. 부르는 도중이어도."""
    path, log = tmp_path / "fake_mcp.py", tmp_path / "mcp.log"
    path.write_text(FAKE_MCP, encoding="utf-8")
    code = (f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import agent; from pathlib import Path\n"
            f"s = agent.Context(None, {{'aside_profile': 'p1'}}, Path({str(tmp_path)!r}), {f'{sys.executable} {path} silent'!r}).aside_mcp()\n"
            "for _ in range(2): print('held', s.repl('// step: qr_hold', 60)[0], flush=True)")
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, env={**os.environ, "FAKE_MCP_LOG": str(log)})
    assert parent.stdout.readline().strip() == b"held ok"
    while log.read_text().count("qr_hold") < 2:
        time.sleep(0.02)
    parent.kill()
    parent.wait()
    parent.stdout.close()
    until = time.monotonic() + 10
    while '"end"' not in log.read_text() and time.monotonic() < until:
        time.sleep(0.05)
    assert '"end"' in log.read_text()


def test_nothing_from_aside_is_kept(mcp, capsys):
    out = mcp("all_fail")
    printed = capsys.readouterr()
    for text in (json.dumps(out), printed.out, printed.err):
        assert "SECRET" not in text and "token" not in text
    assert set(qr_login.WHY["hold"]) == set(pdd_jobs.QR_HOLDS)


# ---------------------------------------------------------------- 나눠 불러도 누르는 횟수는 그대로


def losing(monkeypatch, view: dict, may: str, did: str) -> Browser:
    """누르라고 한 부르기의 대답을 처음 한 번 잃는다(누르기는 했다)."""
    fake_clock(monkeypatch)
    browser = Browser(monkeypatch, view)
    real, lost = browser.hold, []

    def answer(step, code):
        out = real(step, code)
        if f'"may": "{may}"' in code and not lost:
            lost.append(1)
            return did, ""
        return out

    browser.hold = answer
    return browser


@needs_node
@pytest.mark.parametrize("did", ["died", "timeout", "call_error"])
def test_button_is_pressed_once_even_if_answer_is_lost(monkeypatch, did):
    """누른 뒤 대답을 잃어도, 새로 연 탭에서도 다시 누르지 않는다. 새 탭에서 할 것이 없으면 바로 끝낸다."""
    browser = losing(monkeypatch, chooser(), "switch", did)
    out = pdd_jobs.QrTab(context(), 100, 3).wait()
    assert browser.clicks == ["Sign in with QR code"]
    assert (out["hold"], out["state"]) == (("ok", "timeout") if did == "call_error" else (did, "error"))


@needs_node
@pytest.mark.parametrize("did", ["died", "call_error"])
def test_three_refreshes_even_if_answer_is_lost(monkeypatch, did):
    browser = losing(monkeypatch, tab("二维码已失效", QR, el("a", text="点击刷新")), "refresh", did)
    out = pdd_jobs.QrTab(context(), 200, 3).wait()
    assert len(browser.clicks) == 3 == out["refreshes"] and out["state"] == "expired"


@needs_node
def test_fallback_opens_and_presses_like_before(monkeypatch):
    fake_clock(monkeypatch)
    browser = Browser(monkeypatch, chooser(after={"text": GUIDE, "els": [LOGO, QR]}))
    monkeypatch.setattr(agent.Context, "aside_mcp", lambda ctx: None)
    out = pdd_jobs.QrTab(context(), 100, 3).wait()
    assert browser.clicks == ["Sign in with QR code"] and (out["switch"], out["hold"]) == ("pressed", "start_failed")


@needs_node
def test_hold_ends_soon_after_login(monkeypatch):
    """로그인되면 420초도, 한 번에 붙잡는 30초도 채우지 않는다."""
    clock = fake_clock(monkeypatch)
    Browser(monkeypatch, tab("个人中心", url=HOME))
    assert pdd_jobs.QrTab(context(), 420, 3).wait()["state"] == "clear" and clock[0] <= 6


@needs_node
def test_closed_tab_is_noticed(monkeypatch):
    fake_clock(monkeypatch)
    browser = Browser(monkeypatch, tab("扫码登录", QR))
    real = browser.node
    browser.node = lambda code, tabs, *a: real(code, tabs if browser.steps.count("qr_hold") < 3 else [], *a)
    out = pdd_jobs.QrTab(context(), 420, 3).wait()
    assert (out["state"], out["hold"]) == ("error", "tab_gone") and browser.steps.count("qr_hold") == 3


@needs_node
def test_own_tab_is_only_a_new_pdd_tab(monkeypatch):
    """여는 사이에 사람이 다른 탭을 열어도 연결기가 연 탭과 헷갈리지 않는다."""
    browser = Browser(monkeypatch, None)
    old, mine, news = ({**tab("x", url=url), "targetId": name} for name, url in (
        ("OLD", LOGIN), ("MINE", LOGIN), ("NEWS", "https://example.com/")))
    for after, own in (([old, mine, news], "MINE"), ([old, news], ""), ([old, mine, {**mine, "targetId": "M2"}], "")):
        code = pdd_jobs._look_script(pdd_jobs._QR_OPEN_JS, url=HOME, hosts=list(pdd_jobs.PDD_HOSTS))
        code = f"const real = {json.dumps(after)};\nlet n = 0;\nconst all = listBrowserTabs;\n{{ const listBrowserTabs = async () => n++ ? real : all();\n{code} }}"
        assert pdd_jobs.stage_lines(browser.node(code, [old], mine)[0], "qr_open")["own"] == own


# ---------------------------------------------------------------- 작업이 끝나는 여러 길


def test_error_in_job_closes_session(monkeypatch):
    """작업 코드에서 오류가 나거나 연결기를 끄면, 붙잡는 것이 끝나기를 기다리지 않고 세션을 닫는다."""
    laptop = Laptop(monkeypatch, opened=lambda t: QR_VIEW)
    close, looks = Session.close, []
    monkeypatch.setattr(Session, "close", lambda self: (laptop.released.set(), close(self)))
    late = threading.Timer(5, laptop.released.set)  # 닫지 않으면 여기까지 걸린다
    late.start()
    began = time.monotonic()

    def broken(*a, **k):
        looks.append(1)
        if len(looks) > 1:
            raise KeyboardInterrupt
        return {"state": "no_tab", "tabs": []}

    monkeypatch.setattr(pdd_jobs, "qr_look", broken)
    with pytest.raises(KeyboardInterrupt):
        pdd_jobs.run_qr_login({"id": 1}, context())
    late.cancel()
    assert Session.opened == Session.closed == 1 and time.monotonic() - began < 4


@needs_node
def test_job_ended_on_server_stops_holding(client, user, monkeypatch):
    """서버에서 작업이 끝났으면(409) 더 붙잡지 않는다."""
    set_profile("mom")
    laptop = Laptop(monkeypatch, opened=lambda t: QR_VIEW)
    close = Session.close
    monkeypatch.setattr(Session, "close", lambda self: (laptop.released.set(), close(self)))
    ctx = context()
    ctx.api = ServerApi(client)
    out = pdd_jobs.run_qr_login({"id": add_job("pdd_qr_login", "needs_check")}, ctx)
    assert out.result["state"] == "gone" and laptop.clock[0] < 10


@needs_node
def test_qr_of_reopened_tab_replaces_dead_one(monkeypatch):
    """세션이 도중에 죽으면 앞의 QR을 바로 내리고, 새로 연 탭의 QR을 보인다. 새 탭을 사람이 연 탭으로 보지 않는다."""
    laptop = Laptop(monkeypatch)
    laptop.names = ["FIRST"]

    def tabs(_step):
        return [{**tab("扫码登录", {**QR, "data": laptop.names[-1] * 9}), "targetId": laptop.names[-1]}] if laptop.is_open.is_set() else []

    laptop.scene = tabs
    real_hold, real_run = laptop.hold, laptop.run

    def dies(step, code):
        out = real_hold(step, code)
        return ("ok", out[1].replace("OPENED", "FIRST")) if step == "qr_open" else ("died", "")

    def run(code):
        if "// step: qr_hold" not in code:
            return real_run(code)
        laptop.names.append("SECOND")
        until = laptop.clock[0] + 90
        while laptop.clock[0] < until:
            time.sleep(0.005)
        return aside_out({"stage": "qr_hold", "state": "timeout", "refreshes": 0, "switch": "", "was": {}})

    laptop.hold, laptop.run = dies, run
    out, sent, images = go(laptop)
    assert images[-1] == b64(PNG + b"SECOND" * 9) and out.result["hold"] == "died" and out.result["tab"] == "opened"
    if len(images) == 2:
        first, second = (i for i, b in enumerate(sent) if b.get("image"))
        assert "loading" in [b["state"] for b in sent[first:second]]


# ---------------------------------------------------------------- 어느 그림을 보내는가

WHITE = "WHITE"


@needs_node
@pytest.mark.parametrize("view,image,shots", [
    ({**QR, "data": "REAL", "shot": WHITE}, "REAL", 0),                     # 실제: 화면을 찍으면 하얗다. 찍지 않는다
    ({**QR, "data": WHITE, "shot": "REAL"}, "REAL", 1),
    ({**QR, "shot": "REAL"}, "REAL", 1),                                    # 페이지에서 못 뽑는다(다른 도메인 그림)
    ({**QR, "data": WHITE, "shot": WHITE}, None, 1),
    (el("canvas", data="REAL", shot=WHITE), "REAL", 0),                     # 이름이 없는 그림도 같다
])
def test_picture_from_page_comes_first(monkeypatch, view, image, shots):
    browser = Browser(monkeypatch, tab("Scan the QR code", view))
    out = pdd_jobs.qr_look(context())
    assert out["kind"] == "qr" and out.get("image") == (b64(PNG + image.encode()) if image else None) and browser.shots == shots


@needs_node
def test_picture_inside_named_box(monkeypatch):
    """이름이 감싼 요소에만 있으면 그 안의 canvas에서 뽑는다."""
    box = el("div", cls="qrcode-box", id="box")
    browser = Browser(monkeypatch, tab("Scan the QR code", box, el("img", up="box", size=30), el("canvas", up="box", data="REAL"), shot=WHITE))
    out = pdd_jobs.qr_look(context())
    assert out["image"] == b64(PNG + b"REAL") and browser.shots == 0


@needs_node
@pytest.mark.parametrize("view", [
    failed_view(faint="named"), tab("二维码已失效", QR), tab("QR code has expired", QR), tab("扫码登录 拖动滑块完成拼图", QR)])
def test_words_are_read_before_picture(monkeypatch, view):
    """흐린 QR도 페이지에서 뽑으면 진하다. 글로 먼저 걸러 그림은 뽑지도 찍지도 않는다."""
    view["els"] = [{**e, "data": "DARK-AND-FINE"} if "qrcode" in e.get("cls", "") else e for e in view["els"]]
    browser = Browser(monkeypatch, view)
    assert "image" not in pdd_jobs.qr_look(context()) and browser.shots == 0


# ---------------------------------------------------------------- 하얀 그림, 같은 QR, 다른 QR: 서버와 이어서


def marks(n: int, wrong: int = 0) -> str:
    bits = int(hashlib.sha256(str(n).encode()).hexdigest() * 3, 16)
    return f"25:{bits ^ ((1 << wrong) - 1):0192x}"


def qr(n: int, take: int = 0, wrong: int = 0) -> dict:
    """n번 QR을 take번째로 찍은 것(찍을 때마다 파일이 조금 다르다)."""
    return {"kind": "qr", "image": b64(PNG + f"QR-{n}-{take}".encode()), "marks": marks(n, wrong)}


BLANK = {"kind": "qr", "qr_by": "named"}  # QR은 있는데 그림이 QR 모양이 아니다


@pytest.fixture
def phone(client, user, monkeypatch):
    """연결기의 QrRelay → 서버 → 휴대폰 화면이 받는 값. 셋이 같은 가짜 시계를 쓴다."""
    clock = fake_clock(monkeypatch)
    monkeypatch.setattr(qr_login, "_now", lambda: clock[0])
    make_user("son", is_admin=True)
    set_profile("mom")
    login(client, "son")

    class Phone:
        def __init__(self):
            self.clock, self.sent, self.job = clock, [], add_job("pdd_qr_login", "running")
            ctx = context()
            ctx.api = self
            self.server = ServerApi(client)
            self.relay = pdd_jobs.QrRelay(ctx, {"id": self.job}, pdd_jobs.QR_LOGIN_S)

        def json(self, method, path, body=None):
            self.sent.append(body)
            return self.server.json(method, path, body)

        def show(self, seen: dict, wait: float = 3) -> dict:
            clock[0] += wait
            self.relay.show(seen)
            return self.view()

        def view(self) -> dict:
            return client.get("/api/pdd-login").json()

        def image(self) -> int:
            return client.get("/api/pdd-login/image").status_code

    return Phone()


def test_same_qr_keeps_number_and_time_only_goes_down(phone, client):
    """같은 QR을 다시 받아도, [QR 보기]를 다시 눌러도 55초에서 줄기만 한다. 지나면 그림을 내주지 않고 새 그림을 기다린다."""
    lefts, take = [], 0
    while phone.clock[0] < 3 + qr_login.IMAGE_SECONDS - 3:
        take += 1
        view = phone.show(BLANK if take % 3 == 2 else qr(1, take, wrong=take % 3))
        assert (view["state"], view["image_no"]) == ("qr", 1) and phone.image() == 200
        lefts.append(view["image_left"])
    assert lefts[0] == qr_login.IMAGE_SECONDS == 55 and all(a - b == 3 for a, b in zip(lefts, lefts[1:])) and lefts[-1] <= 4
    assert sum("image" in b for b in phone.sent) == 1 and {b["state"] for b in phone.sent} == {"qr"}
    for _ in range(5):
        client.post("/api/pdd-login")
        view = phone.show(qr(1, take))
        assert (view["state"], view["image_id"], view["image_left"]) == ("qr", "", 0) and phone.image() == 404
    view = phone.show(qr(2))
    assert (view["image_no"], view["image_left"]) == (2, 55) and phone.image() == 200


def test_picture_time_is_not_longer_than_the_job(phone):
    """작업이 20초 뒤에 끝나면 새 그림도 20초만 쓸 수 있다."""
    phone.clock[0] = pdd_jobs.QR_LOGIN_S - 23
    view = phone.show(qr(1))
    assert view["image_left"] == view["left"] == 20


def test_other_qr_gets_new_number(phone):
    assert [phone.show(q)["image_no"] for q in (qr(1), qr(1, 2), BLANK, qr(2), qr(2, 2), qr(1, 3))] == [1, 1, 1, 2, 2, 3]
    assert phone.image() == 200


def test_same_number_when_server_asks_again(phone):
    """사이에 다른 화면이 끼어 그림을 지우고 다시 받아도 같은 QR이면 번호가 그대로다."""
    phone.show(qr(1))
    assert phone.show({"kind": "sms"})["state"] == "loading" and phone.image() == 404
    assert phone.show(qr(1, 2))["image_no"] == 1 and phone.image() == 200


def test_waiting_for_new_picture_ends_when_news_stops(phone, client):
    """소식이 끊겨도 그림은 55초에 지운다. 새 그림을 기다린다고 하는 것도 끝이 있고, 사람이 다시 누르면 다시 기다린다."""
    phone.show(qr(1))
    phone.clock[0] += qr_login.IMAGE_SECONDS - 1
    assert phone.image() == 200
    phone.clock[0] += 2
    assert phone.image() == 404 and phone.view()["state"] == "qr"
    phone.clock[0] += qr_login.NEWS_SECONDS
    assert phone.view()["state"] == "expired"
    assert client.post("/api/pdd-login").json()["state"] == "qr" and phone.image() == 404
    assert phone.show(qr(2))["image_no"] == 2 and phone.image() == 200


def test_long_blank_is_not_counted_as_alive(phone):
    """하얗게만 찍히는 것이 1분을 넘으면 살아 있다고 하지 않는다. '못 찾았다'고도 하지 않는다."""
    phone.show(qr(1))
    while phone.clock[0] < 3 + pdd_jobs.QR_UNSURE_S + qr_login.NEWS_SECONDS + 5:
        assert phone.show(BLANK)["state"] in ("qr", "expired")
    assert phone.image() == 404 and {b["state"] for b in phone.sent} == {"qr"} and len(phone.sent) <= 21


def test_blank_from_the_start_says_not_found(phone):
    states = [phone.show(BLANK)["state"] for _ in range(4)]
    assert states[-1] == "manual" and phone.view()["seen"] == "unknown" and phone.image() == 404


def test_one_unread_look_keeps_picture(phone):
    phone.show(qr(1))
    assert phone.show({"kind": "unknown", "unread": True})["state"] == "qr"
    assert phone.show({"kind": "unknown"})["state"] == "qr"           # 아직 두 번째다
    assert phone.show({"kind": "unknown"})["state"] == "manual"


def test_marks_and_name_stay_in_memory(phone, capsys):
    phone.show(qr(1))
    assert all("marks" not in b and marks(1) not in json.dumps(b) for b in phone.sent)
    assert marks(1) not in repr(qr_login._slot) and qr_login._slot.qr_id not in marks(1)
    assert marks(1) not in capsys.readouterr().out


def test_old_connector_still_works(phone, client):
    """이름(qr_id)을 안 보내는 옛 연결기의 그림은 전처럼 받을 때마다 새 번호다."""
    for n in (1, 2):
        client.post(f"/api/agent/pdd-login/{phone.job}", headers=AGENT, json={"state": "qr", "left": 100, "image": qr(1)["image"]})
        assert phone.view()["image_no"] == n


# ---------------------------------------------------------------- 진짜 QR 무늬로: 무엇이 QR이고 무엇이 같은 QR인가

# https://example.com/fake-login?... 을 담은 QR(한 변의 칸 수, 칸을 이어 붙인 16진수). segno로 한 번 만들어 적어 둔 것이다
CODES = {
    "작은 것": (33, "1fd39fa7f8294a920dd3864176eb2a1abb747c9b5d820210a0ff55555fc0329a4016e61e94b007abd369bcd60dec839ca252de1263abb4"
        "b8a9b76126ec531e7e21b99353a5adce91d47edd71be71daf1f60d23864e5c1cd4c3320699c677f8d52a2ca532c8ac7f000fdd18d7f794"
        "dd420abe763f74aeabf6ba946016dd5d00382081faff3fd4be81c"),
    "글자 하나 다름": (33, "1fc39fa7f824fc4a0dd5ebf576eb0a1abb75ba405d82ffa620ff55555fc024412017cba847c887abd36a590d605be72a793f474263ab71"
        "cbc40185dc333e965e25b985cac81b1b030f136f70be71d8238bbbf91cd531aae4e93206c363c123ab734113f6e8ac7f000a6bc8bff2c9"
        "6d5a0bae763f750071fbbaf1d6cddd550038209521929fdb085aa"),
    "큰 것": (49, "1fd9e5b6db17f82e9c1f29fa0dd51b7ac3cd76eafadd2414bb743c77fca05d82cb6a2b2e20ff555555555fc007618e0d2019c44f7e1782"
        "fb5272dbe5368fb286a0a7c6b162f60d60a36bbddc73a1b55c643be736d36d03ba86ce253d12069e571c00d2d44f3adb41371172936db6"
        "099e395ce38243f06bcc702cb90582936d515dc9de39af426d57e06bf6a57e2223608f94e2d35f4f569f35318872a2f438af7c06bf6b0f"
        "e2c5924478f59f84fc79e9b577a93be3b69e6961ddb626cdc9020f8ec60d10d5fa4fdadb5e0b01f2d96dbeebdd71ee6b0601d7cdb8667d"
        "b8fdf295afb4372d8e3b9f93ca23124aea81c41c6561860d149c614f7e179f100df2a3e538eff10695a7c5420a5618e7fe2b759c77e1bd"
        "f4ba33e4b712445d0e852ea579e0a29f171c24dfd54fbedb613"),
    "큰 것 글자 하나 다름": (49, "1fd9e5b6db17f8289c1f29fa0dd41b7ac3cd76ea1add2414bb74ac77fca05d82cb6a2b2e20ff555555555fc005618e0d2019c44f7e1782"
        "fb5a72c3e5368fb886a0a7c6b262760d60a36a7d0c73a1b55c4423e736d36d13b686ce253d1d409e571c00d2644f3adb41375172936db6"
        "09d9395ce38243f06bcc702cb82592936d515d599639af426d57e46bf6a57e2e25608f94e2d35f4f569f35318872a2f438a97d06bf6b0f"
        "e3c4124478f59eafec79e9b57748ebe3b69e6965d5b626cdc90c298ec60d10d5fa4fdadb5e0b01f2d96dbeefdf71ee6b0602d74db8667d"
        "b81d3295afb43729ee3b9f93ca23524aea81c41c6561860d149c614f7e179f100df2a3e538eff00695a7c5420b5618e7fe2b759c77e1bd"
        "f4ba73e4b712445d0e852ea579e0a29f171c24dfd54fbedb613"),
}

# 그림 대신 [너비, 높이, 밝기...]를 쓰는 가짜 createImageBitmap과 canvas
MARKS_JS = r"""
const { images, code } = JSON.parse(require("fs").readFileSync(0, "utf8"));
let now = null;
globalThis.createImageBitmap = async (blob) => {
  const b = Buffer.from(await blob.arrayBuffer());
  return (now = { width: b.readUInt16BE(0), height: b.readUInt16BE(2), light: b.subarray(4) });
};
globalThis.document = { createElement: () => ({ getContext: () => ({ fillRect() {}, drawImage() {}, getImageData: () => ({
  data: Uint8ClampedArray.from({ length: now.light.length * 4 }, (_, i) => (i % 4 === 3 ? 255 : now.light[i >> 2])) }) }) }) };
(async () => {
  const qrMarks = new Function(code + "\nreturn qrMarks;")();
  const out = [];
  for (const image of images) out.push(await qrMarks(image));
  console.log(JSON.stringify(out));
})();
"""


def draw(name: str, unit: float = 6, margin: float = 2, shift: float = 0, logo: float = 0, dark: int = 0, blur: bool = False) -> str:
    """CODES의 QR을 그린 그림. unit은 한 칸의 크기(px), logo는 가운데 로고의 크기(변의 비율)."""
    size, bits = CODES[name]
    cells = f"{int(bits, 16):0{size * size}b}"
    side = round((size + margin * 2) * unit)

    def at(x: int, y: int) -> int:
        c, r = ((v + 0.5 + shift) / unit - margin for v in (x, y))
        if logo and abs(c - size / 2) < logo * size / 2 and abs(r - size / 2) < logo * size / 2:
            return 120 + (x * 7 + y * 3) % 60
        return dark if 0 <= c < size and 0 <= r < size and cells[int(r) * size + int(c)] == "1" else 255

    px = [[at(x, y) for x in range(side)] for y in range(side)]
    if blur:
        px = [[(px[y][x] * 2 + px[y][max(0, x - 1)] + px[max(0, y - 1)][x]) // 4 for x in range(side)] for y in range(side)]
    return b64(side.to_bytes(2, "big") * 2 + bytes(v for row in px for v in row))


def read_marks(*images: str) -> list[str]:
    source = pdd_jobs._LOOK_JS
    code = source[source.index("const qrMarks"):source.index("// 보낼 QR {image, marks}")]
    done = subprocess.run([NODE, "-e", MARKS_JS], capture_output=True, encoding="utf-8", timeout=60,
                          input=json.dumps({"images": images, "code": code}))
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
@pytest.mark.parametrize("name", ["작은 것", "큰 것"])
def test_real_qr_passes_and_is_the_same_however_taken(name):
    plain, *others = read_marks(
        draw(name), draw(name, logo=0.2), draw(name, logo=0.3), draw(name, unit=4.3, shift=0.4), draw(name, margin=0),
        draw(name, unit=3, blur=True), draw(name, unit=2.6), draw(name, dark=70), draw(name, unit=11, margin=5))
    assert plain.startswith(f"{CODES[name][0]}:")
    assert [pdd_jobs.same_qr(plain, other) for other in others] == [True] * len(others)


@needs_node
def test_one_letter_makes_another_qr():
    a, b, c, d = read_marks(*(draw(name) for name in CODES))
    assert not any(pdd_jobs.same_qr(x, y) for x, y in ((a, b), (c, d), (a, c)))


@needs_node
def test_white_and_logo_are_not_qr():
    white = b64((200).to_bytes(2, "big") * 2 + bytes([255]) * 40000)
    stripes = b64((200).to_bytes(2, "big") * 2 + bytes(0 if x // 9 % 2 else 255 for _ in range(200) for x in range(200)))
    faint = draw("작은 것", dark=200)  # 흐리게 찍힌 것
    assert read_marks(white, stripes, faint) == ["", "", ""]


def test_marks_that_could_not_be_read_are_compared_by_picture():
    assert pdd_jobs.same_qr("ab", "ab") and not pdd_jobs.same_qr("ab", "ac") and not pdd_jobs.same_qr(marks(1), "ab")
    assert pdd_jobs.same_qr(marks(1), marks(1, wrong=6)) and not pdd_jobs.same_qr(marks(1), marks(1, wrong=7))
