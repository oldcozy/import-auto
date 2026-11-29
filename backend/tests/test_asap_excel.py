"""에이셉 배송대행 엑셀(개인용) 테스트. 통관번호·수취인은 모두 가짜 값이다."""

import io
from decimal import Decimal

import pytest
import xlrd

from app.asap.excel import TEMPLATE_PATH, ExcelError, build_personal_ship_order, col
from app.asap.rules import Bundle, Item, Purpose, Recipient, assign_ship_methods, next_ship_method

FAKE_CUSTOMS_NO = "P000000000000"
RATE = Decimal("0.14")  # 1위안 = 0.14달러(시험용)


def recipient() -> Recipient:
    return Recipient(
        name="홍길동",
        name_en="HONG GILDONG",
        zipcode="01234",
        address="서울시 어딘가",
        address_detail="1층",
        phone="010-0000-0000",
    )


def item(**kw) -> Item:
    base = dict(
        purpose=Purpose.PERSONAL,
        name_en="Cotton T-shirt",
        hs_no=1234,
        unit_price_cny=Decimal("25.5"),
        qty=1,
        url="https://mobile.yangkeduo.com/goods.html?goods_id=1",
        tracking_no="SF0000000001",
        order_no="000000-000000001",
        color="黑色",
        size="M",
        memo="사이즈 라벨 사진",
    )
    base.update(kw)
    return Item(**base)


def build(bundles, **kw):
    kw.setdefault("recipient", recipient())
    kw.setdefault("customs_no", FAKE_CUSTOMS_NO)
    kw.setdefault("usd_per_cny", RATE)
    return build_personal_ship_order(bundles, **kw)


def sheet_of(content: bytes):
    return xlrd.open_workbook(file_contents=content, formatting_info=True).sheet_by_index(0)


def cell(sheet, row: int, letters: str):
    return sheet.cell_value(row, col(letters))


def test_col():
    assert col("A") == 0
    assert col("H") == 7
    assert col("AA") == 26
    assert col("AN") == 39
    assert col("AP") == 41


def test_keeps_template_header():
    template = xlrd.open_workbook(str(TEMPLATE_PATH), formatting_info=True).sheet_by_index(0)
    result = build([Bundle("1", [item()])])
    sheet = sheet_of(result.content)
    assert sheet.merged_cells == template.merged_cells
    for c in range(template.ncols):
        assert sheet.cell_value(0, c) == template.cell_value(0, c)
        assert sheet.cell_value(1, c) == template.cell_value(1, c)
    assert cell(sheet, 1, "AN").startswith("*개인통관번호")


def test_writes_one_row_per_item_with_recipient_on_every_row():
    bundle = Bundle("7", [item(), item(name_en="Wool scarf", hs_no=99, unit_price_cny=Decimal("40"), qty=2)])
    result = build([bundle], previous_ship_method=None)
    sheet = sheet_of(result.content)

    assert sheet.nrows == 4
    for row in (2, 3):
        assert cell(sheet, row, "B") == "7"
        assert cell(sheet, row, "H") == "29"
        assert cell(sheet, row, "L") == "113"
        assert cell(sheet, row, "M") == ""  # 개인통관: 출고 부가서비스 없음
        assert cell(sheet, row, "AF") == "홍길동"
        assert cell(sheet, row, "AH") == "01234"  # 앞자리 0 유지
        assert cell(sheet, row, "AM") == "010-0000-0000"
        assert cell(sheet, row, "AN") == FAKE_CUSTOMS_NO
        # 아직 뜻을 모르는 칸은 비워 둔다
        for letters in ("A", "C", "D", "E", "F", "G", "I", "J", "K", "N", "AD"):
            assert cell(sheet, row, letters) == ""

    assert cell(sheet, 2, "O") == "Cotton T-shirt"
    assert cell(sheet, 2, "Q") == "1234"
    assert cell(sheet, 2, "R") == "25.50"
    assert cell(sheet, 2, "S") == "1"
    assert cell(sheet, 2, "U") == "SF0000000001"
    assert cell(sheet, 2, "V") == "000000-000000001"
    assert cell(sheet, 2, "X") == "黑色"
    assert cell(sheet, 2, "Y") == "M"
    assert cell(sheet, 2, "AE") == "사이즈 라벨 사진"
    assert cell(sheet, 3, "O") == "Wool scarf"
    assert cell(sheet, 3, "R") == "40.00"
    assert cell(sheet, 3, "S") == "2"


def test_ship_method_alternates_from_previous_bundle():
    assert next_ship_method(None) == 29
    assert next_ship_method(29) == 31
    assert next_ship_method(31) == 29

    bundles = [Bundle("1", [item()]), Bundle("2", [item()]), Bundle("3", [item()])]
    result = build(bundles, previous_ship_method=29)
    assert result.ship_methods == {"1": 31, "2": 29, "3": 31}
    sheet = sheet_of(result.content)
    assert [cell(sheet, r, "H") for r in (2, 3, 4)] == ["31", "29", "31"]


def test_person_can_override_ship_method_and_next_bundle_alternates_from_it():
    bundles = [Bundle("1", [item()], ship_method=31), Bundle("2", [item()])]
    assert assign_ship_methods(bundles, previous=31) == [31, 29]


def test_mixed_purpose_bundle_makes_no_file():
    bundle = Bundle("1", [item(), item(purpose=Purpose.BUSINESS)])
    with pytest.raises(ExcelError) as e:
        build([bundle])
    assert any("섞여" in p for p in e.value.problems)


def test_business_bundle_is_not_built_yet():
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item(purpose=Purpose.BUSINESS)])])
    assert any("판매용" in p for p in e.value.problems)


def test_over_duty_free_limit_only_warns():
    # (500 * 2 + 20) 위안 * 0.14 = 142.8달러 → 알림 없음
    under = build([Bundle("1", [item(unit_price_cny=Decimal("500"), qty=2, local_shipping_cny=Decimal("20"))])])
    assert not any("달러" in w for w in under.warnings)

    # 중국 내 배송비까지 더하면 150달러를 넘는다: (500 * 2 + 80) * 0.14 = 151.2
    over = build([Bundle("1", [item(unit_price_cny=Decimal("500"), qty=2, local_shipping_cny=Decimal("80"))])])
    assert any("150달러" in w for w in over.warnings)
    # 금액은 그대로 적는다(낮추지 않는다)
    sheet = sheet_of(over.content)
    assert cell(sheet, 2, "R") == "500.00"
    assert cell(sheet, 2, "AB") == "80.00"
    assert sheet.nrows == 3  # 묶음을 쪼개지 않는다


def test_same_item_many_warns():
    url = "https://mobile.yangkeduo.com/goods.html?goods_id=9"
    four = build([Bundle("1", [item(url=url, qty=2), item(url=url, qty=2, size="L")])])
    assert not any("5개 이상" in w for w in four.warnings)

    five = build([Bundle("1", [item(url=url, qty=3), item(url=url, qty=2, size="L")])])
    assert sum("5개 이상" in w for w in five.warnings) == 1


def test_missing_tracking_blocks():
    # 에이셉은 트래킹 번호로 입고 물건을 찾는다. 없으면 '미트레킹 입고대기'로 빠지므로 막는다.
    with pytest.raises(ExcelError) as e:
        build([Bundle("261127-1", [item(tracking_no="", order_no="SAMPLE-0001")])])
    assert any(
        p.startswith("주문 SAMPLE-0001: 트래킹 넘버가 없어요")
        for p in e.value.problems
    )


def test_missing_tracking_names_order_by_item_when_no_order_no():
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item(tracking_no=" ", order_no="", name_en="golf bag")])])
    assert any("주문 golf bag:" in p for p in e.value.problems)


def test_missing_tracking_once_per_order():
    same_order = dict(tracking_no="", order_no="SAMPLE-0002")
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item(**same_order), item(**same_order, size="L")])])
    assert sum("트래킹 넘버" in p for p in e.value.problems) == 1


@pytest.mark.parametrize("bad", ["SF12", "SF5140972469632!", "顺丰1234567890", "A" * 41])
def test_bad_tracking_format_blocks(bad):
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item(tracking_no=bad)])])
    assert any("트래킹 넘버 형식" in p for p in e.value.problems)


@pytest.mark.parametrize(
    "good, written",
    [
        ("SF0000000000001", "SF0000000000001"),
        ("JT 0000 0000 0001", "JT000000000001"),
        ("DPK000000000001", "DPK000000000001"),
        ("ABC-12345", "ABC-12345"),
    ],
)
def test_good_tracking_formats(good, written):
    result = build([Bundle("1", [item(tracking_no=good)])])
    assert cell(sheet_of(result.content), 2, "U") == written  # 공백은 지워서 적는다


@pytest.mark.parametrize(
    "bad, text",
    [
        (dict(name_en="면 티셔츠"), "영어"),
        (dict(name_en=""), "영문상품명"),
        (dict(hs_no=0), "품목번호"),
        (dict(unit_price_cny=Decimal("0")), "단가"),
        (dict(qty=0), "수량"),
    ],
)
def test_bad_item_makes_no_file(bad, text):
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item(**bad)])])
    assert any(text in p for p in e.value.problems)


def test_bad_customs_no_is_not_echoed():
    secret = "P12345"
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item()])], customs_no=secret)
    assert any("개인통관고유부호" in p for p in e.value.problems)
    assert secret not in str(e.value)


def test_missing_recipient_field():
    r = recipient()
    r.phone = ""
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item()])], recipient=r)
    assert any("연락처" in p for p in e.value.problems)


def test_bundle_problems():
    with pytest.raises(ExcelError):
        build([])
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item()]), Bundle("1", [item()])])
    assert any("겹쳐" in p for p in e.value.problems)
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [])])
    assert any("물건이 없어요" in p for p in e.value.problems)
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item()], ship_method=99)])
    assert any("운송방법" in p for p in e.value.problems)


def test_missing_rate_makes_no_file():
    with pytest.raises(ExcelError) as e:
        build([Bundle("1", [item()])], usd_per_cny=None)
    assert any("환율" in p for p in e.value.problems)


def test_output_is_real_xls():
    result = build([Bundle("1", [item()])])
    assert result.content[:8] == bytes.fromhex("D0CF11E0A1B11AE1")  # OLE2(BIFF8)
    xlrd.open_workbook(file_contents=io.BytesIO(result.content).getvalue())


def test_number_columns_are_text_cells():
    """2026-11-29 실제: 숫자 칸(서식 General)을 에이셉이 'General'로 읽어 '3행 품목번호[General] 입력오류'로 거절했다.
    운송방법·부가서비스·품목번호·단가·수량·현지운송료를 모두 글자 칸으로 쓴다."""
    bundle = Bundle("7", [item(unit_price_cny=Decimal("68"), qty=3)])
    sheet = sheet_of(build([bundle]).content)
    for letters in ("H", "L", "Q", "R", "S", "AB"):
        assert sheet.cell_type(2, col(letters)) == xlrd.XL_CELL_TEXT, letters
    assert cell(sheet, 2, "R") == "68.00" and cell(sheet, 2, "S") == "3"
