from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from zoneinfo import ZoneInfo

from .scheduler import upcoming_events
from .utils import ensure_timezone, now_in_timezone

VTIMEZONE_AUSTRALIA_SYDNEY = """BEGIN:VTIMEZONE
TZID:Australia/Sydney
X-LIC-LOCATION:Australia/Sydney
BEGIN:DAYLIGHT
TZOFFSETFROM:+1000
TZOFFSETTO:+1100
TZNAME:AEDT
DTSTART:19701004T020000
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=1SU
END:DAYLIGHT
BEGIN:STANDARD
TZOFFSETFROM:+1100
TZOFFSETTO:+1000
TZNAME:AEST
DTSTART:19700405T030000
RRULE:FREQ=YEARLY;BYMONTH=4;BYDAY=1SU
END:STANDARD
END:VTIMEZONE"""


def _fmt_local(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%Y%m%dT%H%M%S")


def _fmt_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _escape_text(value: str) -> str:
    safe = value or ""
    safe = safe.replace("\\", "\\\\")
    safe = safe.replace(",", "\\,")
    safe = safe.replace(";", "\\;")
    safe = safe.replace("\r\n", "\n").replace("\r", "\n")
    safe = safe.replace("\n", "\\n")
    return safe


def export_ics(tasks: Iterable, config, within: timedelta, out_path: Path) -> Path:
    tz_name = config.timezone
    tz = ZoneInfo(tz_name)
    generated_local = now_in_timezone(tz_name)
    dtstamp_utc = _fmt_utc(generated_local)

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//DueRadar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]

    lines.extend(_vtimezone_block(tz_name))

    for task in upcoming_events(tasks, generated_local, within):
        lines.extend(_event_lines(task, generated_local, tz, tz_name, dtstamp_utc))

    lines.append("END:VCALENDAR")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("\r\n".join(lines) + "\r\n")
    return out_path


def _vtimezone_block(tz_name: str) -> list[str]:
    if tz_name == "Australia/Sydney":
        return VTIMEZONE_AUSTRALIA_SYDNEY.strip().splitlines()
    return []


def _event_lines(task, reference_now: datetime, tz: ZoneInfo, tz_name: str, dtstamp_utc: str):
    reference_local = reference_now.astimezone(tz)
    due = ensure_timezone(task.due, tz_name)

    if due:
        event_end = due.astimezone(tz)
        event_start_candidate = event_end - timedelta(hours=1)
        event_start = event_start_candidate if event_start_candidate >= reference_local else reference_local
    else:
        event_start = reference_local
        event_end = event_start + timedelta(hours=1)

    title = task.title or "Untitled"
    course = task.course or "General"
    summary = f"{_escape_text(title)} [{_escape_text(course)}]"
    uid = task.id or "generated"
    pretty_start = event_start.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z")
    pretty_end = event_end.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z")
    description = _escape_text(f"Start {pretty_start}\nEnd {pretty_end}")
    unix_start = int(event_start.timestamp())
    unix_end = int(event_end.timestamp())

    return [
        "BEGIN:VEVENT",
        f"UID:{uid}@dueradar",
        f"DTSTAMP:{dtstamp_utc}",
        f"DTSTART;TZID={tz_name}:{_fmt_local(event_start, tz)}",
        f"DTEND;TZID={tz_name}:{_fmt_local(event_end, tz)}",
        f"SUMMARY:{summary}",
        f"DESCRIPTION:{description}",
        f"X-DUERADAR-UNIX-START:{unix_start}",
        f"X-DUERADAR-UNIX-END:{unix_end}",
        "END:VEVENT",
    ]
