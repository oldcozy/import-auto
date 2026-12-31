"""고르기(pdd_pick)·후보 목록·핀둬둬 설정 API."""

import pytest

from app import models
from app.agent import routes as agent_routes
from app.db import SessionLocal
from app.pdd import pick
from tests.conftest import login, make_user

AGENT = {"Authorization": "Bearer test-agent-token"}


def goods(n: int, **extra) -> dict:
    return {
        "url": f"https://mobile.yangkeduo.com/goods.html?goods_id={1000 + n}&refer_page=x",
        "title": f"시험 상품 {n}",
        "image_url": f"https://img.pddpic.com/{n}.jpg",
        "price_cny": "12.5",
        "options": ["흰색 / L", "검정 / L"],
        "sales_text": "已拼10万+件",
        "rating_text": "4.9",
        "seller": "시험 가게",
        "reason": "조건에 맞음",
        "shop_text": "시험 가게 · 已拼100万+ · 4.8",
        "price_note": "비슷한 상품 ¥10~¥15 중 ¥12.5",
        **extra,
    }


def set_profile(username: str = "mom", profile: str = "p-mom") -> None:
    with SessionLocal() as session:
        user = session.query(models.User).filter_by(username=username).one()
        user.aside_profile = profile
        session.commit()


def make_admin(username: str = "mom") -> None:
    with SessionLocal() as session:
        session.query(models.User).filter_by(username=username).one().is_admin = True
        session.commit()


@pytest.fixture
def ready(logged_in):
    """Aside 프로필이 있고 연결기가 켜진 상태."""
    set_profile()
    assert logged_in.get("/api/agent/ping", headers=AGENT).status_code == 200
    yield logged_in
    agent_routes._last_seen.clear()


def start(client, **body) -> dict:
    r = client.post("/api/picks", json={"prompt": "흰 면 티셔츠, 50위안 이하", "max_count": 5, **body})
    assert r.status_code == 201, r.text
    return r.json()


def run_job(client, status: str, result: dict, kinds=("pdd_pick",)) -> dict:
    claimed = client.post("/api/agent/jobs/claim", json={"kinds": list(kinds)}, headers=AGENT).json()["job"]
    assert claimed is not None
    r = client.post(f"/api/agent/jobs/{claimed['id']}/result", json={"status": status, "result": result}, headers=AGENT)
    assert r.status_code == 200 and r.json()["accepted"], r.text
    return claimed


def test_settings_have_no_auto_pay_switch(logged_in):
    """Aside 결제 스위치는 없다(2026-12-02에 뺌). 옛 화면이 auto_pay를 보내도 켜지지 않는다(DB 칸은 남아 있음)."""
    make_admin()  # 설정 저장은 관리자만
    s = logged_in.get("/api/pdd/settings").json()
    assert set(s) == {"pick_prompt", "pick_criteria", "default_pick_criteria"} and s["pick_prompt"] == ""
    r = logged_in.put("/api/pdd/settings", json={"auto_pay": True, "confirm_auto_pay": True})
    assert r.status_code == 200 and "auto_pay" not in r.json()
    with SessionLocal() as s:
        assert s.query(models.PddSettings).one().auto_pay is False


def test_pick_blocked_without_profile_but_not_when_pc_off(logged_in):
    agent_routes._last_seen.clear()
    r = logged_in.post("/api/picks", json={"prompt": "티셔츠"})
    assert r.status_code == 400 and "준비가 아직 안 됐어요" in r.json()["detail"]
    state = logged_in.get("/api/picks/current").json()
    assert "자동 도우미" in state["pick_block"] and "admin_detail" not in state  # 어머니 화면에 기술 설명 없음
    set_profile()
    # PC(연결기)가 꺼져 있어도 작업은 줄에 남는다(켜지면 돈다). 화면은 'PC가 꺼져 있어요'로 알린다.
    r = logged_in.post("/api/picks", json={"prompt": "티셔츠"})
    assert r.status_code == 201
    state = r.json()
    assert state["pick"]["job"]["status"] == "queued"
    assert state["agent_notice"].startswith("PC가 꺼져 있어요") and "알렸어요" not in state["agent_notice"]
    assert "연결기" not in state["agent_notice"] and "Aside" not in state["agent_notice"]


def test_pick_creates_job_and_remembers_prompt(ready):
    state = start(ready)
    assert state["pick"]["job"]["kind"] == "pdd_pick"
    assert state["pick"]["job"]["status"] == "queued"
    assert state["settings"]["pick_prompt"] == "흰 면 티셔츠, 50위안 이하"
    assert "진행 중" in state["pick_block"]
    # 진행 중이면 409
    assert ready.post("/api/picks", json={"prompt": "또"}).status_code == 409
    job = ready.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pick"]}, headers=AGENT).json()["job"]
    assert job["payload"] == {"pick_id": state["pick"]["id"], "criteria": pick.DEFAULT_PICK_CRITERIA,
                              "prompt": "흰 면 티셔츠, 50위안 이하", "max_count": 5}
    assert job["aside_profile"] == "p-mom"


def test_pick_result_filters_links_and_dedupes(ready):
    start(ready, max_count=3)
    raw = [
        goods(1),
        goods(1, title="같은 상품 다시"),  # 같은 goods_id
        goods(2, url="https://evil.example.com/goods.html?goods_id=1002"),  # 다른 사이트
        goods(3, url="https://yangkeduo.com/goods2.html?goods_id=1003"),
        goods(4, url="javascript:alert(1)"),
        goods(5, url="https://mobile.yangkeduo.com/search_result.html?goods_id=1005"),  # 상품 링크 아님
        goods(6, url="https://mobile.yangkeduo.com/goods.html?goods_id=abc"),
        "문자열 후보",
        goods(7, price_cny="¥8.80", options=[{"color": "빨강", "size": "M"}, "빨강 / M"], image_url="http://x/1.jpg"),
        goods(8, price_cny="0"),
        goods(9),  # max_count=3을 넘음
    ]
    run_job(ready, "done", {"candidates": raw})
    pick_state = ready.get("/api/picks/current").json()["pick"]
    cands = pick_state["candidates"]
    assert [c["goods_id"] for c in cands] == ["1001", "1003", "1007"]
    assert cands[0]["url"] == "https://mobile.yangkeduo.com/goods.html?goods_id=1001"
    assert cands[0]["title"] == "시험 상품 1"
    assert cands[0]["options"] == ["흰색 / L", "검정 / L"]
    assert cands[1]["url"] == "https://mobile.yangkeduo.com/goods.html?goods_id=1003"
    assert cands[2]["price_cny"] == "8.80"
    assert cands[2]["options"] == ["빨강 / M"]
    assert cands[2]["image_url"] == ""  # 핀둬둬 계열 https 사진만
    assert cands[0]["images"] == ["https://img.pddpic.com/1.jpg"]
    assert cands[0]["shop_text"] == "시험 가게 · 已拼100万+ · 4.8"
    assert cands[0]["price_note"] == "비슷한 상품 ¥10~¥15 중 ¥12.5"
    assert all(c["status"] == "new" for c in cands)
    assert pick_state["job"]["result"] == {"stage": "picked", "kept": 3, "dropped": 8}
    assert pick_state["job"]["status"] == "done"
    assert ready.get("/api/picks/current").json()["pick_block"] == ""


def test_pick_failed_or_bad_result_makes_no_candidates(ready):
    start(ready)
    run_job(ready, "failed", {"candidates": [goods(1)]})
    assert ready.get("/api/picks/current").json()["pick"]["candidates"] == []
    start(ready)
    run_job(ready, "done", {"candidates": "없음"})
    assert ready.get("/api/picks/current").json()["pick"]["candidates"] == []


def test_remove_restore_and_choose(ready):
    start(ready)
    run_job(ready, "done", {"candidates": [goods(1), goods(2, options=[])]})
    c1, c2 = ready.get("/api/picks/current").json()["pick"]["candidates"]
    r = ready.patch(f"/api/picks/candidates/{c1['id']}", json={"status": "removed"})
    assert r.status_code == 200 and r.json()["status"] == "removed"
    r = ready.patch(f"/api/picks/candidates/{c1['id']}", json={"status": "new", "chosen_option": "검정 / L", "chosen_qty": 3})
    assert r.json()["status"] == "new" and r.json()["chosen_option"] == "검정 / L" and r.json()["chosen_qty"] == 3
    assert ready.patch(f"/api/picks/candidates/{c1['id']}", json={"chosen_option": "없는 옵션"}).status_code == 400
    assert ready.patch(f"/api/picks/candidates/{c1['id']}", json={"chosen_qty": 0}).status_code == 422
    assert ready.patch(f"/api/picks/candidates/{c1['id']}", json={"status": "ordered"}).status_code == 422
    # 옵션 목록이 없는 상품은 글자를 그대로 받는다
    assert ready.patch(f"/api/picks/candidates/{c2['id']}", json={"chosen_option": "기본"}).status_code == 200


def test_other_account_cannot_see_or_change(ready, client):
    state = start(ready)
    run_job(ready, "done", {"candidates": [goods(1)]})
    cid = ready.get("/api/picks/current").json()["pick"]["candidates"][0]["id"]
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    assert client.get(f"/api/picks/{state['pick']['id']}").status_code == 404
    assert client.get("/api/picks/current").json()["pick"] is None
    assert client.patch(f"/api/picks/candidates/{cid}", json={"status": "removed"}).status_code == 404


def test_goods_url_rules():
    assert pick.goods_url("https://mobile.yangkeduo.com/goods.html?goods_id=123&x=1") == (
        "https://mobile.yangkeduo.com/goods.html?goods_id=123",
        "123",
    )
    assert pick.goods_url("https://user@mobile.yangkeduo.com/goods.html?goods_id=1") is None
    assert pick.goods_url("https://mobile.yangkeduo.com.evil.com/goods.html?goods_id=1") is None
    assert pick.goods_url("https://mobile.yangkeduo.com/goods.html?goods_id=1&goods_id=2") is None
    assert pick.goods_url(None) is None


def test_goods_url_takes_pinduoduo_domain_too():
    # 핀둬둬 웹은 두 도메인이 같은 곳이다. 둘 다 받고 같은 goods_id면 같은 링크로 정리한다(같은 상품 하나만 남김)
    for raw in ("https://mobile.pinduoduo.com/goods.html?goods_id=123&x=1", "https://pinduoduo.com/goods2.html?goods_id=123"):
        assert pick.goods_url(raw) == pick.goods_url("https://mobile.yangkeduo.com/goods.html?goods_id=123")
    assert pick.goods_url("https://mobile.pinduoduo.com.evil.com/goods.html?goods_id=1") is None
    assert pick.goods_url("https://m.pinduoduo.com/goods.html?goods_id=1") is None


def test_pick_criteria_edit_and_reset(ready):
    make_admin()  # 설정 저장은 관리자만
    s = ready.get("/api/pdd/settings").json()
    assert s["pick_criteria"] == "" and "판매점" in s["default_pick_criteria"]
    r = ready.put("/api/pdd/settings", json={"pick_criteria": "  후기 많은 곳만  "})
    assert r.json()["pick_criteria"] == "후기 많은 곳만"
    # 기준을 보내지 않으면 그대로
    assert ready.put("/api/pdd/settings", json={}).json()["pick_criteria"] == "후기 많은 곳만"
    start(ready)
    job = ready.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pick"]}, headers=AGENT).json()["job"]
    assert job["payload"]["criteria"] == "후기 많은 곳만"
    # [기본으로 되돌리기] = 빈 글자
    assert ready.put("/api/pdd/settings", json={"pick_criteria": ""}).json()["pick_criteria"] == ""
    too_long = "가" * (pick.MAX_CRITERIA + 1)
    assert ready.put("/api/pdd/settings", json={"pick_criteria": too_long}).status_code == 422
