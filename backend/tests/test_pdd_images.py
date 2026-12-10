"""후보 사진 더 가져오기(pdd_images): 장바구니 뒤 자동 줄 세우기, [사진 더 가져오기], 받은 사진 검사·저장."""

import json

import pytest

from app import models, notify
from app.agent import routes as agent_routes
from app.db import SessionLocal
from tests.conftest import login, make_user
from tests.test_pdd_pick import AGENT, goods, set_profile


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(notify, "notify", lambda *a, **k: 0)
    monkeypatch.setattr(notify, "notify_admins", lambda *a, **k: 0)


@pytest.fixture
def ready(logged_in):
    set_profile()
    logged_in.get("/api/agent/ping", headers=AGENT)
    yield logged_in
    agent_routes._last_seen.clear()


def claim(client, kind):
    return client.post("/api/agent/jobs/claim", json={"kinds": [kind]}, headers=AGENT).json()["job"]


def finish(client, job, status="done", result=None):
    r = client.post(f"/api/agent/jobs/{job['id']}/result", json={"status": status, "result": result or {}},
                    headers=AGENT)
    assert r.status_code == 200, r.text


def cart_item(n, image=None):
    return {"url": f"https://mobile.yangkeduo.com/goods.html?goods_id={5000 + n}", "title": f"장바구니 {n}",
            "image_url": image or f"https://img.pddpic.com/small{n}.jpg", "price_cny": "10", "option": "", "qty": 1}


def cart(client, items):
    client.post("/api/picks/cart")
    finish(client, claim(client, "pdd_cart_import"), "done", {"items": items})
    return client.get("/api/picks/current").json()


def big(n, k=3):
    return [f"https://img.pddpic.com/big{n}_{i}.jpg" for i in range(k)]


def test_cart_import_queues_images_automatically(ready):
    state = cart(ready, [cart_item(1), cart_item(2)])
    ids = [c["id"] for c in state["pick"]["candidates"]]
    assert sorted(state["images_pending"]) == sorted(ids) and state["images_job_active"] is True
    job = claim(ready, "pdd_images")
    assert job["payload"]["pick_id"] == state["pick"]["id"]
    assert [i["url"] for i in job["payload"]["items"]] == [
        "https://mobile.yangkeduo.com/goods.html?goods_id=5001", "https://mobile.yangkeduo.com/goods.html?goods_id=5002"]


def test_receive_saves_some_even_if_others_fail(ready):
    state = cart(ready, [cart_item(1), cart_item(2), cart_item(3)])
    c1, c2, c3 = state["pick"]["candidates"]
    job = claim(ready, "pdd_images")
    r = ready.post(f"/api/agent/pdd/images/{job['id']}", headers=AGENT, json={"images": {
        str(c1["id"]): big(1, 12) + ["https://evil.com/x.jpg", big(1)[0]],  # 10장까지, 남의 주소·중복 빼기
        # c2는 실패(결과 없음)
        str(c3["id"]): ["https://evil.com/only.jpg"],  # 받을 사진이 없음
        "9999": big(9),  # 이 작업의 후보가 아님
        "x": big(8),
    }})
    assert r.json() == {"saved": 1, "skipped": 3}
    finish(ready, job, "done", {"stage": "images"})
    cands = {c["id"]: c for c in ready.get("/api/picks/current").json()["pick"]["candidates"]}
    assert cands[c1["id"]]["images"] == big(1, 10) and cands[c1["id"]]["image_url"] == big(1)[0]
    assert cands[c2["id"]]["images"] == ["https://img.pddpic.com/small2.jpg"]
    assert cands[c3["id"]]["images"] == ["https://img.pddpic.com/small3.jpg"]
    assert ready.get("/api/picks/current").json()["images_pending"] == []


def test_small_cart_photo_kept_after_big_ones(ready):
    state = cart(ready, [cart_item(1)])
    c1 = state["pick"]["candidates"][0]
    job = claim(ready, "pdd_images")
    ready.post(f"/api/agent/pdd/images/{job['id']}", headers=AGENT, json={"images": {str(c1["id"]): big(1, 2)}})
    got = ready.get("/api/picks/current").json()["pick"]["candidates"][0]["images"]
    assert got == big(1, 2) + ["https://img.pddpic.com/small1.jpg"]


def test_does_not_overwrite_candidates_with_many_images(ready):
    state = cart(ready, [cart_item(1)])
    c1 = state["pick"]["candidates"][0]
    with SessionLocal() as s:
        s.get(models.Candidate, c1["id"]).images_json = json.dumps(big(7, 4))
        s.commit()
    job = claim(ready, "pdd_images")
    r = ready.post(f"/api/agent/pdd/images/{job['id']}", headers=AGENT, json={"images": {str(c1["id"]): big(1)}})
    assert r.json() == {"saved": 0, "skipped": 1}
    assert ready.get("/api/picks/current").json()["pick"]["candidates"][0]["images"] == big(7, 4)


def test_receive_needs_running_job_and_token(ready):
    cart(ready, [cart_item(1)])
    with SessionLocal() as s:
        job_id = s.query(models.Job).filter_by(kind="pdd_images").one().id
    assert ready.post(f"/api/agent/pdd/images/{job_id}", json={"images": {}}).status_code == 401
    assert ready.post(f"/api/agent/pdd/images/{job_id}", headers=AGENT, json={"images": {}}).status_code == 409


def test_more_images_button(ready):
    ready.post("/api/picks", json={"prompt": "x"})
    job = claim(ready, "pdd_pick")
    finish(ready, job, "done", {"candidates": [goods(1, images=big(1, 5)), goods(2, image_url="")]})
    state = ready.get("/api/picks/current").json()
    pick_id = state["pick"]["id"]
    c1, c2 = state["pick"]["candidates"]
    r = ready.post(f"/api/picks/{pick_id}/images")
    assert r.status_code == 200 and r.json()["images_pending"] == [c2["id"]]  # 사진 1장 이하만
    again = ready.post(f"/api/picks/{pick_id}/images")  # 진행 중이면 그 작업
    assert again.status_code == 200
    with SessionLocal() as s:
        assert s.query(models.Job).filter_by(kind="pdd_images").count() == 1
    # 다 끝나고 더 가져올 게 없으면 400
    job = claim(ready, "pdd_images")
    ready.post(f"/api/agent/pdd/images/{job['id']}", headers=AGENT, json={"images": {str(c2["id"]): big(2)}})
    finish(ready, job)
    assert ready.post(f"/api/picks/{pick_id}/images").status_code == 400


def test_other_account_cannot_start(ready, client):
    state = cart(ready, [cart_item(1)])
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    assert client.post(f"/api/picks/{state['pick']['id']}/images").status_code == 404


def test_same_body_twice_keeps_images(ready):
    """연결기 재전송(2026-12-10): 같은 사진 본문이 두 번 와도 후보 사진 목록은 첫 번째 뒤와 같고 두 번째는 saved 0."""
    state = cart(ready, [cart_item(1)])
    c1 = state["pick"]["candidates"][0]
    job = claim(ready, "pdd_images")
    body = {"images": {str(c1["id"]): big(1, 5)}}
    first = ready.post(f"/api/agent/pdd/images/{job['id']}", headers=AGENT, json=body)
    assert first.json()["saved"] == 1
    with SessionLocal() as s:
        after_first = s.get(models.Candidate, c1["id"]).images_json
    second = ready.post(f"/api/agent/pdd/images/{job['id']}", headers=AGENT, json=body)
    assert second.status_code == 200 and second.json()["saved"] == 0
    with SessionLocal() as s:
        assert s.get(models.Candidate, c1["id"]).images_json == after_first
