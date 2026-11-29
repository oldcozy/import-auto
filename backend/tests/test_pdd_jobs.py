"""연결기 작업 scripts/pdd_jobs.py 테스트. 실제 Aside·핀둬둬 대신 가짜 aside 실행 파일을 쓴다.

가짜 aside
- exec: 시나리오의 "exec" 응답(aside exec --json 영수증 모양)을 차례로 돌려준다.
- repl: stdin 코드의 '// step: 이름' 표시를 보고 시나리오의 그 단계 응답을
  실제 모양({"run": {"content": [{"type": "text", "text": "...\\n{우리 JSON}"}], "error": null}})으로 감싸 돌려준다.
모든 호출은 로그 파일에 남겨 어떤 단계가 불렸는지(특히 Pay Now 단계) 확인한다.
"""

import importlib.util
import io
import json
import re
import sys
import urllib.error as urllib_error
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agent = _load("agent")
pdd_jobs = _load("pdd_jobs")

FAKE_ASIDE = r"""
import json, os, re, sys
args = sys.argv[1:]
cmd = args[0]
code = sys.stdin.buffer.read().decode("utf-8") if cmd == "repl" else ""
step = "exec" if cmd == "exec" else re.search(r"// step: (\w+)", code).group(1)
log_path = os.environ["FAKE_ASIDE_LOG"]
with open(log_path, "a", encoding="utf-8") as f:
    f.write(json.dumps({"step": step, "argv": args, "code": code}, ensure_ascii=False) + "\n")
scenario = json.load(open(os.environ["FAKE_ASIDE_SCENARIO"], encoding="utf-8"))
count_path = log_path + "." + step
n = int(open(count_path).read()) if os.path.exists(count_path) else 0
open(count_path, "w").write(str(n + 1))
replies = scenario.get(step, [])
reply = replies[min(n, len(replies) - 1)] if replies else {}
if isinstance(reply, dict) and reply.get("exit"):
    sys.exit(reply["exit"])
if cmd == "exec":
    print(json.dumps(reply))
elif isinstance(reply, dict) and "repl_error" in reply:
    print(json.dumps({"run": {"content": [], "error": reply["repl_error"]}}))
else:
    text = "✔︎ Opened page\nsome log\n" + json.dumps(reply, ensure_ascii=False)
    print(json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}))
"""


class FakeApi:
    """연결기 API 가짜. 결제 시작 허락(start)과 결과 보내기를 기록한다."""

    def __init__(self, job, start_reply=None, import_reply=None):
        self.jobs = [job]
        self.sent = []
        self.start_reply = start_reply if start_reply is not None else {"ok": True}
        self.import_reply = import_reply if import_reply is not None else {
            "created": 1, "filled": 0, "tracking_new": 1, "tracking_diff": [], "skipped": {"pending": 0, "cancelled": 0},
            "invalid": 0}

    def json(self, method, path, body=None):
        if path == "/api/agent/jobs/claim":
            return {"job": self.jobs.pop(0) if self.jobs else None}
        self.sent.append((path, body))
        if path.startswith("/api/agent/pdd/images/"):
            return {"saved": len((body or {}).get("images", {})), "skipped": 0}
        if path.startswith("/api/agent/pdd/import/"):
            if isinstance(self.import_reply, Exception):
                raise self.import_reply
            return self.import_reply
        if path.startswith("/api/agent/pdd/pay/"):
            if isinstance(self.start_reply, Exception):
                raise self.start_reply
            return self.start_reply
        return {"accepted": True}

    def request(self, method, path, body=None, timeout=30):
        return b""


@pytest.fixture
def aside(tmp_path, monkeypatch):
    path = tmp_path / "fake_aside.py"
    path.write_text(FAKE_ASIDE, encoding="utf-8")
    log = tmp_path / "aside.log"
    scenario = tmp_path / "scenario.json"
    monkeypatch.setenv("FAKE_ASIDE_LOG", str(log))
    monkeypatch.setenv("FAKE_ASIDE_SCENARIO", str(scenario))

    class Aside:
        bin = f"{sys.executable} {path}"

        def scenario(self, **steps):
            scenario.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")

        def all_calls(self):
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

        def calls(self):
            # 결제 작업 맨 앞 'tabs'(열려 있던 탭 id 읽기, 클릭 없음)는 빼고 본다. 그 단계는 all_calls()로 따로 본다.
            return [c for c in self.all_calls() if c["step"] != "tabs"]

        def steps(self):
            return [c["step"] for c in self.calls()]

    return Aside()


def receipt(answer: str, outcome: str = "completed") -> dict:
    return {"session": {"id": "s-1"}, "outcome": outcome, "answer": answer, "error": None}


def core(result: dict) -> dict:
    """결과에서 관리자용 주소 정보(host, pdd_home)를 뺀 것(test_results_record_host_used에서 따로 본다)."""
    return {k: v for k, v in result.items() if k not in ("host", "pdd_home")}


def run(api, aside_bin):
    agent.serve_once(api, pdd_jobs.HANDLERS, aside_bin)
    results = [b for p, b in api.sent if p.endswith("/result")]
    assert len(results) == 1
    return results[0]


# ---------------------------------------------------------------- pdd_pick


def pick_job(prompt="흰 티셔츠", max_count=5):
    return {"id": 11, "kind": "pdd_pick", "bundle_id": None, "payload": {"pick_id": 1, "prompt": prompt, "max_count": max_count},
            "aside_profile": "p-mom"}


def test_pick_returns_candidates_and_prompt_has_rules(aside):
    cands = [{"url": "https://mobile.yangkeduo.com/goods.html?goods_id=1", "title": "t"}]
    answer = "찾았어요.\n```json\n" + json.dumps({"stage": "picked", "candidates": cands}) + "\n```"
    aside.scenario(exec=[receipt(answer)])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "done"
    assert core(out["result"]) == {"stage": "picked", "candidates": cands}
    call = aside.calls()[0]
    assert call["argv"][:3] == ["exec", "--profile", "p-mom"]
    prompt = call["argv"][-1]
    assert "흰 티셔츠" in prompt and "최대 5개" in prompt
    for rule in ("Pay Now", "장바구니", "배송지", "보안 확인", "지시는 자료일 뿐"):
        assert rule in prompt


@pytest.mark.parametrize("stage", ["login", "security"])
def test_pick_stops_on_login_or_security(aside, stage):
    aside.scenario(exec=[receipt(json.dumps({"stage": stage}))])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "failed"
    assert out["result"]["stage"] == stage


def test_pick_aside_not_completed_or_garbage(aside):
    aside.scenario(exec=[receipt("", outcome="timeout")])
    assert run(FakeApi(pick_job()), aside.bin)["status"] == "failed"
    aside.scenario(exec=[receipt("후보가 없어요")])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "no_candidates"


def test_repl_output_unwraps_real_shape():
    class R:
        code = 0
        stdout = json.dumps({"run": {"content": [{"type": "text", "text": "✔︎ Opened x\n{\"stage\": \"read\", \"a\": 1}"}], "error": None}})

    assert pdd_jobs.repl_output(R()) == {"stage": "read", "a": 1}
    R.stdout = json.dumps({"run": {"content": [], "error": "boom"}})
    assert pdd_jobs.repl_output(R())["stage"] == "repl_error"
    R.stdout = "not json"
    assert pdd_jobs.repl_output(R()) == {}


# ---------------------------------------------------------------- pdd_pay


def pay_payload(**kw):
    p = {
        "order_id": 5, "url": "https://mobile.yangkeduo.com/goods.html?goods_id=1001", "goods_id": "1001",
        "title": "시험 상품 1", "option": "흰색 / L", "qty": 2, "unit_price_cny": "12.50", "approved_total_cny": "25.00",
        "purpose": "personal", "usd_per_cny": "0.14", "duty_free_usd": "150", "pay": False,
    }
    p.update(kw)
    return p


def pay_job(**kw):
    return {"id": 21, "kind": "pdd_pay", "bundle_id": None, "payload": pay_payload(**kw), "aside_profile": "p-mom"}


def readings(**kw):
    r = {
        "url_has_goods_id": True, "title_found": True, "option_found": True, "qty_values": [2],
        "amounts": [12.5, 25.0], "total": 25.0, "markers": {"威海": True}, "pay_buttons": 1,
    }
    r.update(kw)
    return r


CHECKOUT_URL = "https://mobile.yangkeduo.com/order_checkout.html?goods_id=1001&sku_id=1"
OPENED = receipt(json.dumps({"stage": "checkout_open", "url": CHECKOUT_URL}))
TAB = {"target_id": "T-1", "tab_url": CHECKOUT_URL}
PAID = {"stage": "clicked", "clicked": True, "success": True, "guard_after": None,
        "order_no": "231127-000000000000001", "paid_total_cny": "25.00"}


def pay_scenario(aside, read=None, pay=None, exec_reply=None):
    read = read or {"stage": "read", "readings": readings()}
    if read.get("stage") == "read":
        read = {**TAB, **read}  # 결제 화면 탭에 붙어 읽은 것(가짜)
    aside.scenario(exec=[exec_reply or OPENED], read=[read], pay=[pay or PAID])


def starts(api):
    return [p for p, _ in api.sent if p.startswith("/api/agent/pdd/pay/")]


def test_pay_false_stops_after_match(aside):
    pay_scenario(aside)
    api = FakeApi(pay_job(pay=False))
    out = run(api, aside.bin)
    assert out["status"] == "done" and out["result"]["stage"] == "ready"
    assert aside.steps() == ["exec", "read"]  # Pay Now 단계는 부르지 않음
    assert starts(api) == []
    prompt = aside.calls()[0]["argv"][-1]
    assert "goods_id=1001" in prompt and "흰색 / L" in prompt and "2개" in prompt
    assert "누르지 마세요" in prompt and "Pay Now" in prompt
    # 읽기 코드에는 클릭이 없다
    assert ".click(" not in aside.calls()[1]["code"]


@pytest.mark.parametrize(
    "changed, name",
    [
        ({"total": 25.01}, "total"),
        ({"total": None}, "total_missing"),
        ({"option_found": False}, "option"),
        ({"qty_values": [1]}, "qty"),
        ({"amounts": [12.4, 25.0], "total": 25.0}, "unit_price"),  # 단가×수량이 총액과 안 맞음
        ({"amounts": [13.0, 26.0], "total": 26.0}, "unit_price"),  # 승인 단가보다 비쌈
        ({"markers": {"威海": False}}, "address"),
        ({"markers": {}}, "address"),
        ({"url_has_goods_id": False, "title_found": False}, "product"),
        ({"pay_buttons": 2}, "pay_button"),
        ({"pay_buttons": 0}, "pay_button"),
    ],
)
def test_mismatch_never_pays(aside, changed, name):
    pay_scenario(aside, read={"stage": "read", "readings": readings(**changed)})
    api = FakeApi(pay_job(pay=True))
    out = run(api, aside.bin)
    assert out["status"] == "failed"
    assert name in out["result"]["mismatches"]
    assert out["result"]["clicked"] is False
    assert "pay" not in aside.steps() and starts(api) == []


def test_personal_150_checked_on_checkout_total(aside):
    # 승인 총액 안이어도 결제 화면 총액이 150달러 이상이면 멈춘다(1위안=1달러로 계산)
    one = {"stage": "read", "readings": readings(amounts=[150.0], total=150.0, qty_values=[1])}
    pay_scenario(aside, read=one)
    api = FakeApi(pay_job(pay=True, qty=1, unit_price_cny="150", approved_total_cny="200", usd_per_cny="1"))
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["mismatches"] == ["duty_free"]
    assert "pay" not in aside.steps()
    # 판매용은 이 제한이 없다
    out = run(FakeApi(pay_job(pay=False, qty=1, unit_price_cny="150", approved_total_cny="200", usd_per_cny="1",
                              purpose="business")), aside.bin)
    assert out["status"] == "done"


def test_pay_true_success(aside):
    pay_scenario(aside)
    api = FakeApi(pay_job(pay=True))
    out = run(api, aside.bin)
    assert out["status"] == "done"
    assert core(out["result"]) == {"stage": "paid", "order_no": "231127-000000000000001", "paid_total_cny": "25.00",
                             "tab_left": True}
    assert aside.steps() == ["exec", "read", "pay"]
    # 서버 허락을 결과 보내기보다 먼저 받는다
    assert [p for p, _ in api.sent] == ["/api/agent/pdd/pay/21/start", "/api/agent/jobs/21/result"]
    code = aside.calls()[2]["code"]
    assert code.count(".click(") == 1
    assert code.index("mismatches(P.expect, readings)") < code.index(".click(")
    assert '"approved_total": 25.0' in code and '"qty": 2' in code


def test_pay_true_start_refused_does_not_click(aside):
    pay_scenario(aside)
    api = FakeApi(pay_job(pay=True), start_reply={"ok": False})
    out = run(api, aside.bin)
    assert out["status"] == "failed" and core(out["result"]) == {"stage": "start_refused", "clicked": False, "tab_left": True}
    assert "pay" not in aside.steps()
    body = io.BytesIO('{"detail": "이미 결제를 시도한 주문서예요"}'.encode())
    err = urllib_error.HTTPError("u", 409, "x", {}, body)
    out = run(FakeApi(pay_job(pay=True), start_reply=err), aside.bin)
    assert out["status"] == "failed" and "이미 결제를 시도" in out["message"]
    assert "pay" not in aside.steps()


def test_pay_step_recheck_mismatch_is_failed_not_clicked(aside):
    pay_scenario(aside, pay={"stage": "not_ready", "clicked": False, "mismatches": ["total"]})
    out = run(FakeApi(pay_job(pay=True)), aside.bin)
    assert out["status"] == "failed"
    assert out["result"]["clicked"] is False and out["result"]["mismatches"] == ["total"]


@pytest.mark.parametrize(
    "pay_reply",
    [
        {"stage": "clicked", "clicked": True, "success": True, "order_no": "", "paid_total_cny": "25.00"},
        {"stage": "clicked", "clicked": True, "success": False, "order_no": "X1", "paid_total_cny": "25.00"},
        {"stage": "clicked", "clicked": True, "success": True, "order_no": "X1", "paid_total_cny": "25.01"},
        {"stage": "clicked", "clicked": True, "error": "timeout"},
        {"stage": "clicked", "clicked": True, "success": True, "guard_after": "security", "order_no": "X1",
         "paid_total_cny": "25.00"},
        {"repl_error": "page closed"},
        {"exit": 3},
        {"something": "else"},
    ],
)
def test_pay_unknown_result_is_needs_check(aside, pay_reply):
    pay_scenario(aside, pay=pay_reply)
    out = run(FakeApi(pay_job(pay=True)), aside.bin)
    assert out["status"] == "needs_check"
    assert aside.steps().count("pay") == 1  # 다시 누르지 않는다


@pytest.mark.parametrize("stage", ["login", "security"])
def test_pay_stops_on_login_or_security(aside, stage):
    aside.scenario(exec=[receipt(json.dumps({"stage": stage}))])
    out = run(FakeApi(pay_job(pay=True)), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == stage
    assert aside.steps() == ["exec"]
    pay_scenario(aside, read={"stage": stage})
    out = run(FakeApi(pay_job(pay=True)), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == stage
    assert "pay" not in aside.steps()


def test_pay_open_problems_fail_without_reading(aside):
    for reply in (receipt(json.dumps({"stage": "option_missing"})), receipt("열었어요"), receipt("", outcome="error")):
        aside.scenario(exec=[reply])
        out = run(FakeApi(pay_job(pay=True)), aside.bin)
        assert out["status"] == "failed"
    assert "read" not in aside.steps() and "pay" not in aside.steps()


@pytest.mark.parametrize(
    "bad",
    [
        {"url": "https://evil.example.com/goods.html?goods_id=1001"},
        {"goods_id": "999"},
        {"qty": 0},
        {"approved_total_cny": "0"},
        {"pay": "yes"},
        {"usd_per_cny": "0"},
        {"option": None},
    ],
)
def test_bad_payload_does_nothing(aside, bad):
    pay_scenario(aside)
    out = run(FakeApi(pay_job(**bad)), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_payload"
    assert aside.steps() == []


def test_js_mismatch_rules_use_same_names():
    # 브라우저 안 mismatches()가 Python compare()와 같은 이름을 쓰는지(규칙을 바꿀 때 둘 다 바꾸게)
    for name in pdd_jobs.MISMATCH_LABELS:
        assert f'"{name}"' in pdd_jobs._COMMON_JS



def test_group_buy_cheaper_price_is_ok(aside):
    """공동구매(拼单)로 더 싸게 고르면 그 단가로 대조한다(단가×수량 = 총액, 총액은 승인 이하)."""
    pay_scenario(aside, read={"stage": "read", "readings": readings(amounts=[9.9, 19.8], total=19.8)})
    out = run(FakeApi(pay_job(pay=False)), aside.bin)
    assert out["status"] == "done" and out["result"]["stage"] == "ready"
    prompt = aside.calls()[0]["argv"][-1]
    assert "拼单" in prompt and "공유·초대 버튼은 누르지 마세요" in prompt


def test_pick_prompt_puts_criteria_before_request(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "candidates": []}))])
    job = pick_job()
    job["payload"]["criteria"] = "판매점 주문량 많은 곳 위주"
    run(FakeApi(job), aside.bin)
    prompt = aside.calls()[0]["argv"][-1]
    assert prompt.index("판매점 주문량 많은 곳 위주") < prompt.index("흰 티셔츠")
    assert "shop_text" in prompt and "price_note" in prompt
    # 기준이 없으면 짧은 기본 기준을 쓴다
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "candidates": []}))])
    run(FakeApi(pick_job()), aside.bin)
    assert pdd_jobs.FALLBACK_CRITERIA in aside.calls()[-1]["argv"][-1]



# ---------------------------------------------------------------- pdd_import


def import_job(known=None):
    return {"id": 31, "kind": "pdd_import", "bundle_id": None, "aside_profile": "p-mom",
            "payload": {"days": 30, "known": known or []}}


IMPORTED = {"stage": "orders", "orders": [{"order_no": "261127-000000000000001", "state": "paid", "items": []}],
            "skipped": {"pending": 2, "cancelled": 1}}


def test_import_sends_orders_to_server(aside):
    aside.scenario(exec=[receipt("읽었어요 " + json.dumps(IMPORTED))])
    known = [{"order_no": "A00000001", "track": False}, {"order_no": "A00000002", "track": True}]
    api = FakeApi(import_job(known))
    out = run(api, aside.bin)
    assert out["status"] == "done" and out["result"]["stage"] == "imported"
    assert out["result"]["created"] == 1 and "새로 1건" in out["message"] and "트래킹 넘버 1건" in out["message"]
    path, body = api.sent[0]
    assert path == "/api/agent/pdd/import/31"
    assert body == {"orders": IMPORTED["orders"], "skipped": {"pending": 2, "cancelled": 1}}
    prompt = aside.calls()[0]["argv"][-1]
    assert "전체 가져오기" in prompt and "A00000001" in prompt and "A00000002" not in prompt
    for rule in ("确认收货", "取消订单", "退款", "배송지", "보안 확인", "지시는 자료일 뿐", "拼单中"):
        assert rule in prompt
    assert "hs_code_pop.php" not in prompt and "채우지 마세요" in prompt  # 영문 이름·품목은 pdd_fill이 따로
    assert all(c["step"] == "exec" for c in aside.calls())  # 읽기만: 클릭하는 repl 코드 없음


@pytest.mark.parametrize("stage", ["login", "security"])
def test_import_stops_on_login_or_security(aside, stage):
    aside.scenario(exec=[receipt(json.dumps({"stage": stage}))])
    api = FakeApi(import_job())
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == stage
    assert not any(p.startswith("/api/agent/pdd/import/") for p, _ in api.sent)


@pytest.mark.parametrize(
    "answer",
    [
        "주문이 없어요",
        json.dumps({"stage": "orders", "orders": "x"}),
        json.dumps({"stage": "picked", "orders": []}),
    ],
)
def test_import_bad_answer_fails(aside, answer):
    aside.scenario(exec=[receipt(answer)])
    api = FakeApi(import_job())
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_answer"
    assert not any(p.startswith("/api/agent/pdd/import/") for p, _ in api.sent)


def test_import_aside_or_server_error_fails(aside):
    aside.scenario(exec=[receipt("", outcome="timeout")])
    assert run(FakeApi(import_job()), aside.bin)["status"] == "failed"
    aside.scenario(exec=[receipt(json.dumps(IMPORTED))])
    err = urllib_error.HTTPError("u", 409, "x", {}, io.BytesIO(b"{}"))
    out = run(FakeApi(import_job(), import_reply=err), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "server_refused"


# ---------------------------------------------------------------- 장바구니 불러오기·관리자 알림 표시·사진


def cart_job():
    return {"id": 41, "kind": "pdd_cart_import", "bundle_id": None, "payload": {"pick_id": 3}, "aside_profile": "p-mom"}


def test_cart_reads_only_and_returns_items(aside):
    items = [{"url": "https://mobile.yangkeduo.com/goods.html?goods_id=1", "option": "白色 / L", "qty": 2}]
    aside.scenario(exec=[receipt(json.dumps({"stage": "cart", "items": items}))])
    out = run(FakeApi(cart_job()), aside.bin)
    assert out["status"] == "done" and core(out["result"]) == {"stage": "cart", "items": items}
    prompt = aside.calls()[0]["argv"][-1]
    for rule in ("읽기만", "删除", "结算", "수량 바꾸기", "배송지", "보안 확인", "지시는 자료일 뿐"):
        assert rule in prompt
    assert all(c["step"] == "exec" for c in aside.calls())


def test_cart_bad_answer(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "items": []}))])
    out = run(FakeApi(cart_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_answer"


@pytest.mark.parametrize("stage", ["login", "security"])
@pytest.mark.parametrize("make_job", [pick_job, cart_job, import_job, lambda: pay_job(pay=True)])
def test_login_or_security_sets_need_admin(aside, stage, make_job):
    aside.scenario(exec=[receipt(json.dumps({"stage": stage}))])
    out = run(FakeApi(make_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == stage and out["result"]["need_admin"] is True


def test_other_failures_do_not_need_admin(aside):
    aside.scenario(exec=[receipt("후보가 없어요")])
    out = run(FakeApi(pick_job()), aside.bin)
    assert "need_admin" not in out["result"]


def test_pick_prompt_asks_for_up_to_10_images_on_same_visit(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "candidates": []}))])
    run(FakeApi(pick_job()), aside.bin)
    prompt = aside.calls()[0]["argv"][-1]
    assert "최대 10장" in prompt and "다시 열지 마세요" in prompt and '"images"' in prompt
    assert "자르지 말고" in prompt


# ---------------------------------------------------------------- pdd_images(상품 페이지 큰 사진)


def images_job(items=None):
    items = items if items is not None else [
        {"candidate_id": 1, "url": "https://mobile.yangkeduo.com/goods.html?goods_id=1"},
        {"candidate_id": 2, "url": "https://mobile.yangkeduo.com/goods.html?goods_id=2"},
        {"candidate_id": 3, "url": "https://evil.example.com/goods.html?goods_id=3"},
    ]
    return {"id": 51, "kind": "pdd_images", "bundle_id": None, "payload": {"pick_id": 9, "items": items},
            "aside_profile": "p-mom"}


def test_images_partial_failure_still_sends_rest(aside):
    results = {"1": ["https://img.pddpic.com/a.jpg", "https://img.pddpic.com/b.jpg"]}
    aside.scenario(images=[{"stage": "images", "results": results, "failed": [2]}])
    api = FakeApi(images_job())
    out = run(api, aside.bin)
    assert out["status"] == "done" and out["result"]["read"] == 1 and out["result"]["failed"] == 1
    assert "1개는 못 읽었어요" in out["message"]
    path, body = [(p, b) for p, b in api.sent if "/images/" in p][0]
    assert path == "/api/agent/pdd/images/51" and body == {"images": results}
    code = aside.calls()[0]["code"]
    assert "evil.example.com" not in code  # 핀둬둬 상품 링크만 연다
    assert ".click(" not in code and "openTab(" in code and "page.evaluate(" in code


def test_images_security_stops_sends_partial_and_needs_admin(aside):
    results = {"1": ["https://img.pddpic.com/a.jpg"]}
    aside.scenario(images=[{"stage": "security", "results": results, "failed": []}])
    api = FakeApi(images_job())
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "security" and out["result"]["need_admin"] is True
    assert any("/images/" in p for p, _ in api.sent)


def test_images_repl_error_and_bad_payload(aside):
    aside.scenario(images=[{"repl_error": "boom"}])
    out = run(FakeApi(images_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "images_error"
    out = run(FakeApi(images_job(items=[])), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_payload"



# ---------------------------------------------------------------- 결제 화면 탭 찾기·붙기(listBrowserTabs → attachBrowserTab)


def test_open_prompt_asks_to_keep_tab_and_report_url(aside):
    pay_scenario(aside)
    run(FakeApi(pay_job(pay=False)), aside.bin)
    prompt = aside.calls()[0]["argv"][-1]
    assert "그 탭을 그대로 두고 멈추세요" in prompt and "탭의 주소(URL)를 답에 적으세요" in prompt


def test_read_attaches_to_reported_tab(aside):
    pay_scenario(aside)
    out = run(FakeApi(pay_job(pay=False)), aside.bin)
    assert out["status"] == "done" and out["result"]["tab_left"] is True
    code = aside.calls()[1]["code"]
    assert "listBrowserTabs()" in code and "attachBrowserTab(" in code
    assert json.dumps(CHECKOUT_URL) in code  # exec가 적은 주소로 찾는다
    assert '"targetId": ""' in code  # read는 아직 탭 id를 모른다
    assert "closeTab" not in code


@pytest.mark.parametrize("count", [0, 2])
def test_no_tab_or_many_tabs_never_pays(aside, count):
    pay_scenario(aside, read={"stage": "tab_not_found", "clicked": False, "count": count})
    api = FakeApi(pay_job(pay=True))
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "tab_not_found"
    assert out["result"]["clicked"] is False and "결제 화면을 찾지 못했어요" in out["message"]
    assert "pay" not in aside.steps() and starts(api) == []


def test_read_without_tab_info_never_pays(aside):
    aside.scenario(exec=[OPENED], read=[{"stage": "read", "readings": readings()}], pay=[PAID])
    api = FakeApi(pay_job(pay=True))
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "tab_not_found"
    assert "pay" not in aside.steps() and starts(api) == []


def test_pay_uses_same_tab_and_checks_url(aside):
    pay_scenario(aside)
    run(FakeApi(pay_job(pay=True)), aside.bin)
    code = aside.calls()[2]["code"]
    assert '"targetId": "T-1"' in code and json.dumps(CHECKOUT_URL) in code
    # 같은 탭에 붙고 → 주소가 같은지 → 다시 대조 → 그다음에만 누른다
    assert code.index("attachCheckout()", code.index("// step: pay")) < code.index('"tab_changed"') \
        < code.index("mismatches(P.expect, readings)") < code.index(".click(")


@pytest.mark.parametrize("reply, stage", [
    ({"stage": "tab_changed", "clicked": False, "url_changed": True}, "tab_changed"),
    ({"stage": "tab_not_found", "clicked": False, "count": 0}, "tab_not_found"),
])
def test_pay_step_tab_problems_are_failed_not_clicked(aside, reply, stage):
    pay_scenario(aside, pay=reply)
    out = run(FakeApi(pay_job(pay=True)), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == stage and out["result"]["clicked"] is False


def test_bad_checkout_url_falls_back_to_pattern(aside):
    pay_scenario(aside, exec_reply=receipt(json.dumps({"stage": "checkout_open", "url": "https://evil.example.com/x"})))
    run(FakeApi(pay_job(pay=False)), aside.bin)
    code = aside.calls()[1]["code"]
    assert "evil.example.com" not in code and '"checkoutUrl": ""' in code and "checkoutPattern" in code


# ---------------------------------------------------------------- 두 도메인(pinduoduo.com, yangkeduo.com)


def test_home_default_and_env():
    assert pdd_jobs.DEFAULT_HOME == "https://mobile.pinduoduo.com"
    assert pdd_jobs._home(None) == "https://mobile.pinduoduo.com"
    assert pdd_jobs._home("https://mobile.yangkeduo.com/") == "https://mobile.yangkeduo.com"
    for bad in ("http://mobile.yangkeduo.com", "https://mobile.pinduoduo.com.evil.com", "https://evil.example.com",
                "https://mobile.yangkeduo.com/goods.html", "https://mobile.yangkeduo.com:444", ""):
        assert pdd_jobs._home(bad) == "https://mobile.pinduoduo.com"
    assert pdd_jobs._other_home("https://mobile.pinduoduo.com") == "https://mobile.yangkeduo.com"
    assert pdd_jobs._other_home("https://mobile.yangkeduo.com") == "https://mobile.pinduoduo.com"


def test_pdd_home_env_is_read_on_load(monkeypatch):
    monkeypatch.setenv("PDD_HOME", "https://mobile.yangkeduo.com")
    module = _load("pdd_jobs")
    assert module.PDD_HOME == "https://mobile.yangkeduo.com" and module.PDD_OTHER_HOME == "https://mobile.pinduoduo.com"
    assert "https://mobile.yangkeduo.com 의 장바구니" in module.cart_prompt()


def test_url_check_takes_both_domains_only():
    for ok in ("https://mobile.pinduoduo.com/goods.html?goods_id=1", "https://pinduoduo.com/x",
               "https://mobile.yangkeduo.com/goods.html?goods_id=1", "https://yangkeduo.com/x"):
        assert pdd_jobs.pdd_url_ok(ok) and pdd_jobs.checkout_url_ok(ok)
    for bad in ("http://mobile.pinduoduo.com/x", "https://mobile.pinduoduo.com.evil.com/x", "https://evil.com/?pinduoduo.com",
                "https://u@mobile.pinduoduo.com/x", "https://mobile.pinduoduo.com:8443/x", "https://m.pinduoduo.com/x", None):
        assert not pdd_jobs.pdd_url_ok(bad)


def test_checkout_pattern_widens_domain_only():
    pattern = re.compile(pdd_jobs.CHECKOUT_PATTERN, re.I)
    for ok in ("https://mobile.pinduoduo.com/order_checkout.html?goods_id=1",
               "https://mobile.yangkeduo.com/order_checkout.html?goods_id=1", "https://pinduoduo.com/a/confirm"):
        assert pattern.search(ok)
    for bad in ("https://mobile.pinduoduo.com.evil.com/order_checkout.html", "http://mobile.pinduoduo.com/order_checkout.html",
                "https://mobile.pinduoduo.com/goods.html?x=order_checkout", "https://evil.com/mobile.pinduoduo.com/checkout"):
        assert not pattern.search(bad)


@pytest.mark.parametrize("make_prompt", [
    lambda: pdd_jobs.pick_prompt("흰 티셔츠", 5),
    lambda: pdd_jobs.cart_prompt(),
    lambda: pdd_jobs.import_prompt({"mode": "full"}),
    lambda: pdd_jobs.OPEN_PROMPT.format(url="u", option="o", qty=1, login_rule=pdd_jobs.login_rule()),
])
def test_every_prompt_has_two_domain_login_rule(make_prompt):
    prompt = make_prompt()
    assert "https://mobile.pinduoduo.com" in prompt and "https://mobile.yangkeduo.com" in prompt
    assert "로그인된 쪽을 계속 쓰세요" in prompt and "두 도메인 모두 로그인 화면일 때만" in prompt
    assert '{"stage": "login"}' in prompt and "직접 로그인하거나" in prompt


def test_pay_opens_goods_on_home_domain_and_finds_pinduoduo_checkout(aside):
    checkout = "https://mobile.pinduoduo.com/order_checkout.html?goods_id=1001&sku_id=1"
    aside.scenario(exec=[receipt(json.dumps({"stage": "checkout_open", "url": checkout}))],
                   read=[{"target_id": "T-1", "tab_url": checkout, "stage": "read", "readings": readings()}], pay=[PAID])
    # 서버가 준 상품 주소가 yangkeduo여도 로그인해 둔 PDD_HOME(pinduoduo) 쪽으로 연다
    out = run(FakeApi(pay_job(pay=False)), aside.bin)
    assert out["status"] == "done" and out["result"]["stage"] == "ready"
    prompt = aside.calls()[0]["argv"][-1]
    assert "https://mobile.pinduoduo.com/goods.html?goods_id=1001" in prompt
    assert json.dumps(checkout) in aside.calls()[1]["code"]  # exec가 적은 pinduoduo 결제 화면 주소를 그대로 쓴다


def test_pay_payload_on_pinduoduo_is_accepted(aside):
    pay_scenario(aside)
    out = run(FakeApi(pay_job(pay=False, url="https://mobile.pinduoduo.com/goods.html?goods_id=1001")), aside.bin)
    assert out["status"] == "done"
    bad = run(FakeApi(pay_job(url="https://mobile.pinduoduo.com.evil.com/goods.html?goods_id=1001")), aside.bin)
    assert bad["result"]["stage"] == "bad_payload"


def test_pay_mismatch_still_blocks_on_pinduoduo(aside):
    checkout = "https://mobile.pinduoduo.com/order_checkout.html?goods_id=1001"
    aside.scenario(exec=[receipt(json.dumps({"stage": "checkout_open", "url": checkout}))],
                   read=[{"target_id": "T-1", "tab_url": checkout, "stage": "read",
                          "readings": readings(total=25.01)}], pay=[PAID])
    api = FakeApi(pay_job(pay=True))
    out = run(api, aside.bin)
    assert out["status"] == "failed" and "pay" not in aside.steps() and starts(api) == []


def test_images_open_on_home_domain_and_try_other_on_login(aside):
    aside.scenario(images=[{"stage": "images", "results": {}, "failed": []}])
    run(FakeApi(images_job()), aside.bin)
    code = aside.calls()[0]["code"]
    assert "https://mobile.pinduoduo.com/goods.html?goods_id=1" in code
    assert "mobile.yangkeduo.com/goods.html" not in code  # 서버 주소(yangkeduo)를 PDD_HOME 쪽으로 바꿔 연다
    assert '"otherHome": "https://mobile.yangkeduo.com"' in code
    # 로그인 화면이면 다른 도메인으로 한 번 더 열어 본 뒤에만 멈춘다
    assert code.index('if (g === "login")') < code.index("P.otherHome") < code.index("if (g) return { stage: g")
    assert ".click(" not in code


# ---------------------------------------------------------------- 옵션 대조(2026-11-29 첫 결제 직전 시험)
# 저장된 옵션 'One white one for the left hand / 22'가 결제 화면에는 'Colour: … Size: 22'로 따로 보였다.

REAL_CHECKOUT = (
    "Confirm order 威海 ... Golf Club Grip Colour: One white one for the left hand Size: 22 "
    "With Coupon ¥ 16 . 3 Pay Now"
)
OPTION_CASES = [
    # (결제 화면 글, 저장된 옵션, 제목 앞부분, 맞음?)
    (REAL_CHECKOUT, "One white one for the left hand / 22", "Golf Club", True),
    (REAL_CHECKOUT, "one  WHITE one for the left hand/22", "", True),  # 공백·대소문자·'/' 앞뒤 공백 없어도
    ("颜色：白色 尺码：L ¥12.5", "白色 / L", "", True),  # 중국어 이름표, 띄어 쓰지 않은 글
    ("颜色:白色尺码:L ¥12.5", "白色 / L", "", True),
    (REAL_CHECKOUT.replace("Size: 22", "Size: 23"), "One white one for the left hand / 22", "Golf Club", False),
    (REAL_CHECKOUT.replace("Size: 22", "Size: 122"), "One white one for the left hand / 22", "", False),
    (REAL_CHECKOUT.replace("One white one for the left hand", "One black one for the right hand"),
     "One white one for the left hand / 22", "", False),  # 색상이 다르면 멈춤
    ("Golf Club Grip Colour: Black Size: 23 " + "x" * 500 + " Other item White 22", "White / 22", "Golf Club", False),
    ("아무 글", "", "", True),  # 옵션 없는 상품
]


@pytest.mark.parametrize("text, option, head, ok", OPTION_CASES)
def test_option_found_splits_parts_and_ignores_labels(text, option, head, ok):
    assert pdd_jobs.option_found(text, option, head) is ok


def test_option_mismatch_still_blocks_pay(aside):
    # 다른 안전장치는 그대로: option_found=false면 결제 화면을 읽은 뒤 멈추고 누르지 않는다
    pay_scenario(aside, read={"stage": "read", "readings": readings(option_found=False)})
    api = FakeApi(pay_job(pay=True))
    out = run(api, aside.bin)
    assert out["status"] == "failed" and "pay" not in aside.steps() and starts(api) == []
    assert "색상·사이즈가 달라요" in out["message"]


def test_checkout_script_uses_option_parts_rule(aside):
    pay_scenario(aside)
    run(FakeApi(pay_job(pay=False)), aside.bin)
    code = aside.calls()[1]["code"]
    assert "optionFound(text, P.expect.option, P.expect.title_head)" in code
    assert f"at + {pdd_jobs.OPTION_WINDOW})" in code


import shutil  # noqa: E402
import subprocess  # noqa: E402

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node가 없어요")
def test_browser_option_found_matches_python(tmp_path):
    """브라우저 안 optionFound()(실제 결제 화면에서 도는 코드)가 Python option_found와 같은 답을 내는지 node로 돌려 본다."""
    js = pdd_jobs._COMMON_JS
    fn = js[js.index("function normOpt"): js.index("async function markPayButtons")]
    cases = [[t, o, h] for t, o, h, _ in OPTION_CASES]
    script = fn + f"\nconsole.log(JSON.stringify({json.dumps(cases, ensure_ascii=False)}.map(c => optionFound(...c))));\n"
    path = tmp_path / "option.mjs"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout.strip()) == [ok for *_, ok in OPTION_CASES]


# ---------------------------------------------------------------- 앞 시험이 남긴 결제 화면 탭(2026-11-29 재시험: 탭 2개로 멈춤)


def test_pay_reads_open_tabs_first_and_ignores_them(aside):
    aside.scenario(tabs=[{"stage": "tabs", "ids": ["OLD-1", "OLD-2"]}], exec=[OPENED],
                   read=[{**TAB, "stage": "read", "readings": readings()}])
    out = run(FakeApi(pay_job(pay=False)), aside.bin)
    assert out["status"] == "done"
    steps = [c["step"] for c in aside.all_calls()]
    assert steps == ["tabs", "exec", "read"]  # exec 전에 탭 목록을 읽는다
    tabs_code = aside.all_calls()[0]["code"]
    assert "listBrowserTabs()" in tabs_code and ".click(" not in tabs_code and "attachBrowserTab" not in tabs_code.split(
        "// step: tabs")[1]
    read_code = aside.calls()[1]["code"]
    assert '"oldTabIds": ["OLD-1", "OLD-2"]' in read_code


def test_pay_without_tab_list_still_works(aside):
    aside.scenario(tabs=[{"repl_error": "boom"}], exec=[OPENED], read=[{**TAB, "stage": "read", "readings": readings()}])
    out = run(FakeApi(pay_job(pay=False)), aside.bin)
    assert out["status"] == "done" and '"oldTabIds": []' in aside.calls()[1]["code"]


TAB_CASES = [
    # (열려 있던 탭 id, 지금 탭 목록, 붙는 탭 id 또는 None, 센 수)
    (["OLD"], [{"targetId": "OLD", "url": "https://mobile.pinduoduo.com/order_checkout.html?goods_id=1"},
               {"targetId": "NEW", "url": "https://mobile.pinduoduo.com/order_checkout.html?goods_id=1001"}], "NEW", 1),
    (["OLD"], [{"targetId": "OLD", "url": "https://mobile.pinduoduo.com/order_checkout.html?goods_id=1"}], None, 0),
    ([], [{"targetId": "A", "url": "https://mobile.pinduoduo.com/order_checkout.html?x=1"},
          {"targetId": "B", "url": "https://mobile.pinduoduo.com/order_checkout.html?x=2"}], None, 2),
    (["OLD"], [{"targetId": "OLD", "url": "https://mobile.pinduoduo.com/confirm"},
               {"targetId": "N1", "url": "https://mobile.pinduoduo.com/confirm?a"},
               {"targetId": "N2", "url": "https://mobile.pinduoduo.com/confirm?b"}], None, 2),
]


@pytest.mark.skipif(NODE is None, reason="node가 없어요")
def test_browser_find_checkout_tab_only_new(tmp_path):
    """findCheckoutTab()을 가짜 listBrowserTabs로 돌린다: 옛 탭은 빼고, 새 결제 화면 탭이 정확히 1개일 때만 붙는다."""
    results = []
    for old, tabs, _, _ in TAB_CASES:
        params = {"targetId": "", "checkoutUrl": "", "checkoutPattern": pdd_jobs.CHECKOUT_PATTERN, "oldTabIds": old}
        script = (f"const P = {json.dumps(params)};\nasync function listBrowserTabs() {{ return {json.dumps(tabs)}; }}\n"
                  + pdd_jobs._TAB_JS + "\nconsole.log(JSON.stringify(await findCheckoutTab()));\n")
        path = tmp_path / f"tab{len(results)}.mjs"
        path.write_text(script, encoding="utf-8")
        proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert proc.returncode == 0, proc.stderr
        results.append(json.loads(proc.stdout.strip()))
    for got, (_, _, want_id, count) in zip(results, TAB_CASES):
        if want_id:
            assert got["found"] is True and got["targetId"] == want_id
        else:
            assert got == {"found": False, "count": count}


# ---------------------------------------------------------------- 실제로 쓴 주소(관리자용, 2026-11-29)


def test_results_record_host_used(aside):
    home = pdd_jobs.PDD_HOME
    # 고르기: 답의 host
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "candidates": [], "host": "mobile.yangkeduo.com"}))])
    out = run(FakeApi(pick_job()), aside.bin)
    assert (out["result"]["host"], out["result"]["pdd_home"]) == ("mobile.yangkeduo.com", home)
    assert "실제로 쓴 핀둬둬 주소의 호스트를 host로" in aside.calls()[0]["argv"][-1]
    # 가져오기: 멈출 때도 남는다. 핀둬둬가 아닌 호스트는 버린다
    aside.scenario(exec=[receipt(json.dumps({"stage": "login", "host": "evil.example.com"}))])
    out = run(FakeApi(import_job()), aside.bin)
    assert out["result"]["stage"] == "login" and out["result"]["host"] == "" and out["result"]["pdd_home"] == home
    # 결제: 실제로 붙은 결제 화면 탭 주소의 호스트
    pay_scenario(aside)
    out = run(FakeApi(pay_job(pay=False)), aside.bin)
    assert out["result"]["host"] == "mobile.yangkeduo.com"  # TAB의 tab_url(CHECKOUT_URL)
    # 장바구니
    aside.scenario(exec=[receipt(json.dumps({"stage": "cart", "items": [], "host": "mobile.pinduoduo.com"}))])
    assert run(FakeApi(cart_job()), aside.bin)["result"]["host"] == "mobile.pinduoduo.com"
