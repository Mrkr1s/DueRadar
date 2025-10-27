from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Dict, List, Tuple

from .models import StorageError, Task, TaskNotFoundError
from .utils import atomic_write, db_path


class Storage:
    """Thread-safe JSON-backed storage for tasks."""

    def __init__(self, root: Path):
        self.root = root
        self.path = db_path(root)
        self._lock = threading.RLock()
        self._tasks: Dict[str, Task] = {}
        self._load_from_disk()

    def _load_from_disk(self) -> None:
        with self._lock:
            if not self.path.exists():
                self._tasks = {}
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise StorageError(f"Corrupted DB at {self.path}: {exc}") from exc
            tasks = {}
            for item in raw.get("tasks", []):
                task = Task.from_dict(item)
                tasks[task.id] = task
            self._tasks = tasks

    def list_tasks(self, refresh: bool = False) -> List[Task]:
        if refresh:
            self._load_from_disk()
        with self._lock:
            return list(self._tasks.values())

    def upsert(self, task: Task) -> Tuple[Task, bool]:
        with self._lock:
            existing = self._tasks.get(task.id)
            created = existing is None
            if existing:
                existing.merge_from(task)
                saved = existing
            else:
                self._tasks[task.id] = task
                saved = task
            self._persist()
            return saved, created

    def mark_done(self, task_id: str, done: bool = True) -> Task:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                raise TaskNotFoundError(f"No task with id {task_id}")
            task.is_done = done
            self._persist()
            return task

    def remove(self, task_id: str) -> Task:
        with self._lock:
            task = self._tasks.pop(task_id, None)
            if task is None:
                raise TaskNotFoundError(f"No task with id {task_id}")
            self._persist()
            return task

    def _persist(self) -> None:
        serialised = {"tasks": [task.to_dict() for task in self._tasks.values()]}
        atomic_write(self.path, json.dumps(serialised, indent=2))

