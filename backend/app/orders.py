"""잘못 지운 주문 되돌리기(이슈 #49). 서버에서 명령으로 한다. 화면에는 남의 주문을 보는 길이 없다.

    python -m app.orders deleted --username mom
    python -m app.orders restore --username mom --order-no <핀둬둬 주문번호>

주문번호, 지우기 전 상태, 물건 수만 찍는다(상품 이름·금액·주소는 찍지 않는다).
"""

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.pdd import common


def deleted_orders(session: Session, owner_id: int) -> list[models.Order]:
    return list(session.scalars(
        select(models.Order)
        .where(models.Order.owner_id == owner_id, ~common.NOT_DELETED)
        .options(selectinload(models.Order.items))
        .order_by(models.Order.pdd_order_no, models.Order.id)
    ))


def restore(session: Session, owner_id: int, order_no: str) -> int:
    """지우기 전 상태로 돌린다. 상자에는 넣지 않는다. 되돌린 수를 돌려주고, 못 하면 아무것도 바꾸지 않고 ValueError."""
    order_no = order_no.strip()
    rows = list(session.scalars(
        select(models.Order).where(models.Order.owner_id == owner_id, models.Order.pdd_order_no == order_no)
    )) if order_no else []
    if not rows:
        raise ValueError("그 주문번호의 주문이 없어요")
    deleted = [o for o in rows if common.is_deleted(o)]
    if not deleted:
        raise ValueError("지운 주문이 아니에요")
    for order in deleted:
        order.status = order.status.removeprefix(common.DELETED_PREFIX)
    session.commit()
    return len(deleted)


def main(argv: list[str] | None = None) -> None:
    from app.db import SessionLocal, init_db

    parser = argparse.ArgumentParser(prog="python -m app.orders")
    sub = parser.add_subparsers(dest="cmd", required=True)
    listing = sub.add_parser("deleted", help="지운 주문 목록")
    listing.add_argument("--username", required=True)
    back = sub.add_parser("restore", help="지운 주문 되돌리기")
    back.add_argument("--username", required=True)
    back.add_argument("--order-no", required=True)
    args = parser.parse_args(argv)

    init_db()
    with SessionLocal() as session:
        user = session.scalar(select(models.User).where(models.User.username == args.username.strip().lower()))
        if not user:
            raise SystemExit("그런 아이디가 없어요")
        if args.cmd == "deleted":
            rows = deleted_orders(session, user.id)
            if not rows:
                print("지운 주문이 없어요")
            for o in rows:
                before = o.status.removeprefix(common.DELETED_PREFIX)
                print(f"{o.pdd_order_no}  지우기 전: {before}  물건 {len(o.items)}개")
        else:
            try:
                restore(session, user.id, args.order_no)
            except ValueError as e:
                raise SystemExit(str(e)) from e
            print(f"되돌렸어요: {args.order_no.strip()}")


if __name__ == "__main__":
    sys.exit(main())
