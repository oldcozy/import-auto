"""알림·처음 화면 할 일·관리자에게만 보이는 설명·세관용 정보 미확인 알림(docs/tasks/launch.md의 asap 몫).

알림 키가 없으므로 notify는 보내지 않고 notify._sent_for_tests에 남긴다. 실제 접속은 하지 않는다.
"""

import json
from datetime import datetime

import pytest

from app import models, notify
from app.asap import routes as asap_routes
from app.db import SessionLocal
from tests.conftest import login, make_user
from tests.test_asap_bundles import FAKE_CUSTOMS_NO, RECIPIENT, add, make_order, new_bundle, setup_settings
from tests.test_asap_upload import claim, send, set_profile


@pytest.fixture(autouse=True)
def clear_sent():
    notify._sent_for_tests.clear()
    asap_routes._told.clear()
    yield


@pytest.fixture
def ready(logged_in):
    set_profile()
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    add(logged_in, b["id"], make_order(pdd_order_no="SAMPLE-0001"))
    return logged_in, b


def sent_to(username: str) -> list[dict]:
    with SessionLocal() as s:
        uid = s.query(models.User).filter_by(username=username).one().id
    return [n for n in notify._sent_for_tests if n["user_id"] == uid]


def no_personal_info(notes: list[dict]):
    text = json.dumps(notes, ensure_ascii=False)
    for secret in [FAKE_CUSTOMS_NO, *RECIPIENT.values()]:
        assert secret not in text


# ---------------------------------------------------------------- 알림


def test_notify_test_upload_ready(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "done", {"stage": "ready"}, "시험 올리기가 잘 됐어요.")
    [note] = sent_to("mom")
    assert note["title"] == "에이셉 신청 준비가 끝났어요"
    assert "[신청하기]" in note["body"] and b["bundle_no"] not in note["body"] and "상자" in note["body"]
    assert note["url"] == f"/bundles/{b['id']}"
    no_personal_info([note])


def test_notify_submitted_with_request_no(ready):
    client, b = ready
    client.put("/api/asap/settings", json={"auto_submit": True})
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "done", {"stage": "submitted", "request_no": "GR0000000003"})
    [note] = sent_to("mom")
    assert note["title"] == "에이셉에 신청했어요"
    assert "GR0000000003" in note["body"]


def test_notify_stopped_and_needs_check(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "failed", {"stage": "fields_mismatch"}, "엑셀등록 화면의 칸이 달라요.")
    client.put("/api/asap/settings", json={"auto_submit": True})
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "needs_check", {"stage": "clicked"}, "결과를 몰라요")
    notes = sent_to("mom")
    assert [n["title"] for n in notes] == ["에이셉 올리기가 멈췄어요", "확인이 필요해요"]
    assert "칸이 달라요" not in notes[0]["body"] and "잠시 멈췄어요" in notes[0]["body"]  # 원문은 관리자에게만
    no_personal_info(notes)


def test_login_stop_tells_mom_admin_was_told(client, user):
    make_user("son", is_admin=True)
    login(client, "mom")
    set_profile()
    setup_settings(client)
    b = new_bundle(client)
    add(client, b["id"], make_order())
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "failed", {"stage": "login", "need_admin": True}, "로그인이 풀렸어요")
    [mom] = sent_to("mom")
    assert "알렸어요" not in mom["body"]
    assert sent_to("son")  # 메인 jobs가 need_admin이면 관리자에게 보낸다


def test_already_applied_notice(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "failed", {"stage": "already_applied"}, "이미 있음")
    assert sent_to("mom")[0]["title"] == "이미 신청된 상자예요"


# ---------------------------------------------------------------- 처음 화면 할 일


def todo_of(client) -> list[dict]:
    r = client.get("/api/asap/todo")
    assert r.status_code == 200
    items = r.json()["items"]
    home = [i for i in client.get("/api/home").json()["items"] if i["source"] == "asap"]
    assert sorted(i["title"] for i in home) == sorted(i["title"] for i in items)
    return items


def test_todo_empty_for_new_user(logged_in):
    assert todo_of(logged_in) == []


def test_todo_loose_orders_and_missing_settings(logged_in):
    checked = datetime(2026, 11, 1)  # 에이셉 신청 내역에서 찾아본 주문만 센다(asap_match)
    make_order(asap_checked_at=checked)
    make_order(pdd_order_no="SAMPLE-0002", asap_checked_at=checked)
    make_order(purpose="business", asap_checked_at=checked)  # 판매용은 아직 묶어 보낼 수 없으니 세지 않는다
    items = todo_of(logged_in)
    loose = next(i for i in items if "아직 안 보낸" in i["title"])
    assert loose["title"] == "아직 안 보낸 물건 2개" and loose["priority"] == 40 and loose["button"] == "상자 만들기"
    assert loose["level"] == "action" and loose["url"] == "/bundles"
    missing = next(i for i in items if i["title"] == "신청 정보가 비었어요")
    assert missing["level"] == "warn" and missing["url"] == "/asap/settings"
    setup_settings(logged_in)
    assert not any(i["title"] == "신청 정보가 비었어요" for i in todo_of(logged_in))


def test_todo_upload_states(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    [wait] = todo_of(client)
    assert wait["level"] == "wait" and wait["url"] == f"/bundles/{b['id']}"
    send(client, claim(client)["id"], "done", {"stage": "ready"})
    [action] = todo_of(client)
    assert action["title"] == "에이셉 신청 준비가 끝났어요. [신청하기]를 눌러요" and action["level"] == "action"
    assert b["bundle_no"] not in action["detail"] and "상자 · 물건" in action["detail"] and action["button"] == "신청하러 가기"


def test_todo_needs_check_and_stopped(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "failed", {"stage": "fields_mismatch"})
    [stopped] = todo_of(client)
    assert stopped["level"] == "warn" and "멈췄어요" in stopped["title"]
    client.put("/api/asap/settings", json={"auto_submit": True})
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "needs_check", {"stage": "clicked"})
    [check] = todo_of(client)
    assert check["level"] == "warn" and "확인" in check["title"]


def test_todo_gone_after_applied(ready):
    client, b = ready
    client.put("/api/asap/settings", json={"auto_submit": True})
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "done", {"stage": "submitted", "request_no": "GR0000000004"})
    assert todo_of(client) == []


# ---------------------------------------------------------------- 관리자에게만 보이는 설명


def test_admin_notes_only_for_admin(client, user):
    from app.agent import routes as agent_routes

    agent_routes._last_seen.clear()  # 앞 테스트의 연결기 접속 기록을 지운다(PC 꺼짐)
    make_user("son", is_admin=True)
    for name in ("mom", "son"):
        login(client, name)
        setup_settings(client)
        b = new_bundle(client)
        add(client, b["id"], make_order(owner=name))
        detail = client.get(f"/api/bundles/{b['id']}").json()
        assert detail["has_aside_profile"] is False
        if name == "mom":
            assert detail["is_admin"] is False and detail["admin_notes"] == []
            assert detail["upload_block"] == "자동 도우미가 아직 준비되지 않았어요."
        else:
            assert detail["is_admin"] is True
            assert any("aside_profile" in n for n in detail["admin_notes"])
            assert any("연결기" in n for n in detail["admin_notes"])


def test_missing_profile_tells_admin_once(client, user):
    make_user("son", is_admin=True)
    login(client, "mom")
    setup_settings(client)
    b = new_bundle(client)
    add(client, b["id"], make_order())
    client.get(f"/api/bundles/{b['id']}")
    client.get(f"/api/bundles/{b['id']}")
    notes = sent_to("son")
    assert len(notes) == 1 and "mom" in notes[0]["body"]
    no_personal_info(notes)


# ---------------------------------------------------------------- 자동으로 채운 영문 이름·품목(2026-11-29 사용자: 따로 확인하지 않음)


def test_ai_filled_items_do_not_need_review(ready):
    client, b = ready
    with SessionLocal() as s:
        order = s.query(models.Order).filter_by(pdd_order_no="SAMPLE-0001").one()
        order.items[0].ai_filled = json.dumps(["name_en", "hs_no"])
        s.commit()
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert "unreviewed_item_count" not in detail
    assert "ai_unreviewed" not in detail["orders"][0]["items"][0]
    assert detail["check"]["errors"] == [] and detail["check"]["can_download"] is True
    assert client.post(f"/api/bundles/{b['id']}/excel").status_code == 200
