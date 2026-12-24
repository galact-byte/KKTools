"""后台任务的执行、取消与结果保留。"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Callable

from . import card_scan


class TaskManager:
    """线程安全的轻量后台任务跟踪器（支持取消）。"""

    def __init__(self, *, max_completed: int = 16, retention_seconds: float = 600) -> None:
        self._lock = threading.Lock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._cancels: dict[str, threading.Event] = {}
        self._completed: dict[str, float] = {}
        self._result_groups: dict[str, str] = {}
        self._max_completed = max_completed
        self._retention_seconds = retention_seconds

    def _remove_locked(self, task_id: str) -> None:
        self._tasks.pop(task_id, None)
        self._cancels.pop(task_id, None)
        self._completed.pop(task_id, None)
        self._result_groups.pop(task_id, None)

    def _prune_locked(self) -> None:
        now = time.monotonic()
        ordered = sorted(self._completed, key=self._completed.get)
        for task_id in ordered:
            if now - self._completed[task_id] >= self._retention_seconds:
                self._remove_locked(task_id)
        ordered = sorted(self._completed, key=self._completed.get)
        for task_id in ordered[:max(0, len(ordered) - self._max_completed)]:
            self._remove_locked(task_id)
        seen = set()
        for task_id in reversed(ordered):
            if task_id not in self._tasks:
                continue
            group = self._result_groups.get(task_id)
            task = self._tasks[task_id]
            if not group or task['result'] is None:
                continue
            if group in seen:
                task['result'] = None
                task['resultExpired'] = True
            else:
                seen.add(group)

    def start(
        self,
        fn: Callable[..., Any],
        *,
        cancellable: bool = False,
        result_group: str = "",
    ) -> str:
        task_id = uuid.uuid4().hex[:12]
        cancel_ev = threading.Event()
        with self._lock:
            self._prune_locked()
            self._result_groups[task_id] = result_group
            self._tasks[task_id] = {
                "id": task_id,
                "status": "running",
                "current": 0,
                "total": 0,
                "percent": 0,
                "message": "准备中…",
                "result": None,
                "error": "",
            }
            self._cancels[task_id] = cancel_ev

        def report(current: int, total: int, message: str = "") -> None:
            pct = int((current / total) * 100) if total > 0 else 0
            with self._lock:
                t = self._tasks.get(task_id)
                if t and t["status"] == "running":
                    t["current"] = int(current)
                    t["total"] = int(total)
                    t["percent"] = max(0, min(100, pct))
                    if message:
                        t["message"] = str(message)

        def runner() -> None:
            try:
                res = fn(report, cancel_ev) if cancellable else fn(report)
                with self._lock:
                    t = self._tasks[task_id]
                    if cancel_ev.is_set():
                        t["status"] = "cancelled"
                        t["message"] = "已取消"
                    else:
                        t["status"] = "done"
                        t["percent"] = 100
                        t["result"] = res
            except card_scan.ScanCancelled:
                with self._lock:
                    t = self._tasks[task_id]
                    t["status"] = "cancelled"
                    t["message"] = "已取消扫描"
            except Exception as exc:  # noqa: BLE001
                logging.getLogger("kktools").exception("后台任务失败")
                with self._lock:
                    t = self._tasks[task_id]
                    t["status"] = "error"
                    t["error"] = str(exc)
            finally:
                with self._lock:
                    if task_id in self._tasks:
                        self._completed[task_id] = time.monotonic()
                        self._cancels.pop(task_id, None)
                        self._prune_locked()

        threading.Thread(target=runner, daemon=True).start()
        return task_id

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            ev = self._cancels.get(task_id)
            t = self._tasks.get(task_id)
            if ev is None or t is None or t["status"] != "running":
                return False
            ev.set()
            t["message"] = "正在取消…"
            return True

    def release(self, task_id: str) -> bool:
        with self._lock:
            self._prune_locked()
            task = self._tasks.get(task_id)
            if task is None or task["status"] == "running":
                return False
            self._remove_locked(task_id)
            return True

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._prune_locked()
            t = self._tasks.get(task_id)
            return dict(t) if t else None

    def has_running(self) -> bool:
        with self._lock:
            return any(t["status"] == "running" for t in self._tasks.values())
