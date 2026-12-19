"""周期定时汇总调度器（默认每周五 20:00 自动汇总未切题照片并触发切题）。"""
from __future__ import annotations

import logging
import threading
from datetime import datetime

from . import cloud_sync, db, jobs
from .config import load_settings, save_settings
from .routes_collect import queue_cut

_log = logging.getLogger("wrong-question-h5.scheduler")
_stop = threading.Event()


def check_due_cycles() -> int:
    """检查到达 trigger_at 或每周定时节点的周期，自动触发只切题汇总。返回触发的周期数。"""
    s = load_settings()
    sched = s.get("weekly_schedule") or {}
    now = datetime.now()
    now_iso = now.isoformat(timespec="minutes")
    triggered = 0

    # 1) 检查每个开启了 auto_trigger 且已过 trigger_at 的 collecting 周期
    due_cycles = db.q(
        "SELECT * FROM cycles WHERE auto_trigger=1 AND status='collecting' AND trigger_at != '' AND trigger_at <= ?",
        now_iso,
    )
    for cyc in due_cycles:
        if db.q1(
            "SELECT 1 x FROM jobs WHERE kind='cut_pages' AND ref_id=? AND status='canceled' AND updated_at>=? LIMIT 1", cyc["id"], cyc["trigger_at"]
        ):
            continue  # 到点之后老师取消过，不再自动重来
        pending = db.q("SELECT * FROM pages WHERE cycle_id=? AND cut_status='pending' ORDER BY id", cyc["id"])
        if pending:
            try:
                queue_cut(cyc, pending)
                triggered += 1
            except jobs.Busy:
                pass  # 正在切，完成后状态会更新
            except Exception:  # noqa: BLE001
                _log.exception("scheduled cut failed for cycle %s", cyc["id"])

    # 2) 检查全局每周定时点（如每周五 20:00）
    if sched.get("enabled") and now.weekday() == int(sched.get("weekday", 4)):
        hhmm = str(sched.get("time") or "20:00")
        run_key = f"{now.date().isoformat()}_{hhmm}"
        if now.strftime("%H:%M") >= hhmm and sched.get("last_run_key") != run_key:
            save_settings({"weekly_schedule": {"last_run_key": run_key}})
            if sched.get("auto_cut", True):
                for cyc in db.q("SELECT * FROM cycles WHERE status='collecting'"):
                    pending = db.q("SELECT * FROM pages WHERE cycle_id=? AND cut_status='pending' ORDER BY id", cyc["id"])
                    if pending:
                        try:
                            queue_cut(cyc, pending)
                            triggered += 1
                        except jobs.Busy:
                            pass  # 正在切，完成后状态会更新
                        except Exception:  # noqa: BLE001
                            _log.exception("weekly cut failed for cycle %s", cyc["id"])
    return triggered


def start_scheduler() -> None:
    def _loop():
        while not _stop.wait(30):
            try:
                check_due_cycles()
            except Exception:  # noqa: BLE001
                _log.exception("scheduler loop error")
            try:
                cloud_sync.maybe_auto_pull()
            except Exception:  # noqa: BLE001
                _log.exception("cloud inbox auto pull error")

    t = threading.Thread(target=_loop, name="wqh-scheduler", daemon=True)
    t.start()
