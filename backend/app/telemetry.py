"""算力与 Token 消耗实时追踪（活跃任务 + 历史累计明细）。"""
from __future__ import annotations

import secrets
import threading
import time
from contextlib import contextmanager

from . import db

_lock = threading.Lock()
_active: dict[str, dict] = {}


class RunTracker:
    def __init__(self, run_id: str, task_label: str, engine: str, engine_label: str, model: str, total_items: int):
        self.run_id = run_id
        self.task_label = task_label
        self.engine = engine
        self.engine_label = engine_label
        self.model = model
        self.total_items = total_items
        self.current_item = 0
        self.image_count = 0
        self.input_tokens: int | None = None
        self.output_tokens: int | None = None
        self.total_tokens: int | None = None
        self.started_at = time.time()
        self.failed = False
        self.error = ""  # 未抛异常但有部分失败时写入原因

    def advance(self, idx: int, model: str | None = None) -> None:
        self.current_item = idx
        if model:
            self.model = model
        with _lock:
            if self.run_id in _active:
                _active[self.run_id]["current_item"] = idx
                if model:
                    _active[self.run_id]["model"] = model

    def record_usage(self, usage: dict | None, images: int = 0) -> None:
        with _lock:  # 并行处理时多个线程会同时累加
            self.image_count += images
            if not usage:
                return
            if usage.get("model"):
                self.model = str(usage["model"])
            for field in ("input_tokens", "output_tokens", "total_tokens"):
                val = usage.get(field)
                if val is not None:
                    cur = getattr(self, field) or 0
                    setattr(self, field, cur + int(val))
            if self.run_id in _active:
                _active[self.run_id]["model"] = self.model
                _active[self.run_id]["total_tokens"] = self.total_tokens


@contextmanager
def track_run(task_label: str, engine: str, engine_label: str, model: str, total_items: int = 1):
    run_id = secrets.token_hex(6)
    tracker = RunTracker(run_id, task_label, engine, engine_label, model, total_items)
    with _lock:
        _active[run_id] = {
            "run_id": run_id,
            "task_label": task_label,
            "engine": engine,
            "engine_label": engine_label,
            "model": model,
            "current_item": 0,
            "total_items": total_items,
            "total_tokens": None,
            "started_at": tracker.started_at,
        }
    status = "done"
    err_msg = ""
    try:
        yield tracker
        err_msg = tracker.error[:300]
        if tracker.failed:
            status = "failed"
    except Exception as e:
        status = "failed"
        err_msg = str(e)[:300]
        raise
    finally:
        dur_ms = max(1, int((time.time() - tracker.started_at) * 1000))
        with _lock:
            _active.pop(run_id, None)
        try:
            db.insert(
                "engine_runs",
                {
                    "task_label": task_label,
                    "engine": engine,
                    "engine_label": engine_label,
                    "model": tracker.model or model,
                    "status": status,
                    "duration_ms": dur_ms,
                    "image_count": tracker.image_count,
                    "input_tokens": tracker.input_tokens,
                    "output_tokens": tracker.output_tokens,
                    "total_tokens": tracker.total_tokens,
                    "error": err_msg,
                    "created_at": db.now(),
                },
            )
        except Exception:
            pass


def get_summary(defaults: dict | None = None) -> dict:
    now = time.time()
    with _lock:
        active = [
            {
                **v,
                "elapsed_ms": max(0, int((now - v["started_at"]) * 1000)),
            }
            for v in _active.values()
        ]
    recent = db.q("SELECT * FROM engine_runs ORDER BY id DESC LIMIT 20")
    totals = db.q1(
        """SELECT COUNT(*) runs,
                  COALESCE(SUM(duration_ms), 0) total_duration_ms,
                  COALESCE(SUM(image_count), 0) total_images,
                  COALESCE(SUM(input_tokens), 0) input_tokens,
                  COALESCE(SUM(output_tokens), 0) output_tokens,
                  COALESCE(SUM(total_tokens), 0) total_tokens
           FROM engine_runs"""
    ) or {"runs": 0, "total_duration_ms": 0, "total_images": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    return {
        "active": active,
        "latest": recent[0] if recent else None,
        "totals": totals,
        "recent": recent,
        "defaults": defaults or {},
    }


def clear_history() -> None:
    db.execute("DELETE FROM engine_runs")
