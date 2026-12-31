"""백업 멈춤 알림(app/backup_check.py)과 scripts/server/backup.sh(가짜 docker)."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import backup_check, notify, schedule

KST = timezone(timedelta(hours=9))
NOW = datetime(2027, 1, 10, 9, 30, 20, tzinfo=KST)
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "server" / "backup.sh"


@pytest.fixture
def admins(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "notify_admins", lambda session, title, body="", url="/": out.append(title) or 1)
    return out


def succeeded(data: Path, at: datetime) -> None:
    (data / "last_backup.json").write_text(json.dumps({"at": at.isoformat(), "size": 1}), encoding="utf-8")


def check(data: Path, now: datetime) -> bool:
    return backup_check.check(None, now, data)


def test_registered_only_in_production():
    assert backup_check.is_production("sqlite:////app/data/app.db")
    assert not backup_check.is_production("sqlite:///./data/dev.db")
    assert not backup_check.is_production("postgresql+psycopg://u:p@db:5432/import_auto")
    assert backup_check.SCHEDULE_NAME not in schedule._tasks


def test_alerts_only_after_48_hours(tmp_path, admins):
    succeeded(tmp_path, NOW - timedelta(hours=48))
    assert not check(tmp_path, NOW)
    assert check(tmp_path, NOW + timedelta(seconds=1))
    assert len(admins) == 1


def test_compares_across_time_zones(tmp_path, admins):
    succeeded(tmp_path, (NOW - timedelta(hours=47)).astimezone(timezone.utc))
    assert not check(tmp_path, NOW)


def test_repeats_every_third_day_even_after_restart(tmp_path, admins):
    succeeded(tmp_path, NOW - timedelta(days=5))
    # 셈은 파일에만 있으므로 부를 때마다 서버를 다시 켠 것과 같다. 도는 초는 조금씩 다르다
    sent = [check(tmp_path, NOW + timedelta(days=d, seconds=-d)) for d in range(7)]
    assert sent == [True, False, False, True, False, False, True]


def test_new_success_starts_over(tmp_path, admins):
    succeeded(tmp_path, NOW - timedelta(days=3))
    assert check(tmp_path, NOW)
    succeeded(tmp_path, NOW + timedelta(hours=1))
    assert not check(tmp_path, NOW + timedelta(days=1))
    # 또 멈추면 앞 알림에서 사흘이 안 지났어도 알린다
    succeeded(tmp_path, NOW + timedelta(minutes=1))
    assert check(tmp_path, NOW + timedelta(days=2, hours=1))
    assert len(admins) == 2


def test_no_record_counts_from_first_seen(tmp_path, admins):
    assert not check(tmp_path, NOW)
    assert not check(tmp_path, NOW + timedelta(days=2))
    assert check(tmp_path, NOW + timedelta(days=3))


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"at": "어제"}', '{"at": "2027-01-01T00:00:00"}'])
def test_broken_record_is_unknown(tmp_path, admins, text):
    (tmp_path / "last_backup.json").write_text(text, encoding="utf-8")
    assert not check(tmp_path, NOW)
    assert admins == []


def test_broken_state_does_not_stop(tmp_path, admins):
    (tmp_path / "backup_check.json").write_bytes(b"\xff{")
    succeeded(tmp_path, NOW - timedelta(days=3))
    assert check(tmp_path, NOW)
    assert not check(tmp_path, NOW + timedelta(days=1))


# --- backup.sh ---

FAKE_DOCKER = """#!{python}
import os, shutil, subprocess, sys
data = os.environ["FAKE_DATA"]
mode = os.environ.get("FAKE_MODE", "")
args = [a.replace("/app/data", data) for a in sys.argv[1:]]
if args[:2] == ["compose", "cp"]:
    src, dest = args[2].removeprefix("backend:"), args[3]
    if mode == "cp_fail":
        open(dest, "wb").write(b"half")
        sys.exit(1)
    shutil.copyfile(src, dest)
    if mode == "broken":
        with open(dest, "r+b") as f:
            f.truncate(os.path.getsize(dest) // 2)
    sys.exit(0)
assert args[:4] == ["compose", "exec", "-T", "backend"], args
command = args[4:]
if command[0] == "python":
    command[0] = sys.executable
sys.exit(subprocess.run(command).returncode)
"""


@pytest.fixture
def server(tmp_path):
    if os.name == "nt" or not shutil.which("sh"):
        pytest.skip("backup.sh는 리눅스(sh)에서만 시험한다")
    for folder in ("scripts/server", "backups", "data", "bin"):
        (tmp_path / folder).mkdir(parents=True)
    shutil.copy(SCRIPT, tmp_path / "scripts" / "server" / "backup.sh")
    docker = tmp_path / "bin" / "docker"
    docker.write_text(FAKE_DOCKER.replace("{python}", sys.executable), encoding="utf-8")
    docker.chmod(0o755)
    db = sqlite3.connect(tmp_path / "data" / "app.db")
    db.execute("CREATE TABLE users (username TEXT)")
    db.executemany("INSERT INTO users VALUES (?)", [("가" * 500,)] * 100)
    db.commit()
    db.close()
    for day in range(1, 15):
        old = tmp_path / "backups" / f"app-202601{day:02d}-0400.db"
        old.write_bytes(b"old")
        os.utime(old, (1_700_000_000 + day, 1_700_000_000 + day))
    return tmp_path


def backup(root: Path, mode: str = "") -> int:
    env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}",
           "FAKE_DATA": str(root / "data"), "FAKE_MODE": mode}
    return subprocess.run(["sh", str(root / "scripts" / "server" / "backup.sh")], env=env).returncode


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_script_success(server):
    (server / "data" / "backup-tmp.db").write_bytes(b"left over garbage")
    assert backup(server) == 0
    kept = names(server / "backups")
    assert len(kept) == 14 and "app-20260101-0400.db" not in kept
    new = max((server / "backups").iterdir(), key=lambda p: p.stat().st_mtime)
    record = json.loads((server / "data" / "last_backup.json").read_text())
    assert set(record) == {"at", "size"} and record["size"] == new.stat().st_size
    assert datetime.fromisoformat(record["at"]).tzinfo
    assert names(server / "data") == ["app.db", "last_backup.json"]


@pytest.mark.parametrize("mode", ["broken", "cp_fail", "empty", "no_source", "no_users", "no_users_table"])
def test_script_failure_keeps_old_backups_and_record(server, capfd, mode):
    before = names(server / "backups")
    (server / "data" / "last_backup.json").write_text("previous")
    if mode == "empty":
        (server / "data" / "app.db").write_bytes(b"")
    if mode == "no_source":
        (server / "data" / "app.db").unlink()
    if mode.startswith("no_users"):
        db = sqlite3.connect(server / "data" / "app.db")
        db.execute("DELETE FROM users" if mode == "no_users" else "ALTER TABLE users RENAME TO other")
        db.commit()
        db.close()
    assert backup(server, mode) != 0
    assert names(server / "backups") == before
    assert (server / "data" / "last_backup.json").read_text() == "previous"
    assert not (server / "data" / "backup-tmp.db").exists()
    reason = {"empty": "users", "no_users": "계정이 하나도 없어요", "no_users_table": "users"}.get(mode)
    if reason:
        lines = capfd.readouterr().err.splitlines()
        assert len(lines) == 1 and reason in lines[0]
