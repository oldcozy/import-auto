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
    assert not ok and error == "자동 도우미가 끝내지 못했어요(exit=1, error)"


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
    assert run.result == {"stage": "bad_answer", "answer_len": len(receipt["answer"])}
    assert "P000000000000" not in run.message


def test_asap_screen_error_keeps_only_the_kind():
    wrapped = {"run": {"content": [], "error": f"TimeoutError: locator.fill: Timeout 30000ms exceeded. {SECRET}"}}
    assert asap_jobs.parse(agent.AsideRun(1, json.dumps(wrapped), "")) == {
        "stage": "repl_error",
        "error": "TimeoutError(30000ms 초과)",
    }
    assert asap_jobs.submit_diagnosis({"error": SECRET})["error"] == "오류"
    assert asap_jobs.submit_diagnosis({})["error"] == ""
