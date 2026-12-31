"""신청 정보 형식 검사(이슈 #64). 값은 모두 가짜다."""

import pytest

from app import models
from app.db import SessionLocal
from tests.test_asap_bundles import FAKE_CUSTOMS_NO, RECIPIENT, add, make_order, new_bundle, setup_settings, user_id

URL = "/api/asap/settings"


@pytest.mark.parametrize(
    "name,value",
    [
        ("zipcode", "abc"),
        ("zipcode", "1234"),
        ("zipcode", "123456"),
        ("zipcode", "１２３４５"),
        ("phone", "12"),
        ("phone", "01000000"),
        ("phone", "0100000000000"),
        ("phone", "010-0000-000a"),
        ("recipient_name_en", "시험한글"),
        ("recipient_name_en", "HONG 2"),
        ("recipient_name_en", "-."),
    ],
)
def test_wrong_format_is_not_saved(logged_in, name, value):
    setup_settings(logged_in)
    r = logged_in.put(URL, json={**RECIPIENT, name: value, "address": "바꾼 주소"})
    assert r.status_code == 400
    body = r.json()
    assert list(body["fields"]) == [name] and body["detail"] == body["fields"][name]
    assert len(value) < 3 or value not in r.text  # 적은 값을 되풀이하지 않는다("12"는 안내의 "9~12자리"와 겹친다)
    saved = logged_in.get(URL).json()
    assert saved[name] == RECIPIENT[name] and saved["address"] == RECIPIENT["address"]


@pytest.mark.parametrize(
    "name,value",
    [
        ("zipcode", "00000"),
        ("phone", "02 000 0000"),
        ("phone", "010 - 0000 - 0000"),
        ("phone", "000000000000"),
        ("recipient_name_en", "Hong Gil-dong Jr."),
        ("recipient_name_en", "O'NEIL"),
        ("zipcode", ""),
        ("phone", ""),
        ("recipient_name_en", ""),
    ],
)
def test_right_format_is_saved(logged_in, name, value):
    setup_settings(logged_in)
    r = logged_in.put(URL, json={name: value})
    assert r.status_code == 200, r.text
    assert r.json()[name] == value


def test_curly_apostrophe_from_phone_keyboard(logged_in):
    r = logged_in.put(URL, json={"recipient_name_en": "O\u2019NEIL"})
    assert r.status_code == 200 and r.json()["recipient_name_en"] == "O'NEIL"


def test_all_wrong_fields_at_once_and_nothing_saved(logged_in):
    r = logged_in.put(URL, json={"zipcode": "abc", "phone": "12", "personal_customs_no": "P12", "address": "주소"})
    assert r.status_code == 400
    assert set(r.json()["fields"]) == {"zipcode", "phone", "personal_customs_no"}
    with SessionLocal() as s:
        assert s.query(models.AsapSettings).count() == 0


def test_old_values_stay_and_do_not_block(logged_in):
    """이미 저장된 형식 밖의 값은 그대로 두고, 다른 칸 저장·엑셀을 막지 않는다."""
    setup_settings(logged_in)
    old = {"zipcode": "abc", "phone": "12", "recipient_name_en": "시험\u2019한글"}
    with SessionLocal() as s:
        row = s.get(models.AsapSettings, user_id())
        for name, value in old.items():
            setattr(row, name, value)
        s.commit()
    r = logged_in.put(URL, json={**RECIPIENT, **old, "address": "바꾼 주소"})  # 화면은 모든 칸을 보낸다
    assert r.status_code == 200, r.text
    assert {name: r.json()[name] for name in old} == old and r.json()["address"] == "바꾼 주소"

    b = new_bundle(logged_in)["id"]
    add(logged_in, b, make_order())
    d = logged_in.get(f"/api/bundles/{b}").json()
    assert d["check"]["can_download"] is True
    assert logged_in.post(f"/api/bundles/{b}/excel").status_code == 200


def test_customs_no_is_not_echoed(logged_in):
    r = logged_in.put(URL, json={"personal_customs_no": FAKE_CUSTOMS_NO + "9"})
    assert r.status_code == 400 and FAKE_CUSTOMS_NO not in r.text
