from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, fields
from datetime import datetime
from typing import Any, Dict, List, Optional

from zoneinfo import ZoneInfo

from . import DEFAULT_TIMEZONE_NAME


class DueRadarError(Exception):
    """Base class for DueRadar-specific exceptions."""


class ParseError(DueRadarError):
    """Raised when user-provided input cannot be parsed."""


class StorageError(DueRadarError):
    """Raised when persistence operations fail."""


class ConfigError(DueRadarError):
    """Raised for invalid configuration files."""


class TaskNotFoundError(DueRadarError):
    """Raised when a task lookup fails."""


def _now_tz() -> datetime:
    return datetime.now(ZoneInfo(DEFAULT_TIMEZONE_NAME))


def normalise_tags(raw_tags: Optional[List[str]]) -> List[str]:
    """Trim, deduplicate, and preserve insertion order for tags."""
    if not raw_tags:
        return []
    seen = set()
    result: List[str] = []
    for tag in raw_tags:
        cleaned = tag.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


@dataclass
class Config:
    """Urgency coefficients and global settings."""

    alpha: float = 1.0
    beta: float = 0.5
    gamma: float = 0.5
    epsilon: float = 0.01
    timezone: str = DEFAULT_TIMEZONE_NAME

    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@dataclass
class Task:
    """Dataclass representing a tracked deadline."""

    title: Optional[str]
    course: Optional[str]
    due: Optional[datetime]
    weight: float = 0.0
    tags: List[str] = field(default_factory=list)
    url: Optional[str] = None
    importance: float = 0.0
    attempts: Optional[str] = None
    available_from: Optional[datetime] = None
    available_until: Optional[datetime] = None
    is_done: bool = False
    created_at: datetime = field(default_factory=_now_tz)
    updated_at: datetime = field(default_factory=_now_tz)
    id: Optional[str] = None

    def __post_init__(self) -> None:
        if not (self.title or self.due):
            raise ParseError("At least one of title or due must be provided.")
        self.tags = normalise_tags(self.tags)
        self._ensure_timezone()
        if self.id is None:
            self.id = self._generate_id()

    def _ensure_timezone(self) -> None:
        tz_fields = (
            "due",
            "available_from",
            "available_until",
            "created_at",
            "updated_at",
        )
        for name in tz_fields:
            value = getattr(self, name)
            if value and value.tzinfo is None:
                raise ParseError(f"{name.replace('_', ' ')} must be timezone aware.")

    def identity_string(self) -> str:
        due_part = self.due.isoformat() if self.due else ""
        title_part = (self.title or "").strip()
        course_part = (self.course or "").strip()
        return f"{title_part}|{course_part}|{due_part}"

    def _generate_id(self) -> str:
        digest = hashlib.sha256(self.identity_string().encode("utf-8")).hexdigest()
        return digest

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if isinstance(value, datetime):
                payload[f.name] = value.isoformat()
            else:
                payload[f.name] = value
        return payload

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "Task":
        datetime_fields = {
            "due",
            "available_from",
            "available_until",
            "created_at",
            "updated_at",
        }
        kwargs: Dict[str, Any] = {}
        for f in fields(cls):
            value = raw.get(f.name)
            if value is None:
                kwargs[f.name] = None
                continue
            if f.name in datetime_fields and isinstance(value, str):
                kwargs[f.name] = datetime.fromisoformat(value)
            else:
                kwargs[f.name] = value
        task = cls(**kwargs)
        task.tags = normalise_tags(task.tags)
        return task

    def merge_from(self, newer: "Task") -> None:
        """Merge newer task data into this task, preserving identifiers."""
        if self.id != newer.id:
            raise StorageError("Cannot merge tasks with different identities.")

        def prefer(current, new):
            return new if new not in (None, "", [], {}) else current

        self.title = prefer(self.title, newer.title)
        self.course = prefer(self.course, newer.course)
        self.due = prefer(self.due, newer.due)
        self.weight = newer.weight if newer.weight else self.weight
        self.tags = normalise_tags(self.tags + newer.tags)
        self.url = prefer(self.url, newer.url)
        self.importance = newer.importance if newer.importance else self.importance
        self.attempts = prefer(self.attempts, newer.attempts)
        self.available_from = prefer(self.available_from, newer.available_from)
        self.available_until = prefer(self.available_until, newer.available_until)
        self.is_done = self.is_done and newer.is_done
        self.updated_at = _now_tz()
