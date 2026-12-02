from datetime import datetime

import pytest

from app import schedule


@pytest.fixture(autouse=True)
def clean():
    schedule.reset_for_tests()
    saved = dict(schedule._tasks)
    schedule._tasks.clear()
    yield
    schedule._tasks.clear()
    schedule._tasks.update(saved)
    schedule.reset_for_tests()


def test_runs_once_per_slot(db):
    calls = []
    schedule.register("t", ["08:00", "12:30", "19:00"], lambda s: calls.append(1))
    assert schedule.tick(db, datetime(2026, 11, 28, 7, 59)) == []
    assert schedule.tick(db, datetime(2026, 11, 28, 8, 0)) == ["t"]
    assert schedule.tick(db, datetime(2026, 11, 28, 8, 1)) == []
    assert schedule.tick(db, datetime(2026, 11, 28, 12, 31)) == ["t"]
    assert schedule.tick(db, datetime(2026, 11, 29, 8, 5)) == ["t"]
    assert len(calls) == 3


def test_start_after_missed_slots_runs_only_last(db):
    calls = []
    schedule.register("t", ["08:00", "12:30"], lambda s: calls.append(1))
    assert schedule.tick(db, datetime(2026, 11, 28, 15, 0)) == ["t"]
    assert schedule.tick(db, datetime(2026, 11, 28, 15, 1)) == []
    assert len(calls) == 1


def test_failure_does_not_stop_others(db):
    calls = []
    schedule.register("bad", ["08:00"], lambda s: 1 / 0)
    schedule.register("good", ["08:00"], lambda s: calls.append(1))
    assert schedule.tick(db, datetime(2026, 11, 28, 8, 0)) == ["good"]
    assert calls == [1]


def test_bad_time_format():
    with pytest.raises(ValueError):
        schedule.register("x", ["8시"], lambda s: None)


def test_done_slots_survive_restart(db, tmp_path):
    """서버를 다시 켜도(메모리가 비어도) 이미 돈 시각은 다시 돌지 않는다(2026-12-02: 자동 배포로 다시 켜는 일이 잦음)."""
    path = tmp_path / "data" / "schedule.json"
    calls = []
    schedule.reset_for_tests(path)
    schedule.register("t", ["08:00", "12:30"], lambda s: calls.append(1))
    assert schedule.tick(db, datetime(2026, 11, 28, 8, 0)) == ["t"]
    schedule.reset_for_tests(path)  # 다시 켬: 메모리는 비고 파일은 남는다
    assert schedule.tick(db, datetime(2026, 11, 28, 9, 0)) == []
    assert schedule.tick(db, datetime(2026, 11, 28, 12, 30)) == ["t"]
    assert len(calls) == 2


def test_broken_state_file_is_ignored(db, tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text('{"t": "not a slot", "x": 3', encoding="utf-8")
    schedule.reset_for_tests(path)
    schedule.register("t", ["08:00"], lambda s: None)
    assert schedule.tick(db, datetime(2026, 11, 28, 8, 0)) == ["t"]  # 못 읽으면 예전처럼 한 번 돈다
    assert '"t": "2026-11-28 08:00"' in path.read_text(encoding="utf-8")
