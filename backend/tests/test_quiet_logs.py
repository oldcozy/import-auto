"""서버 기록, 연결기 기록, 작업 결과에 개인정보·지시문·화면 글이 남지 않는다(이슈 #59). 값은 모두 가짜다."""

import importlib.util
import json
import subprocess
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from app import models
from app.db import SessionLocal

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _script(name):
    spec = importlib.util.spec_from_file_location(f"quiet_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


agent = _script("agent")
pdd_jobs = _script("pdd_jobs")
asap_jobs = _script("asap_jobs")

SECRET = "가짜받는이 P000000000000 010-0000-0000"


def test_db_error_hides_values():
    with SessionLocal() as session:
        session.add(models.AsapSettings(user_id=999999, recipient_name="가짜받는이", phone="010-0000-0000"))
        with pytest.raises(IntegrityError) as caught:  # 없는 계정이라 저장이 안 된다
            session.commit()
    text = "".join(traceback.format_exception(caught.value))
    assert "asap_settings" in text
    assert "가짜받는이" not in text and "010-0000-0000" not in text


@pytest.mark.parametrize(
    "error, kept",
    [
        (subprocess.TimeoutExpired(["aside", "exec", SECRET], 930, output=SECRET), "930초 안에 안 끝남"),
        (subprocess.CalledProcessError(7, ["aside", SECRET], SECRET, SECRET), "끝 코드 7"),
        (ValueError(SECRET), "ValueError"),
        (KeyError(SECRET), "KeyError"),
    ],
)
def test_job_error_log_and_result_hide_command_and_values(capsys, error, kept):
    def handler(job, ctx):
        try:
            raise error
        except Exception as e:
            raise RuntimeError("작업 코드가 멈춤") from e  # 원인으로 이어진 오류도 가린다

    class Api:
        def json(self, *a, **k):
            return {"ok": True}

    for run in (handler, lambda job, ctx: (_ for _ in ()).throw(error)):
        outcome = agent.run_job(Api(), {"id": 1, "kind": "k"}, {"k": run}, "aside")
        printed = capsys.readouterr().out
        assert outcome.status == "needs_check"
        assert kept in printed and "test_quiet_logs.py:" in printed
        assert "P000000000000" not in printed + json.dumps(outcome.result)


def test_uncaught_error_of_the_script_is_filtered(tmp_path):
    class Broken(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b'{"')

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Broken)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        done = subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPTS / "agent.py"), "ping", "--server", f"http://127.0.0.1:{server.server_port}"],
            capture_output=True,
            encoding="utf-8",
            env={"AGENT_TOKEN": "fake", "PATH": "", "SYSTEMROOT": "C:\\Windows", "no_proxy": "*"},
            timeout=60,
        )
    finally:
        server.shutdown()
    assert done.returncode == 1
    assert "연결기 오류" in done.stdout and "JSONDecodeError" in done.stdout
    assert "Traceback" not in done.stdout + done.stderr


def test_aside_receipt_error_text_is_dropped():
    receipt = {"outcome": "error", "answer": "", "error": f"failed: {SECRET}"}
    ok, _, error = pdd_jobs.exec_answer(agent.AsideRun(1, json.dumps(receipt), SECRET))
    assert not ok and error == "자동 도우미가 끝내지 못했어요(exit=1, error) failed:"


@pytest.mark.parametrize("handler", ["run_import", "run_cart", "run_wish", "run_fill"])
def test_unreadable_answer_is_not_kept(handler):
    receipt = {"outcome": "completed", "answer": f"읽은 주문: {SECRET}"}

    class Api:
        def json(self, method, path, body=None):
            return {"items": [{"item_id": 1, "title": "가짜"}]}

    class Ctx:
        api = Api()

        def aside_exec(self, prompt, timeout=None, permission=None):
            return agent.AsideRun(0, json.dumps(receipt), "")

    run = getattr(pdd_jobs, handler)({"id": 1, "payload": {"candidate_ids": [1]}}, Ctx())
    assert run.result == {
        "stage": "bad_answer",
        "answer_len": len(receipt["answer"]),
        "answer_shape": {"json": False, "stage": "", "keys": []},
    }
    assert "P000000000000" not in run.message


def test_asap_screen_error_keeps_only_the_kind():
    wrapped = {"run": {"content": [], "error": f"TimeoutError: locator.fill: Timeout 30000ms exceeded. {SECRET}"}}
    assert asap_jobs.parse(agent.AsideRun(1, json.dumps(wrapped), "")) == {
        "stage": "repl_error",
        "error": "TimeoutError(30000ms 초과): locator.fill: Timeout exceeded.",
    }
    assert asap_jobs.submit_diagnosis({"error": SECRET})["error"] == "오류"
    assert asap_jobs.submit_diagnosis({})["error"] == ""


# 주문번호, 받는 사람 이름·전화·주소, 통관번호, 물건 이름, 지시문(모두 가짜)
VALUES = [
    "261231-000000000000001", "가짜받는이", "010-0000-0000", "+82 10 0000 0000", "가짜시 가짜구 가짜로 101동 1203호",
    "Fake Receiver", "P000000000000", "女士针织开衫", "golf bag", "당신은 핀둬둬를 읽기만 하는 도우미입니다", "GR00000000",
]
LEAKY = (
    "261231-000000000000001 가짜받는이 010-0000-0000 +82 10 0000 0000 가짜시 가짜구 가짜로 101동 1203호 "
    "\'Fake Receiver\' P000000000000 女士针织开衫 \"golf bag\" 당신은 핀둬둬를 읽기만 하는 도우미입니다 "
    "https://example.com/?order=GR00000000 GR00000000"
)
CAUSES = ["usage limit reached", "model not found", "connection reset"]


def _nothing_left(text):
    assert not [v for v in VALUES if v in text], text
    assert "1203" not in text and "0000" not in text, text


@pytest.mark.parametrize("cause", CAUSES)
def test_outside_error_keeps_the_cause_without_values(cause):
    error = f"{cause}: {LEAKY}\n둘째 줄 Fake Receiver"
    _, _, message = pdd_jobs.exec_answer(agent.AsideRun(1, json.dumps({"outcome": "error", "error": error}), ""))
    screen = asap_jobs.parse(agent.AsideRun(1, json.dumps({"run": {"content": [], "error": f"Error: {error}"}}), ""))
    for text in (message, screen["error"], asap_jobs.submit_diagnosis({"error": error})["error"]):
        assert cause in text
        _nothing_left(text)


@pytest.mark.parametrize("cut", ['fill("golf bag', "value 'Fake Receiver", "name=「golf bag"])
def test_unclosed_quote_is_dropped_to_the_end(cut):
    _nothing_left(asap_jobs.scrub(f"connection reset {cut}"))
    assert asap_jobs.scrub("can't reach model: connection reset").endswith("connection reset")


def test_unreadable_answer_keeps_only_its_shape():
    answer = json.dumps({"stage": "cart_list", "orders": [LEAKY], "가짜받는이": 1, "P000000000000": 2}, ensure_ascii=False)
    assert pdd_jobs.answer_shape(answer) == {"json": True, "stage": "cart_list", "keys": ["stage", "orders"]}
    assert pdd_jobs.answer_shape(json.dumps({"stage": LEAKY}))["stage"] == ""
    assert pdd_jobs.answer_shape(LEAKY) == {"json": False, "stage": "", "keys": []}
