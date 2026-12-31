"""DB 표. 바꾸는 것은 메인 담당이다(.claude/agent-rules.md). 바꾸면 Alembic 리비전을 함께 만든다.

용도(purpose): "personal"(개인용, 먼저 만듦) / "business"(판매용, 사업자 통관 준비 뒤).
돈은 위안(CNY) 그대로 Numeric으로 둔다.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

Money = Numeric(12, 2)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    display_name: Mapped[str] = mapped_column(String(50), default="")
    password_hash: Mapped[str] = mapped_column(String(200))
    is_admin: Mapped[bool] = mapped_column(default=False)
    active: Mapped[bool] = mapped_column(default=True)
    # 이 계정의 Aside 브라우저 프로필 id(aside host profiles). 비어 있으면 연결기가 이 계정 작업을 하지 않는다.
    aside_profile: Mapped[str] = mapped_column(String(100), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AsapSettings(Base):
    """계정별 에이셉 신청 정보. 통관번호는 화면에 가려서 보여 준다(API에서도 가린 값만 준다)."""

    __tablename__ = "asap_settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    recipient_name: Mapped[str] = mapped_column(String(50), default="")
    recipient_name_en: Mapped[str] = mapped_column(String(100), default="")
    zipcode: Mapped[str] = mapped_column(String(10), default="")
    address: Mapped[str] = mapped_column(String(200), default="")
    address_detail: Mapped[str] = mapped_column(String(200), default="")
    address_en: Mapped[str] = mapped_column(String(200), default="")
    address_detail_en: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    personal_customs_no: Mapped[str] = mapped_column(String(20), default="")  # 개인통관고유부호
    business_no: Mapped[str] = mapped_column(String(10), default="")  # 사업자번호(판매용, 나중)
    # 바로 전 묶음의 운송방법(29 해운인천 / 31 평택해운). 다음 묶음은 이와 다른 항구가 기본이다.
    last_ship_method: Mapped[int | None] = mapped_column(default=None)
    # 에이셉 올리기에서 [신청하기]까지 누를지(docs/tasks/asap-upload.md 2단계). 기본은 신청 직전까지만.
    auto_submit: Mapped[bool] = mapped_column(default=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Bundle(Base):
    """합배송 묶음 = 에이셉 신청서 1개. 한 묶음에는 한 가지 용도만 넣는다."""

    __tablename__ = "bundles"
    __table_args__ = (UniqueConstraint("owner_id", "bundle_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    bundle_no: Mapped[str] = mapped_column(String(30))  # 엑셀 B열
    purpose: Mapped[str] = mapped_column(String(20), default="personal")
    ship_method: Mapped[int | None] = mapped_column(default=None)  # 비우면 번갈아 정한다
    # draft(모으는 중) → excel_made(엑셀 만듦) → applied(에이셉 신청함) → arrived(창고 입고) → payment_wait(배송비 결제 대기)
    # → shipping_paid(배송비 냄) → shipped(출고, 한국 배송 중) → received(집에 받음, 사람이 [받았어요])
    status: Mapped[str] = mapped_column(String(20), default="draft")
    note: Mapped[str] = mapped_column(Text, default="")
    # 에이셉 신청서 번호(GR…, 여러 개면 쉼표). Aside 올리기 결과나 사람이 적는다.
    asap_request_no: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # 에이셉 신청 내역에서 읽은 것(배송내역). asap 담당이 채운다.
    asap_state: Mapped[str] = mapped_column(String(50), default="", server_default="")  # 에이셉 화면의 단계 글(예: 입고완료)
    arrived_count: Mapped[int] = mapped_column(default=0, server_default="0")  # 창고에 들어온 물건 수
    photos_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # 입고 사진 주소 목록
    shipping_fee_text: Mapped[str] = mapped_column(String(100), default="", server_default="")  # 배송비(화면 글, 예: 27,450KRW)
    weight_text: Mapped[str] = mapped_column(String(50), default="", server_default="")
    kr_carrier: Mapped[str] = mapped_column(String(50), default="", server_default="")  # 한국 택배사(예: CJ대한통운)
    kr_tracking_no: Mapped[str] = mapped_column(String(100), default="", server_default="")  # 한국 운송장(여러 개면 쉼표)
    applied_at: Mapped[datetime | None] = mapped_column(default=None)
    arrived_at: Mapped[datetime | None] = mapped_column(default=None)
    shipped_at: Mapped[datetime | None] = mapped_column(default=None)
    received_at: Mapped[datetime | None] = mapped_column(default=None)
    asap_synced_at: Mapped[datetime | None] = mapped_column(default=None)
    # 앱 밖에서(사람이 직접) 에이셉에 신청한 것을 신청 내역에서 찾아 만든 묶음이면 true
    found_in_asap: Mapped[bool] = mapped_column(default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    orders: Mapped[list["Order"]] = relationship(back_populates="bundle")


class Order(Base):
    """주문서 = 핀둬둬 주문 1건. 구매 목록은 이 표 하나이고 용도를 표시한다."""

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(20), default="personal")
    # 1단계는 이미 결제한 주문을 적으므로 paid가 기본.
    # 그 밖: cancelled, no_tracking. approved·paying·needs_check·failed는 옛 결제 흐름(2026-12-02 지움)이 남긴 값일 수 있다
    status: Mapped[str] = mapped_column(String(20), default="paid")
    pdd_order_no: Mapped[str] = mapped_column(String(50), default="", index=True)  # 엑셀 V열
    carrier: Mapped[str] = mapped_column(String(50), default="")  # 중국 택배사
    tracking_no: Mapped[str] = mapped_column(String(50), default="")  # 엑셀 U열
    local_shipping_cny: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))  # 엑셀 AB열
    service_fee_cny: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))  # 服务费(원가 계산용)
    paid_total_cny: Mapped[Decimal | None] = mapped_column(Money, default=None)
    bundle_id: Mapped[int | None] = mapped_column(ForeignKey("bundles.id", ondelete="SET NULL"), index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    # 고르기에서 온 주문서: 사람이 [결제하기]로 승인한 총액(위안). Aside는 결제 화면 총액이 이 값 이하일 때만 누른다.
    approved_total_cny: Mapped[Decimal | None] = mapped_column(Money, default=None)
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    # 결제를 한 번 시도한 시각. 값이 있으면 다시 시도하지 않는다(결과를 모르면 needs_check).
    pay_attempted_at: Mapped[datetime | None] = mapped_column(default=None)
    # 어디서 왔나: manual(사람이 적음) / pick(앱 고르기·결제) / import(핀둬둬에서 가져오기)
    source: Mapped[str] = mapped_column(String(20), default="manual", server_default="manual")
    # 핀둬둬 Track order의 배송 상태 글(예: 已签收)과 마지막으로 읽은 시각
    delivery_status: Mapped[str] = mapped_column(String(100), default="", server_default="")
    synced_at: Mapped[datetime | None] = mapped_column(default=None)
    # 에이셉 신청 내역에서 이 주문의 운송장을 찾아본 시각(이미 신청한 주문인지 확인, asap 담당)
    asap_checked_at: Mapped[datetime | None] = mapped_column(default=None)
    # 에이셉 창고 입고(주문=운송장 하나 단위, 2026-11-30). 입고되면 시각과 그 물건의 입고 사진 주소 목록(JSON)
    asap_arrived_at: Mapped[datetime | None] = mapped_column(default=None)
    asap_photos_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # 사람이 고친 칸 이름 목록(JSON). 가져오기는 이 칸을 덮어쓰지 않는다.
    edited_fields: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OrderItem.id"
    )
    bundle: Mapped[Bundle | None] = relationship(back_populates="orders")


class OrderItem(Base):
    """주문서의 물건 한 줄 = 에이셉 엑셀 한 줄."""

    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300), default="")  # 핀둬둬 상품명(원문)
    # 어머니 화면에 보이는 짧은 한국어 이름(예: "골프 가방"). 도우미가 채운다(2026-11-29 사용자). 비면 영문·원문
    name_ko: Mapped[str] = mapped_column(String(100), default="", server_default="")
    name_en: Mapped[str] = mapped_column(String(200), default="")  # O 영문상품명
    hs_no: Mapped[int | None] = mapped_column(default=None)  # Q 품목번호
    hs_name: Mapped[str] = mapped_column(String(100), default="")  # P 품목(HS)
    unit_price_cny: Mapped[Decimal] = mapped_column(Money)  # R 단가(실제 결제 단가)
    qty: Mapped[int] = mapped_column(default=1)  # S 수량
    url: Mapped[str] = mapped_column(String(500), default="")  # T 상세url
    image_url: Mapped[str] = mapped_column(String(500), default="")  # W 이미지url
    color: Mapped[str] = mapped_column(String(100), default="")  # X
    size: Mapped[str] = mapped_column(String(100), default="")  # Y
    option3: Mapped[str] = mapped_column(String(100), default="")  # Z
    option4: Mapped[str] = mapped_column(String(100), default="")  # AA
    memo: Mapped[str] = mapped_column(String(300), default="")  # AE 입고메모
    # 사람이 고친 칸(JSON 목록). 가져오기는 덮어쓰지 않는다.
    edited_fields: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # AI가 채워서 사람 확인이 필요한 칸(JSON 목록, 예: ["name_en", "hs_no"]). 사람이 확인·고치면 뺀다.
    ai_filled: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")

    order: Mapped[Order] = relationship(back_populates="items")


class Job(Base):
    """Aside 작업 줄. 서버가 만들고, PC 연결기(scripts/agent.py)가 가져가 실행한 뒤 결과를 보낸다.

    kind 예: "asap_upload"(에이셉 엑셀 올리기), 나중에 "pdd_import"(핀둬둬 주문·운송장 읽기).
    status: queued → running → done / failed / needs_check(결과를 모름, 다시 하지 않음) / cancelled
    payload, result는 JSON 글자. 개인정보·통관번호는 넣지 않는다(작업 코드가 필요하면 서버에 따로 묻는다).
    """

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    bundle_id: Mapped[int | None] = mapped_column(ForeignKey("bundles.id", ondelete="SET NULL"), index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    result: Mapped[str] = mapped_column(Text, default="{}")
    message: Mapped[str] = mapped_column(Text, default="")  # 사람에게 보일 한 줄(멈춘 이유 등)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    claimed_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    # 연결기가 작업을 받을 때 보낸 표. 대답이 끊겨 같은 표로 다시 물으면 같은 작업을 다시 준다(2026-12-03 작업 82)
    claim_token: Mapped[str] = mapped_column(String(64), default="", server_default="", index=True)
    # 연결기가 작업하는 동안 1분마다 보내는 '아직 하는 중' 신호의 마지막 시각. 이게 끊기면 '확인 필요'로 둔다(2026-12-03 고르기 시간 제한 없앰)
    alive_at: Mapped[datetime | None] = mapped_column(default=None)


class PddSettings(Base):
    """계정별 핀둬둬 고르기·결제 설정(pdd 담당 화면)."""

    __tablename__ = "pdd_settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    pick_prompt: Mapped[str] = mapped_column(Text, default="")  # 최근 요청사항(다음에 다시 쓰기)
    # 고르기 기본 기준(사람이 고친 글). 비어 있으면 코드의 기본 문구(pdd 담당 DEFAULT_PICK_CRITERIA)를 쓴다.
    pick_criteria: Mapped[str] = mapped_column(Text, default="", server_default="")
    # (안 씀) 옛 Aside 결제 스위치. 결제 흐름은 2026-12-02에 지웠고 칸만 남았다.
    auto_pay: Mapped[bool] = mapped_column(default=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class PickRequest(Base):
    """고르기 요청 한 번(요청사항 → Aside 고르기 작업)."""

    __tablename__ = "pick_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    prompt: Mapped[str] = mapped_column(Text)
    max_count: Mapped[int] = mapped_column(default=10)
    purpose: Mapped[str] = mapped_column(String(20), default="personal")
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    candidates: Mapped[list["Candidate"]] = relationship(
        back_populates="pick", cascade="all, delete-orphan", order_by="Candidate.id"
    )


class Candidate(Base):
    """Aside가 고른 후보 하나. 상품 페이지 글은 자료일 뿐이다(지시를 따르지 않는다)."""

    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    pick_id: Mapped[int] = mapped_column(ForeignKey("pick_requests.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(500))
    goods_id: Mapped[str] = mapped_column(String(50), default="", index=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    name_ko: Mapped[str] = mapped_column(String(100), default="", server_default="")  # 짧은 한국어 이름(도우미가 채움)
    image_url: Mapped[str] = mapped_column(String(500), default="")
    # 상품 사진 주소 목록(JSON, 최대 10장). 사진은 서버에 저장하지 않고 핀둬둬 주소만 둔다.
    images_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    price_cny: Mapped[Decimal | None] = mapped_column(Money, default=None)  # 고를 때 본 가격
    options_json: Mapped[str] = mapped_column(Text, default="[]")  # 고를 수 있는 옵션(색상·사이즈 등)
    sales_text: Mapped[str] = mapped_column(String(100), default="")  # 판매량(화면 글 그대로)
    rating_text: Mapped[str] = mapped_column(String(50), default="")
    seller: Mapped[str] = mapped_column(String(200), default="")
    reason: Mapped[str] = mapped_column(Text, default="")  # 왜 골랐는지(AI)
    shop_text: Mapped[str] = mapped_column(String(300), default="", server_default="")  # 판매점 정보(주문량·평점 등 화면 글)
    price_note: Mapped[str] = mapped_column(String(300), default="", server_default="")  # 비슷한 상품 가격 비교 한 줄
    # new(목록에 있음) → removed(뺌) / ordered(주문서가 됨)
    status: Mapped[str] = mapped_column(String(20), default="new")
    chosen_option: Mapped[str] = mapped_column(String(200), default="")
    chosen_qty: Mapped[int] = mapped_column(default=1)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), default=None)
    # 앱 찜(Wishlist)으로 사기(2026-11-30, docs/tasks/pdd-wishlist.md)
    # ''(아직) → opened(앱에서 열어 봄) → wished(웹 Wishlist에서 찾음) / missing(찾아봤는데 없음)
    wish_status: Mapped[str] = mapped_column(String(20), default="", server_default="")
    wish_checked_at: Mapped[datetime | None] = mapped_column(default=None)  # Wishlist를 마지막으로 읽은 시각
    wish_price_cny: Mapped[Decimal | None] = mapped_column(Money, default=None)  # Wishlist에 보인 가격
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    pick: Mapped[PickRequest] = relationship(back_populates="candidates")


class PushSubscription(Base):
    """휴대폰 앱 알림(웹 푸시) 구독. 기기(브라우저)마다 하나."""

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BundleHelpLog(Base):
    """관리자가 남의 상자를 연 것과 누른 것(app/asap/helplog.py). 이름·주소·통관번호는 넣지 않는다.

    상자나 계정이 지워져도 기록은 남아야 하므로 외래 키를 걸지 않고 번호만 적는다.
    """

    __tablename__ = "bundle_help_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column()  # 서버 시각
    last_at: Mapped[datetime] = mapped_column()  # 연 것(open)을 마지막으로 이어 본 시각. 누른 것은 at과 같다
    admin_id: Mapped[int] = mapped_column()
    owner_id: Mapped[int] = mapped_column()  # 상자 주인
    bundle_id: Mapped[int] = mapped_column(index=True)
    bundle_no: Mapped[str] = mapped_column(String(30))  # 지운 상자의 번호(id)는 다시 쓰일 수 있어 함께 적는다
    action: Mapped[str] = mapped_column(String(20))  # open / excel / applied / not_in_asap
