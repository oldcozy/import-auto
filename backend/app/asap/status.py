"""에이셉 배송 상태 읽기(asap_status)와 배송내역. 할 일: docs/tasks/delivery-tracking.md 'asap' 절.

- 연결기(scripts/asap_jobs.py run_status)가 에이셉 신청 내역을 **읽기만** 해서 묶음마다 단계 글·입고·사진·무게·배송비·
  한국 택배사·운송장을 보낸다. 서버는 받은 값을 걸러서 묶음에 적고, 단계가 앞으로 나아가면 알림을 보낸다.
- 단계는 앞으로만 간다(received는 사람이 [받았어요]로만). 배송비 결제는 사람이 에이셉에서 한다.
- payload·result·알림에는 개인정보·통관번호를 넣지 않는다(묶음번호·신청서 번호·운송장 번호·사진 주소만).
"""

import json
import re
import time
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app import models, notify, schedule, told
from app.agent import hold, jobs, login_check
from app.asap.service import approx_krw, box_name, order_goods_cny

KIND = "asap_status"
TIMES = ["09:00", "13:00", "18:00"]

# 에이셉에 신청한 뒤 따라가는 묶음 상태(앞으로만 간다)
TRACKED = ("applied", "arrived", "payment_wait", "shipping_paid", "shipped")
ORDER = ["applied", "arrived", "payment_wait", "shipping_paid", "shipped", "received"]
STORAGE_FREE_DAYS = 30  # 결제 요청 뒤 이 기간이 지나면 보관료가 붙는다
RECEIVE_CHECK_DAYS = 7  # 출고 뒤 이만큼 지나면 '받았나요?'를 묻는다
LISTED_DAYS = 365  # 연결기가 신청 내역을 찾는 기간(scripts/asap_jobs.py SEARCH_DAYS_BACK_YEARS)
GIVE_UP_DAYS = 7  # 이보다 오래 안 보인 상자는 '다 못 찾음(gr_missing)'을 가리는 데서 뺀다(취소·삭제한 신청서)
MISSING_TOLD = "missing_told"  # 안 보이는 상자를 관리자에게 알린 작업의 result 표시(알린 상자 id 목록)

# 에이셉 단계 글 → 묶음 상태. 위에서부터 먼저 맞는 것(늦은 단계부터).
# 실제 글은 첫 실제 확인 때 메인이 맞춘다(docs/asap/README.md '지난 신청서에서 확인한 것': 출고완료 등).
STATE_RULES: list[tuple[str, str]] = [
    (r"출고\s*완료|배송\s*중|배송\s*완료", "shipped"),
    (r"출고\s*준비|결제\s*확인|결제\s*완료", "shipping_paid"),
    (r"결제\s*대기|결제\s*요청", "payment_wait"),
    (r"미\s*트레킹|입고\s*대기|신청\s*완료|접수", "applied"),
    (r"입고\s*완료|무게\s*측정|검수|부분\s*입고", "arrived"),
]

# 이 단계 글이면 신청서의 물건이 모두 창고에 들어온 것이다(에이셉은 다 들어와야 무게를 잰다).
# 무게측정부터는 물건 줄 머리에 '입고완료' 글이 사라지고, 늦게 온 물건은 사진도 없을 수 있다(2026-12-01 실제: 모자 1개).
ALL_ARRIVED = re.compile(r"무게\s*측정|결제|출고|배송\s*중|배송\s*완료")

# 물건이 다 들어와 에이셉이 무게를 재는 중(곧 배송비가 나온다). 상태는 arrived 그대로이고 화면 말만 바뀐다(2026-12-02 사용자)
WEIGHING = re.compile(r"무게\s*측정")


def is_weighing(bundle: models.Bundle) -> bool:
    return bundle.status == "arrived" and bool(WEIGHING.search(bundle.asap_state or ""))


_URL = re.compile(r"^https?://[^\s\"'<>]{1,500}$")
# 입고 사진 주소 모양(연결기 scripts/asap_jobs.py ARRIVAL_PHOTO_PATTERN과 같음, docs/tasks/asap-arrival.md).
# 국기(/img/cn_co.gif)·아이콘·핀둬둬 상품 사진(img.pddpic.com)은 맞지 않아 빠진다.
ARRIVAL_PHOTO = re.compile(
    r"^https://([a-z0-9-]+\.)*asap-china\.com/data/[^\s\"'<>?#]{1,400}\.(?:jpe?g|png|webp)$", re.IGNORECASE
)
_IT_CODE = re.compile(r"^IT\d{6,20}$")
ITEM_PHOTOS = 20  # 물건 하나에 남기는 입고 사진 수
_KR_TRACKING = re.compile(r"^\d{10,14}$")
_REQUEST_NO = re.compile(r"^GR\d{6,}$")


def status_for(state_text: str) -> str | None:
    text = (state_text or "").strip()
    if not text:
        return None
    for pattern, status in STATE_RULES:
        if re.search(pattern, text):
            return status
    return None


def stage_of(state_text: str, kr_tracking: list[str]) -> str | None:
    """단계 글만 따른다. 단계 글을 못 읽었으면 None(상태를 바꾸지 않는다).
    에이셉은 입고대기 때부터 신청서 머리에 한국 택배 번호를 미리 붙여 두므로(2026-11-30 실제 확인) 한국 운송장만으로는
    '출고됨'으로 보지 않는다. 화면이 바뀌어 단계 글을 못 읽을 때 잘못 '한국으로 출발'이 되면 되돌릴 수 없다(2026-12-02 검토)."""
    return status_for(state_text) if (state_text or "").strip() else None


def box_url(bundle: models.Bundle) -> str:
    """배송내역에서 그 상자가 바로 보이는 주소(frontend/app/shipments/page.tsx의 카드 id와 같다)."""
    return f"/shipments#box-{bundle.id}"


def rank(status: str) -> int:
    return ORDER.index(status) if status in ORDER else -1


# 에이셉에 신청한 뒤의 묶음 상태(신고가 끝남). 구매 목록에서 '묶음 안 됨'·'세관용 정보 확인'에서 뺄 때 쓴다(pdd).
APPLIED_OR_LATER = tuple(ORDER)


def is_applied(bundle_status: str | None) -> bool:
    """묶음 상태가 applied 이후(applied·arrived·payment_wait·shipping_paid·shipped·received)인지."""
    return bundle_status in APPLIED_OR_LATER


def tracked_bundles(session: Session, owner_id: int) -> list[models.Bundle]:
    return list(
        session.scalars(
            select(models.Bundle)
            .where(models.Bundle.owner_id == owner_id, models.Bundle.status.in_(TRACKED))
            .order_by(models.Bundle.id)
        ).all()
    )


def should_be_listed(bundle: models.Bundle, today: date) -> bool:
    """에이셉 신청 내역에 보여야 하는 상자인가(안 보이면 관리자에게 알린다): 신청서 번호가 있고, 검색 기간 안에 신청한 것이 확실하다.
    받은 상자는 TRACKED가 아니라 찾지 않는다. 운송장으로만 찾는 상자는 아직 신청 내역에 없을 수 있다.
    에이셉의 신청일은 남기지 않으므로(에이셉에서 찾은 상자는 applied_at도 없다), 신청보다 늦을 수 없는 주문일까지
    넣어 가장 이른 날로 본다. 그날이 검색 기간 안이면 신청일도 기간 안이다."""
    if not (bundle.asap_request_no or "").split(",")[0].strip():
        return False
    days = [order_day(o) for o in bundle.orders]
    days += [t.date() for t in (bundle.created_at, bundle.applied_at, bundle.shipped_at) if t]
    known = [d for d in days if d]
    return bool(known) and min(known) >= today - timedelta(days=LISTED_DAYS)


def days_unseen(bundle: models.Bundle, today: date) -> int:
    """마지막으로 보인 지(한 번도 안 보였으면 신청한 지) 며칠인가."""
    seen = bundle.asap_synced_at or bundle.applied_at or bundle.created_at
    return (today - seen.date()).days if seen else 0


def expect_listed(bundle: models.Bundle, today: date) -> bool:
    """연결기가 '하나도 못 찾으면 실패'를 가릴 때 세는 상자인가. 오래 안 보인 상자는 뺀다:
    에이셉에서 취소·삭제한 신청서 하나 때문에 날마다 실패하지 않게."""
    return should_be_listed(bundle, today) and days_unseen(bundle, today) <= GIVE_UP_DAYS


def make_payload(bundles: list[models.Bundle]) -> dict:
    """찾을 묶음: 신청서 번호(GR…)가 있으면 그것으로, 없으면 운송장 번호로 찾는다."""
    from app.asap import upload

    today = date.today()
    return {
        "bundles": [
            {
                "bundle_id": b.id,
                "bundle_no": b.bundle_no,
                "request_no": (b.asap_request_no or "").split(",")[0].strip(),
                "tracking_nos": upload.tracking_numbers(b),
                "item_count": sum(len(o.items) for o in b.orders),
                "expect_listed": expect_listed(b, today),
            }
            for b in bundles
        ]
    }


def enqueue_for(session: Session, user: models.User, auto: bool = False) -> models.Job | None:
    """그 사람의 따라갈 묶음이 있으면 상태 읽기 작업을 하나 줄 세운다(진행 중이면 그것). auto: 저절로 돈 일."""
    bundles = tracked_bundles(session, user.id)
    if not bundles:
        return None
    job = jobs.enqueue(session, user, KIND, {**make_payload(bundles), **hold.auto_mark(auto)})
    return job if auto else hold.by_person(job)


def run_scheduled(session: Session) -> None:
    """하루 3번: Aside 프로필이 있는 계정마다, 따라갈 묶음이 있으면 상태 읽기를,
    확인 안 한 주문이 있으면 이미 신청한 주문 찾기(asap_match)를 줄 세운다(둘 다 중복 방지).
    에이셉 로그인이 풀린 것을 아는 계정은 이번 회차를 조용히 건너뛴다(이슈 #35)."""
    from app.asap import match

    users = session.scalars(select(models.User).where(models.User.active.is_(True))).all()
    for user in users:
        if user.aside_profile and login_check.lost(session, user, "asap") is None:
            enqueue_for(session, user, auto=True)
            match.enqueue_if_needed(session, user, auto=True)


schedule.register(KIND, TIMES, run_scheduled)


def latest_job(session: Session, owner_id: int) -> models.Job | None:
    return session.scalar(
        select(models.Job)
        .where(models.Job.owner_id == owner_id, models.Job.kind == KIND)
        .order_by(models.Job.id.desc())
        .limit(1)
    )


# ---------------------------------------------------------------- 결과 반영


def _text(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def clean_read(raw: dict) -> dict:
    """연결기가 읽은 값 하나를 거른다. 정해진 칸만, 정해진 모양만 남긴다."""
    photos = arrival_photos(raw.get("photos"))[:30]
    numbers = [
        n for n in (re.sub(r"\D", "", str(x)) for x in (raw.get("kr_tracking_nos") or [])) if _KR_TRACKING.match(n)
    ]
    request_nos = [str(x) for x in (raw.get("request_nos") or []) if _REQUEST_NO.match(str(x))]
    arrived = raw.get("arrived_count")
    return {
        "found": raw.get("found") is True,
        "state_text": _text(raw.get("state_text"), 50),
        "arrived_count": arrived if isinstance(arrived, int) and not isinstance(arrived, bool) and 0 <= arrived <= 500 else None,
        "photos": photos,
        "items": clean_items(raw.get("items")),
        "weight_text": _text(raw.get("weight_text"), 50),
        "fee_text": _text(raw.get("fee_text"), 100),
        "kr_carrier": _text(raw.get("kr_carrier"), 50),
        "kr_tracking_nos": list(dict.fromkeys(numbers))[:5],
        "request_nos": list(dict.fromkeys(request_nos))[:5],
        "ship_date": ship_date_of(raw.get("ship_date")),
        "ship_method": ship_method_of(raw.get("ship_method")),
    }


def arrival_photos(value) -> list[str]:
    """입고 사진 주소만(모양이 다른 주소는 버린다), 같은 주소는 한 번."""
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(p for p in value if isinstance(p, str) and ARRIVAL_PHOTO.match(p)))


def clean_items(value) -> list[dict] | None:
    """신청서 안 물건(운송장)별 입고. 연결기가 물건 줄을 못 읽었으면 None(옛 연결기 포함)."""
    if not isinstance(value, list) or not value:
        return None
    from app.asap.service import normalize_tracking_no

    items = []
    for raw in value[:200]:
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("it_code") or "").strip()
        tracking = normalize_tracking_no(str(raw.get("tracking") or ""))[:50]
        if not tracking and not _IT_CODE.match(code):
            continue
        photos = arrival_photos(raw.get("photos"))
        if _IT_CODE.match(code):
            photos = [p for p in photos if code in p]  # 그 물건 번호가 든 사진만
        items.append(
            {
                "it_code": code if _IT_CODE.match(code) else "",
                "tracking": tracking,
                "arrived": raw.get("arrived") is True,
                "photos": photos[:ITEM_PHOTOS],
            }
        )
    return items or None


def apply_items(bundle: models.Bundle, items: list[dict], now: datetime) -> tuple[list[str], int]:
    """물건(운송장)별 입고를 그 주문에 적는다. 입고는 되돌리지 않는다.
    어느 주문에도 안 붙은 입고 사진과, 주문에 못 맞춘 입고 운송장 수를 돌려준다."""
    from app.asap.service import normalize_tracking_no

    by_tracking: dict[str, list[models.Order]] = {}
    for order in bundle.orders:
        number = normalize_tracking_no(order.tracking_no)
        if number:
            by_tracking.setdefault(number, []).append(order)
    photos_for: dict[int, list[str]] = {}
    leftover: list[str] = []
    unmatched: set[str] = set()
    for item in items:
        orders = by_tracking.get(item["tracking"]) if item["tracking"] else None
        if not orders:
            leftover += item["photos"]
            if item["arrived"]:
                unmatched.add(item["tracking"] or item["it_code"])
            continue
        for order in orders:
            if item["arrived"] and order.asap_arrived_at is None:
                order.asap_arrived_at = now
            photos_for.setdefault(order.id, []).extend(item["photos"])
    for order in bundle.orders:
        photos = list(dict.fromkeys(photos_for.get(order.id, [])))[:ITEM_PHOTOS]
        if photos:
            order.asap_photos_json = json.dumps(photos, ensure_ascii=False)
    return list(dict.fromkeys(leftover)), len(unmatched)


def ship_method_of(value) -> int | None:
    """연결기가 수취인 칸에서 읽은 항구(29 인천, 31 평택). 다른 값은 None."""
    from app.asap.rules import SHIP_METHODS

    return value if isinstance(value, int) and not isinstance(value, bool) and value in SHIP_METHODS else None


def ship_date_of(value) -> date | None:
    """연결기가 읽은 출고일(YYYY-MM-DD). 모양이 다르면 None."""
    text = str(value or "").strip()
    if not re.fullmatch(r"20\d\d-\d\d-\d\d", text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def day_start(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time())


def apply_read(session: Session, bundle: models.Bundle, read: dict, now: datetime) -> str | None:
    """읽은 값을 묶음에 적는다. 단계가 앞으로 나아가면 새 상태를 돌려준다."""
    if not read["found"]:
        return None  # asap_synced_at은 마지막으로 보인 시각이라 그대로 둔다(며칠째 안 보이는지 센다)
    bundle.asap_synced_at = now
    if read["state_text"]:
        bundle.asap_state = read["state_text"]
    items = read.get("items")
    if items and ALL_ARRIVED.search(read["state_text"] or ""):
        items = [{**item, "arrived": True} for item in items]  # 무게측정 뒤면 물건 줄 글과 상관없이 모두 도착
    if items:
        # 물건별로 읽었으면: 입고 수는 입고된 주문 수, 묶음 사진은 어느 주문에도 안 붙은 입고 사진만
        leftover, unmatched_arrived = apply_items(bundle, items, now)
        photos = list(dict.fromkeys(leftover + read["photos"]))[:30]
        bundle.photos_json = json.dumps(photos, ensure_ascii=False)
        matched = sum(1 for o in bundle.orders if o.asap_arrived_at is not None)
        bundle.arrived_count = matched + unmatched_arrived
    else:
        if read["arrived_count"] is not None:
            bundle.arrived_count = read["arrived_count"]
        if read["photos"]:
            bundle.photos_json = json.dumps(read["photos"], ensure_ascii=False)
    if read["weight_text"]:
        bundle.weight_text = read["weight_text"]
    if read["fee_text"]:
        bundle.shipping_fee_text = read["fee_text"]
    if read["kr_carrier"]:
        bundle.kr_carrier = read["kr_carrier"]
    if read["kr_tracking_nos"]:
        bundle.kr_tracking_no = ",".join(read["kr_tracking_nos"])
    if read["request_nos"] and not bundle.asap_request_no:
        bundle.asap_request_no = ",".join(read["request_nos"])
    if read.get("ship_date"):
        bundle.shipped_at = day_start(read["ship_date"])  # 에이셉 화면의 실제 출고일
    if read.get("ship_method"):
        bundle.ship_method = read["ship_method"]  # 에이셉 화면의 실제 항구(다음 상자 기본 항구의 기준)

    new = stage_of(read["state_text"], read["kr_tracking_nos"])
    if (bundle.arrived_count or 0) > 0 and (new is None or rank(new) < rank("arrived")):
        new = "arrived"  # 물건 하나라도 창고에 들어왔으면 '창고 도착'(나머지는 물건마다 '아직')
    if new is None or bundle.status == "received" or rank(new) <= rank(bundle.status):
        return None
    bundle.status = new
    if rank(new) >= rank("arrived") and bundle.arrived_at is None:
        bundle.arrived_at = now
    # 출고일을 못 읽었으면 shipped_at은 비워 둔다(지금 시각을 넣으면 실제 출고일처럼 보인다).
    # '받았나요?'는 receive_check_since()로 판단한다.
    return new


def receive_check_since(bundle: models.Bundle) -> datetime | None:
    """'받았나요?'를 물을 기준 시각: 실제 출고일, 없으면 에이셉에서 찾은 시각(찾은 묶음), 없으면 신청한 시각."""
    if bundle.shipped_at:
        return bundle.shipped_at
    if bundle.found_in_asap and bundle.created_at:
        return bundle.created_at
    return bundle.applied_at


def storage_deadline(bundle: models.Bundle, now: datetime | None = None) -> datetime:
    """보관료가 붙기 전 기한(대략). 결제 요청 시각을 따로 남기지 않아 입고 시각(없으면 지금) 기준으로 센다."""
    start = bundle.arrived_at or now or datetime.now()
    return start + timedelta(days=STORAGE_FREE_DAYS)


def _md(day: datetime) -> str:
    return f"{day.month}월 {day.day}일"


def partial_arrival(bundle: models.Bundle) -> tuple[int, int] | None:
    """일부만 창고에 들어왔으면 (전체 주문 수, 도착 수). 다 왔거나 하나도 안 왔으면 None.
    물건 하나만 들어와도 상자는 'arrived'가 되므로, 화면·알림 말은 이걸로 '9개 중 8개'를 붙인다(2026-12-01 사용자)."""
    total, arrived = len(bundle.orders), bundle.arrived_count or 0
    return (total, arrived) if 0 < arrived < total else None


def box_progress(bundle: models.Bundle) -> str:
    """홈 '배송 중인 상자' 한 줄의 단계 말."""
    part = partial_arrival(bundle)
    if bundle.status == "applied":
        return "창고 도착 기다림"
    if bundle.status == "arrived":
        return f"{part[0]}개 중 {part[1]}개 창고 도착" if part else "모두 창고 도착 · 사진 확인"
    if bundle.status == "payment_wait":
        return "배송비 결제 기다림"
    if bundle.status == "shipping_paid":
        return "배송비 냄 · 출고 준비"
    if bundle.status == "shipped":
        return "한국으로 오는 중"
    return ""


def change_notice(bundle: models.Bundle, new: str, now: datetime) -> tuple[str, str]:
    name = box_name(bundle)
    if new == "arrived":
        part = partial_arrival(bundle)
        if part:
            return f"중국 창고에 {part[0]}개 중 {part[1]}개 도착했어요", f"{name}: 도착한 물건 사진을 확인해 주세요."
        return "중국 창고에 도착했어요", f"{name}: 사진을 확인해 주세요."
    if new == "payment_wait":
        fee = bundle.shipping_fee_text or "배송비"
        return (
            "배송비를 결제해 주세요",
            f"{name}: {fee}를 에이셉에서 결제해 주세요. {_md(storage_deadline(bundle, now))}쯤 지나면 보관료가 붙어요.",
        )
    if new == "shipped":
        number = bundle.kr_tracking_no.split(",")[0] if bundle.kr_tracking_no else ""
        where = " ".join(x for x in (bundle.kr_carrier, number) if x)
        return "한국으로 출발했어요", f"{name}" + (f" ({where})" if where else "")
    return "", ""


def handle_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    # 멈춤·확인 필요는 묶음을 바꾸지 않는다(로그인 풀림은 메인 jobs가 관리자에게 알림).
    # gr_missing은 신청서 번호 상자를 다 못 찾은 것이라, 운송장으로 찾은 상자는 반영한다.
    if status != "done" and not (status == "failed" and result.get("stage") == "gr_missing"):
        return
    payload = jobs.loads(job.payload)
    allowed = {b.get("bundle_id") for b in payload.get("bundles") or []}
    now = jobs.now()
    missing: list[models.Bundle] = []
    for raw in result.get("bundles") or []:
        if not isinstance(raw, dict) or raw.get("bundle_id") not in allowed:
            continue
        bundle = session.get(models.Bundle, raw["bundle_id"])
        if bundle is None or bundle.owner_id != job.owner_id or bundle.status not in TRACKED:
            continue
        read = clean_read(raw)
        if not read["found"] and should_be_listed(bundle, now.date()):
            missing.append(bundle)
        if read["found"]:
            tell_unknown_stage(session, bundle, read["state_text"])
        new = apply_read(session, bundle, read, now)
        if new:
            title, body = change_notice(bundle, new, now)
            if title:
                notify.notify(session, job.owner_id, title, body, box_url(bundle))
    if status != "done":  # 가리는 데 센 상자는 jobs의 실패 알림이 맡고, 뺀 상자만 여기서 알린다
        counted = {b.get("bundle_id") for b in payload.get("bundles") or [] if b.get("expect_listed")}
        missing = [b for b in missing if b.id not in counted]
    tell_missing(session, job, missing, now)


def tell_unknown_stage(session: Session, bundle: models.Bundle, state_text: str) -> None:
    """모르는 단계 글(예: 취소)을 관리자에게 알린다(같은 상자·같은 글은 한 번만, 상자 상태는 그대로).
    단계 글은 바깥 자료라 한 줄로 줄이고, 번호처럼 보이는 긴 숫자(통관부호·전화)는 지운다."""
    if not state_text or status_for(state_text):
        return
    text = re.sub(r"P?\d(?:[\d-]{4,})\d", "…", " ".join(state_text.split()))[:30]
    key = f"unknown_stage:{bundle.id}:{text}"
    if not text or told.at(key) is not None:
        return
    notify.notify_admins(session, "에이셉에 모르는 단계가 나왔어요", f"{box_name(bundle)}: {text}", box_url(bundle))
    told.mark(key, time.time())


def missing_day(days: int) -> bool:
    """알리는 날: 1·2·3일째, 그 뒤로는 7일마다(10·17·24…)."""
    return days in (1, 2, 3) or (days > 3 and (days - 3) % 7 == 0)


def tell_missing(session: Session, job: models.Job, bundles: list[models.Bundle], now: datetime) -> None:
    """안 보이는 상자를 관리자에게 알린다(상자마다 알리는 날에 한 번, 상자 상태는 그대로)."""
    due = [(b, days_unseen(b, now.date())) for b in bundles]
    due = [(b, days) for b, days in due if missing_day(days)]
    if not due:
        return
    today = now.replace(hour=0, minute=0, second=0)
    results = session.scalars(
        select(models.Job.result).where(
            models.Job.owner_id == job.owner_id,
            models.Job.kind == KIND,
            models.Job.finished_at >= today,
            models.Job.result.contains(f'"{MISSING_TOLD}"'),
        )
    ).all()
    told = {i for r in results for i in jobs.loads(r).get(MISSING_TOLD) or []}
    due = [(b, days) for b, days in due if b.id not in told]
    if not due:
        return
    owner = session.get(models.User, job.owner_id)
    who = f"{owner.display_name or owner.username} 계정: " if owner else ""
    body = who + ", ".join(f"{b.bundle_no} {days}일째" for b, days in due)
    notify.notify_admins(session, "에이셉 신청 내역에서 안 보이는 상자가 있어요", body[:150], "/")
    job.result = json.dumps({**jobs.loads(job.result), MISSING_TOLD: [b.id for b, _ in due]}, ensure_ascii=False)


jobs.on_result(KIND, handle_result)


# ---------------------------------------------------------------- 화면


def _photo_list(text: str | None) -> list[str]:
    """저장된 사진 JSON에서 입고 사진 주소만. 예전에 잘못 모인 국기·핀둬둬 사진은 여기서 빠진다."""
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    return arrival_photos(value)


def photos_of(bundle: models.Bundle) -> list[str]:
    """묶음 사진: 어느 물건에도 안 붙은 입고 사진만(물건별 사진은 arrival_items)."""
    attached = {p for o in bundle.orders for p in _photo_list(o.asap_photos_json)}
    return [p for p in _photo_list(bundle.photos_json) if p not in attached]


def item_option(item: models.OrderItem) -> str:
    return " / ".join(x.strip() for x in (item.color, item.size, item.option3, item.option4) if x and x.strip())


def arrival_items(bundle: models.Bundle) -> list[dict]:
    """[물건 보기]: 물건마다 사진·한국어 이름·옵션·도착 여부, 도착한 물건은 그 주문의 입고 사진.
    한 주문(운송장)에 물건이 여럿이면 입고 사진은 그 주문의 첫 물건에만 붙인다."""
    out = []
    for order in sorted(bundle.orders, key=lambda o: o.id):
        photos = _photo_list(order.asap_photos_json)
        for index, item in enumerate(order.items):
            out.append(
                {
                    "order_id": order.id,
                    "name": item_name(item),
                    "image_url": item.image_url if _URL.match(item.image_url or "") else "",
                    "option": item_option(item)[:100],
                    "arrived": order.asap_arrived_at is not None,
                    "arrived_at": _iso(order.asap_arrived_at),
                    "photos": photos if index == 0 else [],
                }
            )
    return out[:50]


def arrival_out(bundle: models.Bundle) -> dict:
    """상자 보기(app/asap/service.bundle_detail)와 배송내역이 같이 쓰는 창고 도착 정보."""
    return {
        "order_count": len(bundle.orders),
        "arrived_count": bundle.arrived_count,
        "items": arrival_items(bundle),
        "photos": photos_of(bundle),
    }


def kr_tracking_url(carrier: str, number: str) -> str:
    """한국 택배사 조회 페이지. 모르는 택배사는 빈 글자."""
    if not number:
        return ""
    if "CJ" in carrier.upper() or "대한통운" in carrier:
        return f"https://trace.cjlogistics.com/next/tracking.html?wblNo={number}"
    if "우체국" in carrier:
        return f"https://service.epost.go.kr/trace.RetrieveDomRigiTraceList.comm?sid1={number}"
    if "롯데" in carrier:
        return f"https://www.lotteglogis.com/home/reservation/tracking/linkView?InvNo={number}"
    if "한진" in carrier:
        return f"https://www.hanjin.com/kor/CMS/DeliveryMgr/WaybillResult.do?mCode=MN038&wblnum={number}"
    if "로젠" in carrier:
        return f"https://www.ilogen.com/web/personal/trace/{number}"
    return ""


NAME_LIMIT = 24  # 카드 제목의 물건 이름 길이(넘치면 …)
SHIPMENT_IMAGES = 12  # 카드에 넘기는 물건 사진 주소 수


def item_name(item: models.OrderItem) -> str:
    """물건 이름: 한국어 이름 → 영문 이름 → 핀둬둬 상품명(원문)."""
    name = re.sub(r"\s+", " ", (item.name_ko or item.name_en or item.title or "").strip())
    return name if len(name) <= NAME_LIMIT else name[: NAME_LIMIT - 1].rstrip() + "…"


def shipment_title(bundle: models.Bundle) -> str:
    """카드 제목: '골프 핸드백 외 6개'처럼 첫 물건 이름 + 나머지 개수. 물건이 없으면 묶음번호."""
    items = [i for o in sorted(bundle.orders, key=lambda o: o.id) for i in o.items]
    names = [n for n in (item_name(i) for i in items) if n]
    if not names:
        return box_name(bundle)
    return names[0] if len(items) == 1 else f"{names[0]} 외 {len(items) - 1}개"


def shipment_images(bundle: models.Bundle) -> list[str]:
    """물건 사진 주소(order_items.image_url, 같은 사진은 한 번)."""
    urls = [i.image_url for o in sorted(bundle.orders, key=lambda o: o.id) for i in o.items]
    return list(dict.fromkeys(u for u in urls if u and _URL.match(u)))


_ORDER_DAY = re.compile(r"^(\d{2})(\d{2})(\d{2})-")  # 핀둬둬 주문번호 앞 6자리(YYMMDD), app/pdd/fill.ORDER_DATE_RE와 같다


def order_day(order: models.Order) -> date | None:
    """주문한 날: 핀둬둬 주문번호 앞 6자리. 모양이 다르면 앱에 적힌 날."""
    m = _ORDER_DAY.match(order.pdd_order_no or "")
    if m:
        try:
            return date(2000 + int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    return order.created_at.date() if order.created_at else None


def order_days(bundle: models.Bundle) -> tuple[str | None, str | None]:
    """묶음 주문일 범위(가장 이른 날, 가장 늦은 날)."""
    days = sorted(d for d in (order_day(o) for o in bundle.orders) if d)
    return (days[0].isoformat(), days[-1].isoformat()) if days else (None, None)


def shipment_out(bundle: models.Bundle, now: datetime | None = None) -> dict:
    now = now or datetime.now()
    # 한국 운송장은 출고 뒤에만 보인다(입고대기 때부터 미리 붙은 번호는 아직 조회가 안 된다)
    shipped = rank(bundle.status) >= rank("shipped")
    numbers = [n for n in (bundle.kr_tracking_no or "").split(",") if n] if shipped else []
    deadline = storage_deadline(bundle, now) if bundle.status == "payment_wait" else None
    images = shipment_images(bundle)
    ordered_from, ordered_to = order_days(bundle)
    return {
        "id": bundle.id,
        "bundle_no": bundle.bundle_no,
        "title": shipment_title(bundle),
        "box_name": box_name(bundle),
        # [물건 보기]: 물건마다 사진·이름·옵션·도착 여부·입고 사진(어머니 화면)
        "items": arrival_items(bundle),
        "item_images": images[:SHIPMENT_IMAGES],
        "item_image_count": len(images),
        "purpose": bundle.purpose,
        "status": bundle.status,
        "asap_state": bundle.asap_state,
        "weighing": is_weighing(bundle),
        "asap_request_no": bundle.asap_request_no,
        "found_in_asap": bundle.found_in_asap,
        "order_count": len(bundle.orders),
        "item_count": sum(len(o.items) for o in bundle.orders),
        "approx_krw": approx_krw(sum((order_goods_cny(o) for o in bundle.orders), Decimal("0"))),
        "arrived_count": bundle.arrived_count,
        "photos": photos_of(bundle),
        "weight_text": bundle.weight_text,
        "shipping_fee_text": bundle.shipping_fee_text,
        "storage_deadline": deadline.date().isoformat() if deadline else None,
        "kr_carrier": bundle.kr_carrier if shipped else "",
        "kr_tracking": [{"number": n, "url": kr_tracking_url(bundle.kr_carrier, n)} for n in numbers],
        # 주문일(카드 머리): 'YYYY-MM-DD'. 하루면 둘이 같다
        "ordered_from": ordered_from,
        "ordered_to": ordered_to,
        "applied_at": _iso(bundle.applied_at),
        "arrived_at": _iso(bundle.arrived_at),
        "shipped_at": _iso(bundle.shipped_at),
        "received_at": _iso(bundle.received_at),
        "asap_synced_at": _iso(bundle.asap_synced_at),
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def job_view(job: models.Job | None) -> dict | None:
    if job is None:
        return None
    data = jobs.job_out(job)
    return {
        "id": job.id,
        "status": job.status,
        "message": job.message,
        "login_wait": job.status == "queued" and data["result"].get("stage") == hold.STAGE_WAIT,
        "created_at": data["created_at"],
        "finished_at": data["finished_at"],
        "last_success_at": _iso(_last_success(job)),
    }


def _last_success(job: models.Job) -> datetime | None:
    """같은 사람·같은 종류 작업이 마지막으로 성공한 시각('마지막 확인')."""
    return object_session(job).scalar(
        select(models.Job.finished_at)
        .where(models.Job.owner_id == job.owner_id, models.Job.kind == job.kind, models.Job.status == "done")
        .order_by(models.Job.finished_at.desc())
        .limit(1)
    )


# ---------------------------------------------------------------- 처음 화면 할 일


def shipment_todo(session: Session, user: models.User, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    items = []
    to_check = coming = 0
    for b in tracked_bundles(session, user.id):
        name = box_name(b)
        if b.status == "arrived":
            part = partial_arrival(b)
            items.append(
                {
                    # 일부만 왔으면 '9개 중 8개'(물건 하나만 와도 상자는 arrived라 다 온 것처럼 보였음, 2026-12-01 사용자)
                    "title": f"중국 창고에 {part[0]}개 중 {part[1]}개 도착했어요" if part else "중국 창고에 다 도착했어요. 사진을 확인해 주세요",
                    "detail": f"{name} · 도착한 물건 사진을 확인해 주세요" if part else name,
                    "url": box_url(b),
                    "level": "action",
                    "priority": 20,
                    "button": "사진 보기",
                }
            )
        elif b.status == "payment_wait":
            fee = b.shipping_fee_text or "배송비"
            deadline = _md(storage_deadline(b, now))
            items.append(
                {
                    "title": "배송비 결제가 필요해요",
                    "detail": f"{name} · {fee} · {deadline}쯤까지(에이셉에서 결제)",
                    "url": box_url(b),
                    "level": "action",
                    "priority": 10,
                    "button": "결제 안내 보기",
                }
            )
        elif b.status == "shipped":
            since = receive_check_since(b)
            if since and now - since >= timedelta(days=RECEIVE_CHECK_DAYS):
                to_check += 1
            else:
                coming += 1
    # 상자마다 따로 내면 이름이 같아 구별이 안 되므로 한 장으로 모은다
    if to_check:
        items.append(
            {
                "title": f"받았는지 확인할 상자 {to_check}개",
                "detail": "받은 상자는 배송내역에서 [받았어요]를 눌러 주세요",
                "url": "/shipments",
                "level": "action",
                "priority": 50,
                "button": "배송내역 보기",
            }
        )
    if coming:
        items.append({"title": f"한국으로 오는 중인 상자 {coming}개", "url": "/shipments", "level": "wait"})
    return items

