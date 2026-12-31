"""이미 에이셉에 신청한 주문 찾기(asap_match). 할 일: docs/tasks/asap-match.md.

- 핀둬둬에서 가져온 주문 중 운송장이 있고 묶음이 없고 아직 확인하지 않은(asap_checked_at 비어 있음) 주문을 찾는다.
  묶음은 개인용 주문만 만든다. 판매용 주문은 찾아도 확인 표시만 남긴다(한 묶음에 섞지 않음).
- 작업 payload는 {}다(pdd가 가져오기 뒤 jobs.enqueue(..., "asap_match", {})로 줄 세운다).
  연결기는 GET /api/agent/asap/match/orders?job=…로 찾을 주문을 받고, 서버는 그 목록을 작업 payload에 적어 둔다.
  결과는 payload에 적어 둔 주문만 반영한다.
- 찾은 주문은 같은 신청서(GR…)끼리 묶음을 만든다(found_in_asap). 이미 그 신청서의 묶음이 있으면 거기에 넣는다.
- 못 찾은 주문은 asap_checked_at만 넣고 다시 찾지 않는다. 사람이 [다시 찾기]를 누르면 비우고 다시 찾는다.
- 읽기만 한다. 신청서 수정·삭제, 배송비 결제, 반송·교환은 하지 않는다. payload·result에 개인정보·통관번호를 넣지 않는다.
"""

import json
import re
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.agent import hold, jobs
from app.asap import status
from app.asap.rules import Purpose
from app.pdd import common

KIND = "asap_match"
MAX_PER_JOB = 30  # 한 작업에서 찾는 주문 수. 남으면 끝난 뒤 다음 작업을 줄 세운다.
DELIVERED = re.compile(r"배송\s*완료")

_REQUEST_NO = re.compile(r"^GR\d{6,}$")
_KR_TRACKING = re.compile(r"^\d{10,14}$")


def candidates_query(owner_id: int):
    """찾을 주문: 운송장 있음, 묶음 없음, 아직 확인 안 함(pdd common.needs_asap_match와 같은 기준).
    판매용도 찾기는 하지만 묶음은 개인용만 만든다(한 묶음에 섞지 않음). 판매용은 확인 표시만 남긴다."""
    return select(models.Order).where(
        models.Order.owner_id == owner_id,
        models.Order.tracking_no != "",
        models.Order.bundle_id.is_(None),
        models.Order.asap_checked_at.is_(None),
        common.NOT_DELETED,
    )


def unchecked_count(session: Session, owner_id: int) -> int:
    return len(session.scalars(candidates_query(owner_id)).all())


def enqueue_if_needed(session: Session, user: models.User, auto: bool = False) -> models.Job | None:
    """확인 안 한 주문이 있으면 찾기 작업을 하나 줄 세운다(진행 중이면 그것). auto: 저절로 돈 일(app/agent/hold.py)."""
    if not unchecked_count(session, user.id):
        return None
    job = jobs.enqueue(session, user, KIND, hold.auto_mark(auto))
    return job if auto else hold.by_person(job)


def latest_job(session: Session, owner_id: int) -> models.Job | None:
    return session.scalar(
        select(models.Job)
        .where(models.Job.owner_id == owner_id, models.Job.kind == KIND)
        .order_by(models.Job.id.desc())
        .limit(1)
    )


def targets_for(session: Session, job: models.Job) -> list[dict]:
    """연결기에 줄 주문(주문 번호·운송장만). 고른 목록을 작업 payload에 적어 결과를 받을 때 쓴다."""
    payload = jobs.loads(job.payload)
    if "order_ids" in payload:  # 같은 작업에서 다시 물으면 처음 고른 것을 준다
        ids = [i for i in payload["order_ids"] if isinstance(i, int)]
        orders = [session.get(models.Order, i) for i in ids]
        orders = [o for o in orders if o is not None and o.owner_id == job.owner_id and not common.is_deleted(o)]
    else:
        orders = list(session.scalars(candidates_query(job.owner_id).order_by(models.Order.id).limit(MAX_PER_JOB)))
        payload["order_ids"] = [o.id for o in orders]
        job.payload = json.dumps(payload, ensure_ascii=False)
        session.flush()
    return [{"order_id": o.id, "tracking_no": o.tracking_no.strip()} for o in orders]


# ---------------------------------------------------------------- 결과 반영


def _ship_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value or ""))
    except ValueError:
        return None


def status_from(state_text: str, kr_tracking: list[str], ship_day: date | None, today: date) -> str:
    """에이셉 단계 → 묶음 상태. 출고된 지 7일이 넘었거나 배송완료면 받은 것으로 둔다."""
    new = status.stage_of(state_text, kr_tracking) or "applied"  # 신청 내역에 있으면 적어도 신청은 됐다
    if new == "shipped":
        if DELIVERED.search(state_text or ""):
            return "received"
        if ship_day and today - ship_day > timedelta(days=status.RECEIVE_CHECK_DAYS):
            return "received"
    return new


def _bundle_for(session: Session, owner_id: int, request_no: str) -> models.Bundle | None:
    """그 신청서 번호를 가진 개인용 묶음(이미 찾았거나 앱에서 올린 것)."""
    rows = session.scalars(
        select(models.Bundle).where(
            models.Bundle.owner_id == owner_id,
            models.Bundle.purpose == Purpose.PERSONAL,
            models.Bundle.asap_request_no.contains(request_no),
        )
    ).all()
    for b in rows:
        if request_no in [x.strip() for x in b.asap_request_no.split(",")]:
            return b
    return None


def _new_bundle(session: Session, owner_id: int, found: dict, now: datetime) -> models.Bundle:
    ship_day = _ship_date(found["ship_date"])
    kr = found["kr_tracking_nos"]
    new = status_from(found["state_text"], kr, ship_day, now.date())
    shipped_at = datetime.combine(ship_day, datetime.min.time()) if ship_day else None
    bundle = models.Bundle(
        owner_id=owner_id,
        bundle_no=found["request_no"],
        purpose=Purpose.PERSONAL,
        status=new,
        found_in_asap=True,
        asap_request_no=found["request_no"],
        asap_state=found["state_text"],
        kr_carrier=found["kr_carrier"],
        kr_tracking_no=",".join(kr),
        ship_method=found["ship_method"],  # 수취인 칸의 항구(모르면 비움)
        asap_synced_at=now,
        created_at=now,  # 찾은 시각(서버 시각). 출고일을 모를 때 '받았나요?' 기준(status.receive_check_since)
    )
    if status.rank(new) >= status.rank("arrived"):
        bundle.arrived_at = shipped_at  # 입고 시각은 모른다. 출고일이 있으면 그 이전이므로 출고일로 둔다.
    if status.rank(new) >= status.rank("shipped"):
        bundle.shipped_at = shipped_at  # 출고일을 못 읽었으면 비워 둔다(지금 시각은 실제 출고일처럼 보인다)
    if new == "received":
        bundle.received_at = now
    session.add(bundle)
    session.flush()
    return bundle


def _clean_found(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    request_no = str(raw.get("request_no") or "")
    if not _REQUEST_NO.match(request_no):
        return None
    ids = [i for i in raw.get("order_ids") or [] if isinstance(i, int)]
    kr = [n for n in (re.sub(r"\D", "", str(x)) for x in raw.get("kr_tracking_nos") or []) if _KR_TRACKING.match(n)]
    return {
        "order_ids": ids,
        "request_no": request_no,
        "state_text": str(raw.get("state_text") or "").strip()[:50],
        "ship_date": str(raw.get("ship_date") or "")[:10],
        "kr_carrier": str(raw.get("kr_carrier") or "").strip()[:50],
        "kr_tracking_nos": list(dict.fromkeys(kr))[:5],
        "ship_method": status.ship_method_of(raw.get("ship_method")),
    }


def handle_result(session: Session, job: models.Job, status_: str, result: dict) -> None:
    if status_ != "done":
        return  # 멈춤(로그인 풀림 등)은 아무것도 바꾸지 않는다. 관리자 알림은 메인 jobs가 한다.
    allowed = {i for i in jobs.loads(job.payload).get("order_ids") or [] if isinstance(i, int)}
    now = jobs.now()

    def usable(order_id) -> models.Order | None:
        if order_id not in allowed:
            return None
        order = session.get(models.Order, order_id)
        if order is None or order.owner_id != job.owner_id or order.bundle_id is not None or common.is_deleted(order):
            return None
        return order

    business_found = 0

    bundles: dict[str, models.Bundle] = {}
    for raw in result.get("found") or []:
        found = _clean_found(raw)
        if found is None:
            continue
        orders = [o for o in (usable(i) for i in found["order_ids"]) if o is not None]
        # 판매용 주문은 개인용 묶음에 넣지 않는다(섞지 않음). 확인 표시만 남기고 사람이 본다.
        for order in [o for o in orders if o.purpose != Purpose.PERSONAL]:
            order.asap_checked_at = now
            business_found += 1
        orders = [o for o in orders if o.purpose == Purpose.PERSONAL]
        if not orders:
            continue
        no = found["request_no"]
        bundle = bundles.get(no) or _bundle_for(session, job.owner_id, no) or _new_bundle(session, job.owner_id, found, now)
        bundles[no] = bundle
        for order in orders:
            order.bundle_id = bundle.id
            order.asap_checked_at = now
    # 못 찾은 주문과 신청서를 하나로 정하지 못한 주문은 확인했다고만 적는다(다시 찾지 않음)
    for order_id in [*(result.get("none") or []), *(result.get("ambiguous") or [])]:
        order = usable(order_id)
        if order is not None:
            order.asap_checked_at = now
    session.flush()

    # 한 번에 다 못 찾았으면 다음 작업을 줄 세운다(이번에 고른 주문은 모두 확인됐거나 '모름'이라 줄어든다)
    progressed = bool(result.get("found") or result.get("none") or result.get("ambiguous"))
    if business_found:
        job.message = (job.message + f" 판매용 주문 {business_found}건은 신청 내역에 있었지만 묶지 않았어요.").strip()[:2000]
    owner = session.get(models.User, job.owner_id)
    if progressed and owner is not None and owner.aside_profile:
        enqueue_if_needed(session, owner, hold.is_auto(job))
    if progressed:
        _tell_ready_to_bundle(session, job.owner_id)


def _tell_ready_to_bundle(session: Session, owner_id: int) -> None:
    """찾기가 끝나 묶을 주문만 남았으면 '묶어서 보낼까요?'를 보낸다(pdd는 찾기 전에는 이 알림을 미룬다)."""
    from app.pdd import imports

    if imports.ready_to_bundle(session, owner_id):
        common.tell(session, owner_id, "상자에 모아 보낼까요?", "결제한 주문에 트래킹 넘버가 다 들어왔어요.", "/bundles")


jobs.on_result(KIND, handle_result)


# ---------------------------------------------------------------- 다시 찾기


def reset_checked(session: Session, owner_id: int, order_ids: list[int] | None = None) -> int:
    """확인했다는 표시를 지워 다시 찾게 한다. 묶음이 없는 주문만."""
    query = select(models.Order).where(
        models.Order.owner_id == owner_id,
        models.Order.tracking_no != "",
        models.Order.bundle_id.is_(None),
        models.Order.asap_checked_at.is_not(None),
        common.NOT_DELETED,
    )
    if order_ids is not None:
        query = query.where(models.Order.id.in_(order_ids))
    orders = session.scalars(query).all()
    for o in orders:
        o.asap_checked_at = None
    session.flush()
    return len(orders)
