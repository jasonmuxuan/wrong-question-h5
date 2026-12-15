"""后台任务队列（线程池，支持取消、进度追踪、启动恢复）。"""
from __future__ import annotations

import logging
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from . import db

_log = logging.getLogger("wrong-question-h5.jobs")
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="wqh-job")
_canceled: set[int] = set()
_lock = threading.Lock()


class JobCanceled(Exception):
    pass


class Busy(Exception):
    """同一对象的同类任务正在执行。"""


_claimed: set[str] = set()


def claim(key: str) -> bool:
    """占用一个任务键；已被占用返回 False。用完必须 release。"""
    with _lock:
        if key in _claimed:
            return False
        _claimed.add(key)
        return True


def release(key: str) -> None:
    with _lock:
        _claimed.discard(key)


@contextmanager
def exclusive(key: str, busy_msg: str):
    if not claim(key):
        raise Busy(busy_msg)
    try:
        yield
    finally:
        release(key)


def is_canceled(jid: int) -> bool:
    with _lock:
        return jid in _canceled


def cancel(jid: int) -> dict | None:
    j = db.q1("SELECT * FROM jobs WHERE id=?", jid)
    if not j:
        return None
    if j["status"] in ("queued", "running"):
        with _lock:
            _canceled.add(jid)
        if j["status"] == "queued":
            db.update("jobs", jid, {"status": "canceled", "message": "已取消", "updated_at": db.now()})
    return db.q1("SELECT * FROM jobs WHERE id=?", jid)


def update(jid: int, **fields) -> None:
    if is_canceled(jid):
        raise JobCanceled()
    fields["updated_at"] = db.now()
    db.update("jobs", jid, fields)


def submit(kind: str, ref_type: str, ref_id: int, fn, payload: dict | None = None, total: int = 0, exclusive_key: str = "", busy_msg: str = "该任务正在执行") -> int:
    """提交后台任务。给了 exclusive_key 时，同键任务未结束前再次提交会抛 Busy。"""
    if exclusive_key and not claim(exclusive_key):
        raise Busy(busy_msg)
    try:
        jid = db.insert(
            "jobs",
            {
                "kind": kind,
                "status": "queued",
                "progress": 0,
                "total": total,
                "message": "等待执行",
                "payload": payload or {},
                "ref_type": ref_type,
                "ref_id": ref_id,
                "created_at": db.now(),
                "updated_at": db.now(),
            },
        )
    except Exception:
        if exclusive_key:
            release(exclusive_key)
        raise

    def _run():
        try:
            if is_canceled(jid):
                db.update("jobs", jid, {"status": "canceled", "message": "已取消", "updated_at": db.now()})
                return
            db.update("jobs", jid, {"status": "running", "message": "开始处理", "updated_at": db.now()})
            res = fn(jid)
            db.update(
                "jobs",
                jid,
                {"status": "done", "message": "处理完成", "result": res, "updated_at": db.now()},
            )
        except JobCanceled:
            db.update("jobs", jid, {"status": "canceled", "message": "已取消", "updated_at": db.now()})
        except Exception as e:  # noqa: BLE001
            _log.exception("job %s (%s) failed", jid, kind)
            db.update(
                "jobs",
                jid,
                {
                    "status": "failed",
                    "error": str(e) or traceback.format_exc(limit=3),
                    "message": f"失败：{e}",
                    "updated_at": db.now(),
                },
            )
        finally:
            with _lock:
                _canceled.discard(jid)
            if exclusive_key:
                release(exclusive_key)

    _pool.submit(_run)
    return jid


def resume_on_startup() -> None:
    db.execute(
        "UPDATE jobs SET status='failed', error='服务重启导致中断，请重试', updated_at=? WHERE status IN ('queued','running')",
        db.now(),
    )
