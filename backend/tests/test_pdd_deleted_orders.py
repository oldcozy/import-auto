"""지운 주문 기억하기(이슈 #49): 다음 가져오기에 되살아나지 않고, 어디에도 나오지 않는다."""

from datetime import datetime

import pytest
from sqlalchemy import select

from app import models
from app import orders as orders_cli
from app.agent import jobs
from app.asap import match
from app.db import SessionLocal
from app.pdd import fill, imports, pick_orders

from tests.conftest import make_user
from tests.orders_helper import make_order
from tests.test_pdd_import import pdd_order, ready, send_orders, start_and_claim  # noqa: F401
from tests.test_pdd_orders import order_body
from tests.test_pdd_pick import AGENT

NO = "261127-000000000000001"


def rows() -> list[models.Order]:
    with SessionLocal() as session:
        return list(session.scalars(select(models.Order).order_by(models.Order.id)))


def imported(client, **kw) -> int:
    """가져오기 한 번으로 주문을 만들고 id를 돌려준다. 작업은 running으로 둔다."""
    job = start_and_claim(client)
    send_orders(client, job, [pdd_order(**kw)])
    return client.get("/api/orders").json()[0]["id"]


def finish(job_id: int) -> None:
    with SessionLocal() as session:
        session.get(models.Job, job_id).status = "done"
        session.commit()


def delete(client, order_id: int) -> None:
    assert client.delete(f"/api/orders/{order_id}").status_code == 204


def test_deleted_order_does_not_come_back(ready):  # noqa: F811
    """#41의 3번 순서: 지우기 → 같은 주문이 든 가져오기 결과."""
    job = start_and_claim(ready)
    send_orders(ready, job, [pdd_order()])
    delete(ready, ready.get("/api/orders").json()[0]["id"])
    finish(job["id"])

    summary = send_orders(ready, start_and_claim(ready), [pdd_order()])
    assert summary["created"] == 0 and summary["filled"] == 0 and summary["tracking_new"] == 0
    assert ready.get("/api/orders").json() == []
    assert len(rows()) == 1  # 지웠다는 기억만 남는다


def test_delete_while_import_running(ready):  # noqa: F811
    order_id = imported(ready)
    with SessionLocal() as session:
        running = session.scalar(select(models.Job).where(models.Job.kind == imports.KIND))
        job = {"id": running.id}
    delete(ready, order_id)
    summary = send_orders(ready, job, [pdd_order(tracking_no="SF9999999999999")])
    assert summary["created"] == 0 and summary["tracking_diff"] == []
    assert ready.get("/api/orders").json() == []
    assert rows()[0].tracking_no == "SF5140972469632"  # 지운 주문은 건드리지 않는다


def test_hidden_from_screens_and_actions(ready):  # noqa: F811
    order_id = imported(ready, tracking_no="", items=[{"title": "시험", "qty": 1, "unit_price_cny": "10"}])
    delete(ready, order_id)

    assert ready.get("/api/orders").json() == []
    assert ready.get("/api/orders?unbundled=true").json() == []
    assert ready.get("/api/orders?tracking=missing").json() == []
    for row in rows():
        assert ready.get(f"/api/orders?status={row.status}").json() == []
    assert set(ready.get("/api/orders/counts").json().values()) == {0}
    assert ready.get(f"/api/orders/{order_id}").status_code == 404
    assert ready.put(f"/api/orders/{order_id}", json=order_body()).status_code == 404
    assert ready.delete(f"/api/orders/{order_id}").status_code == 404
    assert ready.post(f"/api/orders/{order_id}/back-to-pick").status_code in (404, 409)
    assert not [t for t in ready.get("/api/home").json()["items"] if t["url"].startswith("/orders?filter=t")]


def test_hidden_from_auto_import(ready):  # noqa: F811
    order_id = imported(ready, delivery_status="运输中")
    delete(ready, order_id)
    with SessionLocal() as session:
        user = session.scalar(select(models.User))
        assert imports.oldest_open_order_no(session, user) == ""
        assert imports.known_orders(session, user) == [{"order_no": NO, "track": False}]
        for job in session.scalars(select(models.Job)):
            job.status = "done"
        assert imports.auto_import(session) == []
        assert not imports.has_unmatched(session, user.id)
        assert not imports.ready_to_bundle(session, user.id)


def test_hidden_from_fill(ready):  # noqa: F811
    order_id = imported(ready, items=[{"title": "시험", "qty": 1, "unit_price_cny": "10"}])
    with SessionLocal() as session:
        order = session.get(models.Order, order_id)
        order.asap_checked_at = datetime(2026, 12, 1)
        item_id = order.items[0].id
        owner_id = order.owner_id
        job = models.Job(owner_id=owner_id, kind=fill.KIND, status="running",
                         payload=f'{{"item_ids": [{item_id}], "needs": {{"{item_id}": ["name_en"]}}}}')
        session.add(job)
        session.commit()
        job_id = job.id
    delete(ready, order_id)

    # 지우기 전에 고른 작업도 지운 물건은 주지 않고 채우지 않는다
    assert ready.get(f"/api/agent/pdd/fill/{job_id}", headers=AGENT).json() == {"items": []}
    with SessionLocal() as session:
        job = session.get(models.Job, job_id)
        assert fill.apply_fill(session, job, [{"item_id": item_id, "name_en": "bag"}]) == 0
        assert fill.targets(session, owner_id) == []
        user = session.get(models.User, owner_id)
        assert fill.enqueue_if_needed(session, user) is None


def test_hidden_from_box_excel_and_match(logged_in):
    order = make_order(logged_in, order_body())
    with SessionLocal() as session:
        owner_id = session.get(models.Order, order["id"]).owner_id
        job = models.Job(owner_id=owner_id, kind=match.KIND, status="running", payload="{}")
        session.add(job)
        session.flush()
        assert [t["order_id"] for t in match.targets_for(session, job)] == [order["id"]]
        session.commit()
        job_id = job.id
    r = logged_in.post("/api/bundles", json={"purpose": "personal"})
    assert r.status_code in (200, 201), r.text
    bundle_id = r.json()["id"]
    delete(logged_in, order["id"])

    detail = logged_in.get(f"/api/bundles/{bundle_id}").json()
    assert detail["orders"] == [] and detail["available_orders"] == []
    assert logged_in.post(f"/api/bundles/{bundle_id}/orders", json={"order_ids": [order["id"]]}).status_code == 404
    with SessionLocal() as session:
        job = session.get(models.Job, job_id)
        # 지우기 전에 고른 '신청한 주문 찾기'도 지운 주문을 상자에 넣지 않는다
        assert match.targets_for(session, job) == []
        match.handle_result(session, job, "done", {
            "found": [{"order_ids": [order["id"]], "request_no": "GR000001", "state_text": "신청"}],
        })
        session.commit()
        assert session.get(models.Order, order["id"]).bundle_id is None
        assert match.unchecked_count(session, owner_id) == 0
        assert pick_orders.unsent_personal_cny(session, session.get(models.User, owner_id)) == 0
    assert "아직 안 보낸" not in str(logged_in.get("/api/home").json()["items"])


def test_deleted_order_leaves_bought_list(logged_in):
    """앱에서 산 물건(후보와 이어진 주문)을 지우면 고르기 화면 '산 물건'에서도 빠진다."""
    order = make_order(logged_in, order_body())
    with SessionLocal() as session:
        owner_id = session.get(models.Order, order["id"]).owner_id
        pick = models.PickRequest(owner_id=owner_id, prompt="시험")
        session.add(pick)
        session.flush()
        cand = models.Candidate(pick_id=pick.id, owner_id=owner_id, url="", title="시험", price_cny=1, status="ordered",
                                order_id=order["id"])
        session.add(cand)
        session.commit()
    assert len(logged_in.get("/api/picks/current").json()["pick"]["orders"]) == 1
    delete(logged_in, order["id"])
    assert logged_in.get("/api/picks/current").json()["pick"]["orders"] == []


def test_order_without_number_is_really_deleted(logged_in):
    order = make_order(logged_in, order_body(pdd_order_no=""))
    delete(logged_in, order["id"])
    assert rows() == []


def test_live_duplicate_is_updated_not_the_deleted_one(ready):  # noqa: F811
    first = imported(ready, tracking_no="")
    with SessionLocal() as session:
        owner_id = session.get(models.Order, first).owner_id
        session.add(models.Order(owner_id=owner_id, status="paid", pdd_order_no=NO))
        session.commit()
        job_id = session.scalar(select(models.Job.id).where(models.Job.kind == imports.KIND))
    delete(ready, first)
    summary = send_orders(ready, {"id": job_id}, [pdd_order()])
    assert summary["tracking_new"] == 1
    assert [o["tracking_no"] for o in ready.get("/api/orders").json()] == ["SF5140972469632"]
    with SessionLocal() as session:
        user = session.scalar(select(models.User))
        assert [k["track"] for k in imports.known_orders(session, user) if k["track"]] == [True]


def test_dropped_line_hides_deleted_order(ready):  # noqa: F811
    order_id = imported(ready)
    with SessionLocal() as session:
        job_id = session.scalar(select(models.Job.id).where(models.Job.kind == imports.KIND))
    bad = pdd_order(items=[{"title": "시험", "qty": 1, "unit_price_cny": "0"}])
    send_orders(ready, {"id": job_id}, [bad])
    with SessionLocal() as session:
        session.get(models.Order, order_id).synced_at = datetime(2000, 1, 1)
        session.commit()
        assert imports.dropped_lines(session)
    delete(ready, order_id)
    with SessionLocal() as session:
        assert imports.dropped_lines(session) == []
        assert jobs.loads(session.get(models.Job, job_id).payload)["dropped"]  # 기록 자체는 둔다


def test_restore_command(ready, capsys):  # noqa: F811
    """지우기 → 가져오기에 안 돌아옴 → 되돌리기 → 목록에 보이고 가져오기가 다시 채움. 다른 계정의 같은 번호는 그대로."""
    job = start_and_claim(ready)
    send_orders(ready, job, [pdd_order(tracking_no="")])
    order_id = ready.get("/api/orders").json()[0]["id"]
    make_user("other")
    with SessionLocal() as session:
        username = session.get(models.User, session.get(models.Order, order_id).owner_id).username
        other = session.scalar(select(models.User).where(models.User.username == "other"))
        session.add(models.Order(owner_id=other.id, status="deleted:paid", pdd_order_no=NO))
        session.commit()
    delete(ready, order_id)
    assert send_orders(ready, job, [pdd_order()])["created"] == 0
    assert ready.get("/api/orders").json() == []

    capsys.readouterr()
    orders_cli.main(["deleted", "--username", username])
    assert capsys.readouterr().out == f"{NO}  지우기 전: paid  물건 1개\n"  # 이름·금액은 찍지 않는다
    orders_cli.main(["restore", "--username", username, "--order-no", NO])

    [restored] = ready.get("/api/orders").json()
    assert restored["id"] == order_id and restored["status"] == "paid" and restored["bundle_id"] is None
    assert send_orders(ready, job, [pdd_order()])["tracking_new"] == 1
    assert ready.get("/api/orders").json()[0]["tracking_no"] == "SF5140972469632"
    assert [o.status for o in rows() if o.id != order_id] == ["deleted:paid"]  # 다른 계정은 그대로


@pytest.mark.parametrize("before", ["no_tracking", "failed"])
def test_restore_keeps_previous_status(logged_in, before):
    order = make_order(logged_in, order_body())
    with SessionLocal() as session:
        row = session.get(models.Order, order["id"])
        row.status = before
        owner_id = row.owner_id
        session.commit()
    delete(logged_in, order["id"])
    with SessionLocal() as session:
        assert orders_cli.restore(session, owner_id, order["pdd_order_no"]) == 1
    assert [o.status for o in rows()] == [before]


def test_restore_refuses_without_changing(logged_in):
    order = make_order(logged_in, order_body())
    username = logged_in.get("/api/me").json()["username"]
    for args, why in (
        (["--username", username, "--order-no", "261127-999999999999999"], "그 주문번호의 주문이 없어요"),
        (["--username", username, "--order-no", " "], "그 주문번호의 주문이 없어요"),
        (["--username", username, "--order-no", order["pdd_order_no"]], "지운 주문이 아니에요"),
        (["--username", "nobody", "--order-no", order["pdd_order_no"]], "그런 아이디가 없어요"),
    ):
        with pytest.raises(SystemExit, match=why):
            orders_cli.main(["restore", *args])
    assert [o.status for o in rows()] == ["paid"]
