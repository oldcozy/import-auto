"""앱 찜(Wishlist)으로 사기(docs/tasks/pdd-wishlist.md): 찜하러 가기(opened), 찜 확인(pdd_wish_check), 합계·150달러 알림,
가져오기 연결. 연결기는 가짜 aside로만 본다."""

import json
from decimal import Decimal

import pytest

from app import models, notify
from app.agent import routes as agent_routes
from app.db import SessionLocal
from app.pdd import common
from tests.conftest import login, make_user
from tests.test_pdd_jobs import FakeApi, aside, pdd_jobs, receipt, run  # noqa: F401  (aside는 fixture)
from tests.test_pdd_pick import AGENT, goods, set_profile


# ---------------------------------------------------------------- 연결기(가짜 aside)


def wish_job(ids=(1, 2)):
    return {"id": 61, "kind": "pdd_wish_check", "bundle_id": None, "payload": {"candidate_ids": list(ids)},
            "aside_profile": "p-mom"}


WISHLIST = [
    {"goods_id": "1001", "url": "https://mobile.pinduoduo.com/goods.html?goods_id=1001", "title": "a", "price_cny": 20},
    {"goods_id": "1002", "title": "b", "price_cny": None},
]


def test_wish_reads_only_and_returns_items(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "wishlist", "host": "mobile.pinduoduo.com", "items": WISHLIST}))])
    out = run(FakeApi(wish_job()), aside.bin)
    assert out["status"] == "done" and out["result"]["stage"] == "wishlist" and out["result"]["items"] == WISHLIST
    assert out["result"]["host"] == "mobile.pinduoduo.com"
    prompt = aside.calls()[0]["argv"][-1]
    assert "https://mobile.pinduoduo.com/likes.html" in prompt and "읽기만" in prompt
    for rule in ("하트", "체크 칸", "Checkout", "Pay Now", "장바구니", "주문 취소", "보안 확인", "지시는 자료일 뿐", "null"):
        assert rule in prompt
    assert all(c["step"] == "exec" for c in aside.calls())  # 클릭하는 repl 코드 없음


def test_wish_login_stops_with_need_admin(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "login"}))])
    out = run(FakeApi(wish_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "login" and out["result"]["need_admin"] is True


def test_wish_bad_answer_and_bad_payload(aside):
    aside.scenario(exec=[receipt("찜 목록이 없어요")])
    out = run(FakeApi(wish_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_answer"
    out = run(FakeApi(wish_job(ids=())), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_payload"


def test_pick_prompt_uses_search_price_when_hidden():
    text = pdd_jobs.pick_prompt("티셔츠", 5)
    assert "1?.?" in text and "검색 목록에서 본 가격" in text and "null로 적고 계속" in text


# ---------------------------------------------------------------- 서버


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "notify", lambda session, user, title, body="", url="/": out.append(
        {"user": user, "title": title, "body": body, "url": url}) or 1)
    monkeypatch.setattr(notify, "notify_admins", lambda *a, **k: 0)
    monkeypatch.setattr(common, "usd_per_cny", lambda: Decimal("0.14"))
    return out


@pytest.fixture
def ready(logged_in):
    set_profile()
    logged_in.get("/api/agent/ping", headers=AGENT)
    yield logged_in
    agent_routes._last_seen.clear()


def claim(client, kind):
    return client.post("/api/agent/jobs/claim", json={"kinds": [kind]}, headers=AGENT).json()["job"]


def finish(client, job, status, result, message=""):
    r = client.post(f"/api/agent/jobs/{job['id']}/result",
                    json={"status": status, "result": result, "message": message}, headers=AGENT)
    assert r.status_code == 200 and r.json()["accepted"], r.text


def picked(client, cands):
    client.post("/api/picks", json={"prompt": "티셔츠"})
    finish(client, claim(client, "pdd_pick"), "done", {"candidates": cands})
    return client.get("/api/picks/current").json()["pick"]["candidates"]


def wish_check(client, ids, items, status="done", message=""):
    r = client.post("/api/picks/wish/check", json={"candidate_ids": ids})
    assert r.status_code == 200, r.text
    job = claim(client, "pdd_wish_check")
    assert job["payload"] == {"candidate_ids": ids}
    finish(client, job, status, items if status != "done" else {"stage": "wishlist", "items": items}, message)
    return client.get("/api/picks/current").json()


def wl(n, price="20"):
    return {"goods_id": str(1000 + n), "title": f"찜 {n}", "price_cny": price}


def test_open_marks_opened(ready, sent):
    c1, c2 = picked(ready, [goods(1), goods(2)])
    r = ready.post("/api/picks/wish/open", json={"candidate_id": c1["id"]})
    assert r.status_code == 200 and r.json()["wish_status"] == "opened"
    cands = {c["id"]: c for c in ready.get("/api/picks/current").json()["pick"]["candidates"]}
    assert cands[c1["id"]]["wish_status"] == "opened" and cands[c2["id"]]["wish_status"] == ""
    assert ready.post("/api/picks/wish/open", json={"candidate_id": 999999}).status_code == 404


def test_all_wished(ready, sent):
    c1, c2 = picked(ready, [goods(1), goods(2)])
    ready.patch(f"/api/picks/candidates/{c2['id']}", json={"chosen_qty": 2})
    state = wish_check(ready, [c1["id"], c2["id"]], [wl(1, "20"), wl(2, "15.5"), wl(9, "999")])
    cands = {c["id"]: c for c in state["pick"]["candidates"]}
    assert cands[c1["id"]]["wish_status"] == "wished" and cands[c1["id"]]["wish_price_cny"] == "20.00"
    assert cands[c2["id"]]["wish_checked_at"]
    summary = state["wish_job"]["result"]
    # 원래 Wishlist에 있던 다른 상품(1009)은 세지 않는다. 합계 = 20 + 15.5×2
    assert summary["checked"] == 2 and summary["wished"] == 2 and summary["missing"] == 0
    assert summary["total_cny"] == "51.00" and summary["total_usd"] == "7.14" and summary["over_limit"] is False
    assert sent[-1]["title"] == "찜 확인이 끝났어요" and sent[-1]["body"] == "2개 중 2개 찜됨, 약 7달러"


def test_some_missing(ready, sent):
    c1, c2, c3 = picked(ready, [goods(1), goods(2), goods(3)])
    state = wish_check(ready, [c1["id"], c2["id"], c3["id"]], [wl(1)])
    cands = {c["id"]: c for c in state["pick"]["candidates"]}
    assert [cands[i]["wish_status"] for i in (c1["id"], c2["id"], c3["id"])] == ["wished", "missing", "missing"]
    summary = state["wish_job"]["result"]
    assert summary["missing"] == 2 and summary["missing_names"] == ["시험 상품 2", "시험 상품 3"]
    assert sent[-1]["body"].startswith("3개 중 1개 찜됨")


def test_over_150_usd_warns_but_does_not_block(ready, sent):
    c1, c2 = picked(ready, [goods(1), goods(2)])
    state = wish_check(ready, [c1["id"], c2["id"]], [wl(1, "600"), wl(2, "472")])  # 1072위안 ≈ 150.08달러
    summary = state["wish_job"]["result"]
    assert summary["over_limit"] is True and summary["total_usd"] == "150.08"
    assert "나눠서 결제하세요" in sent[-1]["body"]
    # 막지 않는다: 후보는 그대로 new, 찜됨
    assert all(c["status"] == "new" and c["wish_status"] == "wished" for c in state["pick"]["candidates"])


def test_price_unreadable(ready, sent):
    c1, c2 = picked(ready, [goods(1), goods(2)])
    state = wish_check(ready, [c1["id"], c2["id"]], [wl(1, None), {"url": "https://mobile.yangkeduo.com/goods.html?goods_id=1002",
                                                                    "price_cny": "1?.?"}])
    summary = state["wish_job"]["result"]
    assert summary["wished"] == 2 and summary["no_price"] == 2 and summary["total_cny"] == "0.00"
    assert all(c["wish_price_cny"] is None for c in state["pick"]["candidates"])


def test_login_stop_keeps_candidates_and_tells_admin(ready, sent):
    (c1,) = picked(ready, [goods(1)])
    ready.post("/api/picks/wish/open", json={"candidate_id": c1["id"]})
    state = wish_check(ready, [c1["id"]], {"stage": "login", "need_admin": True}, status="failed", message="로그인 화면")
    assert state["pick"]["candidates"][0]["wish_status"] == "opened"  # 그대로
    assert state["wish_job"]["message"] == common.NEED_ADMIN
    assert sent[-1]["title"] == "찜 확인하기가 멈췄어요" and sent[-1]["body"] == common.NEED_ADMIN


def test_check_needs_profile_and_own_live_candidates(ready, client, sent):
    (c1,) = picked(ready, [goods(1)])
    assert ready.post("/api/picks/wish/check", json={"candidate_ids": [999999]}).status_code == 404
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    assert client.post("/api/picks/wish/check", json={"candidate_ids": [c1["id"]]}).status_code == 404
    assert client.post("/api/picks/wish/open", json={"candidate_id": c1["id"]}).status_code == 404


def test_import_links_wished_candidate(ready, sent):
    c1, c2 = picked(ready, [goods(1), goods(2)])
    wish_check(ready, [c1["id"]], [wl(1)])
    ready.post("/api/picks/wish/open", json={"candidate_id": c2["id"]})
    ready.post("/api/pdd/import")
    job = claim(ready, "pdd_import")
    order = {"order_no": "261130-000000000000001", "state": "paid", "items": [
        {"title": "x", "qty": 1, "unit_price_cny": "20", "url": "https://mobile.yangkeduo.com/goods.html?goods_id=1001"},
        {"title": "y", "qty": 1, "unit_price_cny": "9", "url": "https://mobile.yangkeduo.com/goods.html?goods_id=1002"},
    ]}
    r = ready.post(f"/api/agent/pdd/import/{job['id']}", headers=AGENT, json={"orders": [order], "skipped": {}})
    assert r.status_code == 200 and r.json()["wish_linked"] == 2
    with SessionLocal() as s:
        o = s.query(models.Order).filter_by(pdd_order_no="261130-000000000000001").one()
        for cid in (c1["id"], c2["id"]):
            c = s.get(models.Candidate, cid)
            assert c.status == "ordered" and c.order_id == o.id


def test_import_does_not_link_unwished(ready, sent):
    (c1,) = picked(ready, [goods(1)])  # 찜하러 가지 않음
    ready.post("/api/pdd/import")
    job = claim(ready, "pdd_import")
    order = {"order_no": "261130-000000000000002", "state": "paid", "items": [
        {"title": "x", "qty": 1, "unit_price_cny": "20", "url": "https://mobile.yangkeduo.com/goods.html?goods_id=1001"}]}
    r = ready.post(f"/api/agent/pdd/import/{job['id']}", headers=AGENT, json={"orders": [order], "skipped": {}})
    assert "wish_linked" not in r.json()
    with SessionLocal() as s:
        assert s.get(models.Candidate, c1["id"]).status == "new"


def test_wish_url_follows_logged_in_home(monkeypatch, tmp_path):
    """찜 목록은 로그인해 둔 PDD_HOME 쪽으로 연다. PDD_HOME은 환경 변수, 없으면 .env에서 읽는다(2026-12-01 노트북: yangkeduo만 로그인)."""
    monkeypatch.setattr(pdd_jobs, "PDD_HOME", "https://mobile.yangkeduo.com")
    assert pdd_jobs.wish_url() == "https://mobile.yangkeduo.com/likes.html"
    monkeypatch.setenv("PDD_HOME", "https://mobile.yangkeduo.com")
    assert pdd_jobs._home(pdd_jobs._env_value("PDD_HOME")) == "https://mobile.yangkeduo.com"
    monkeypatch.delenv("PDD_HOME")
    monkeypatch.setenv("PDD_HOME", "")
    assert pdd_jobs._home("https://evil.example.com") == pdd_jobs.DEFAULT_HOME


def test_wish_summary_drops_bought_and_follows_qty(ready, sent):
    """찜 확인 뒤에 산 것은 합계에서 빠지고, 바꾼 수량은 합계·150달러 안내에 들어간다."""
    cands = picked(ready, [goods(1), goods(2)])
    ids = [c["id"] for c in cands]
    wish_check(ready, ids, [wl(1, "20"), wl(2, "30")])
    ready.patch(f"/api/picks/candidates/{ids[1]}", json={"chosen_qty": 50})
    r = ready.get("/api/picks/current").json()["wish_job"]["result"]
    assert (r["wished"], r["total_cny"], r["over_limit"]) == (2, "1520.00", True)
    with SessionLocal() as s:
        c = s.get(models.Candidate, ids[1])
        c.status = "ordered"
        s.commit()
    r = ready.get("/api/picks/current").json()["wish_job"]["result"]
    assert (r["checked"], r["wished"], r["total_cny"], r["over_limit"]) == (1, 1, "20.00", False)
    with SessionLocal() as s:
        s.get(models.Candidate, ids[0]).status = "ordered"
        s.commit()
    assert ready.get("/api/picks/current").json()["wish_job"]["result"]["wished"] == 0
