"""시험용 주문서 만들기. 앱에서는 주문서를 가져오기(pdd_import)가 만들고, 손으로 만드는 API는 없다."""

from fastapi.testclient import TestClient

from app import models
from app.db import SessionLocal
from app.pdd.routes import OrderIn, _apply


def make_order(client: TestClient, body: dict) -> dict:
    """로그인한 계정의 결제된 주문서를 DB에 만들고, 화면 API가 주는 모양으로 돌려준다."""
    username = client.get("/api/me").json()["username"]
    with SessionLocal() as session:
        owner = session.query(models.User).filter_by(username=username).one()
        order = models.Order(owner_id=owner.id, status="paid")
        _apply(order, OrderIn(**body))
        session.add(order)
        session.commit()
        order_id = order.id
    r = client.get(f"/api/orders/{order_id}")
    assert r.status_code == 200, r.text
    return r.json()
