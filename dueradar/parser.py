from __future__ import annotations

import re
from typing import Dict, Optional

from .models import ParseError
from .utils import parse_datetime

COURSE_PATTERN = re.compile(r"\b[A-Z]{4}\d{4}\b")
ASSIGNMENT_PATTERN = re.compile(r"assignment\s*\d+.*", re.IGNORECASE)
DUE_PATTERN = re.compile(r"due\s*:\s*([^\r\n]+)", re.IGNORECASE)
AVAILABLE_PATTERN = re.compile(r"available\s*:\s*(.+?)\s+until\s+(.+)", re.IGNORECASE)
ATTEMPTS_PATTERN = re.compile(r"unlimited attempts allowed", re.IGNORECASE)


def parse_pasted_task(text: str, tz_name: str) -> Dict[str, Optional[str]]:
    if not text or not text.strip():
        raise ParseError("Pasted text is empty.")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    course_tokens = []
    seen = set()
    for line in lines:
        for match in COURSE_PATTERN.findall(line):
            if match not in seen:
                seen.add(match)
                course_tokens.append(match)
    course = "/".join(course_tokens) if course_tokens else None

    title = _extract_title(lines)
    due = _extract_due(text, tz_name)
    available_from, available_until = _extract_availability(text, tz_name)
    attempts = "unlimited" if ATTEMPTS_PATTERN.search(text) else None

    return {
        "course": course,
        "title": title,
        "due": due,
        "available_from": available_from,
        "available_until": available_until,
        "attempts": attempts,
    }


def _extract_title(lines) -> Optional[str]:
    for line in lines:
        if ASSIGNMENT_PATTERN.fullmatch(line):
            return line
    candidates = [line for line in lines if "assignment" in line.lower()]
    if candidates:
        return max(candidates, key=len)
    return lines[0] if lines else None


def _extract_due(text: str, tz_name: str):
    matches = DUE_PATTERN.findall(text)
    due_candidate = None
    for raw_due in matches:
        candidate = raw_due.strip().rstrip(".")
        parts = [part.strip() for part in re.split(r"(?i)due\s*:", candidate) if part.strip()]
        if parts:
            candidate = parts[0]
        try:
            parsed = parse_datetime(candidate, tz_name)
        except ValueError:
            continue
        if due_candidate is None or parsed < due_candidate:
            due_candidate = parsed
    return due_candidate


def _extract_availability(text: str, tz_name: str):
    match = AVAILABLE_PATTERN.search(text)
    if not match:
        return None, None
    start_raw, end_raw = match.groups()
    try:
        start = parse_datetime(start_raw.strip(), tz_name)
        end = parse_datetime(end_raw.strip(), tz_name)
        return start, end
    except ValueError:
        return None, None
