"""에이셉에 자동으로 올리기: 승인·연결기 엑셀·결과 처리. 실제 Aside·에이셉에는 접속하지 않는다.

통관번호·수취인은 모두 가짜 값이다.
"""

import json

import pytest

from app import models
from app.asap.routes import UPLOADING_MESSAGE
from app.db import SessionLocal
from tests.conftest import login, make_user
from tests.test_asap_bundles import FAKE_CUSTOMS_NO, RECIPIENT, add, make_order, new_bundle, setup_settings

AGENT = {"Authorization": "Bearer test-agent-token"}


def set_profile(username: str = "mom", profile: str = "profile-1"):
    with SessionLocal() as s:
        s.query(models.User).filter_by(username=username).one().aside_profile = profile
        s.commit()


def make_admin(username: str = "mom"):
    with SessionLocal() as s:
        s.query(models.User).filter_by(username=username).one().is_admin = True
        s.commit()


def turn_on_auto_submit(username: str = "mom"):
    """이미 켜져 있는 계정. 켜는 API는 관리자만 쓸 수 있어 DB에 바로 넣는다(이 계정은 관리자가 아닌 채로 둔다)."""
    with SessionLocal() as s:
        user = s.query(models.User).filter_by(username=username).one()
        s.get(models.AsapSettings, user.id).auto_submit = True
        s.commit()


@pytest.fixture
def ready(logged_in):
    """올릴 수 있는 개인용 묶음 하나(주문 2건, 물건 3줄)."""
    set_profile()
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    o1 = make_order(items=2, pdd_order_no="SAMPLE-0001", tracking_no="SF0000000000001")
    o2 = make_order(pdd_order_no="SAMPLE-0002", tracking_no="JT 0000 0000 0002")
    add(logged_in, b["id"], o1, o2)
    return logged_in, b


def jobs_of(bundle_id: int) -> list[models.Job]:
    with SessionLocal() as s:
        return s.query(models.Job).filter_by(bundle_id=bundle_id).order_by(models.Job.id).all()


def claim(client):
    r = client.post("/api/agent/jobs/claim", json={"kinds": ["asap_upload"]}, headers=AGENT)
    assert r.status_code == 200, r.text
    return r.json()["job"]


def send(client, job_id: int, status: str, result: dict, message: str = ""):
    r = client.post(
        f"/api/agent/jobs/{job_id}/result",
        json={"status": status, "result": result, "message": message},
        headers=AGENT,
    )
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- 승인 조건


def test_approve_creates_job_without_personal_info(ready):
    client, b = ready
    r = client.post(f"/api/bundles/{b['id']}/upload")
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "excel_made"
    assert detail["upload"]["view"] == "waiting"
    assert detail["upload"]["submit"] is False  # 처음엔 신청 직전까지

    [job] = jobs_of(b["id"])
    payload = json.loads(job.payload)
    assert payload["bundle_no"] == b["bundle_no"]
    assert payload["tracking_nos"] == ["SF0000000000001", "JT000000000002"]  # 공백 지움
    assert payload["item_count"] == 3
    assert payload["submit"] is False
    assert len(payload["sha256"]) == 64
    text = job.payload
    for secret in [FAKE_CUSTOMS_NO, *RECIPIENT.values()]:
        assert secret not in text
    assert FAKE_CUSTOMS_NO not in r.text


def test_approve_uses_auto_submit_setting(ready):
    client, b = ready
    make_admin()
    r = client.put("/api/asap/settings", json={"auto_submit": True})
    assert r.json()["auto_submit"] is True
    client.post(f"/api/bundles/{b['id']}/upload")
    assert json.loads(jobs_of(b["id"])[0].payload)["submit"] is True


def test_no_duplicate_job(ready):
    client, b = ready
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 200
    r = client.post(f"/api/bundles/{b['id']}/upload")
    assert r.status_code == 400
    assert "진행 중" in r.json()["detail"]
    assert len(jobs_of(b["id"])) == 1


def test_approve_blocked_without_profile(ready):
    client, b = ready
    set_profile(profile="")
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload_block"] == "자동 도우미가 아직 준비되지 않았어요."
    assert detail["has_aside_profile"] is False
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 400
    assert jobs_of(b["id"]) == []


def test_approve_blocked_by_excel_problems(logged_in):
    set_profile()
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    add(logged_in, b["id"], make_order(tracking_no=""))
    r = logged_in.post(f"/api/bundles/{b['id']}/upload")
    assert r.status_code == 400
    assert jobs_of(b["id"]) == []


def test_approve_blocked_for_business(logged_in):
    set_profile()
    setup_settings(logged_in)
    b = new_bundle(logged_in, purpose="business")
    add(logged_in, b["id"], make_order(purpose="business"))
    r = logged_in.post(f"/api/bundles/{b['id']}/upload")
    assert r.status_code == 400 and "판매용" in r.json()["detail"]
    assert jobs_of(b["id"]) == []


def test_approve_blocked_after_applied(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/excel")
    client.put(f"/api/bundles/{b['id']}", json={"status": "applied"})
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 400


def test_other_users_bundle(client, user):
    make_user("me")
    set_profile("me")
    login(client, "mom")
    setup_settings(client)
    b = new_bundle(client)
    add(client, b["id"], make_order())
    login(client, "me")
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 404


def test_bundle_locked_while_uploading(ready):
    client, b = ready
    extra = make_order(pdd_order_no="SAMPLE-0003")
    client.post(f"/api/bundles/{b['id']}/upload")
    assert client.post(f"/api/bundles/{b['id']}/orders", json={"order_ids": [extra]}).status_code == 400
    order_id = client.get(f"/api/bundles/{b['id']}").json()["orders"][0]["id"]
    assert client.delete(f"/api/bundles/{b['id']}/orders/{order_id}").status_code == 400
    assert client.put(f"/api/bundles/{b['id']}", json={"ship_method": 31}).status_code == 400
    # 멈추면 다시 바꿀 수 있다
    job_id = jobs_of(b["id"])[0].id
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    assert client.post(f"/api/bundles/{b['id']}/orders", json={"order_ids": [extra]}).status_code == 200


@pytest.mark.parametrize("submit", [False, True])  # 미리 채워 보기 / 신청까지
def test_excel_download_blocked_while_uploading(ready, submit):
    """옛 화면의 단추로 받아 직접 올리면 두 번 신청될 수 있다(#72)."""
    client, b = ready
    if submit:
        turn_on_auto_submit()
    url = f"/api/bundles/{b['id']}/excel"
    client.post(f"/api/bundles/{b['id']}/upload")

    def blocked():
        r = client.post(url)
        assert r.status_code == 400 and r.json()["detail"] == UPLOADING_MESSAGE

    blocked()  # 줄에 있음
    job = claim(client)
    blocked()  # 진행 중
    send(client, job["id"], "failed", {})
    assert client.post(url).status_code == 200


# ---------------------------------------------------------------- 연결기 엑셀


def test_agent_gets_approved_excel(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    assert job["payload"]["bundle_id"] == b["id"]
    assert FAKE_CUSTOMS_NO not in json.dumps(job)

    url = f"/api/agent/asap/bundles/{b['id']}/excel?job={job['id']}"
    assert client.get(url).status_code == 401  # 연결기 토큰이 있어야 한다
    r = client.get(url, headers=AGENT)
    assert r.status_code == 200
    import hashlib

    assert hashlib.sha256(r.content).hexdigest() == job["payload"]["sha256"]
    # 올리기가 끝난 뒤 사람이 받는 엑셀과 같다
    send(client, job["id"], "failed", {})
    assert client.post(f"/api/bundles/{b['id']}/excel").content == r.content


def test_agent_excel_conflict_when_changed(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    client.put("/api/asap/settings", json={"phone": "010-9999-9999"})  # 승인 뒤 신청 정보가 바뀜
    r = client.get(f"/api/agent/asap/bundles/{b['id']}/excel?job={job['id']}", headers=AGENT)
    assert r.status_code == 409
    assert FAKE_CUSTOMS_NO not in r.text


def test_agent_excel_wrong_job(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    job_id = jobs_of(b["id"])[0].id
    # 아직 가져가지 않은(queued) 작업
    assert client.get(f"/api/agent/asap/bundles/{b['id']}/excel?job={job_id}", headers=AGENT).status_code == 409
    other = new_bundle(client)
    assert client.get(f"/api/agent/asap/bundles/{other['id']}/excel?job={job_id}", headers=AGENT).status_code == 404


# ---------------------------------------------------------------- 결과 처리


def test_result_ready_keeps_bundle_for_person(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    assert client.get(f"/api/bundles/{b['id']}").json()["upload"]["view"] == "running"
    send(client, job["id"], "done", {"stage": "ready"}, "신청 직전에서 멈췄어요.")
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "ready"
    assert detail["status"] == "excel_made"
    assert detail["asap_request_no"] == ""
    # 사람이 [신청하기]를 누른 뒤 손으로 '올렸어요'
    assert client.put(f"/api/bundles/{b['id']}", json={"status": "applied"}).json()["status"] == "applied"


def test_result_submitted_records_request_no(ready):
    client, b = ready
    turn_on_auto_submit()
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    send(client, job["id"], "done", {"stage": "submitted", "request_no": "GR0000000001"})
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["status"] == "applied"
    assert detail["asap_request_no"] == "GR0000000001"
    assert detail["upload"]["view"] == "submitted"
    assert detail["upload"]["request_no"] == "GR0000000001"
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 400


def test_result_needs_check_after_submit_blocks_retry(ready):
    client, b = ready
    turn_on_auto_submit()
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    send(client, job["id"], "needs_check", {"stage": "clicked"}, "결과를 읽지 못했어요.")
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "needs_check"
    assert detail["status"] == "excel_made"
    assert "다시 누르지 마세요" in detail["upload_block"]
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 400


def test_result_failed_can_retry(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    send(client, job["id"], "failed", {"stage": "login"}, "에이셉 로그인이 필요해요.")
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "failed"
    assert detail["upload"]["message"] == "에이셉 로그인이 필요해요."
    assert detail["upload_block"] == ""
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 200


def test_result_already_applied(ready):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    send(client, job["id"], "failed", {"stage": "already_applied"}, "이미 신청됨")
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "already_applied"
    assert detail["status"] == "excel_made"


def test_settings_auto_submit_default_off(logged_in):
    make_admin()
    assert logged_in.get("/api/asap/settings").json()["auto_submit"] is False
    assert logged_in.put("/api/asap/settings", json={"auto_submit": True}).json()["auto_submit"] is True
    assert logged_in.put("/api/asap/settings", json={"phone": "010-0000-0000"}).json()["auto_submit"] is True


# ---------------------------------------------------------------- 시험 올리기 뒤 신청 승인


def _tested(client, b):
    """시험 올리기(submit=false)를 끝낸 상태로 만든다."""
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    assert job["payload"]["submit"] is False
    send(client, job["id"], "done", {"stage": "ready"}, "시험 올리기가 잘 됐어요.")
    return job


def test_submit_requires_successful_test(ready):
    client, b = ready
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["submit_block"] is None
    assert client.post(f"/api/bundles/{b['id']}/submit").status_code == 400
    # 시험이 실패했으면 승인할 수 없다
    client.post(f"/api/bundles/{b['id']}/upload")
    send(client, claim(client)["id"], "failed", {"stage": "fields_mismatch"}, "칸이 달라요")
    assert client.post(f"/api/bundles/{b['id']}/submit").status_code == 400
    assert len(jobs_of(b["id"])) == 1


def test_submit_after_test_reuses_same_excel(ready):
    client, b = ready
    tested = _tested(client, b)
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "ready"
    assert detail["submit_block"] == ""
    assert detail["status"] == "excel_made"

    r = client.post(f"/api/bundles/{b['id']}/submit")
    assert r.status_code == 200, r.text
    assert r.json()["upload"]["view"] == "waiting" and r.json()["upload"]["submit"] is True
    first, second = jobs_of(b["id"])
    p1, p2 = json.loads(first.payload), json.loads(second.payload)
    assert p2["submit"] is True and p1["submit"] is False
    assert p2["sha256"] == p1["sha256"] == tested["payload"]["sha256"]
    assert p2["tracking_nos"] == p1["tracking_nos"]
    for secret in [FAKE_CUSTOMS_NO, *RECIPIENT.values()]:
        assert secret not in second.payload
    # 두 번 눌러도 작업은 하나
    assert client.post(f"/api/bundles/{b['id']}/submit").status_code == 400
    assert len(jobs_of(b["id"])) == 2

    # 연결기가 같은 엑셀을 받고 신청까지
    job = claim(client)
    assert job["payload"]["submit"] is True
    assert client.get(f"/api/agent/asap/bundles/{b['id']}/excel?job={job['id']}", headers=AGENT).status_code == 200
    send(client, job["id"], "done", {"stage": "submitted", "request_no": "GR0000000002"})
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["status"] == "applied" and detail["asap_request_no"] == "GR0000000002"


def test_submit_blocked_when_changed_after_test(ready):
    client, b = ready
    _tested(client, b)
    client.put("/api/asap/settings", json={"phone": "010-9999-9999"})
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert "미리 채워 보기부터 다시" in detail["submit_block"]
    assert "받는 사람 정보가 바뀌었어요" in detail["submit_block"]  # 항구·물건이 그대로면 신청 정보 쪽
    assert client.post(f"/api/bundles/{b['id']}/submit").status_code == 400
    # 다시 시험 올리기는 된다
    assert detail["upload_block"] == ""
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 200


def test_submit_blocked_when_orders_changed_after_test(ready):
    client, b = ready
    _tested(client, b)
    order_id = client.get(f"/api/bundles/{b['id']}").json()["orders"][0]["id"]
    assert client.delete(f"/api/bundles/{b['id']}/orders/{order_id}").status_code == 200
    assert client.post(f"/api/bundles/{b['id']}/submit").status_code == 400


def test_submit_block_says_port_changed(ready):
    """2026-11-29 실제: 미리 채워 본 뒤 항구가 '자동'으로 바뀌어 막혔는데 이유가 안 보였다."""
    client, b = ready
    _tested(client, b)
    assert client.put(f"/api/bundles/{b['id']}", json={"ship_method": 31}).status_code == 200
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert "항구가 바뀌었어요(해운인천 → 평택해운)" in detail["submit_block"]


def test_submit_block_says_item_count_changed(ready):
    client, b = ready
    _tested(client, b)
    order_id = client.get(f"/api/bundles/{b['id']}").json()["orders"][0]["id"]
    client.delete(f"/api/bundles/{b['id']}/orders/{order_id}")
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert "물건 수가 바뀌었어요" in detail["submit_block"]


def test_submitted_updates_last_ship_method(ready):
    client, b = ready
    _tested(client, b)
    assert client.post(f"/api/bundles/{b['id']}/submit").status_code == 200
    job = claim(client)
    send(client, job["id"], "done", {"stage": "submitted", "request_no": "GR0000000001"})
    assert client.get("/api/asap/settings").json()["last_ship_method"] == 29


def test_test_fill_does_not_change_last_ship_method(ready):
    client, b = ready
    _tested(client, b)
    assert client.get("/api/asap/settings").json()["last_ship_method"] is None


def test_excel_made_box_can_be_deleted(ready):
    client, b = ready
    assert client.post(f"/api/bundles/{b['id']}/excel").status_code == 200
    assert client.delete(f"/api/bundles/{b['id']}").status_code == 200


# ---------------------------------------------------------------- 2026-11-29 실제: [신청하기]는 눌렸는데 신청 내역에 없음


def _stuck_after_submit(client, b, detail_text="주소 /service/service_03_excel.php → ? · 창 없음"):
    turn_on_auto_submit()
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    send(client, job["id"], "needs_check", {"stage": "clicked", "admin_detail": detail_text}, "결과를 몰라요.")
    return job


def test_admin_detail_only_for_admin(ready):
    client, b = ready
    _stuck_after_submit(client, b)
    assert client.get(f"/api/bundles/{b['id']}").json()["upload"]["admin_detail"] == ""
    make_admin()
    assert "창 없음" in client.get(f"/api/bundles/{b['id']}").json()["upload"]["admin_detail"]


def test_confirm_not_in_asap_is_admin_only_and_allows_retry(ready):
    client, b = ready
    job = _stuck_after_submit(client, b)
    assert client.post(f"/api/bundles/{b['id']}/upload/not-in-asap").status_code == 403
    make_admin()
    r = client.post(f"/api/bundles/{b['id']}/upload/not-in-asap")
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["upload"]["view"] == "failed" and detail["upload_block"] == ""
    assert "관리자가 에이셉 신청 내역에 없다고 확인" in detail["upload"]["message"]
    with SessionLocal() as s:
        row = s.get(models.Job, job["id"])
        assert row.status == "failed" and json.loads(row.result)["stage"] == "admin_not_found"
    # 자동으로 다시 하지 않는다: 새 작업은 사람이 눌러야 생긴다
    assert len(jobs_of(b["id"])) == 1
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 200
    # 확인 필요가 아니면 누를 수 없다
    assert client.post(f"/api/bundles/{b['id']}/upload/not-in-asap").status_code == 400


def test_asap_rejected_shows_and_allows_retry(ready):
    client, b = ready
    turn_on_auto_submit()
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)
    send(client, job["id"], "failed",
         {"stage": "asap_rejected", "errors": ["3행 품목번호[General] 입력오류"], "need_admin": True,
          "admin_detail": "에이셉 오류안내: 3행 품목번호[General] 입력오류"},
         "에이셉이 신청서를 받지 않았어요.")
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "rejected"
    assert detail["upload"]["admin_detail"] == ""  # 어머니에게는 오류 줄을 보이지 않는다
    assert detail["upload_block"] == ""  # 바로 다시 할 수 있다
    assert len(jobs_of(b["id"])) == 1  # 자동으로 다시 하지 않는다
    make_admin()
    assert "General" in client.get(f"/api/bundles/{b['id']}").json()["upload"]["admin_detail"]
