from __future__ import annotations

import html
import urllib.parse
from datetime import timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable
import json

from .ics import export_ics
from .models import ParseError, Task
from .parser import parse_pasted_task
from .utils import compute_urgency, format_due, format_urgency_details, now_in_timezone, parse_datetime, parse_tags, parse_duration


def run(context, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Run a lightweight HTTP UI for DueRadar."""
    handler = _make_handler(context)
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}/"
    print(f"DueRadar web interface running at {url}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping web interface.")
    finally:
        server.server_close()


def _make_handler(context) -> Callable[..., BaseHTTPRequestHandler]:
    storage = context.storage
    config = context.config

    class Handler(BaseHTTPRequestHandler):
        server_version = "DueRadarHTTP/1.0"

        def log_message(self, format: str, *args) -> None:
            return

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            if path == "/":
                message = query.get("msg", [""])[0]
                error = query.get("error", [""])[0]
                self._render_index(message=message, error=error)
            elif path == "/ics":
                within_raw = query.get("within", ["30d"])[0]
                self._serve_ics(within_raw)
            else:
                self.send_error(HTTPStatus.NOT_FOUND, "Unknown endpoint")

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            params = urllib.parse.parse_qs(body)

            if parsed.path == "/add":
                self._handle_add(params)
            elif parsed.path == "/paste":
                self._handle_paste(params)
            elif parsed.path == "/done":
                self._handle_done(params)
            elif parsed.path == "/remove":
                self._handle_remove(params)
            else:
                self.send_error(HTTPStatus.NOT_FOUND, "Unknown endpoint")

        def _handle_add(self, params):
            """Add a task either from pasted text or manual overrides."""
            blob = _first(params, "blob") or ""
            overrides = {
                "title": _first(params, "override_title"),
                "course": _first(params, "override_course"),
                "due": _first(params, "override_due"),
                "weight": _first(params, "override_weight"),
                "tags": _first(params, "override_tags"),
            }

            if not blob.strip():
                # Manual entry path: only validate overrides.
                if not overrides["title"] and not overrides["due"]:
                    self._redirect("/", error="Provide at least a title or a due date for manual entry.")
                    return
                try:
                    due_override = parse_datetime(overrides["due"], config.timezone) if overrides["due"] else None
                except ValueError as exc:
                    self._redirect("/", error=f"Invalid due datetime: {exc}")
                    return
                weight_value = 0.0
                if overrides["weight"]:
                    try:
                        weight_value = float(overrides["weight"])
                    except ValueError:
                        self._redirect("/", error="Weight override must be numeric.")
                        return
                tags = parse_tags(overrides["tags"]) if overrides["tags"] else []
                try:
                    task = Task(
                        title=overrides["title"] or "Untitled task",
                        course=overrides["course"] or None,
                        due=due_override,
                        weight=weight_value,
                        tags=tags,
                        url=None,
                        importance=0.0,
                        attempts=None,
                        available_from=None,
                        available_until=None,
                    )
                    storage.upsert(task)
                    self._redirect("/", msg="Task added manually.")
                    return
                except ParseError as exc:
                    self._redirect("/", error=str(exc))
                    return

            try:
                parsed = parse_pasted_task(blob, config.timezone)
            except ParseError as exc:
                self._redirect("/", error=str(exc))
                return

            try:
                due_override = parse_datetime(overrides["due"], config.timezone) if overrides["due"] else None
            except ValueError as exc:
                self._redirect("/", error=f"Invalid due datetime: {exc}")
                return

            weight_value = 0.0
            if overrides["weight"]:
                try:
                    weight_value = float(overrides["weight"])
                except ValueError:
                    self._redirect("/", error="Weight override must be numeric.")
                    return

            tags = parse_tags(overrides["tags"]) if overrides["tags"] else []
            try:
                task = Task(
                    title=overrides["title"] or parsed.get("title"),
                    course=overrides["course"] or parsed.get("course"),
                    due=due_override or parsed.get("due"),
                    weight=weight_value,
                    tags=tags,
                    url=None,
                    importance=0.0,
                    attempts=parsed.get("attempts"),
                    available_from=parsed.get("available_from"),
                    available_until=parsed.get("available_until"),
                )
                storage.upsert(task)
                self._redirect("/", msg="Task added from pasted text.")
            except ParseError as exc:
                self._redirect("/", error=str(exc))

        def _handle_paste(self, params):
            return self._handle_add(params)

        def _handle_done(self, params):
            task_id = _first(params, "id")
            if not task_id:
                self._redirect("/", error="Task id required.")
                return
            try:
                task = _resolve_by_prefix(task_id)
                storage.mark_done(task.id, True)
                self._redirect("/", msg="Task marked completed.")
            except ParseError as exc:
                self._redirect("/", error=str(exc))

        def _handle_remove(self, params):
            task_id = _first(params, "id")
            if not task_id:
                self._redirect("/", error="Task id required.")
                return
            try:
                task = _resolve_by_prefix(task_id)
                storage.remove(task.id)
                self._redirect("/", msg="Task removed.")
            except ParseError as exc:
                self._redirect("/", error=str(exc))

        def _serve_ics(self, within_raw: str):
            try:
                within_td = parse_duration(within_raw, default_unit="d")
            except ValueError as exc:
                self._redirect("/", error=str(exc))
                return
            within_td = within_td or timedelta(days=30)
            tasks = [task for task in storage.list_tasks(refresh=True) if not task.is_done]
            with NamedTemporaryFile(delete=False, suffix=".ics") as tmp:
                tmp_path = Path(tmp.name)
            export_ics(tasks, config, within_td, tmp_path)
            data = tmp_path.read_bytes()
            tmp_path.unlink(missing_ok=True)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="due.ics"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _render_index(self, message: str, error: str):
            now = now_in_timezone(config.timezone)
            tasks = storage.list_tasks(refresh=True)
            tasks.sort(key=lambda t: (t.due or now, t.title or ""))
            rows = []
            countdown_data = []
            for task in tasks:
                urgency, breakdown = compute_urgency(task, now, config)
                breakdown_text = format_urgency_details(urgency, breakdown)
                urgency_score = f"{urgency:.2f}"
                weight_value = task.weight if task.weight is not None else 0.0
                due_iso = task.due.isoformat() if task.due else ""
                countdown_data.append({"id": task.id, "due": due_iso})
                rows.append(
                    f"<tr class=\"{'done' if task.is_done else ''}\">"
                    f"<td>{html.escape(task.id[:8])}</td>"
                    f"<td>{html.escape(task.title or '')}</td>"
                    f"<td>{html.escape(task.course or '—')}</td>"
                    f"<td>{html.escape(format_due(task.due))}</td>"
                    f"<td>{weight_value:.2f}</td>"
                    f"<td>{html.escape(','.join(task.tags))}</td>"
                    f"<td>"
                    f"<div class='urgency'>"
                    f"<span class='urgency-score' title='{html.escape(breakdown_text)}'>{html.escape(urgency_score)}</span>"
                    f"<span class='urgency-detail'>hover for breakdown</span>"
                    f"</div>"
                    f"<div class='countdown' id='cd-{html.escape(task.id)}'>"
                    f"<svg viewBox='0 0 36 36'>"
                    f"<path class='bg' d='M18 2.0845a15.9155 15.9155 0 1 1 0 31.831a15.9155 15.9155 0 1 1 0 -31.831'/>"
                    f"<path class='progress' d='M18 2.0845a15.9155 15.9155 0 1 1 0 31.831a15.9155 15.9155 0 1 1 0 -31.831'/>"
                    f"</svg>"
                    f"<span class='countdown-label'>--</span>"
                    f"</div>"
                    f"</td>"
                    f"<td>"
                    f"<form method='post' action='/done' style='display:inline'>"
                    f"<input type='hidden' name='id' value='{html.escape(task.id)}'/>"
                    f"<button type='submit'>Done</button>"
                    f"</form>"
                    f"<form method='post' action='/remove' style='display:inline;margin-left:4px'>"
                    f"<input type='hidden' name='id' value='{html.escape(task.id)}'/>"
                    f"<button type='submit'>Remove</button>"
                    f"</form>"
                    f"</td>"
                    f"</tr>"
                )
            rows_html = "\n".join(rows) if rows else "<tr><td colspan='8'>No tasks yet. Add one below.</td></tr>"
            flash_html = ""
            if message:
                flash_html += f"<div class='flash success'>{html.escape(message)}</div>"
            if error:
                flash_html += f"<div class='flash error'>{html.escape(error)}</div>"

            countdown_json = json.dumps(countdown_data).replace("</", "<\\/")

            body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <title>DueRadar</title>
  <style>
    :root {{
      color-scheme: dark;
      --bg: #0f1219;
      --panel: #161d26;
      --panel-border: #263142;
      --accent: #4f7df1;
      --accent-hover: #3f6ce0;
      --text: #f5f7ff;
      --muted: #7d8895;
      --danger: #ff6d8a;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      font-family: "Inter", "Segoe UI", sans-serif;
      margin: 0;
      background: var(--bg);
      color: var(--text);
    }}
    header {{
      padding: 20px 28px;
      background: #1a2232;
      border-bottom: 1px solid var(--panel-border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }}
    header h1 {{ margin: 0; font-size: 1.4rem; }}
    main {{ padding: 28px; display: flex; flex-direction: column; gap: 28px; }}
    section {{
      background: var(--panel);
      border: 1px solid var(--panel-border);
      border-radius: 12px;
      padding: 20px;
      box-shadow: 0 12px 30px rgba(10,14,25,0.35);
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      margin-top: 12px;
    }}
    th, td {{
      padding: 10px 12px;
      border-bottom: 1px solid #212a3a;
      text-align: left;
      vertical-align: top;
    }}
    th {{ font-weight: 600; color: var(--muted); text-transform: uppercase; font-size: 0.75rem; letter-spacing: 0.05em; }}
    tr:last-child td {{ border-bottom: none; }}
    tr.done td {{ color: var(--muted); text-decoration: line-through; }}
    button {{
      padding: 7px 14px;
      border-radius: 8px;
      border: none;
      background: var(--accent);
      color: #fff;
      cursor: pointer;
      font-weight: 600;
    }}
    button:hover {{ background: var(--accent-hover); }}
    .btn-inline {{ display: inline-block; margin-right: 6px; }}
    textarea, input[type=text], input[type=number] {{
      width: 100%;
      background: #0f1420;
      border: 1px solid #2a3445;
      color: var(--text);
      padding: 10px 12px;
      border-radius: 8px;
      font-size: 0.95rem;
      transition: border-color 0.2s ease, box-shadow 0.2s ease;
    }}
    textarea:focus, input[type=text]:focus, input[type=number]:focus {{
      border-color: var(--accent);
      box-shadow: 0 0 0 2px rgba(79,125,241,0.25);
      outline: none;
    }}
    textarea.large {{
      min-height: 200px;
      resize: vertical;
    }}
    .flash {{
      padding: 12px 16px;
      border-radius: 10px;
      margin-top: -12px;
      margin-bottom: 16px;
      font-weight: 600;
    }}
    .flash.success {{ background: rgba(22, 115, 76, 0.35); color: #9ff5c7; border: 1px solid rgba(83, 214, 156, 0.45); }}
    .flash.error {{ background: rgba(135, 32, 64, 0.3); color: #ffb3c6; border: 1px solid rgba(249, 109, 147, 0.45); }}
    a {{ color: #9ab7ff; text-decoration: none; font-weight: 600; }}
    a:hover {{ text-decoration: underline; }}
    .urgency {{
      display: flex;
      flex-direction: column;
      gap: 2px;
    }}
    .urgency-score {{
      font-size: 1rem;
      font-weight: 600;
      color: #f7fbff;
    }}
    .urgency-detail {{
      font-size: 0.75rem;
      color: var(--muted);
    }}
    .countdown {{
      display: flex;
      align-items: center;
      gap: 8px;
      margin-top: 6px;
    }}
    .countdown svg {{
      width: 42px;
      height: 42px;
    }}
    .countdown path.bg {{
      fill: none;
      stroke: #1f2735;
      stroke-width: 3;
    }}
    .countdown path.progress {{
      fill: none;
      stroke-width: 3;
      stroke-linecap: round;
      stroke: #3ad174;
      stroke-dasharray: 100;
      stroke-dashoffset: 100;
      transition: stroke 0.4s ease, stroke-dashoffset 0.4s ease;
    }}
    .countdown-label {{
      font-size: 0.85rem;
      color: var(--muted);
    }}
    details {{
      margin-top: 14px;
      background: rgba(18, 24, 34, 0.75);
      border-radius: 8px;
      padding: 10px 14px;
      border: 1px solid #202a3a;
    }}
    details summary {{
      cursor: pointer;
      font-weight: 600;
      color: var(--muted);
    }}
    .override-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 12px;
      margin-top: 12px;
    }}
  </style>
</head>
<body>
  <header>
    <h1>DueRadar — Semester Deadline Radar</h1>
    <p style="margin:0;">Timezone: {html.escape(config.timezone)}</p>
    <p style="margin:0;"><a href="/ics?within=120d">Download .ics (120d)</a></p>
  </header>
  <main>
    {flash_html}
    <section>
      <table>
        <thead>
          <tr><th>ID</th><th>Title</th><th>Course</th><th>Due</th><th>Weight</th><th>Tags</th><th>Urgency &amp; Countdown</th><th>Actions</th></tr>
        </thead>
        <tbody>
          {rows_html}
        </tbody>
      </table>
    </section>
    <section>
      <h2>Paste &amp; Add Task</h2>
      <p style="color: var(--muted); margin-top: 8px;">Paste the full assignment brief below. DueRadar will detect the course, title, due date, and availability windows automatically.</p>
      <form method="post" action="/add" style="display:flex; flex-direction:column; gap:16px;">
        <textarea class="large" name="blob" placeholder="Paste syllabus / assignment text here..."></textarea>
        <details>
          <summary>Manual overrides (optional)</summary>
          <div class="override-grid">
            <label>Title<br/><input type="text" name="override_title" placeholder="Override detected title"/></label>
            <label>Course<br/><input type="text" name="override_course" placeholder="Override detected course"/></label>
            <label>Due (YYYY-MM-DD HH:MM)<br/><input type="text" name="override_due" placeholder="Override detected due"/></label>
            <label>Weight<br/><input type="text" name="override_weight" placeholder="0.0 - 1.0"/></label>
            <label>Tags<br/><input type="text" name="override_tags" placeholder="comma,separated"/></label>
          </div>
        </details>
        <div style="display:flex; justify-content:flex-end;">
          <button type="submit">Parse &amp; Save</button>
        </div>
      </form>
    </section>
  </main>
    <script>
    const countdownData = {countdown_json};
    const MAX_DAYS = 30;
    function computeColor(daysLeft, overdue) {{
      if (overdue) return '#6b6f80';
      if (daysLeft >= 30) return 'transparent';
      if (daysLeft >= 12) return '#3ad174';
      if (daysLeft >= 7) return '#f7c94d';
      return '#f26d6d';
    }}
    function updateCountdown() {{
      const now = new Date();
      countdownData.forEach(item => {{
        const element = document.getElementById(`cd-${{item.id}}`);
        if (!element) return;
        const label = element.querySelector('.countdown-label');
        const progressCircle = element.querySelector('.progress');
        if (!item.due) {{
          label.textContent = 'No due date';
          progressCircle.style.stroke = '#6b6f80';
          progressCircle.style.strokeDashoffset = 100;
          return;
        }}
        const dueDate = new Date(item.due);
        const diff = dueDate - now;
        const overdue = diff <= 0;
        const remaining = Math.abs(diff);
        const days = Math.floor(remaining / (24*3600*1000));
        const hours = Math.floor((remaining % (24*3600*1000)) / (3600*1000));
        label.textContent = overdue
          ? `Overdue by ${{days}}d ${{hours}}h`
          : `${{days}}d ${{hours}}h left`;
        const totalMillis = MAX_DAYS * 24 * 3600 * 1000;
        const millisLeft = Math.max(0, diff);
        let progress = overdue ? 1 : 1 - Math.min(millisLeft, totalMillis) / totalMillis;
        progress = Math.max(0, Math.min(1, progress));
        const offset = 100 - progress * 100;
        progressCircle.style.strokeDashoffset = offset;
        const floatDaysLeft = diff / (24*3600*1000);
        progressCircle.style.stroke = computeColor(floatDaysLeft, overdue);
      }});
    }}
    updateCountdown();
    setInterval(updateCountdown, 60000);
  </script>
</body>
</html>
"""
            body_bytes = body.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body_bytes)))
            self.end_headers()
            self.wfile.write(body_bytes)

        def _redirect(self, location: str, msg: str | None = None, error: str | None = None):
            query = {}
            if msg:
                query["msg"] = msg
            if error:
                query["error"] = error
            if query:
                location = location + ("&" if "?" in location else "?") + urllib.parse.urlencode(query)
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", location)
            self.end_headers()

    def _resolve_by_prefix(prefix: str) -> Task:
        matches = [task for task in storage.list_tasks(refresh=True) if task.id.startswith(prefix)]
        if not matches:
            raise ParseError(f"No task matches id prefix {prefix}")
        if len(matches) > 1:
            raise ParseError(f"Multiple tasks match id prefix {prefix}")
        return matches[0]

    def _first(params, key: str):
        values = params.get(key)
        if not values:
            return ""
        return values[0]

    return Handler
