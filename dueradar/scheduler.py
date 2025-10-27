from __future__ import annotations

import sched
import time
from datetime import datetime, timedelta
from typing import Generator, Iterable, Optional, Set

from .models import Task
from .utils import compute_urgency, format_due, format_urgency_details, now_in_timezone


def upcoming_events(tasks: Iterable[Task], now: datetime, window: timedelta) -> Generator[Task, None, None]:
    end = now + window
    for task in sorted(tasks, key=lambda t: (t.due or datetime.max, t.title or "")):
        if task.is_done or task.due is None:
            continue
        if task.due < now:
            continue
        if task.due <= end:
            yield task


def run_watch(storage, config, ahead: timedelta, interval_seconds: float, *, demo: bool, duration: Optional[float], stdout) -> int:
    scheduler = sched.scheduler(timefunc=time.monotonic, delayfunc=time.sleep)
    scheduled_ids: Set[str] = set()
    fired: Set[str] = set()
    tz_name = config.timezone
    speed = 360.0 if demo else 1.0
    stop_at = (time.monotonic() + (duration / speed)) if duration else None

    def emit_banner() -> None:
        window_minutes = ahead.total_seconds() / 60.0
        print(
            f"Watching tasks due within {window_minutes:.0f} minutes (demo={'on' if demo else 'off'})",
            file=stdout,
        )

    def remind(task: Task) -> None:
        fired.add(task.id)
        now_local = now_in_timezone(tz_name)
        urgency_score, breakdown = compute_urgency(task, now_local, config)
        detail = format_urgency_details(urgency_score, breakdown)
        print(
            f"REMINDER: '{task.title or 'Untitled'}' [{task.course or '—'}] "
            f"due at {format_due(task.due)} | urgency {detail}",
            file=stdout,
        )
        stdout.flush()

    def poll() -> None:
        now_local = now_in_timezone(tz_name)
        for task in upcoming_events(storage.list_tasks(refresh=True), now_local, ahead):
            if task.id in scheduled_ids:
                continue
            delay = max(0.0, (task.due - now_local).total_seconds()) / speed
            scheduler.enter(delay, 1, remind, argument=(task,))
            scheduled_ids.add(task.id)
        next_poll_in = interval_seconds / speed
        if stop_at is None or time.monotonic() + next_poll_in < stop_at:
            scheduler.enter(next_poll_in, 0, poll)

    emit_banner()
    scheduler.enter(0, 0, poll)
    try:
        scheduler.run()
    except KeyboardInterrupt:
        print("Stopping watcher.", file=stdout)
    return len(fired)
