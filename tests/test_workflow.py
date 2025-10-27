from __future__ import annotations

import io
import json
from datetime import datetime, timedelta
from pathlib import Path
import sys

import pytest
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dueradar.cli import main
from dueradar.scheduler import upcoming_events
from dueradar.models import Task

SYDNEY = ZoneInfo("Australia/Sydney")


@pytest.fixture(autouse=True)
def temp_home(monkeypatch, tmp_path):
    monkeypatch.setenv("DUERADAR_HOME", str(tmp_path))
    return tmp_path


def run_cli(args, monkeypatch, capsys, stdin_text: str | None = None):
    if stdin_text is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin_text))
    exit_code = main(args)
    captured = capsys.readouterr()
    assert exit_code == 0
    return captured.out, captured.err


def load_tasks(tmp_path):
    db = tmp_path / "data" / "db.json"
    return json.loads(db.read_text())["tasks"]


def test_capture_and_list(monkeypatch, capsys, temp_home):
    sample = (Path(PROJECT_ROOT) / "sample_paste.txt").read_text()
    run_cli(["capture"], monkeypatch, capsys, stdin_text=sample)
    run_cli(
        [
            "add",
            "--title",
            "COMP5318 Report",
            "--course",
            "COMP5318",
            "--due",
            (datetime.now(SYDNEY) + timedelta(days=7)).strftime("%Y-%m-%d %H:%M"),
            "--weight",
            "0.4",
            "--tags",
            "ml,report",
        ],
        monkeypatch,
        capsys,
    )
    out, _ = run_cli(["ls", "--sort", "urgency", "--within", "400d"], monkeypatch, capsys)
    assert "Assignment 2 (Report)" in out
    assert "COMP5318 Report" in out
    assert "Urgency" in out


def test_idempotent_upsert(monkeypatch, capsys, temp_home):
    sample = (Path(PROJECT_ROOT) / "sample_paste.txt").read_text()
    run_cli(["capture"], monkeypatch, capsys, stdin_text=sample)
    run_cli(["add", "--paste", sample], monkeypatch, capsys)
    tasks = load_tasks(temp_home)
    assert len(tasks) == 1
    assert tasks[0]["title"].startswith("Assignment 2")


def test_ics_export(monkeypatch, capsys, temp_home):
    due_future = (datetime.now(SYDNEY) + timedelta(days=3)).strftime("%Y-%m-%d %H:%M")
    run_cli(
        ["add", "--title", "Calendar Check", "--course", "COMP9999", "--due", due_future],
        monkeypatch,
        capsys,
    )
    out_path = temp_home / "due.ics"
    out, _ = run_cli(["ics", "--within", "30d", "--out", str(out_path)], monkeypatch, capsys)
    assert "Wrote" in out
    content = out_path.read_text()
    assert "BEGIN:VEVENT" in content
    assert "SUMMARY:Calendar Check" in content
    assert "BEGIN:VTIMEZONE" in content
    lines = [line.strip() for line in content.splitlines()]
    assert any(line.startswith("DTSTAMP:") and line.endswith("Z") for line in lines)
    assert "TZID=Australia/Sydney" in content


def test_upcoming_events_window():
    now = datetime.now(SYDNEY)
    soon = now + timedelta(minutes=30)
    later = now + timedelta(hours=5)
    tasks = [
        Task(title="Soon Due", course="TEST1000", due=soon),
        Task(title="Later Due", course="TEST2000", due=later),
    ]
    window = timedelta(hours=1)
    events = list(upcoming_events(tasks, now, window))
    assert len(events) == 1
    assert events[0].title == "Soon Due"
