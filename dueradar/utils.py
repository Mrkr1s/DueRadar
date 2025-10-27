from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

from zoneinfo import ZoneInfo

try:
    from dateutil import parser as dateutil_parser
except Exception:
    dateutil_parser = None

from . import DEFAULT_TIMEZONE_NAME
from .models import Config, ConfigError, normalise_tags

_DURATION_PATTERN = re.compile(r"^(?P<value>\d+(?:\.\d+)?)(?P<unit>[dhms]?)$", re.IGNORECASE)
_DEFAULT_CONFIG = Config()
_DATA_SUBDIR = "data"


def resolve_data_root() -> Path:
    """Resolve the working directory for data (config, DB)."""
    env = os.environ.get("DUERADAR_HOME")
    root = Path(env).expanduser() if env else Path.cwd()
    root.mkdir(parents=True, exist_ok=True)
    (root / _DATA_SUBDIR).mkdir(parents=True, exist_ok=True)
    return root


def config_path(root: Path) -> Path:
    return root / "config.json"


def db_path(root: Path) -> Path:
    return root / _DATA_SUBDIR / "db.json"


def atomic_write(path: Path, payload: str) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path.write_text(payload, encoding="utf-8")
    os.replace(tmp_path, path)


def load_config(root: Path) -> Config:
    cfg = Config()
    cfg_file = config_path(root)
    if not cfg_file.exists():
        return cfg
    try:
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON in {cfg_file}: {exc}") from exc
    cfg.alpha = float(data.get("alpha", cfg.alpha))
    cfg.beta = float(data.get("beta", cfg.beta))
    cfg.gamma = float(data.get("gamma", cfg.gamma))
    cfg.epsilon = float(data.get("epsilon", cfg.epsilon))
    cfg.timezone = data.get("timezone", cfg.timezone)
    return cfg


def parse_datetime(value: str, tz_name: str = DEFAULT_TIMEZONE_NAME) -> datetime:
    if not value:
        raise ValueError("Datetime string cannot be empty.")
    tz = ZoneInfo(tz_name)
    parsed: Optional[datetime] = None
    if dateutil_parser is not None:
        parsed = dateutil_parser.parse(value)
    else:
        formats = [
            "%a %b %d, %Y %H:%M",
            "%a %b %d %Y %H:%M",
            "%A %B %d, %Y %H:%M",
            "%d %b %Y %H:%M",
            "%B %d, %Y %H:%M",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%d/%m/%Y %H:%M",
        ]
        for fmt in formats:
            try:
                parsed = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        raise ValueError(f"Could not parse datetime: {value}")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    else:
        parsed = parsed.astimezone(tz)
    return parsed


def parse_duration(raw: Optional[str], default_unit: str = "d") -> Optional[timedelta]:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        amount = float(raw)
        unit = default_unit
    else:
        match = _DURATION_PATTERN.match(raw.strip())
        if not match:
            raise ValueError(f"Invalid duration value: {raw}")
        amount = float(match.group("value"))
        unit = match.group("unit").lower() or default_unit
    multiplier = {"d": 86400, "h": 3600, "m": 60, "s": 1}.get(unit)
    if multiplier is None:
        raise ValueError(f"Unsupported duration unit: {unit}")
    return timedelta(seconds=amount * multiplier)


def format_due(dt: Optional[datetime]) -> str:
    if dt is None:
        return "-"
    return dt.astimezone(ZoneInfo(DEFAULT_TIMEZONE_NAME)).strftime("%Y-%m-%d %H:%M")


def parse_tags(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    return normalise_tags(raw.split(","))


def now_in_timezone(tz_name: str) -> datetime:
    return datetime.now(ZoneInfo(tz_name))


def compute_urgency(task, now: datetime, config: Config) -> Tuple[float, dict]:
    if task.due is None:
        return 0.0, {
            "time": 0.0,
            "weight": config.beta * task.weight,
            "importance": config.gamma * task.importance,
            "hours_left": None,
        }
    hours_left = (task.due - now).total_seconds() / 3600.0
    denominator = max(hours_left, config.epsilon)
    time_score = config.alpha / denominator
    weight_score = config.beta * task.weight
    importance_score = config.gamma * task.importance
    total = time_score + weight_score + importance_score
    return total, {
        "time": time_score,
        "weight": weight_score,
        "importance": importance_score,
        "hours_left": hours_left,
    }


def ensure_timezone(dt: Optional[datetime], tz_name: str) -> Optional[datetime]:
    if dt is None:
        return None
    tz = ZoneInfo(tz_name)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def format_urgency_details(score: float, breakdown: dict) -> str:
    hours_left = breakdown.get("hours_left")
    hours_piece = "∞" if hours_left is None else f"{hours_left:.2f}h"
    return (
        f"{score:.2f} "
        f"(time={breakdown['time']:.2f} | weight={breakdown['weight']:.2f} | "
        f"importance={breakdown['importance']:.2f} | hours_left={hours_piece})"
    )
