"""60초마다 만료되는 가짜 로그인 화면으로 연결기 → 서버 → 휴대폰 화면 API를 420초 동안 이어 본다(이슈 #85).

연결기의 브라우저 코드는 Node로 그대로 돌린다. 셋이 같은 가짜 시계를 쓰므로 빠르게 끝난다. 실제 Aside·핀둬둬·QR은 쓰지 않는다.
"""

import json
import re
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agent import qr_login
from app.main import app
from tests.conftest import login, make_user
from tests.test_agent_hold import seen
from tests.test_pdd_jobs import agent, pdd_jobs
from tests.test_pdd_pick import AGENT, set_profile
from tests.test_qr_login import (GUIDE, HOME, LOGO, PNG, QR, REFRESH, Browser, ServerApi, add_job, all_jobs, aside_out, b64,
                                 context, fake_clock, failed_view, fresh, needs_node, said, send, serve, tab, told)  # noqa: F401

STATE, IMAGE = "/api/pdd-login", "/api/pdd-login/image"
LIVES_S = 60


class Minute(Browser):
    """QR이 LIVES_S초만 사는 화면과, 2~3초마다 묻는 휴대폰. looking(초)가 거짓이면 휴대폰은 묻지 않는다(가려짐).
    붙잡기(qr-hold 스레드)는 Node로 바로 끝까지 돌려 언제 무엇을 눌렀는지 안 뒤, 시계가 거기까지 가기를 기다렸다가 답한다."""

    def __init__(self, monkeypatch, phone, looking=lambda t: True, login_at=10**9, buttons=(REFRESH,), loads=True):
        self.phone, self.looking, self.login_at, self.buttons, self.loads = phone, looking, login_at, buttons, loads
        self.clock = fake_clock(monkeypatch)
        monkeypatch.setattr(qr_login, "_now", lambda: self.clock[0])
        monkeypatch.setattr(pdd_jobs, "time", SimpleNamespace(sleep=self.sleep))
        super().__init__(monkeypatch, lambda step: self.page() if self.births else None)
        self.births: list[float] = []  # 새 QR이 나온 때
        self.views: list[tuple] = []   # 휴대폰이 받은 (때, 상태, 그림 응답)
        self.ready = threading.Event()

    def live(self, n: int) -> dict:
        return tab(GUIDE, LOGO, {**QR, "y": 300, "data": f"QR-{n}"})

    def page(self) -> dict:
        t = self.clock[0]
        if t >= self.login_at:
            return tab("个人中心", url=HOME)
        births = [b for b in self.births if b <= t]
        return self.live(len(births)) if self.loads and t < births[-1] + LIVES_S else failed_view(*self.buttons)

    def sleep(self, s: float) -> None:
        if threading.current_thread().name == "qr-hold":
            return
        while not self.ready.is_set() and any(t.name == "qr-hold" for t in threading.enumerate()):
            time.sleep(0.001)
        self.clock[0] += s
        if self.looking(self.clock[0]):
            view = self.phone.get(STATE).json()
            self.views.append((self.clock[0], view, self.phone.get(IMAGE)))

    def hold(self, step: str, code: str):
        self.ready.clear()
        self.steps.append(step)
        if step == "qr_open":
            self.births.append(self.clock[0])
            return said(stage=step, own="T1")
        began, page = self.clock[0], self.page()
        if page["url"] != HOME:
            into = tab("个人中心", url=HOME)
            dies = self.births[-1] + LIVES_S if "QR code failed" not in page["text"] else 10**9
            page["life"] = (min(dies, self.login_at) - began) * 1000
            page["dead"] = into if self.login_at <= dies else failed_view(*self.buttons)
            after = self.live(len(self.births) + 1)
            fresh_page = {**({"text": after["text"], "els": after["els"]} if self.loads else {}), "life": LIVES_S * 1000}
            fresh_page["dead"] = failed_view(*self.buttons)
            for one in (page, page["dead"]):
                one["after"] = fresh_page
        text, end = self.node(code, [page], None, page)
        self.births += [began + at / 1000 for at in end["at"]]
        until = began + end["ms"] / 1000
        self.ready.set()
        while self.clock[0] < until:
            time.sleep(0.001)
        self.ready.clear()
        return "ok", text

    def run(self, code: str):
        if "// step: login_check" in code:
            self.steps.append("login_check")
            return aside_out({"stage": "login_check", "state": "ok" if self.clock[0] >= self.login_at else "login",
                              "host": "mobile.pinduoduo.com"})
        return super().run(code)

    def shown(self) -> list[tuple]:
        """그림이 보인 때와 번호, 남은 시간."""
        return [(t, v["image_no"], v["image_left"]) for t, v, _ in self.views if v["image_left"] > 0]


@pytest.fixture
def mom(client, user, told):
    make_user("son", is_admin=True)
    set_profile("mom", "p-mom")
    set_profile("son", "p-son")
    login(client, "mom")
    seen("pdd", "login")
    told.clear()  # 풀렸다는 알림은 여기서 보지 않는다
    assert client.post(STATE).status_code == 200
    return client


@pytest.fixture
def connector():
    with TestClient(app) as c:
        yield c


def ended() -> dict:
    return json.loads(all_jobs("pdd_qr_login")[0].result)


@needs_node
def test_new_picture_every_minute_for_420_seconds(mom, connector, told, monkeypatch):
    page = Minute(monkeypatch, mom)
    serve(connector)
    shown = page.shown()
    numbers = [no for _, no, _ in shown]
    assert sorted(set(numbers)) == list(range(1, max(numbers) + 1)) and 6 <= max(numbers) <= 7 and numbers == sorted(numbers)
    assert page.clicks == ["Refresh"] * (len(page.births) - 1) and len(page.clicks) <= 7
    assert all(LIVES_S <= b - a <= LIVES_S + 10 for a, b in zip(page.births, page.births[1:]))
    for t, view, image in page.views:
        assert (image.status_code == 200) == (view["image_left"] > 0 or view["image_id"] != "")  # 시간이 지난 그림은 안 나간다
        if image.status_code == 200:
            assert image.content == PNG + f"QR-{view['image_no']}".encode()
    for no in set(numbers):
        lefts = [(t, left) for t, n, left in shown if n == no]
        assert lefts[0][1] <= 55 and lefts[-1][0] - lefts[0][0] <= 55
        assert all(b[1] - a[1] == a[0] - b[0] for a, b in zip(lefts, lefts[1:]))  # 1초에 1씩만 줄어든다
        assert no == 7 or lefts[0][1] >= 50  # 새 그림은 [이미지 저장]을 누를 만큼 남아 있다
    # 그림 사이에는 끝났다고 하지 않고 새 그림을 기다린다
    first, last = shown[0][0], shown[-1][0]
    assert {v["state"] for t, v, _ in page.views if first <= t <= last} <= {"qr", "loading"}
    result = ended()
    assert result["state"] == "timeout" and result.get("expiry") in (None, "expired") and result["refreshes"] == len(page.clicks)
    view = mom.get(STATE).json()
    assert (view["state"], view["can_start"], view["told"]) == ("expired", True, False) and told == []
    assert login(mom, "son").get(STATE).json()["state"] == "expired"


@needs_node
def test_nobody_looking_means_no_press_and_no_alarm(mom, connector, told, monkeypatch):
    """마지막으로 본 뒤 2분이 지나면 새로 고치지 않고 끝낸다."""
    page = Minute(monkeypatch, mom, looking=lambda t: t <= 20)
    serve(connector)
    assert all(at <= 20 + qr_login.WATCH_SECONDS + pdd_jobs.QR_POLL_S for at in page.births) and page.clock[0] < 200
    assert (ended()["state"], ended()["expiry"], ended()["seen"]) == ("expired", "unwatched", "qr")
    assert all_jobs("pdd_qr_login")[0].message == "시간이 끝났어요. [QR 보기]를 다시 눌러 주세요."
    view = mom.get(STATE).json()
    assert (view["state"], view["can_start"], view["told"]) == ("expired", True, False) and told == []
    assert login(mom, "son").get(STATE).json()["state"] == "expired"


@needs_node
def test_save_and_90_seconds_in_the_app_goes_on(mom, connector, told, monkeypatch):
    """저장하고 90초 가려진 동안에도 새 그림으로 이어지고, 승인되면 바로 '확인하는 중'이 된다."""
    page = Minute(monkeypatch, mom, looking=lambda t: not 40 < t < 130, login_at=150)
    serve(connector)
    assert ended()["state"] == "ok" and told == []
    back = next(v for t, v, _ in page.views if t >= 130)
    assert back["state"] == "qr" and len(page.births) == 3
    after = [v["state"] for t, v, _ in page.views if t >= page.login_at + 2 * pdd_jobs.QR_POLL_S]
    assert set(after) <= {"loading", "ok"} and page.clock[0] < 170


@needs_node
@pytest.mark.parametrize("loads,buttons,state,expiry,mom_sees", [
    (False, (REFRESH,), "expired", "failed", "failed"),   # 한 번도 안 나왔다: 못 불러왔다
    (True, (), "expired", "expired", "expired")])         # 나온 뒤 새로 고칠 단추가 없다: 시간이 끝났다
def test_never_loaded_is_told_apart_from_time_over(mom, connector, told, monkeypatch, loads, buttons, state, expiry, mom_sees):
    page = Minute(monkeypatch, mom, loads=loads, buttons=buttons)
    serve(connector)
    assert (ended()["state"], ended()["expiry"]) == (state, expiry) and len(page.clicks) == (0 if loads else 7)
    view = mom.get(STATE).json()
    assert view["state"] == mom_sees and view["told"] is (not loads) and len(told) == (not loads)
    message = login(mom, "son").get(STATE).json()["message"]
    assert message == ("시간이 끝났어요. [QR 보기]를 다시 눌러 주세요." if loads else "QR을 불러오지 못했어요. 잠시 뒤 다시 눌러 주세요.")


# ---------------------------------------------------------------- 누가 보고 있는가


def watching(connector, job_id: int) -> bool:
    return send(connector, job_id).json()["watching"]


def test_who_counts_as_watching(client, user, connector, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(qr_login, "_now", lambda: now[0])
    make_user("son", is_admin=True)
    make_user("aunt")
    for name in ("mom", "aunt"):
        set_profile(name, f"p-{name}")
    job_id = add_job("pdd_qr_login", "running")
    login(client, "aunt")
    client.get(STATE)
    assert client.post(STATE).status_code == 400 and watching(connector, job_id) is False  # 그 QR을 볼 수 없는 사람
    for name, method in (("mom", "GET"), ("son", "GET"), ("mom", "POST")):
        login(client, name)
        client.request(method, STATE)
        now[0] += qr_login.WATCH_SECONDS
        assert watching(connector, job_id) is True
        now[0] += 1
        assert watching(connector, job_id) is False
    assert client.post(f"/api/agent/pdd-login/{job_id}", json={"state": "closed"}, headers=AGENT).json()["watching"] is False


@pytest.mark.parametrize("reply,may", [({"ok": True}, True), ({"watching": True}, True), ({"watching": False}, False)])
def test_person_tab_is_not_refreshed_when_nobody_looks(monkeypatch, reply, may):
    """사람이 연 탭도 같다. watching을 안 보내는 옛 서버면 보는 중으로 본다."""
    fake_clock(monkeypatch)
    ctx = context()
    ctx.api = SimpleNamespace(json=lambda *a: reply)
    steps = []

    def repl(self, code, timeout_s=120):
        step = re.search(r"// step: (\w+)", code).group(1)
        steps.append(step)
        return aside_out({"stage": step, "did": "pressed"} if step == "qr_refresh" else
                         {"stage": step, "state": "blocked", "kind": "qr", "expired": True, "expiry": "failed", "qr_by": "named", "target": "T1", "tab": "existing"})

    monkeypatch.setattr(agent.Context, "aside_repl", repl)
    out = pdd_jobs.run_qr_login({"id": 1}, ctx).result
    assert steps.count("qr_refresh") == (7 if may else 0) and out["state"] == "expired"
    assert out["expiry"] == ("failed" if may else "unwatched")


@needs_node
def test_single_repl_is_not_allowed_to_refresh_when_nobody_looks(monkeypatch):
    """세션을 못 써서 한 번에 붙잡을 때도 여는 때 보는 사람이 없으면 누르지 않는다."""
    fake_clock(monkeypatch)
    browser = Browser(monkeypatch, failed_view(REFRESH))
    monkeypatch.setattr(agent.Context, "aside_mcp", lambda ctx: None)
    out = pdd_jobs.QrTab(context(), 100, 7, lambda: False).wait()
    assert browser.clicks == [] and (out["state"], out["expiry"]) == ("expired", "unwatched")


# ---------------------------------------------------------------- QR에 든 것의 종류만 남기기


SECRET = "s3cret-token"


@needs_node
@pytest.mark.parametrize("barcode,kept", [
    (f"https://mobile.example.com/login/{SECRET}?t={SECRET}#{SECRET}", {"qr_holds": "url", "qr_host": "mobile.example.com"}),
    (f"https://{SECRET * 5}.example.com/", {"qr_holds": "url"}),       # 도메인 모양이 아니거나 너무 길면 도메인도 안 남긴다
    (f"http://10.0.0.1/{SECRET}", {"qr_holds": "url"}),
    (f"pinduoduo://login?t={SECRET}", {"qr_holds": "app_link"}),
    (SECRET, {"qr_holds": "other"}), (f"token:{SECRET}", {"qr_holds": "other"}), (f"https://[{SECRET}", {"qr_holds": "unread"}),
    ("", {"qr_holds": "unread"}), (None, {"qr_holds": "unread"}), ("THROWS", {"qr_holds": "unread"}), ("HANGS", {"qr_holds": "unread"})])
def test_only_kind_of_content_leaves_the_page(monkeypatch, barcode, kept):
    """읽은 글은 페이지 밖으로 나오지 않는다. 도구가 없거나 오류가 나거나 안 끝나도 그림은 그대로 보낸다."""
    view = tab("扫码登录", {**QR, "data": "REAL"}, **({} if barcode is None else {"barcode": barcode}))
    browser = Browser(monkeypatch, view)
    raw = browser.run(pdd_jobs._look_script(pdd_jobs._QR_LOOK_JS, hosts=list(pdd_jobs.PDD_HOSTS), homeHost="", target="", own="",
                                            opened=False, skip=[], holds=True)).stdout
    assert SECRET not in raw and "SECRET-IN-ERROR" not in raw
    out = pdd_jobs.qr_look(context(), holds=True)
    assert out["image"] == b64(PNG + b"REAL") and out["kind"] == "qr" and pdd_jobs._qr_holds(out) == kept
    assert "qr_holds" not in pdd_jobs.qr_look(context())


@needs_node
@pytest.mark.parametrize("barcode", [f"https://mobile.example.com/{SECRET}?t={SECRET}", "HANGS"])
def test_content_is_read_once_and_never_kept(mom, connector, monkeypatch, capsys, caplog, barcode):
    caplog.set_level("DEBUG")
    page = Minute(monkeypatch, mom, login_at=40)
    live = page.live
    page.live = lambda n: {**live(n), "barcode": barcode}
    asked, run = [], page.run
    monkeypatch.setattr(agent.Context, "aside_repl", lambda ctx, code, timeout_s=120: asked.append('"holds": true' in code) or run(code))
    serve(connector)
    result, printed = ended(), capsys.readouterr()
    assert result["state"] == "ok" and page.shown() and asked.count(True) == 2 and asked[-3:] == [False] * 3  # 탭을 열기 전과 첫 그림
    assert result["qr_holds"] == ("unread" if barcode == "HANGS" else "url")
    assert result.get("qr_host") == (None if barcode == "HANGS" else "mobile.example.com")
    for text in (json.dumps(result), all_jobs("pdd_qr_login")[0].message, printed.out, printed.err, caplog.text, json.dumps([v for _, v, _ in page.views])):
        assert SECRET not in text


def test_minute_page_really_expires(monkeypatch):
    """시험의 가짜 페이지가 정말 60초에 만료되는지."""
    page = Minute(monkeypatch, None, looking=lambda t: False)
    page.births = [0.0]
    for t, text in ((59, GUIDE), (60, "failed to load")):
        page.clock[0] = t
        assert text in page.page()["text"]
