from __future__ import annotations

import argparse
import sys
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from .ics import export_ics
from .models import Config, DueRadarError, ParseError, Task
from .parser import parse_pasted_task
from .scheduler import run_watch
from .store import Storage
from .utils import (
    compute_urgency,
    format_due,
    format_urgency_details,
    load_config,
    now_in_timezone,
    parse_datetime,
    parse_duration,
    parse_tags,
    resolve_data_root,
)


@dataclass
class CLIContext:
    root: Path
    config: Config
    storage: Storage


def cli_error_guard(handler: Callable[[argparse.Namespace, CLIContext], int]) -> Callable[[argparse.Namespace, CLIContext], int]:
    def wrapper(args: argparse.Namespace, context: CLIContext) -> int:
        try:
            return handler(args, context)
        except DueRadarError as exc:
            print(f"Error: {exc}")
            return 1
        except ValueError as exc:
            print(f"Error: {exc}")
            return 1
    return wrapper


def validate_due(handler: Callable[[argparse.Namespace, CLIContext], int]) -> Callable[[argparse.Namespace, CLIContext], int]:
    def wrapper(args: argparse.Namespace, context: CLIContext) -> int:
        tz_name = context.config.timezone
        for attr in ("due", "available_from", "available_until"):
            raw = getattr(args, attr, None)
            parsed = None
            if raw:
                parsed = parse_datetime(raw, tz_name)
            setattr(args, f"{attr}_parsed", parsed)
        return handler(args, context)
    return wrapper


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="due", description="DueRadar — manage semester deadlines.")
    subparsers = parser.add_subparsers(dest="command")

    add_parser = subparsers.add_parser("add", help="Create or extend a task entry.")
    add_parser.add_argument("--title", help="Task title")
    add_parser.add_argument("--course", help="Course code, e.g. COMP5318")
    add_parser.add_argument("--due", help="Due datetime (timezone aware or local Australia/Sydney)")
    add_parser.add_argument("--weight", type=float, default=0.0, help="Relative weight (0.0-1.0)")
    add_parser.add_argument("--tags", help="Comma-separated tags")
    add_parser.add_argument("--url", help="Reference URL")
    add_parser.add_argument("--importance", type=float, default=0.0, help="Subjective importance 0-1")
    add_parser.add_argument("--paste", help="Raw text to parse for fields")
    add_parser.add_argument("--available-from", dest="available_from", help="Availability start")
    add_parser.add_argument("--available-until", dest="available_until", help="Availability end")
    add_parser.set_defaults(handler=handle_add)

    ls_parser = subparsers.add_parser("ls", help="List tasks.")
    ls_parser.add_argument("--sort", choices=["due", "urgency"], default="due")
    ls_parser.add_argument("--within", help="Show tasks due within this window (e.g. 30d)")
    ls_parser.add_argument("--course", help="Filter by course code")
    ls_parser.add_argument("--tags", help="Filter by comma-separated tags")
    ls_parser.add_argument("--include-done", action="store_true", help="Include completed tasks")
    ls_parser.set_defaults(handler=handle_ls)

    done_parser = subparsers.add_parser("done", help="Mark a task as completed.")
    done_parser.add_argument("id", help="Task id (prefix accepted)")
    done_parser.set_defaults(handler=handle_done)

    rm_parser = subparsers.add_parser("rm", help="Remove a task.")
    rm_parser.add_argument("id", help="Task id (prefix accepted)")
    rm_parser.set_defaults(handler=handle_remove)

    watch_parser = subparsers.add_parser("watch", help="Watch for upcoming tasks.")
    watch_parser.add_argument("--ahead", default="60m", help="Window to look ahead (e.g. 60m)")
    watch_parser.add_argument("--interval", default="30s", help="Polling interval")
    watch_parser.add_argument("--demo", action="store_true", help="Accelerated classroom demo mode")
    watch_parser.add_argument("--duration", help="Optional total run duration (e.g. 12s) for demos/tests")
    watch_parser.set_defaults(handler=handle_watch)

    capture_parser = subparsers.add_parser("capture", help="Interactive paste-to-add workflow.")
    capture_parser.add_argument("--title", help="Override parsed title")
    capture_parser.add_argument("--course", help="Override parsed course code")
    capture_parser.add_argument("--importance", type=float, default=0.0, help="Subjective importance 0-1")
    capture_parser.add_argument("--weight", type=float, default=0.0, help="Relative weight 0-1")
    capture_parser.add_argument("--tags", help="Comma-separated tags")
    capture_parser.set_defaults(handler=handle_capture)

    ics_parser = subparsers.add_parser("ics", help="Export upcoming tasks to iCalendar.")
    ics_parser.add_argument("--within", default="30d", help="Include tasks due within this window")
    ics_parser.add_argument("--out", required=True, help="Output .ics path")
    ics_parser.set_defaults(handler=handle_ics)

    ui_parser = subparsers.add_parser("ui", help="Launch the web interface.")
    ui_parser.add_argument("--host", default="127.0.0.1", help="Host interface to bind (default: 127.0.0.1)")
    ui_parser.add_argument("--port", type=int, default=8765, help="Port to serve on (default: 8765)")
    ui_parser.set_defaults(handler=handle_ui)

    return parser


@cli_error_guard
@validate_due
def handle_add(args: argparse.Namespace, context: CLIContext) -> int:
    tz_name = context.config.timezone
    parsed = parse_pasted_task(args.paste, tz_name) if args.paste else {}
    title = args.title or parsed.get("title")
    due = args.due_parsed or parsed.get("due")
    course = args.course or parsed.get("course")
    available_from = args.available_from_parsed or parsed.get("available_from")
    available_until = args.available_until_parsed or parsed.get("available_until")
    attempts = parsed.get("attempts")
    tags = parse_tags(args.tags)
    if not (title or due):
        raise ParseError("Provide at least a title or a due datetime.")
    task = Task(
        title=title,
        course=course,
        due=due,
        weight=args.weight or 0.0,
        tags=tags,
        url=args.url,
        importance=args.importance or 0.0,
        attempts=attempts,
        available_from=available_from,
        available_until=available_until,
    )
    stored, created = context.storage.upsert(task)
    verb = "Created" if created else "Updated"
    print(f"{verb} task {stored.id[:8]} — {stored.title or 'Untitled'}")
    return 0


@cli_error_guard
def handle_ls(args: argparse.Namespace, context: CLIContext) -> int:
    tasks = context.storage.list_tasks(refresh=True)
    tz_name = context.config.timezone
    now = now_in_timezone(tz_name)
    within = parse_duration(args.within, default_unit="d") if args.within else None
    tag_filters = parse_tags(args.tags) if args.tags else []

    filtered: List[Task] = []
    for task in tasks:
        if not args.include_done and task.is_done:
            continue
        if args.course and (task.course or "").lower() != args.course.lower():
            continue
        if tag_filters:
            task_tags = {tag.lower() for tag in task.tags}
            if not all(tag.lower() in task_tags for tag in tag_filters):
                continue
        if within and task.due and task.due > now + within:
            continue
        filtered.append(task)

    if not filtered:
        print("No tasks match the filters.")
        return 0

    if args.sort == "due":
        filtered.sort(key=lambda t: (t.due or datetime.max, t.title or ""))
    else:
        filtered.sort(key=lambda t: compute_urgency(t, now, context.config)[0], reverse=True)

    header = f"{'ID':<8}  {'Title':<32}  {'Course':<12}  {'Due':<16}  {'Weight':<6}  {'Tags':<20}  {'Urgency'}"
    print(header)
    print("-" * len(header))
    for task in filtered:
        urgency, breakdown = compute_urgency(task, now, context.config)
        urgency_text = format_urgency_details(urgency, breakdown)
        print(
            f"{task.id[:8]:<8}  {(task.title or '')[:32]:<32}  {(task.course or '—')[:12]:<12}  "
            f"{format_due(task.due):<16}  {task.weight:<6.2f}  {','.join(task.tags)[:20]:<20}  {urgency_text}"
        )
    return 0


@cli_error_guard
def handle_done(args: argparse.Namespace, context: CLIContext) -> int:
    task = _resolve_by_prefix(context.storage, args.id)
    context.storage.mark_done(task.id, True)
    print(f"Marked {task.id[:8]} as completed.")
    return 0


@cli_error_guard
def handle_remove(args: argparse.Namespace, context: CLIContext) -> int:
    task = _resolve_by_prefix(context.storage, args.id)
    context.storage.remove(task.id)
    print(f"Removed task {task.id[:8]}.")
    return 0


@cli_error_guard
def handle_watch(args: argparse.Namespace, context: CLIContext) -> int:
    ahead_td = parse_duration(args.ahead, default_unit="m") or parse_duration("60m", default_unit="m")
    interval_td = parse_duration(args.interval, default_unit="s") or parse_duration("30s", default_unit="s")
    duration_td = parse_duration(args.duration, default_unit="s") if args.duration else None
    reminders = run_watch(
        context.storage,
        context.config,
        ahead=ahead_td,
        interval_seconds=interval_td.total_seconds(),
        demo=args.demo,
        duration=duration_td.total_seconds() if duration_td else None,
        stdout=sys.stdout,
    )
    if args.demo:
        print(f"Demo finished with {reminders} reminder(s).")
    return 0


@cli_error_guard
def handle_capture(args: argparse.Namespace, context: CLIContext) -> int:
    tz_name = context.config.timezone
    print("Paste assignment text, then press Ctrl-D (Unix/macOS) or Ctrl-Z Enter (Windows) to finish:", file=sys.stderr)
    buffer = sys.stdin.read()
    if not buffer.strip():
        raise ParseError("No text captured from input.")
    parsed = parse_pasted_task(buffer, tz_name)
    title = args.title or parsed.get("title")
    due = parsed.get("due")
    course = args.course or parsed.get("course")
    available_from = parsed.get("available_from")
    available_until = parsed.get("available_until")
    attempts = parsed.get("attempts")
    tags = parse_tags(args.tags)
    if not (title or due):
        raise ParseError("Unable to extract title or due time from pasted text. Supply overrides.")
    task = Task(
        title=title,
        course=course,
        due=due,
        weight=args.weight or 0.0,
        tags=tags,
        importance=args.importance or 0.0,
        attempts=attempts,
        available_from=available_from,
        available_until=available_until,
    )
    stored, created = context.storage.upsert(task)
    verb = "Created" if created else "Updated"
    print(f"{verb} task {stored.id[:8]} — {stored.title or 'Untitled'}")
    if due:
        print(f"  Due: {format_due(due)}")
    if course:
        print(f"  Course: {course}")
    if attempts:
        print(f"  Attempts: {attempts}")
    if available_from and available_until:
        print(f"  Window: {format_due(available_from)} → {format_due(available_until)}")
    return 0


@cli_error_guard
def handle_ics(args: argparse.Namespace, context: CLIContext) -> int:
    within_td = parse_duration(args.within, default_unit="d") or parse_duration("30d", default_unit="d")
    out_path = Path(args.out)
    tasks = [task for task in context.storage.list_tasks(refresh=True) if not task.is_done]
    export_path = export_ics(tasks, context.config, within_td, out_path)
    print(f"Wrote {export_path}")
    return 0


@cli_error_guard
def handle_ui(args: argparse.Namespace, context: CLIContext) -> int:
    try:
        from .gui import run as run_gui
    except Exception as exc:
        print(f"Failed to start UI: {exc}")
        return 1
    run_gui(context, host=args.host, port=args.port)
    return 0


def _resolve_by_prefix(storage: Storage, prefix: str) -> Task:
    prefix_lower = prefix.lower()
    matches = [task for task in storage.list_tasks(refresh=True) if task.id.startswith(prefix_lower)]
    if not matches:
        raise ParseError(f"No task matches id prefix {prefix}")
    if len(matches) > 1:
        raise ParseError(f"Multiple tasks match id prefix {prefix}")
    return matches[0]


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "handler"):
        parser.print_help()
        return 1
    root = resolve_data_root()
    config = load_config(root)
    storage = Storage(root)
    context = CLIContext(root=root, config=config, storage=storage)
    return args.handler(args, context)
