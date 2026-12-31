"""에이셉 쪽 API: 신청 정보(/api/asap/settings)와 묶음(/api/bundles).

- 로그인한 사람의 것만 보고 바꾼다. 다른 계정의 묶음·주문은 '없음'(404)으로 답한다.
- 관리자만 남의 묶음을 열어 본다(이슈 #48). 할 수 있는 것은 [에이셉에 올렸어요]·[에이셉에 없음]·엑셀 받기 셋이고,
  _get_for_help를 지나는 길뿐이다. 나머지는 _get_bundle이 403으로 막는다. 연 것과 누른 것은 helplog에 남긴다.
  수취인·통관번호·프로필·항구는 언제나 상자 주인 것을 쓴다(보는 사람 것이 아니다).
- 통관번호는 응답·오류 문구·로그에 넣지 않는다. 가린 값과 '적혀 있음' 여부만 준다.
- 판매용 묶음은 만들 수는 있지만 엑셀은 막는다(사업자 통관 준비 뒤). 판매용을 개인통관부호로 신청하는 길은 없다.
- 150달러를 넘어도 알리기만 한다. 묶음을 쪼개거나 금액을 낮추지 않는다.
- 주문서(orders)는 읽기만 하고, 묶음에 넣고 뺄 때 orders.bundle_id만 바꾼다.
"""

import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.agent import hold, jobs
from app.agent.routes import agent_state, require_agent
from app import notify, told
from app.asap import helplog, match, service, status, todo, upload
from app.asap.excel import ExcelError
from app.asap.rules import (
    SHIP_INCHEON,
    SHIP_METHODS,
    SHIP_PYEONGTAEK,
    Purpose,
    check_personal_customs_no,
    check_setting_format,
)
from app.auth import current_user, require_admin
from app.db import get_session
from app.pdd import common


class _QuietValidationRoute(APIRoute):
    """입력 형식 오류(422)에 보낸 값을 되돌려 주지 않는다(통관번호·주소가 응답에 남지 않게)."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "입력한 값을 다시 확인해 주세요.") from None

        return route


router = APIRouter(prefix="/api", route_class=_QuietValidationRoute)

EDITABLE_STATUSES = ("draft", "excel_made")  # 이 상태에서만 주문·항구를 바꾼다
LOCKED_MESSAGE = "에이셉에 이미 올린 상자라 바꿀 수 없어요."
NO_PROFILE_MESSAGE = "자동 도우미가 아직 준비되지 않았어요."
UPLOADING_MESSAGE = "에이셉에 올리는 중이라 바꿀 수 없어요. 올리기를 멈추거나 끝난 뒤에 바꿔 주세요."
CHECKING_MESSAGE = "에이셉에 신청됐는지 확인하고 있어요. 다시 누르지 마세요."
CHECKING_LOCKED_MESSAGE = "에이셉에 신청됐는지 확인하고 있어요. 확인이 끝난 뒤에 할 수 있어요."
NOT_YOURS_MESSAGE = "다른 사람 상자에서는 할 수 없어요."


# ---------------------------------------------------------------- 신청 정보


SETTING_FIELDS = (
    "recipient_name",
    "recipient_name_en",
    "zipcode",
    "address",
    "address_detail",
    "address_en",
    "address_detail_en",
    "phone",
)
FIELD_LIMITS = {
    "recipient_name": 50,
    "recipient_name_en": 100,
    "zipcode": 10,
    "address": 200,
    "address_detail": 200,
    "address_en": 200,
    "address_detail_en": 200,
    "phone": 30,
}


class SettingsIn(BaseModel):
    recipient_name: str | None = None
    recipient_name_en: str | None = None
    zipcode: str | None = None
    address: str | None = None
    address_detail: str | None = None
    address_en: str | None = None
    address_detail_en: str | None = None
    phone: str | None = None
    # 비어 오면 그대로 둔다. 형식 오류 문구에 번호를 넣지 않으려고 타입 검사도 직접 한다.
    personal_customs_no: Any = None
    # 에이셉 올리기에서 [신청하기]까지 누를지. 처음엔 끄고 쓴다(docs/tasks/asap-upload.md).
    auto_submit: bool | None = None


def _settings_out(row: models.AsapSettings | None) -> dict:
    data = {name: (getattr(row, name) if row else "") for name in SETTING_FIELDS}
    customs = row.personal_customs_no if row else ""
    business = row.business_no if row else ""
    data.update(
        personal_customs_no_masked=service.mask_number(customs),
        has_personal_customs_no=bool(customs),
        business_no_masked=service.mask_number(business),
        has_business_no=bool(business),
        last_ship_method=row.last_ship_method if row else None,
        auto_submit=bool(row.auto_submit) if row else False,
    )
    return data


@router.get("/asap/settings")
def get_asap_settings(
    user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    return _settings_out(session.get(models.AsapSettings, user.id))


@router.put("/asap/settings")
def put_asap_settings(
    body: SettingsIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> Any:
    if body.auto_submit and not user.is_admin:  # 끄는 것은 주인도 된다
        raise HTTPException(403, "에이셉 신청까지 자동으로 하기는 관리자만 켤 수 있어요")
    row = session.get(models.AsapSettings, user.id)
    changes: dict[str, str] = {}
    errors: dict[str, str] = {}  # 칸 이름 → 쉬운 말. 하나라도 있으면 아무것도 저장하지 않는다
    for name in SETTING_FIELDS:
        value = getattr(body, name)
        if value is None:
            continue
        value = value.strip()
        if len(value) > FIELD_LIMITS[name]:
            errors[name] = f"'{service.FIELD_LABELS[name]}'이 너무 길어요({FIELD_LIMITS[name]}자까지)."
            continue
        if value != ((getattr(row, name) or "") if row else ""):  # 화면은 모든 칸을 보낸다. 바꾼 칸만 형식을 본다
            if name == "recipient_name_en":
                value = value.replace("\u2019", "'")  # 아이폰 자판은 '를 ’로 바꿔 넣는다
            problem = check_setting_format(name, value)
            if problem:
                errors[name] = problem
                continue
            changes[name] = value

    raw = body.personal_customs_no
    if raw is not None:
        customs = re.sub(r"[\s-]", "", raw).upper() if isinstance(raw, str) else None
        if customs is None or (customs and check_personal_customs_no(customs)):
            errors["personal_customs_no"] = "개인통관고유부호 형식이 맞지 않아요(P와 숫자 12자리)."
        elif customs:
            changes["personal_customs_no"] = customs

    if errors:
        return JSONResponse(status_code=400, content={"detail": "\n".join(errors.values()), "fields": errors})

    if row is None:
        row = models.AsapSettings(user_id=user.id)
        session.add(row)
    for name, value in changes.items():
        setattr(row, name, value)

    if body.auto_submit is not None:
        row.auto_submit = body.auto_submit

    session.commit()
    return _settings_out(row)


# ---------------------------------------------------------------- 묶음


class BundleIn(BaseModel):
    purpose: str = Purpose.PERSONAL.value


class BundleUpdate(BaseModel):
    ship_method: int | None = None
    note: str | None = Field(default=None, max_length=2000)
    status: str | None = None


class OrderIds(BaseModel):
    order_ids: list[int] = Field(min_length=1, max_length=200)


def _find_bundle(session: Session, bundle_id: int) -> models.Bundle | None:
    return session.scalar(
        select(models.Bundle)
        .where(models.Bundle.id == bundle_id)
        .options(selectinload(models.Bundle.orders).selectinload(models.Order.items))
    )


def _get_bundle(session: Session, user: models.User, bundle_id: int) -> models.Bundle:
    """내 상자만. 남의 상자는 관리자에게는 403, 그 밖에는 있는지도 알리지 않는다(404)."""
    bundle = _find_bundle(session, bundle_id)
    if bundle is None or (bundle.owner_id != user.id and not user.is_admin):
        raise HTTPException(404, "상자를 찾을 수 없어요.")
    if bundle.owner_id != user.id:
        raise HTTPException(403, NOT_YOURS_MESSAGE)
    return bundle


def _get_to_view(session: Session, user: models.User, bundle_id: int) -> models.Bundle:
    """내 상자, 관리자는 남의 상자도(보기만)."""
    bundle = _find_bundle(session, bundle_id)
    if bundle is None or (bundle.owner_id != user.id and not user.is_admin):
        raise HTTPException(404, "상자를 찾을 수 없어요.")
    return bundle


def _get_for_help(session: Session, user: models.User, bundle_id: int) -> tuple[models.Bundle, bool]:
    """내 상자, 관리자는 올리기가 막힌 남의 상자도. (상자, 남의 상자인가)
    쓰기 잠금을 먼저 잡고 읽는다: 관리자가 누르는 사이 주인이 다시 올리거나 늦은 결과가 와도 엇갈리지 않게."""
    _get_to_view(session, user, bundle_id)
    jobs._lock(session)
    session.expire_all()
    bundle = _get_to_view(session, user, bundle_id)
    helping = bundle.owner_id != user.id
    if helping and not upload.can_help(session, _owner(session, bundle), bundle):
        if upload.active_job(session, bundle):
            raise HTTPException(400, "지금 에이셉에 올리는 중이에요. 끝난 뒤에 다시 봐 주세요.")
        raise HTTPException(400, "올리기가 막힌 상자가 아니에요. 화면을 다시 불러와 주세요.")
    return bundle, helping


def _owner(session: Session, bundle: models.Bundle) -> models.User:
    owner = session.get(models.User, bundle.owner_id)
    assert owner is not None  # 계정이 지워지면 상자도 함께 지워진다(CASCADE)
    return owner


def _require_editable(bundle: models.Bundle, session: Session | None = None) -> None:
    if bundle.status not in EDITABLE_STATUSES:
        raise HTTPException(400, LOCKED_MESSAGE)
    if session is not None and upload.active_job(session, bundle):
        raise HTTPException(400, UPLOADING_MESSAGE)
    if session is not None and upload.unknown_submit(upload.latest_job(session, bundle)):
        # 이미 신청됐을 수 있다. 주문을 빼서(또는 상자를 지워서) 새 상자에 넣으면 두 번 신청될 수 있다
        raise HTTPException(400, CHECKING_LOCKED_MESSAGE)


def _mark_changed(bundle: models.Bundle) -> None:
    """엑셀을 받은 뒤 내용이 바뀌면 다시 받게 한다."""
    if bundle.status == "excel_made":
        bundle.status = "draft"


def _next_bundle_no(session: Session, user: models.User) -> str:
    prefix = datetime.now().strftime("%y%m%d") + "-"
    existing = session.scalars(
        select(models.Bundle.bundle_no).where(
            models.Bundle.owner_id == user.id, models.Bundle.bundle_no.like(prefix + "%")
        )
    ).all()
    numbers = [int(no[len(prefix) :]) for no in existing if no[len(prefix) :].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1}"


@router.get("/bundles")
def list_bundles(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> list[dict]:
    bundles = session.scalars(
        select(models.Bundle)
        .where(models.Bundle.owner_id == user.id)
        .options(selectinload(models.Bundle.orders).selectinload(models.Order.items))
        .order_by(models.Bundle.id.desc())
    ).all()
    return [{**service.bundle_summary(b), "checking": upload.help_needed(session, b) == upload.HELP_UNKNOWN} for b in bundles]


@router.get("/bundles/others")
def list_others(admin: models.User = Depends(require_admin), session: Session = Depends(get_session)) -> list[dict]:
    """관리자 전용: 다른 사람의 아직 신청 안 한 상자. 신청됐는지 모르는 것 → 올리기가 멈춘 것 → 나머지(각각 최근 것부터)."""
    if jobs.mark_stale(session):
        session.commit()
    rows = session.scalars(
        select(models.Bundle)
        .where(models.Bundle.owner_id != admin.id, models.Bundle.status.in_(EDITABLE_STATUSES))
        .options(selectinload(models.Bundle.orders).selectinload(models.Order.items))
        .order_by(models.Bundle.id.desc())
    ).all()
    out = [
        {**service.bundle_summary(b), "owner_name": todo.owner_name(_owner(session, b)), "help": upload.help_needed(session, b)}
        for b in rows
    ]
    return sorted(out, key=lambda b: (upload.HELP_UNKNOWN, upload.HELP_STUCK, "").index(b["help"]))


@router.get("/asap/available")
def available_count(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """배송신청 목록 위: 상자에 넣을 수 있는(아직 안 보낸) 개인용 결제 주문과 물건 수."""
    orders = session.scalars(
        select(models.Order)
        .where(
            models.Order.owner_id == user.id,
            models.Order.purpose == Purpose.PERSONAL,
            models.Order.bundle_id.is_(None),
            models.Order.status.in_(service.BUNDLEABLE_ORDER_STATUSES),
        )
        .options(selectinload(models.Order.items))
    ).all()
    return {
        "order_count": len(orders),
        "item_count": sum(len(o.items) for o in orders),
        "is_admin": user.is_admin,
        # 받는 사람 정보(신청 정보)가 비었으면 배송신청 위에 '먼저 적어 주세요'
        "settings_missing": todo.settings_missing(session.get(models.AsapSettings, user.id)),
    }


@router.post("/bundles", status_code=201)
def create_bundle(
    body: BundleIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    if body.purpose not in (Purpose.PERSONAL, Purpose.BUSINESS):
        raise HTTPException(400, "용도는 개인용이나 판매용이어야 해요.")
    bundle = models.Bundle(
        owner_id=user.id,
        bundle_no=_next_bundle_no(session, user),
        purpose=body.purpose,
        created_at=datetime.now().replace(microsecond=0),  # 화면 이름 '11월 29일 상자'의 날짜(서버 시각)
    )
    session.add(bundle)
    session.commit()
    session.expire_all()
    return service.bundle_summary(_get_bundle(session, user, bundle.id))


def _detail(session: Session, user: models.User, bundle_id: int) -> dict:
    """상자 화면. user는 보는 사람이고, 신청 정보·항구·프로필은 상자 주인 것으로 따진다."""
    jobs.mark_stale(session)  # 오래 결과가 없는 올리기는 '확인 필요'로
    session.commit()
    session.expire_all()  # 커밋 뒤에도 묶음에 든 주문 목록을 새로 읽는다(expire_on_commit=False)
    bundle = _get_to_view(session, user, bundle_id)
    owner = _owner(session, bundle)
    mine = owner.id == user.id
    settings = session.get(models.AsapSettings, owner.id)
    available = session.scalars(
        select(models.Order)
        .where(
            models.Order.owner_id == owner.id,
            models.Order.purpose == bundle.purpose,
            models.Order.bundle_id.is_(None),
            models.Order.status.in_(service.BUNDLEABLE_ORDER_STATUSES),
        )
        .options(selectinload(models.Order.items))
        .order_by(models.Order.id.desc())
    ).all() if mine else []  # 남의 상자에는 넣을 수 없으므로 보이지도 않는다
    previous = service.previous_ship_method(session, owner.id, settings, exclude_id=bundle.id)
    data = service.bundle_detail(bundle, settings, list(available), previous)
    data.update(_upload_info(session, user, owner, bundle, settings, data["check"]))
    data.update(
        mine=mine,
        owner_name=todo.owner_name(owner),
        # 남의 상자: 관리자가 지금 [에이셉에 올렸어요]·엑셀 받기를 할 수 있는가
        can_help=not mine and upload.can_help(session, owner, bundle),
    )
    return data


def _upload_block(
    session: Session, owner: models.User, bundle: models.Bundle, check: dict, latest: models.Job | None
) -> str:
    """상자 주인이 [에이셉에 올리기]를 누를 수 없는 이유. 없으면 빈 글자."""
    if bundle.purpose != "personal":
        return service.BUSINESS_NOT_READY
    if bundle.status not in EDITABLE_STATUSES or bundle.asap_request_no:
        return "이미 에이셉에 올린 상자예요."
    if latest and latest.status in ("queued", "running"):
        return "올리기가 이미 진행 중이에요."
    if upload.unknown_submit(latest):
        return CHECKING_MESSAGE
    if not check["can_download"]:
        return "엑셀을 받을 수 없는 문제가 있어요. 위 빨간 칸을 먼저 고쳐 주세요."
    if not owner.aside_profile:
        return NO_PROFILE_MESSAGE
    return ""


TELL_ADMIN_HOURS = 12


def _tell_admins_once(session: Session, key: str, title: str, body: str) -> None:
    """어머니 화면에 '관리자(아들)에게 알렸어요'를 보일 때 실제로 알린다. 같은 일은 12시간에 한 번."""
    import time

    now = time.time()
    last = told.at(key)
    if last is not None and now - last < TELL_ADMIN_HOURS * 3600:
        return
    told.mark(key, now)
    notify.notify_admins(session, title, body, "/")


def _upload_info(
    session: Session,
    user: models.User,
    owner: models.User,
    bundle: models.Bundle,
    settings: models.AsapSettings | None,
    check: dict,
) -> dict:
    latest = upload.latest_job(session, bundle)
    block = _upload_block(session, owner, bundle, check, latest)
    view = upload.job_state(latest)
    if view is not None and not user.is_admin:
        view["admin_detail"] = ""  # 누른 뒤 기록은 관리자에게만
    agent = agent_state()
    if user.id == owner.id and not owner.aside_profile and bundle.status in EDITABLE_STATUSES:
        _tell_admins_once(session, f"profile:{owner.id}", "자동 도우미 프로필이 없어요", f"계정 {owner.username}: set-profile이 필요해요")
    admin_notes: list[str] = []
    if user.is_admin:
        # 기술 설명은 관리자에게만 보인다
        if not owner.aside_profile:
            admin_notes.append("이 계정의 aside_profile이 비어 있어요: python -m app.users set-profile --username ... --profile ...")
        if not agent["online"]:
            seen = agent.get("last_seen_seconds_ago")
            admin_notes.append(
                "연결기(scripts/agent.py)가 꺼져 있어요" + (f"(마지막 접속 {seen}초 전)" if seen is not None else "(접속 기록 없음)")
            )
    return {
        "is_admin": user.is_admin,
        "admin_notes": admin_notes,
        "asap_request_no": bundle.asap_request_no,
        "upload": view,
        "upload_block": block,
        # 시험 올리기(ready) 뒤 [에이셉에 신청하기]를 누를 수 없는 이유. 시험이 없으면 None.
        "submit_block": _submit_block(owner, bundle, settings, latest, session)
        if view and view["view"] == "ready" and user.id == owner.id
        else None,
        "agent_online": agent["online"],
        "has_aside_profile": bool(owner.aside_profile),
        "auto_submit": bool(settings.auto_submit) if settings else False,
    }


@router.get("/asap/todo")
def asap_todo(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """처음 화면 할 일(에이셉). 메인 /api/home에도 register_todo로 들어간다."""
    return {"items": todo.asap_todo(session, user)}


@router.get("/bundles/{bundle_id}")
def get_bundle(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    bundle = _get_to_view(session, user, bundle_id)
    if bundle.owner_id != user.id:
        helplog.opened(session, user, bundle)
        session.commit()
    return _detail(session, user, bundle_id)


def _mark_applied(session: Session, user: models.User, bundle_id: int) -> dict:
    """[에이셉에 올렸어요]: 신청 내역에서 본 상자(또는 엑셀로 직접 올린 상자)를 '신청함'으로."""
    if _get_to_view(session, user, bundle_id).status == "applied":
        return get_bundle(bundle_id, user, session)  # 대답을 못 받아 다시 누름
    bundle, helping = _get_for_help(session, user, bundle_id)
    # 신청됐는지 모르게 끝난 뒤 내용이 바뀌어 '모으는 중'으로 돌아간 상자도 관리자가 확인했으면 된다
    checked = user.is_admin and bundle.status == "draft" and upload.unknown_submit(upload.latest_job(session, bundle))
    if bundle.status != "excel_made" and not checked:
        raise HTTPException(400, "엑셀을 먼저 받아 주세요." if bundle.status == "draft" else "지금은 그 상태로 바꿀 수 없어요.")
    bundle.status = "applied"
    bundle.applied_at = datetime.now().replace(microsecond=0)
    if helping:
        helplog.record(session, user, bundle, helplog.APPLIED)
    session.commit()
    return _detail(session, user, bundle_id)


@router.put("/bundles/{bundle_id}")
def update_bundle(
    bundle_id: int,
    body: BundleUpdate,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    fields = body.model_fields_set
    if fields == {"status"} and body.status == "applied":
        return _mark_applied(session, user, bundle_id)
    bundle = _get_bundle(session, user, bundle_id)

    if "ship_method" in fields and body.ship_method != bundle.ship_method:
        _require_editable(bundle, session)
        if body.ship_method is not None and body.ship_method not in (SHIP_INCHEON, SHIP_PYEONGTAEK):
            raise HTTPException(400, "항구는 해운인천(29)이나 평택해운(31)만 고를 수 있어요.")
        bundle.ship_method = body.ship_method
        _mark_changed(bundle)

    if "note" in fields and body.note is not None:
        bundle.note = body.note.strip()

    if "status" in fields and body.status is not None and body.status != bundle.status:
        allowed = {("excel_made", "applied"), ("applied", "excel_made")}
        if (bundle.status, body.status) not in allowed:
            if body.status == "applied":
                raise HTTPException(400, "엑셀을 먼저 받아 주세요.")
            raise HTTPException(400, "지금은 그 상태로 바꿀 수 없어요.")
        bundle.status = body.status
        bundle.applied_at = datetime.now().replace(microsecond=0) if body.status == "applied" else None

    session.commit()
    return _detail(session, user, bundle_id)


@router.delete("/bundles/{bundle_id}")
def delete_bundle(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    bundle = _get_bundle(session, user, bundle_id)
    if bundle.status not in EDITABLE_STATUSES or bundle.asap_request_no:
        raise HTTPException(400, "에이셉에 신청하기 전인 상자만 지울 수 있어요.")
    _require_editable(bundle, session)
    for order in bundle.orders:
        order.bundle_id = None
    session.flush()
    session.delete(bundle)
    session.commit()
    return {"ok": True}


@router.post("/bundles/{bundle_id}/orders")
def add_orders(
    bundle_id: int,
    body: OrderIds,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    bundle = _get_bundle(session, user, bundle_id)
    _require_editable(bundle, session)
    orders = session.scalars(
        select(models.Order).where(
            models.Order.id.in_(body.order_ids), models.Order.owner_id == user.id, common.NOT_DELETED
        )
    ).all()
    if len(orders) != len(set(body.order_ids)):
        raise HTTPException(404, "주문을 찾을 수 없어요.")

    changed = False
    for order in orders:
        if order.bundle_id == bundle.id:
            continue
        if order.bundle_id is not None:
            raise HTTPException(400, f"주문 {service.order_label(order)}은 이미 다른 상자에 들어 있어요.")
        if order.purpose != bundle.purpose:
            raise HTTPException(400, "용도가 다른 주문은 넣을 수 없어요. 개인용과 판매용은 상자를 나눠 주세요.")
        if order.status not in service.BUNDLEABLE_ORDER_STATUSES:
            raise HTTPException(400, f"주문 {service.order_label(order)}은 아직 결제한 주문이 아니에요.")
        order.bundle_id = bundle.id
        changed = True
    if changed:
        _mark_changed(bundle)
    session.commit()
    return _detail(session, user, bundle_id)


@router.delete("/bundles/{bundle_id}/orders/{order_id}")
def remove_order(
    bundle_id: int,
    order_id: int,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    bundle = _get_bundle(session, user, bundle_id)
    _require_editable(bundle, session)
    order = next((o for o in bundle.orders if o.id == order_id), None)
    if order is None:
        raise HTTPException(404, "이 상자에 그 주문이 없어요.")
    order.bundle_id = None
    _mark_changed(bundle)
    session.commit()
    return _detail(session, user, bundle_id)


@router.post("/bundles/{bundle_id}/excel")
def download_excel(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> Response:
    if jobs.mark_stale(session):  # 신호가 끊긴 신청도 '신청됐는지 모름'으로 보고 막는다
        session.commit()
    bundle, helping = _get_for_help(session, user, bundle_id)
    _require_editable(bundle)
    if upload.unknown_submit(upload.latest_job(session, bundle)):
        # 이미 신청됐을 수 있다. 이 엑셀을 직접 올리면 두 번 신청될 수 있다(주인도 관리자도)
        raise HTTPException(400, CHECKING_LOCKED_MESSAGE)
    if bundle.purpose != Purpose.PERSONAL:
        return _excel_error([service.BUSINESS_NOT_READY])

    settings = session.get(models.AsapSettings, bundle.owner_id)  # 관리자가 받아도 상자 주인의 수취인·통관번호
    previous = service.previous_ship_method(session, bundle.owner_id, settings, exclude_id=bundle.id)
    try:
        result, method = service.build_excel(bundle, settings, previous)
    except ExcelError as e:
        return _excel_error(e.problems)
    if settings is None:  # build가 수취인 검사로 막으므로 여기 오지 않는다
        raise HTTPException(400, "신청 정보를 먼저 적어 주세요.")
    # 이 상자의 항구를 고정해 두어 다시 받아도 같은 항구가 되게 한다.
    # 다음 상자의 기본 항구는 실제로 신청된 상자로 정한다(service.previous_ship_method). 여기서는 바꾸지 않는다.
    bundle.ship_method = method
    if bundle.status == "draft":
        bundle.status = "excel_made"
    if helping:
        helplog.record(session, user, bundle, helplog.EXCEL)
    session.commit()

    return Response(
        content=result.content,
        media_type="application/vnd.ms-excel",
        headers={"Content-Disposition": f'attachment; filename="asap_{bundle.bundle_no}.xls"'},
    )


def _excel_error(problems: list[str]) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": "\n".join(problems), "problems": problems})


# ---------------------------------------------------------------- 에이셉에 자동으로 올리기(Aside)


def _require_login(session: Session, user: models.User) -> None:
    """에이셉 로그인이 풀린 것을 알면 올리기·신청을 줄 세우지 않고 알린다(app/agent/hold.py)."""
    message = hold.refuse(session, user, upload.KIND)
    if message:
        session.commit()  # 줄 세운 로그인 확인을 남긴다
        raise HTTPException(400, message)


@router.post("/bundles/{bundle_id}/upload")
def approve_upload(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> Any:
    """사람의 승인. 엑셀 막힘이 없는 개인용 묶음만 올리기 작업을 만든다.

    auto_submit이 꺼져 있으면(기본) 시험 올리기다: 끝까지 채우고 확인만 하고 [신청하기]는 누르지 않는다.
    """
    session.expire_all()
    bundle = _get_bundle(session, user, bundle_id)
    settings = session.get(models.AsapSettings, user.id)
    latest = upload.latest_job(session, bundle)
    check = service.bundle_check(bundle, settings)
    block = _upload_block(session, user, bundle, check, latest)
    if block:
        raise HTTPException(400, block)
    _require_login(session, user)
    previous = service.previous_ship_method(session, user.id, settings, exclude_id=bundle.id)
    try:
        result, method = service.build_excel(bundle, settings, previous)
    except ExcelError as e:
        return _excel_error(e.problems)
    assert settings is not None  # build_excel이 수취인·통관번호 검사로 막는다
    # 엑셀 받기와 같이 항구를 고정한다(올리는 동안 다른 상자 때문에 엑셀이 바뀌지 않게).
    # last_ship_method는 신청이 끝났을 때(upload.handle_result) 바꾼다.
    bundle.ship_method = method
    if bundle.status == "draft":
        bundle.status = "excel_made"
    upload_payload = upload.make_payload(bundle, result.content, settings.auto_submit)
    jobs.enqueue(session, user, upload.KIND, upload_payload, bundle_id=bundle.id)
    session.commit()
    return _detail(session, user, bundle_id)


def _changed_since_test(session: Session, bundle: models.Bundle, latest: models.Job) -> str:
    """미리 채워 본 뒤 무엇이 바뀌었는지 한 줄(항구·물건 수·트래킹 넘버). 모르면 빈 글자."""
    payload = jobs.loads(latest.payload)
    changes = []
    before = payload.get("ship_method")
    settings = session.get(models.AsapSettings, bundle.owner_id)
    previous = service.previous_ship_method(session, bundle.owner_id, settings, exclude_id=bundle.id)
    now_method = service.effective_ship_method(bundle, previous)
    if isinstance(before, int) and before != now_method:
        name = lambda m: SHIP_METHODS.get(m, str(m))  # noqa: E731
        changes.append(f"항구가 바뀌었어요({name(before)} → {name(now_method)})")
    count = sum(len(o.items) for o in bundle.orders)
    if isinstance(payload.get("item_count"), int) and payload["item_count"] != count:
        changes.append(f"물건 수가 바뀌었어요({payload['item_count']}개 → {count}개)")
    if "tracking_nos" in payload and sorted(payload["tracking_nos"]) != sorted(upload.tracking_numbers(bundle)):
        changes.append("트래킹 넘버가 바뀌었어요")
    return ", ".join(changes)


def _submit_block(
    user: models.User,
    bundle: models.Bundle,
    settings: models.AsapSettings | None,
    latest: models.Job | None,
    session: Session | None = None,
) -> str:
    """시험 올리기 뒤 신청 승인을 막는 이유. 없으면 빈 글자."""
    state = upload.job_state(latest)
    if latest is None or state is None or state["view"] != "ready" or state["submit"]:
        return "신청서 미리 채워 보기를 먼저 해 주세요."
    if bundle.purpose != "personal":
        return service.BUSINESS_NOT_READY
    if bundle.status not in EDITABLE_STATUSES or bundle.asap_request_no:
        return "이미 에이셉에 올린 상자예요."
    if not user.aside_profile:
        return NO_PROFILE_MESSAGE
    previous = (
        service.previous_ship_method(session, user.id, settings, exclude_id=bundle.id) if session is not None else None
    )
    what = _changed_since_test(session, bundle, latest) if session is not None else ""
    try:
        result, _ = service.build_excel(bundle, settings, previous)
    except ExcelError:
        return "미리 채워 본 뒤 상자가 바뀌어 엑셀을 만들 수 없어요. 고친 뒤 신청서 미리 채워 보기부터 다시 해 주세요."
    if upload.fingerprint(result.content) != jobs.loads(latest.payload).get("sha256"):
        reason = what or "상자나 받는 사람 정보가 바뀌었어요"
        return f"미리 채워 본 뒤 {reason}. 신청서 미리 채워 보기부터 다시 해 주세요."
    return ""


@router.post("/bundles/{bundle_id}/upload/not-in-asap")
def confirm_not_in_asap(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> Any:
    """관리자 전용 [에이셉에 없음 확인]: '확인 필요'로 멈춘 올리기를 실패로 바꿔 다시 할 수 있게 한다.
    에이셉 신청 내역에 정말 없는지는 관리자가 직접 본 뒤 누른다. 다시 올리기는 사람이 따로 누른다."""
    if not user.is_admin:
        raise HTTPException(403, "관리자만 할 수 있어요.")
    bundle, helping = _get_for_help(session, user, bundle_id)
    latest = upload.latest_job(session, bundle)
    if latest is None or latest.status != "needs_check":
        raise HTTPException(400, "확인이 필요한 올리기가 없어요.")
    if bundle.status not in EDITABLE_STATUSES or bundle.asap_request_no:
        raise HTTPException(400, "이미 에이셉에 신청된 상자예요.")
    upload.mark_not_in_asap(session, latest, user)
    if helping:
        helplog.record(session, user, bundle, helplog.NOT_IN_ASAP)
    session.commit()
    return _detail(session, user, bundle_id)


@router.post("/bundles/{bundle_id}/submit")
def approve_submit(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> Any:
    """시험 올리기가 잘 된 뒤 사람이 누르는 신청 승인. 같은 엑셀(같은 지문)로 [신청하기]까지 하는 작업을 만든다."""
    session.expire_all()
    bundle = _get_bundle(session, user, bundle_id)
    settings = session.get(models.AsapSettings, user.id)
    latest = upload.latest_job(session, bundle)
    block = _submit_block(user, bundle, settings, latest, session)
    if block:
        raise HTTPException(400, block)
    _require_login(session, user)
    assert latest is not None
    payload = {**jobs.loads(latest.payload), "submit": True, "tested_job_id": latest.id}
    jobs.enqueue(session, user, upload.KIND, payload, bundle_id=bundle.id)
    session.commit()
    return _detail(session, user, bundle_id)


@router.get("/agent/asap/bundles/{bundle_id}/excel", dependencies=[Depends(require_agent)])
def agent_excel(bundle_id: int, job: int, session: Session = Depends(get_session)) -> Response:
    """연결기용: 그 작업이 승인한 엑셀. 그사이 내용이 바뀌었으면 409."""
    row = session.get(models.Job, job)
    if row is None or row.kind != upload.KIND or row.bundle_id != bundle_id:
        raise HTTPException(404, "작업이 없어요")
    if row.status != "running":
        raise HTTPException(409, "진행 중인 작업이 아니에요")
    bundle = session.get(models.Bundle, bundle_id)
    if bundle is None or bundle.owner_id != row.owner_id:
        raise HTTPException(404, "묶음이 없어요")
    settings = session.get(models.AsapSettings, row.owner_id)
    previous = service.previous_ship_method(session, row.owner_id, settings, exclude_id=bundle.id)
    try:
        result, _ = service.build_excel(bundle, settings, previous)
    except ExcelError:
        raise HTTPException(409, "승인한 뒤 상자가 바뀌어 엑셀을 만들 수 없어요. 앱에서 다시 올려 주세요.") from None
    if upload.fingerprint(result.content) != jobs.loads(row.payload).get("sha256"):
        raise HTTPException(409, "승인한 뒤 상자나 신청 정보가 바뀌었어요. 앱에서 다시 올려 주세요.")
    return Response(content=result.content, media_type="application/vnd.ms-excel")


# ---------------------------------------------------------------- 이미 에이셉에 신청한 주문 찾기(asap_match)


@router.get("/agent/asap/match/orders", dependencies=[Depends(require_agent)])
def agent_match_orders(job: int, session: Session = Depends(get_session)) -> dict:
    """연결기용: 그 찾기 작업이 찾을 주문(주문 번호·운송장 번호만)."""
    row = session.get(models.Job, job)
    if row is None or row.kind != match.KIND:
        raise HTTPException(404, "작업이 없어요")
    if row.status != "running":
        raise HTTPException(409, "진행 중인 작업이 아니에요")
    orders = match.targets_for(session, row)
    session.commit()
    return {"orders": orders}


def _match_view(session: Session, user: models.User) -> dict:
    return {
        "unchecked_count": match.unchecked_count(session, user.id),
        "job": status.job_view(match.latest_job(session, user.id)),
    }


@router.get("/asap/match")
def get_match(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """찾기 상태: 아직 확인 안 한 주문 수와 마지막 찾기 작업."""
    jobs.mark_stale(session)
    session.commit()
    return _match_view(session, user)


class MatchRetryIn(BaseModel):
    order_ids: list[int] | None = Field(default=None, max_length=500)


@router.post("/asap/match/retry")
def retry_match(
    body: MatchRetryIn | None = None,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    """[다시 찾기]: 못 찾았던 주문(order_ids를 주면 그것만)을 에이셉 신청 내역에서 다시 찾는다(읽기만)."""
    if not user.aside_profile:
        _tell_admins_once(session, f"profile:{user.id}", "자동 도우미 프로필이 없어요", f"계정 {user.username}: set-profile이 필요해요")
        session.commit()
        raise HTTPException(400, NO_PROFILE_MESSAGE)
    match.reset_checked(session, user.id, body.order_ids if body else None)
    if match.enqueue_if_needed(session, user) is None:
        raise HTTPException(400, "다시 찾을 주문이 없어요.")
    session.commit()
    return _match_view(session, user)


# ---------------------------------------------------------------- 배송내역(에이셉에 신청한 뒤)


@router.get("/shipments")
def list_shipments(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """배송내역: 에이셉에 신청한 묶음(진행 중)과 받은 것(최근 것부터)."""
    jobs.mark_stale(session)
    session.commit()
    rows = session.scalars(
        select(models.Bundle)
        .where(models.Bundle.owner_id == user.id, models.Bundle.status.in_((*status.TRACKED, "received")))
        .options(selectinload(models.Bundle.orders).selectinload(models.Order.items))
        .order_by(models.Bundle.id.desc())
    ).all()
    now = datetime.now()
    active = [status.shipment_out(b, now) for b in rows if b.status != "received"]
    received = sorted(
        (status.shipment_out(b, now) for b in rows if b.status == "received"),
        key=lambda x: x["received_at"] or "",
        reverse=True,
    )
    agent = agent_state()
    return {
        "active": active,
        "received": received,
        "status_job": status.job_view(status.latest_job(session, user.id)),
        "check_times": status.TIMES,
        "agent_online": agent["online"],
        "has_aside_profile": bool(user.aside_profile),
        "is_admin": user.is_admin,
    }


@router.post("/shipments/refresh")
def refresh_shipments(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[지금 확인하기]: 에이셉 신청 내역을 읽는 작업을 줄 세운다(읽기만)."""
    if not user.aside_profile:
        _tell_admins_once(session, f"profile:{user.id}", "자동 도우미 프로필이 없어요", f"계정 {user.username}: set-profile이 필요해요")
        session.commit()
        raise HTTPException(400, NO_PROFILE_MESSAGE)
    job = status.enqueue_for(session, user)
    if job is None:
        raise HTTPException(400, "에이셉에 신청한 상자가 없어요.")
    session.commit()
    return list_shipments(user, session)


def _get_shipment(session: Session, user: models.User, bundle_id: int) -> models.Bundle:
    bundle = _get_bundle(session, user, bundle_id)
    if bundle.status not in (*status.TRACKED, "received"):
        raise HTTPException(400, "에이셉에 신청한 상자가 아니에요.")
    return bundle


@router.post("/shipments/{bundle_id}/received")
def mark_received(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    """[받았어요]: 출고된 묶음을 '받은 것'으로 넘긴다."""
    bundle = _get_shipment(session, user, bundle_id)
    if bundle.status != "shipped":
        raise HTTPException(400, "한국으로 출발한 뒤에 [받았어요]를 누를 수 있어요.")
    bundle.status = "received"
    bundle.received_at = datetime.now().replace(microsecond=0)
    session.commit()
    return list_shipments(user, session)


@router.delete("/shipments/{bundle_id}/received")
def undo_received(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    """되돌리기: 받은 것을 다시 '오는 중'으로."""
    bundle = _get_shipment(session, user, bundle_id)
    if bundle.status != "received":
        raise HTTPException(400, "받은 것으로 표시한 상자가 아니에요.")
    bundle.status = "shipped"
    bundle.received_at = None
    session.commit()
    return list_shipments(user, session)
