"""다시 고르기(체크한 건 남기고 나머지 새로)와 고르기 목록 삭제."""

from decimal import Decimal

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


def claim(client, kind="pdd_pick"):
    return client.post("/api/agent/jobs/claim", json={"kinds": [kind]}, headers=AGENT).json()["job"]


def finish(client, job, result):
    r = client.post(f"/api/agent/jobs/{job['id']}/result", json={"status": "done", "result": result}, headers=AGENT)
    assert r.status_code == 200, r.text


def first_pick(client, n=5):
    client.post("/api/picks", json={"prompt": "티셔츠", "max_count": n})
    finish(client, claim(client), {"candidates": [goods(i) for i in range(1, n + 1)]})
    return client.get("/api/picks/current").json()["pick"]


def repick(client, keep, max_count=5, prompt="티셔츠 다시"):
    return client.post("/api/picks/repick", json={"prompt": prompt, "max_count": max_count, "keep_candidate_ids": keep})


# ---------------------------------------------------------------- 다시 고르기


def test_repick_keeps_checked_removes_rest_and_excludes_seen(ready):
    p = first_pick(ready)
    c = p["candidates"]
    keep = [c[0]["id"], c[2]["id"]]
    # 지운 상품과 최근 결제한 상품도 다시 고르지 않는다
    ready.delete(f"/api/candidates/{c[4]['id']}")
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        o = models.Order(owner_id=owner.id, status="paid")
        o.items.append(models.OrderItem(title="산 것", unit_price_cny=Decimal("1"), qty=1,
                                        url="https://mobile.yangkeduo.com/goods.html?goods_id=7777"))
        s.add(o)
        s.commit()

    r = repick(ready, keep)
    assert r.status_code == 201, r.text
    state = r.json()
    new_pick = state["pick"]
    assert new_pick["max_count"] == 3  # 5 - 남긴 2
    assert [x["id"] for x in new_pick["candidates"] if x["status"] == "new"] == keep  # 한 목록, 남긴 것이 위
    job = claim(ready)
    assert job["payload"]["max_count"] == 3 and job["payload"]["prompt"] == "티셔츠 다시"
    assert set(job["payload"]["exclude_goods_ids"]) == {"1001", "1002", "1003", "1004", "1005", "7777"}
    with SessionLocal() as s:
        statuses = {x.goods_id: x.status for x in s.query(models.Candidate).all()}
    assert statuses == {"1001": "new", "1002": "removed", "1003": "new", "1004": "removed", "1005": "deleted"}

    # 결과: 이미 본 상품은 서버가 거르고, 새로 고를 개수만큼만
    finish(ready, job, {"candidates": [goods(2), goods(5), goods(11), goods(12), goods(13), goods(14),
                                       goods(0, url="https://mobile.yangkeduo.com/goods.html?goods_id=7777")]})
    after = ready.get("/api/picks/current").json()["pick"]
    live = [x["goods_id"] for x in after["candidates"] if x["status"] == "new"]
    assert live == ["1001", "1003", "1011", "1012", "1013"]
    assert after["job"]["result"]["kept"] == 3
    # 뺀 것은 되살리기 목록에 남고, 지운 것은 안 보인다
    shown = {x["goods_id"]: x["status"] for x in after["candidates"]}
    assert "1005" not in shown


def test_repick_prompt_has_exclude_list():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("pj_x", Path(__file__).resolve().parents[2] / "scripts" / "pdd_jobs.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    text = m.pick_prompt("티셔츠", 3, "기준", ["1001", "1002", "x"])
    assert "다시 고르지 마세요" in text and "1001, 1002" in text and "x" not in text.split("다시 고르지 마세요")[1][:30]
    assert "다시 고르지" not in m.pick_prompt("티셔츠", 3, "기준", [])


def test_repick_blocked_while_picking_and_bad_input(ready):
    p = first_pick(ready, 3)
    ids = [c["id"] for c in p["candidates"]]
    assert repick(ready, ids, max_count=3).status_code == 400  # 남긴 게 최대 개수만큼
    assert repick(ready, [999999]).status_code == 404
    ready.patch(f"/api/picks/candidates/{ids[1]}", json={"status": "removed"})
    assert repick(ready, [ids[1]]).status_code == 409  # 뺀 것은 남길 수 없음
    assert repick(ready, [ids[0]]).status_code == 201
    assert repick(ready, [ids[0]]).status_code == 409  # 고르기 진행 중


def test_repick_with_nothing_checked(ready):
    p = first_pick(ready, 3)
    r = repick(ready, [], max_count=4)
    assert r.status_code == 201 and r.json()["pick"]["max_count"] == 4
    with SessionLocal() as s:
        assert {x.status for x in s.query(models.Candidate).all()} == {"removed"}


def test_repick_other_account_candidates_404(ready, client):
    p = first_pick(ready, 2)
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    set_profile("me", "p-me")
    assert repick(client, [p["candidates"][0]["id"]]).status_code == 404


def test_source_label(ready):
    p = first_pick(ready, 1)
    assert p["candidates"][0]["source"] == "pick" and p["candidates"][0]["source_text"] == "고르기: 티셔츠"
    ready.post("/api/picks/cart")
    finish(ready, claim(ready, "pdd_cart_import"), {"items": [
        {"url": "https://mobile.yangkeduo.com/goods.html?goods_id=8001", "title": "c", "option": "", "qty": 1}]})
    cands = ready.get("/api/picks/current").json()["pick"]["candidates"]
    by = {c["goods_id"]: c for c in cands}
    assert by["8001"]["source"] == "cart" and by["8001"]["source_text"] == "장바구니"
    assert by["1001"]["source"] == "pick"


# ---------------------------------------------------------------- 삭제


def test_delete_one_many_and_clear(ready):
    p = first_pick(ready, 5)
    ids = [c["id"] for c in p["candidates"]]
    assert ready.delete(f"/api/candidates/{ids[0]}").status_code == 204
    r = ready.post("/api/candidates/delete", json={"ids": [ids[1], ids[2]]})
    assert r.json() == {"deleted": 2}
    ready.patch(f"/api/picks/candidates/{ids[3]}", json={"status": "removed"})
    shown = ready.get("/api/picks/current").json()["pick"]["candidates"]
    assert [(c["id"], c["status"]) for c in shown] == [(ids[3], "removed"), (ids[4], "new")]
    # 지운 것은 되살릴 수도, 다시 지울 수도 없다
    assert ready.patch(f"/api/picks/candidates/{ids[0]}", json={"status": "new"}).status_code == 404
    assert ready.delete(f"/api/candidates/{ids[0]}").status_code == 404
    assert ready.post("/api/picks/clear").json() == {"deleted": 2}  # new + removed
    assert ready.get("/api/picks/current").json()["pick"]["candidates"] == []


def test_ordered_cannot_be_deleted_and_clear_keeps_it(ready):
    p = first_pick(ready, 2)
    c1, c2 = p["candidates"]
    with SessionLocal() as s:  # 앱에서 사서 가져오기가 주문서와 이은 후보(ordered)
        cand = s.get(models.Candidate, c1["id"])
        order = models.Order(owner_id=cand.owner_id, status="paid", source="import")
        order.items.append(models.OrderItem(title=cand.title, unit_price_cny=Decimal("12.5"), qty=1))
        s.add(order)
        s.flush()
        cand.status, cand.order_id = "ordered", order.id
        s.commit()
    assert ready.delete(f"/api/candidates/{c1['id']}").status_code == 409
    r = ready.post("/api/candidates/delete", json={"ids": [c1["id"], c2["id"]]})
    assert r.status_code == 409  # 하나라도 안 되면 아무것도 지우지 않음
    with SessionLocal() as s:
        assert s.get(models.Candidate, c2["id"]).status == "new"
    assert ready.post("/api/picks/clear").json() == {"deleted": 1}
    with SessionLocal() as s:
        assert s.get(models.Candidate, c1["id"]).status == "ordered"


def test_delete_only_mine(ready, client):
    p = first_pick(ready, 1)
    cid = p["candidates"][0]["id"]
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    assert client.delete(f"/api/candidates/{cid}").status_code == 404
    assert client.post("/api/candidates/delete", json={"ids": [cid]}).status_code == 404
    assert client.post("/api/picks/clear").json() == {"deleted": 0}
    with SessionLocal() as s:
        assert s.get(models.Candidate, cid).status == "new"


# ---------------------------------------------------------------- 다시 고르기가 새 후보 없이 끝나면 되돌린다


def statuses():
    with SessionLocal() as s:
        return {x.goods_id: x.status for x in s.query(models.Candidate).all()}


def live_goods(client):
    p = client.get("/api/picks/current").json()["pick"]
    return [x["goods_id"] for x in p["candidates"] if x["status"] == "new"]


def start_repick(client):
    """1001은 사람이 빼고 1002는 지운 뒤, 1003을 남기고 다시 고른다(1004·1005는 다시 고르기가 뺀다)."""
    c = first_pick(client)["candidates"]
    client.patch(f"/api/picks/candidates/{c[0]['id']}", json={"status": "removed"})
    client.delete(f"/api/candidates/{c[1]['id']}")
    assert repick(client, [c[2]["id"]]).status_code == 201
    return c


@pytest.mark.parametrize(
    "status,result",
    [("failed", {}), ("needs_check", {}), ("done", {"candidates": []}), ("done", {"candidates": [goods(4)]})],
)
def test_repick_without_new_candidates_restores(ready, status, result):
    start_repick(ready)
    job = claim(ready)
    url = f"/api/agent/jobs/{job['id']}/result"
    assert ready.post(url, json={"status": status, "result": result}, headers=AGENT).status_code == 200
    assert live_goods(ready) == ["1003", "1004", "1005"]
    assert statuses()["1001"] == "removed" and statuses()["1002"] == "deleted"
    # 결과가 두 번 와도 한 번만: 그 뒤에 사람이 뺀 것은 다시 살아나지 않는다
    four = next(x for x in ready.get("/api/picks/current").json()["pick"]["candidates"] if x["goods_id"] == "1004")
    ready.patch(f"/api/picks/candidates/{four['id']}", json={"status": "removed"})
    ready.post(url, json={"status": status, "result": result}, headers=AGENT)
    assert live_goods(ready) == ["1003", "1005"]


def test_repick_cancelled_restores_once(ready):
    start_repick(ready)
    job_id = ready.get("/api/picks/current").json()["pick"]["job"]["id"]
    assert ready.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    assert live_goods(ready) == ["1003", "1004", "1005"]
    four = next(x for x in ready.get("/api/picks/current").json()["pick"]["candidates"] if x["goods_id"] == "1004")
    ready.patch(f"/api/picks/candidates/{four['id']}", json={"status": "removed"})
    assert live_goods(ready) == ["1003", "1005"]


def test_repick_does_not_restore_bought(ready):
    """다시 고르는 동안 가져오기가 산 물건으로 이은 것은 되돌리지 않는다."""
    from app.pdd import wish

    c = first_pick(ready)["candidates"]
    ready.post("/api/picks/wish/open", json={"candidate_id": c[3]["id"]})
    assert repick(ready, []).status_code == 201
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        o = models.Order(owner_id=owner.id, status="paid")
        s.add(o)
        s.flush()
        assert wish.link_wished(s, owner.id, o, ["1004"]) == 1
        s.commit()
    job = claim(ready)
    ready.post(f"/api/agent/jobs/{job['id']}/result", json={"status": "failed", "result": {}}, headers=AGENT)
    assert live_goods(ready) == ["1001", "1002", "1003", "1005"]
    assert statuses()["1004"] == "ordered"
