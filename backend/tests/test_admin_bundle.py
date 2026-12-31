"""관리자가 어머니 상자를 열어 풀어 주기(이슈 #48). 누가 무엇을 할 수 있는지의 표가 여기 있다.

실제 Aside·에이셉에는 접속하지 않는다. 통관번호·수취인은 모두 가짜 값이다.
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from app import models, notify
from app.agent import jobs
from app.agent import routes as agent_routes
from app.asap import helplog
from app.db import ALEMBIC_INI, SessionLocal
from app.main import app
from tests.conftest import login, make_user
from tests.test_asap_bundles import FAKE_CUSTOMS_NO, RECIPIENT, add, cell, make_order, new_bundle, setup_settings, sheet_of
from tests.test_asap_upload import set_profile
from tests.test_submit_safety import SUBMITTED, add_job, get_job, late, lose_signal

ADMIN_CUSTOMS_NO = "P000000000999"
ADMIN_RECIPIENT = {
    "recipient_name": "김관리",
    "recipient_name_en": "KIM ADMIN",
    "zipcode": "99999",
    "address": "부산시 다른 곳",
    "address_detail": "9층",
    "phone": "010-9999-9999",
}


@pytest.fixture(autouse=True)
def agent_online():
    """연결기가 켜져 있다(꺼져 있으면 그것만으로 '올리기가 막힌 상자'가 된다)."""
    agent_routes._last_seen.clear()
    agent_routes._last_seen["agent"] = time.time()
    notify._sent_for_tests.clear()
    yield
    agent_routes._last_seen.clear()


@pytest.fixture
def people():
    """어머니(mom), 다른 일반 계정(dad), 관리자(son). 신청 정보는 저마다 다르다."""
    out = {}
    for name in ("mom", "dad", "son"):
        make_user(name, is_admin=name == "son")
        out[name] = login(TestClient(app), name)
        set_profile(name)
    setup_settings(out["mom"])
    setup_settings(out["dad"])
    setup_settings(out["son"], **ADMIN_RECIPIENT, personal_customs_no=ADMIN_CUSTOMS_NO)
    return out


def make_box(people, state: str) -> int:
    """어머니 상자. unknown: 신청됐는지 모름 / stuck: 올리기가 멈춤 / fine: 막힌 것이 없음 / working: 올리는 중"""
    b = new_bundle(people["mom"])["id"]
    add(people["mom"], b, make_order(items=2, tracking_no=f"SF00000001{b:04d}"))
    if state != "fine":
        add_job(b, status={"unknown": "needs_check", "stuck": "failed", "working": "running"}[state])
    with SessionLocal() as s:
        s.get(models.Bundle, b).status = "excel_made"
        s.commit()
    return b


def box(bundle_id: int) -> models.Bundle | None:
    with SessionLocal() as s:
        return s.get(models.Bundle, bundle_id)


def logs(*actions: str) -> list[models.BundleHelpLog]:
    with SessionLocal() as s:
        rows = s.query(models.BundleHelpLog).order_by(models.BundleHelpLog.id).all()
    return [r for r in rows if not actions or r.action in actions]


def user_id(name: str) -> int:
    with SessionLocal() as s:
        return s.query(models.User).filter_by(username=name).one().id


# ---------------------------------------------------------------- 누가 무엇을 할 수 있는가

ORDER = "/api/bundles/{b}/orders"
# 이름: (방법, 주소, 보낼 것)
CALLS = {
    "열기": ("GET", "/api/bundles/{b}", None),
    "올렸어요": ("PUT", "/api/bundles/{b}", {"status": "applied"}),
    "없음": ("POST", "/api/bundles/{b}/upload/not-in-asap", None),
    "엑셀": ("POST", "/api/bundles/{b}/excel", None),
    "올렸어요+메모": ("PUT", "/api/bundles/{b}", {"status": "applied", "note": "x"}),
    "되돌리기": ("PUT", "/api/bundles/{b}", {"status": "excel_made"}),
    "메모": ("PUT", "/api/bundles/{b}", {"note": "x"}),
    "항구": ("PUT", "/api/bundles/{b}", {"ship_method": 31}),
    "지우기": ("DELETE", "/api/bundles/{b}", None),
    "넣기": ("POST", ORDER, {"order_ids": ["loose"]}),
    "빼기": ("DELETE", ORDER + "/{o}", None),
    "올리기": ("POST", "/api/bundles/{b}/upload", None),
    "신청": ("POST", "/api/bundles/{b}/submit", None),
    "받았어요": ("POST", "/api/shipments/{b}/received", None),
    "받았어요 되돌리기": ("DELETE", "/api/shipments/{b}/received", None),
}
HELP = ("열기", "올렸어요", "없음", "엑셀")

# 어머니 상자에 관리자가 하는 것: 상태마다. 여기 없는 것은 모두 403
ADMIN = {
    "unknown": {"열기": 200, "올렸어요": 200, "없음": 200, "엑셀": 400},
    "stuck": {"열기": 200, "올렸어요": 200, "없음": 400, "엑셀": 200},
    "fine": {"열기": 200, "올렸어요": 400, "없음": 400, "엑셀": 400},
    "working": {"열기": 200, "올렸어요": 400, "없음": 400, "엑셀": 400},
}
# 어머니가 신청됐는지 모르는 제 상자에 하는 것
MOM_UNKNOWN = {
    "열기": 200, "올렸어요": 200, "없음": 403, "엑셀": 400, "올렸어요+메모": 200, "되돌리기": 200, "메모": 200,
    "항구": 400, "지우기": 400, "넣기": 400, "빼기": 400, "올리기": 400, "신청": 400,
    "받았어요": 400, "받았어요 되돌리기": 400,
}  # fmt: skip


def call(client, name: str, b: int):
    method, url, body = CALLS[name]
    with SessionLocal() as s:
        order = s.query(models.Order).filter_by(bundle_id=b).first()
        order_id = order.id if order else 0
    if name == "넣기":
        body = {"order_ids": [make_order(tracking_no=f"YT00000009{b:04d}")]}
    return client.request(method, url.format(b=b, o=order_id), json=body)


def snapshot() -> list:
    with SessionLocal() as s:
        return [
            [(b.id, b.status, b.note, b.ship_method) for b in s.query(models.Bundle).order_by(models.Bundle.id)],
            [(o.id, o.bundle_id) for o in s.query(models.Order).order_by(models.Order.id) if o.bundle_id],
            [(j.id, j.status) for j in s.query(models.Job).order_by(models.Job.id)],
        ]


def test_table_covers_every_bundle_address():
    """상자 주소가 새로 생기면 이 표에도 적게 한다."""
    known = {(m, re.sub(r"\{\w+\}", "{}", u)) for m, u, _ in CALLS.values()}
    real = set()
    for path, methods in app.openapi()["paths"].items():
        if "{bundle_id}" in path and not path.startswith("/api/agent/"):  # 연결기용은 토큰으로 막는다
            real |= {(m.upper(), re.sub(r"\{\w+\}", "{}", path)) for m in methods}
    assert real == known


@pytest.mark.parametrize("state", list(ADMIN))
def test_admin_can_only_help(people, state):
    for name in CALLS:
        b = make_box(people, state)
        before = snapshot()
        r = call(people["son"], name, b)
        assert r.status_code == ADMIN[state].get(name, 403), (name, r.text)
        if r.status_code != 200:
            assert [x[:len(y)] for x, y in zip(snapshot(), before)] == before, name  # 아무것도 바뀌지 않았다
    assert {x.action for x in logs()} == {
        {"열기": "open", "올렸어요": "applied", "없음": "not_in_asap", "엑셀": "excel"}[n]
        for n, code in ADMIN[state].items()
        if code == 200
    }


@pytest.mark.parametrize("state", list(ADMIN))
def test_other_plain_account_sees_nothing(people, state):
    for name in CALLS:
        b = make_box(people, state)
        # [없음]은 전부터 관리자가 아니면 상자와 상관없이 403이다
        assert call(people["dad"], name, b).status_code == (403 if name == "없음" else 404), name
        # 관리자 상자도 어머니·다른 계정에게는 없다
    mine = new_bundle(people["son"])["id"]
    for name in CALLS:
        for who in ("mom", "dad"):
            assert call(people[who], name, mine).status_code == (403 if name == "없음" else 404), name
    assert logs() == []


def test_missing_and_wrong_box_look_the_same_to_plain_account(people):
    b = make_box(people, "unknown")
    assert people["dad"].get(f"/api/bundles/{b}").json() == people["dad"].get("/api/bundles/999999").json()
    assert people["son"].get("/api/bundles/999999").status_code == 404


def test_mom_with_unknown_box(people):
    for name in CALLS:
        r = call(people["mom"], name, make_box(people, "unknown"))
        assert r.status_code == MOM_UNKNOWN[name], (name, r.text)
    assert logs() == []  # 제 상자를 연 것은 남기지 않는다


def test_not_logged_in(people):
    b = make_box(people, "unknown")
    for name in CALLS:
        assert call(TestClient(app), name, b).status_code == 401
    assert TestClient(app).get("/api/bundles/others").status_code == 401


# ---------------------------------------------------------------- 상자 주인의 정보를 쓴다


def test_excel_has_owner_recipient(people):
    b = make_box(people, "stuck")
    mine = people["mom"].post(f"/api/bundles/{b}/excel")
    r = people["son"].post(f"/api/bundles/{b}/excel")
    assert r.status_code == 200, r.text
    sheet = sheet_of(r.content)
    assert cell(sheet, 2, "AF") == RECIPIENT["recipient_name"]
    assert cell(sheet, 2, "AH") == RECIPIENT["zipcode"]
    assert cell(sheet, 2, "AN") == FAKE_CUSTOMS_NO
    values = {str(v) for row in range(sheet.nrows) for v in sheet.row_values(row)}
    assert not values & {ADMIN_CUSTOMS_NO, *ADMIN_RECIPIENT.values()}
    assert r.content == mine.content  # 어머니가 받은 것과 똑같다


def test_excel_does_not_fall_back_to_admin_info(people):
    """어머니 신청 정보가 비었으면 관리자 것으로 채우지 않고 막는다."""
    b = make_box(people, "stuck")
    with SessionLocal() as s:
        s.delete(s.get(models.AsapSettings, user_id("mom")))
        s.commit()
    r = people["son"].post(f"/api/bundles/{b}/excel")
    assert r.status_code == 400 and logs("excel") == []


def test_port_follows_owner_history(people):
    """항구는 어머니의 지난 신청과 번갈아 정한다(관리자의 지난 신청이 아니다)."""
    b = make_box(people, "stuck")
    with SessionLocal() as s:
        s.get(models.AsapSettings, user_id("mom")).last_ship_method = 29
        s.get(models.AsapSettings, user_id("son")).last_ship_method = 31
        s.commit()
    detail = people["son"].get(f"/api/bundles/{b}").json()
    assert detail["effective_ship_method"] == 31 and detail["last_ship_method"] == 29


def test_admin_screen_of_other_box(people):
    b = make_box(people, "unknown")
    make_order(owner="son", tracking_no="YT0000000777")
    make_order(owner="mom", tracking_no="YT0000000778")
    r = people["son"].get(f"/api/bundles/{b}")
    d = r.json()
    assert d["mine"] is False and d["owner_name"] == "mom" and d["can_help"] is True
    assert d["item_count"] == 2 and d["available_orders"] == [] and d["submit_block"] is None
    for number in (FAKE_CUSTOMS_NO, ADMIN_CUSTOMS_NO):
        assert number not in r.text
    d = people["mom"].get(f"/api/bundles/{b}").json()
    assert d["mine"] is True and d["can_help"] is False and len(d["available_orders"]) == 1


# ---------------------------------------------------------------- 풀어 주기


def test_applied_by_admin(people):
    b = make_box(people, "unknown")
    d = people["son"].put(f"/api/bundles/{b}", json={"status": "applied"}).json()
    assert d["status"] == "applied" and d["can_help"] is False
    assert [x["id"] for x in people["mom"].get("/api/shipments").json()["active"]] == [b]
    # 대답을 못 받아 다시 눌러도 같다. 누른 기록은 하나다
    assert people["son"].put(f"/api/bundles/{b}", json={"status": "applied"}).status_code == 200
    assert len(logs("applied")) == 1


def test_applied_even_if_box_went_back_to_draft(people):
    """신청됐는지 모르게 끝난 뒤 예전 규칙으로 내용이 바뀌어 '모으는 중'이 된 상자도 풀 수 있다."""
    b = make_box(people, "unknown")
    with SessionLocal() as s:
        s.get(models.Bundle, b).status = "draft"
        s.commit()
    assert people["son"].put(f"/api/bundles/{b}", json={"status": "applied"}).status_code == 200


def test_not_in_asap_by_admin_opens_the_door_for_mom(people):
    b = make_box(people, "unknown")
    assert people["mom"].delete(f"/api/bundles/{b}").status_code == 400
    d = people["son"].post(f"/api/bundles/{b}/upload/not-in-asap").json()
    assert d["upload"]["view"] == "failed" and d["mine"] is False
    detail = people["mom"].get(f"/api/bundles/{b}").json()
    assert detail["upload_block"] == ""
    assert people["mom"].delete(f"/api/bundles/{b}").status_code == 200


@pytest.mark.parametrize("why", ["no_profile", "offline"])
def test_box_that_cannot_start_can_be_helped(people, why):
    b = make_box(people, "fine")
    assert people["son"].post(f"/api/bundles/{b}/excel").status_code == 400
    if why == "no_profile":
        set_profile("mom", "")
    else:
        agent_routes._last_seen.clear()
    assert people["son"].post(f"/api/bundles/{b}/excel").status_code == 200


# ---------------------------------------------------------------- 어머니 쪽


def test_mom_cannot_delete_or_empty_unknown_box(people):
    """지우거나 주문을 빼서 새 상자에 넣으면 두 번 신청될 수 있다."""
    b = make_box(people, "unknown")
    for name in ("지우기", "빼기"):
        r = call(people["mom"], name, b)
        assert r.status_code == 400 and "확인하고 있어요" in r.json()["detail"]
    assert box(b) is not None and len(people["mom"].get(f"/api/bundles/{b}").json()["orders"]) == 1


def test_admin_cannot_delete_own_unknown_box_either(people):
    b = new_bundle(people["son"])["id"]
    job = add_job(b, status="needs_check")
    assert people["son"].delete(f"/api/bundles/{b}").status_code == 400
    assert people["son"].post(f"/api/bundles/{b}/upload/not-in-asap").status_code == 200
    assert get_job(job).status == "failed"
    assert people["son"].delete(f"/api/bundles/{b}").status_code == 200
    assert logs() == []  # 제 상자는 남기지 않는다


@pytest.mark.parametrize("status", ["excel_made", "draft"])
def test_no_excel_while_checking(people, status):
    """신청됐는지 모르는 상자의 엑셀을 직접 올리면 두 번 신청될 수 있다(이슈 #64)."""
    b = make_box(people, "unknown")
    with SessionLocal() as s:
        s.get(models.Bundle, b).status = status
        s.commit()
    for who in ("mom", "son"):
        r = people[who].post(f"/api/bundles/{b}/excel")
        assert r.status_code == 400 and "확인하고 있어요" in r.json()["detail"]
    assert logs("excel") == [] and box(b).status == status
    assert people["son"].post(f"/api/bundles/{b}/upload/not-in-asap").status_code == 200
    for who in ("mom", "son"):
        assert people[who].post(f"/api/bundles/{b}/excel").status_code == 200


def test_no_excel_when_submit_signal_is_lost(people):
    """아무도 화면을 열지 않아 아직 '진행 중'인, 신호가 끊긴 신청도 막는다."""
    b = make_box(people, "fine")
    job = add_job(b, status="running")
    lose_signal(job)
    assert people["mom"].post(f"/api/bundles/{b}/excel").status_code == 400
    assert get_job(job).status == "needs_check"


def test_lost_preview_can_still_be_deleted(people):
    """신청을 누르지 않는 미리 채워 보기가 끊긴 상자는 지워도 된다."""
    b = make_box(people, "fine")
    add_job(b, submit=False, status="needs_check")
    assert people["mom"].delete(f"/api/bundles/{b}").status_code == 200


def test_mom_sees_wait_and_admin_sees_check(people):
    b = make_box(people, "unknown")
    detail = people["mom"].get(f"/api/bundles/{b}").json()
    assert detail["upload_block"] == "에이셉에 신청됐는지 확인하고 있어요. 다시 누르지 마세요."
    fine = make_box(people, "fine")
    assert {r["id"]: r["checking"] for r in people["mom"].get("/api/bundles").json()} == {b: True, fine: False}
    [mom] = [i for i in people["mom"].get("/api/asap/todo").json()["items"] if i["url"] == f"/bundles/{b}"]
    assert mom["level"] == "wait" and "다시 누르지 마세요" in mom["detail"]
    [son] = people["son"].get("/api/asap/todo").json()["items"]
    assert son["url"] == f"/bundles/{b}" and son["title"].startswith("mom님 상자") and son["level"] == "warn"
    assert people["dad"].get("/api/asap/todo").json()["items"] == []


def test_admin_list_puts_unknown_first(people):
    fine, stuck, unknown, newest = (make_box(people, s) for s in ("fine", "stuck", "unknown", "fine"))
    done = make_box(people, "fine")
    people["mom"].put(f"/api/bundles/{done}", json={"status": "applied"})
    own = new_bundle(people["son"])["id"]
    rows = people["son"].get("/api/bundles/others").json()
    assert [(r["id"], r["help"]) for r in rows] == [(unknown, "unknown"), (stuck, "stuck"), (newest, ""), (fine, "")]
    assert {r["owner_name"] for r in rows} == {"mom"}
    assert [r["id"] for r in people["son"].get("/api/bundles").json()] == [own]  # 내 목록은 그대로
    for who in ("mom", "dad"):
        assert people[who].get("/api/bundles/others").status_code == 403


# ---------------------------------------------------------------- 기록


def test_log_says_when_who_which_what(people):
    b = make_box(people, "unknown")
    start = jobs.now()
    people["son"].get(f"/api/bundles/{b}")
    people["son"].post(f"/api/bundles/{b}/upload/not-in-asap")
    people["son"].post(f"/api/bundles/{b}/excel")
    people["son"].put(f"/api/bundles/{b}", json={"status": "applied"})
    rows = logs()
    assert [r.action for r in rows] == ["open", "not_in_asap", "excel", "applied"]
    for r in rows:
        assert (r.admin_id, r.owner_id, r.bundle_id) == (user_id("son"), user_id("mom"), b)
        assert start <= r.at <= jobs.now() and r.bundle_no == box(b).bundle_no
    # 이름·주소·통관번호를 적을 칸이 없다
    assert set(models.BundleHelpLog.__table__.columns.keys()) == {
        "id", "at", "last_at", "admin_id", "owner_id", "bundle_id", "bundle_no", "action",
    }  # fmt: skip


def test_refresh_does_not_pile_up(people, monkeypatch):
    """저절로 새로 고쳐도 한 줄. 이어 보는 동안은 오래 지나도 한 줄이고, 쉬었다 다시 열면 새 줄이다."""
    b = make_box(people, "unknown")
    now = [jobs.now()]
    monkeypatch.setattr(helplog.jobs, "now", lambda: now[0])
    for _ in range(100):  # 25분
        people["son"].get(f"/api/bundles/{b}")
        now[0] += timedelta(seconds=15)
    assert len(logs()) == 1
    now[0] += timedelta(minutes=helplog.VISIT_MINUTES + 1)
    people["son"].get(f"/api/bundles/{b}")
    assert [r.action for r in logs()] == ["open", "open"]


def test_opening_twice_at_once_is_one_line(people):
    b = make_box(people, "unknown")
    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda _n: people["son"].get(f"/api/bundles/{b}").status_code, range(6)))
    assert codes == [200] * 6 and len(logs()) == 1


def test_log_outlives_the_box(people):
    b = make_box(people, "stuck")
    people["son"].get(f"/api/bundles/{b}")
    people["mom"].delete(f"/api/bundles/{b}")
    [row] = logs()
    assert box(b) is None and row.bundle_id == b


# ---------------------------------------------------------------- 알림과 표


def test_stopped_notice_opens_the_box(people):
    b = make_box(people, "fine")
    job = add_job(b, status="running")
    with SessionLocal() as s:
        jobs.finish(s, s.get(models.Job, job), "failed", {"stage": "fields_mismatch"}, "칸이 달라요")
        s.commit()
    [note] = [n for n in notify._sent_for_tests if n["user_id"] == user_id("son")]
    assert note["url"] == f"/bundles/{b}"


def admin_urls(title: str) -> list[str]:
    son = user_id("son")
    return [n["url"] for n in notify._sent_for_tests if n["user_id"] == son and n["title"] == title]


def finish(job_id: int, status: str, result: dict) -> None:
    with SessionLocal() as s:
        assert jobs.finish(s, s.get(models.Job, job_id), status, result, "살펴봐 주세요")
        s.commit()


@pytest.mark.parametrize(
    "status, result",
    [("needs_check", {"stage": "clicked"}), ("failed", {"stage": "asap_rejected", "need_admin": True})],
)
def test_check_notice_opens_the_box(people, status, result):
    b = make_box(people, "fine")
    finish(add_job(b, status="running"), status, result)
    assert admin_urls("확인이 필요한 작업이 있어요") == [f"/bundles/{b}"]
    assert people["son"].get(f"/api/bundles/{b}").status_code == 200  # 알림이 여는 곳을 관리자가 볼 수 있다


def test_lost_signal_notice_opens_the_box(people):
    b = make_box(people, "fine")
    lose_signal(add_job(b, status="running"))
    assert admin_urls("확인이 필요한 작업이 있어요") == [f"/bundles/{b}"]


@pytest.mark.parametrize("deleted", [False, True])
def test_late_result_notice_opens_the_box_unless_deleted(people, deleted):
    b = make_box(people, "fine")
    job = add_job(b, status="running")
    lose_signal(job)
    if deleted:
        people["son"].post(f"/api/bundles/{b}/upload/not-in-asap")
        assert people["mom"].delete(f"/api/bundles/{b}").status_code == 200
    else:
        people["son"].put(f"/api/bundles/{b}", json={"status": "applied"})
    assert late(people["son"], job, "done", SUBMITTED) is False
    assert admin_urls("늦게 온 결과가 있어요") == ["/" if deleted else f"/bundles/{b}"]


@pytest.mark.parametrize(
    "kind, stage, url", [("pdd_pick", "login", "/pdd-login"), ("pdd_pick", "security", "/pdd-login"), ("asap_status", "login", "/")]
)
def test_notice_without_box_stays(people, kind, stage, url):
    with SessionLocal() as s:
        job = models.Job(owner_id=user_id("mom"), kind=kind, payload="{}", status="running")
        s.add(job)
        s.commit()
    finish(job.id, "failed", {"stage": stage, "need_admin": True})
    assert admin_urls("확인이 필요한 작업이 있어요") == [url]


def _upgrade(url: str, revision: str) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ALEMBIC_INI.parent / "alembic"))
    engine = create_engine(url)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
    engine.dispose()


@pytest.mark.parametrize("filled", [False, True])
def test_revision_goes_up(tmp_path, filled):
    """빈 DB와, 자료가 든 지금(0014) DB에서 올라가고 있던 자료는 그대로다."""
    url = f"sqlite:///{tmp_path}/m.db"
    engine = create_engine(url)
    tables = ("users", "bundles", "jobs")

    def rows():
        with engine.connect() as c:
            return [c.execute(text(f"SELECT * FROM {t}")).fetchall() for t in tables]

    if filled:
        _upgrade(url, "0014")
        with engine.begin() as c:
            c.execute(text("INSERT INTO users (id, username, display_name, password_hash, is_admin, active) VALUES (1,'m','m','x',0,1)"))
            c.execute(text("INSERT INTO bundles (id, owner_id, bundle_no, purpose, status, note) VALUES (1,1,'260101-1','personal','draft','')"))
            c.execute(text("INSERT INTO jobs (owner_id, kind, status, bundle_id, payload, result, message) VALUES (1,'asap_upload','needs_check',1,'{}','{}','')"))
        before = rows()
    _upgrade(url, "head")
    assert "bundle_help_logs" in inspect(engine).get_table_names()
    if filled:
        assert rows() == before and all(before)
    engine.dispose()


def test_payload_of_job_keeps_admin_name_only_as_account(people):
    """[에이셉에 없음]을 누른 사람은 작업에도 계정 이름으로만 남는다(전과 같다)."""
    b = make_box(people, "unknown")
    people["son"].post(f"/api/bundles/{b}/upload/not-in-asap")
    with SessionLocal() as s:
        result = json.loads(s.query(models.Job).filter_by(bundle_id=b).one().result)
    assert result["checked_by"] == "son"
