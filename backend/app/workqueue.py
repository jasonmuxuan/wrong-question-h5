"""并行处理队列：教辅拆题、作业切题、错因分析共用，一页（或一题）一条记录。

- 同时处理数由设置 queue_concurrency 决定，多个文件轮流取页，保证一起推进；
- 每条记录落库，完成一页保存一页；重启后未完成的退回等待，由老师点继续；
- 超时、限流自动重试；额度用尽时同一引擎的任务整体暂停，不自动换引擎。
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

from . import db, jobs, telemetry
from .config import load_settings, save_settings
from .engines import get_engine
from .engines.base import QuotaExceeded

_log = logging.getLogger("wrong-question-h5.queue")

MAX_CONCURRENCY = 12
MAX_ATTEMPTS = 3
RETRY_WAIT = 10.0  # 秒，按次数翻倍
LOCAL_ENGINES = {"mineru_local", "docling"}  # 本机模型，同时只跑一页，避免抢内存
OPEN = ("queued", "running", "paused")

_QUOTA = re.compile(r"额度已?用[尽完]|usage limit|insufficient_quota|quota exceeded|exceeded your current quota|余额不足|欠费", re.I)
_RATE = re.compile(r"\b429\b|rate.?limit|too many requests|限流|请求过于频繁", re.I)
_TRANSIENT = re.compile(r"超时|timed? ?out|\b50[0234]\b|overloaded|连接|connection|无法从引擎输出中解析", re.I)


@dataclass
class Handler:
    """一类任务怎么处理。run 返回存入 result 的小字典；finish 返回 (任务结果, 提示文字)。"""

    purpose: str
    label: str
    run: Callable[[dict, dict, object, telemetry.RunTracker], dict]
    finish: Callable[[dict, list[dict]], tuple[dict, str]]
    failed: Callable[[dict, dict, str, str], None] | None = None


HANDLERS: dict[str, Handler] = {}
_lock = threading.RLock()
_active: dict[int, tuple[int, str, str]] = {}  # unit_id -> (job_id, group_key, engine)
_runs: dict[int, tuple[object, telemetry.RunTracker]] = {}
_cap: dict[str, float] = {"value": MAX_CONCURRENCY, "since": 0.0}
_served: dict[tuple[int, str], int] = {}  # 每份文件上次取页的次序，用来轮流
_timer: threading.Timer | None = None


def is_quota(msg: str) -> bool:
    # 解析失败的报错里带着题目原文，“余额不足”可能只是应用题，不能当成额度用尽
    return not (msg or "").startswith("无法从引擎输出") and bool(_QUOTA.search(msg or ""))


def concurrency() -> int:
    try:
        n = int(load_settings().get("queue_concurrency") or 8)
    except (TypeError, ValueError):
        n = 8
    return max(1, min(MAX_CONCURRENCY, n))


def set_concurrency(n: int) -> int:
    save_settings({"queue_concurrency": max(1, min(MAX_CONCURRENCY, int(n)))})
    _cap["value"] = MAX_CONCURRENCY
    pump()
    return concurrency()


def owns(jid: int) -> bool:
    return bool(db.q1("SELECT 1 x FROM work_units WHERE job_id=? LIMIT 1", jid))


def open_job(kind: str, ref_id: int) -> dict | None:
    return db.q1(
        "SELECT * FROM jobs WHERE kind=? AND ref_id=? AND id IN (SELECT job_id FROM work_units) "
        "AND (status IN ('queued','running','paused') OR id IN (SELECT job_id FROM work_units WHERE status='running')) "  # 刚取消的要等手上的页做完
        "ORDER BY id DESC LIMIT 1",
        kind,
        ref_id,
    )


def submit(kind: str, ref_type: str, ref_id: int, units: list[dict], engine: str, payload: dict | None = None, *, unique_msg: str = "") -> int:
    """units: [{group_key, title, ref_id, page_no}]。给了 unique_msg 时，同对象同类任务未结束就抛 jobs.Busy。"""
    with _lock:
        if unique_msg and open_job(kind, ref_id):
            raise jobs.Busy(unique_msg)
        with db.tx():
            jid = db.insert(
                "jobs",
                {
                    "kind": kind,
                    "status": "running",
                    "progress": 0,
                    "total": len(units),
                    "message": "等待执行",
                    "payload": {**(payload or {}), "engine": engine},
                    "ref_type": ref_type,
                    "ref_id": ref_id,
                    "created_at": db.now(),
                    "updated_at": db.now(),
                },
            )
            for u in units:
                db.insert("work_units", {**u, "job_id": jid, "status": "queued", "created_at": db.now(), "updated_at": db.now()})
    pump()
    return jid


def _engine_of(job: dict) -> str:
    return str((job.get("payload") or {}).get("engine") or "")


def _next_unit() -> tuple[dict, dict] | None:
    """取下一条：先给处理中最少的文件，一样多就轮到最久没取过的。调用方持锁。"""
    busy_groups: dict[tuple[int, str], int] = {}
    busy_local = set()
    for jid, grp, eng in _active.values():
        busy_groups[(jid, grp)] = busy_groups.get((jid, grp), 0) + 1
        if eng in LOCAL_ENGINES:
            busy_local.add(eng)
    heads = db.q(
        "SELECT u.job_id, u.group_key, MIN(u.id) uid FROM work_units u JOIN jobs j ON j.id=u.job_id "
        "WHERE u.status='queued' AND u.not_before<=? AND j.status='running' GROUP BY u.job_id, u.group_key",
        time.time(),
    )
    heads.sort(key=lambda h: (busy_groups.get((h["job_id"], h["group_key"]), 0), _served.get((h["job_id"], h["group_key"]), 0), h["uid"]))
    for h in heads:
        job = db.q1("SELECT * FROM jobs WHERE id=?", h["job_id"])
        if job and job["kind"] in HANDLERS and _engine_of(job) not in busy_local:
            return db.q1("SELECT * FROM work_units WHERE id=?", h["uid"]), job
    return None


def _schedule_retry() -> None:
    """有等待重试的条目时，到点再取一次。调用方持锁。"""
    global _timer
    nxt = db.q1(
        "SELECT MIN(u.not_before) t FROM work_units u JOIN jobs j ON j.id=u.job_id "
        "WHERE u.status='queued' AND u.not_before>? AND j.status='running'",
        time.time(),
    )
    if not nxt or not nxt["t"] or (_timer and _timer.is_alive()):
        return
    _timer = threading.Timer(max(0.05, nxt["t"] - time.time() + 0.02), _on_timer)
    _timer.daemon = True
    _timer.start()


def _on_timer() -> None:
    global _timer
    with _lock:
        _timer = None
    pump()


def pump() -> None:
    with _lock:
        limit = min(concurrency(), int(_cap["value"]))
        while len(_active) < limit:
            picked = _next_unit()
            if not picked:
                break
            unit, job = picked
            db.update("work_units", unit["id"], {"status": "running", "attempts": unit["attempts"] + 1, "updated_at": db.now()})
            unit["attempts"] += 1
            _served[(job["id"], unit["group_key"])] = max(_served.values(), default=0) + 1
            _active[unit["id"]] = (job["id"], unit["group_key"], _engine_of(job))
            try:
                _launch(unit, job)
            except Exception as e:  # noqa: BLE001
                _log.exception("launch unit %s", unit["id"])
                _active.pop(unit["id"], None)
                db.update("work_units", unit["id"], {"status": "failed", "error": str(e)[:300], "updated_at": db.now()})
                _refresh(db.q1("SELECT * FROM jobs WHERE id=?", job["id"]))
        _schedule_retry()


def _launch(unit: dict, job: dict) -> None:
    if job["id"] not in _runs:
        eng = get_engine(_engine_of(job) or None, purpose=HANDLERS[job["kind"]].purpose)
        cm = telemetry.track_run(HANDLERS[job["kind"]].label, eng.name, eng.label, eng.model_display(), total_items=job["total"])
        _runs[job["id"]] = (cm, cm.__enter__())
    # 守护线程：关服务时不用等几分钟的识别请求跑完
    threading.Thread(target=_execute, args=(unit, job, _runs[job["id"]][1]), daemon=True, name=f"wqh-unit-{unit['id']}").start()


def _close_run(jid: int, error: str = "", failed: bool = False) -> None:
    run = _runs.pop(jid, None)
    if run:
        cm, tracker = run
        tracker.error = error
        tracker.failed = failed
        cm.__exit__(None, None, None)


def _execute(unit: dict, job: dict, tracker) -> None:
    h = HANDLERS[job["kind"]]
    t0 = time.time()
    patch: dict = {}
    try:
        eng = get_engine(_engine_of(job) or None, purpose=h.purpose)  # 每条独立实例，用量和姓名结果不会串
        res = h.run(unit, job, eng, tracker)
        patch = {"status": "done", "error": "", "result": res or {}}
    except Exception as e:  # noqa: BLE001
        msg = str(e)[:300] or type(e).__name__
        if isinstance(e, QuotaExceeded) or is_quota(msg):
            patch = {"status": "queued", "attempts": max(0, unit["attempts"] - 1), "error": msg}
            _pause_engine(_engine_of(job), msg)
        else:
            rate = bool(_RATE.search(msg))
            if rate:
                with _lock:
                    _cap.update(value=max(1, int(min(_cap["value"], concurrency())) // 2), since=time.time())
            if (rate or _TRANSIENT.search(msg)) and unit["attempts"] < MAX_ATTEMPTS:
                patch = {"status": "queued", "not_before": time.time() + RETRY_WAIT * 2 ** (unit["attempts"] - 1), "error": msg}
            else:
                _log.warning("unit %s failed: %s", unit["id"], msg)
                patch = {"status": "failed", "error": msg}
                if h.failed:
                    try:
                        h.failed(unit, job, msg, _engine_of(job))
                    except Exception:  # noqa: BLE001
                        _log.exception("failed hook")
    patch.update(duration_ms=int((time.time() - t0) * 1000), updated_at=db.now())
    for left in (4, 3, 2, 1, 0):  # 数据库一时被占用就多试几次，否则这一页会一直显示处理中
        try:
            _settle(unit, job["id"], dict(patch))
            break
        except Exception:  # noqa: BLE001
            _log.exception("settle unit %s", unit["id"])
            if left:
                time.sleep(1)
    with _lock:
        _active.pop(unit["id"], None)
    pump()


def _settle(unit: dict, jid: int, patch: dict) -> None:
    with _lock:
        job = db.q1("SELECT * FROM jobs WHERE id=?", jid)
        if patch["status"] == "queued" and (not job or job["status"] == "canceled"):
            patch["status"] = "canceled"
        db.update("work_units", unit["id"], patch)
        _active.pop(unit["id"], None)
        if patch["status"] == "done" and _cap["value"] < MAX_CONCURRENCY and time.time() - _cap["since"] > 60:
            _cap["value"] += 1  # 限流过后逐步恢复
        if job:
            _refresh(job)


def _counts(jid: int) -> dict[str, int]:
    return {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM work_units WHERE job_id=? GROUP BY status", jid)}


def _refresh(job: dict) -> None:
    """按各条状态更新任务进度，全部结束时收尾。调用方持锁。"""
    jid, c = job["id"], _counts(job["id"])
    done, failed, left = c.get("done", 0), c.get("failed", 0), c.get("queued", 0) + c.get("running", 0)
    run = _runs.get(jid)
    if run:
        run[1].advance(done + failed)
    patch: dict = {"progress": done + failed, "total": sum(c.values()) - c.get("canceled", 0), "updated_at": db.now()}
    if job["status"] == "canceled":
        if not c.get("running"):
            _close_run(jid, "已取消")
        return
    if left:
        if job["status"] == "running":
            patch["message"] = f"正在同时处理 {c.get('running', 0)} 项，已完成 {done}/{patch['total']}"
        elif not c.get("running"):
            _close_run(jid, job.get("error") or "已暂停")
        db.update("jobs", jid, patch)
        return
    units = db.q("SELECT * FROM work_units WHERE job_id=? ORDER BY id", jid)
    error = next((u["error"] for u in units if u["status"] == "failed"), "")
    try:
        result, message = HANDLERS[job["kind"]].finish(job, units)
    except Exception as e:  # noqa: BLE001
        _log.exception("finish job %s", jid)
        result, message, error = {}, f"收尾失败：{e}", str(e)
    ok = done > 0
    patch.update(status="done" if ok else "failed", result=result, message=message if ok else f"失败：{error}", error="" if ok else error, pause_reason="")
    db.update("jobs", jid, patch)
    for k in [k for k in _served if k[0] == jid]:
        _served.pop(k)
    _close_run(jid, f"{failed} 项失败：{error}" if failed else "", failed=not ok)


def _pause_engine(engine: str, msg: str) -> None:
    with _lock:
        for j in db.q("SELECT * FROM jobs WHERE status='running' AND id IN (SELECT job_id FROM work_units)"):
            if _engine_of(j) == engine:
                db.update("jobs", j["id"], {"status": "paused", "pause_reason": "quota", "error": msg, "message": "额度用完，已自动暂停", "updated_at": db.now()})


def pause(jid: int) -> dict | None:
    with _lock:
        j = db.q1("SELECT * FROM jobs WHERE id=?", jid)
        if j and j["status"] == "running" and owns(jid):
            db.update("jobs", jid, {"status": "paused", "pause_reason": "manual", "message": "已暂停", "updated_at": db.now()})
            _refresh(db.q1("SELECT * FROM jobs WHERE id=?", jid))
    return db.q1("SELECT * FROM jobs WHERE id=?", jid)


def resume(jid: int, engine: str = "") -> dict | None:
    with _lock:
        j = db.q1("SELECT * FROM jobs WHERE id=?", jid)
        if j and j["status"] == "paused" and owns(jid):
            payload = dict(j.get("payload") or {})
            if engine and engine != payload.get("engine"):
                payload["engine"] = engine
                _close_run(jid, "更换引擎")
            db.update("jobs", jid, {"status": "running", "pause_reason": "", "error": "", "payload": payload, "message": "继续处理", "updated_at": db.now()})
            db.execute("UPDATE work_units SET not_before=0 WHERE job_id=? AND status='queued'", jid)
            _refresh(db.q1("SELECT * FROM jobs WHERE id=?", jid))
    pump()
    return db.q1("SELECT * FROM jobs WHERE id=?", jid)


def cancel(jid: int) -> dict | None:
    with _lock:
        j = db.q1("SELECT * FROM jobs WHERE id=?", jid)
        if j and j["status"] in OPEN:
            db.update("jobs", jid, {"status": "canceled", "message": "已取消，拆好的已保存", "pause_reason": "", "updated_at": db.now()})
            db.execute("UPDATE work_units SET status='canceled', updated_at=? WHERE job_id=? AND status='queued'", db.now(), jid)
            _refresh(db.q1("SELECT * FROM jobs WHERE id=?", jid))
    return db.q1("SELECT * FROM jobs WHERE id=?", jid)


def retry_failed(jid: int, unit_id: int | None = None) -> dict | None:
    """重试失败的页；任务已经结束也可以。"""
    with _lock:
        j = db.q1("SELECT * FROM jobs WHERE id=?", jid)
        if not j:
            return None
        if j["status"] not in OPEN and j["ref_id"] and (o := open_job(j["kind"], j["ref_id"])) and o["id"] != jid:
            raise jobs.Busy("同一批内容正在另一个任务里处理")
        n = db.execute(
            "UPDATE work_units SET status='queued', attempts=0, not_before=0, error='', updated_at=? "
            "WHERE job_id=? AND status='failed' AND NOT EXISTS (SELECT 1 FROM work_units o JOIN jobs oj ON oj.id=o.job_id WHERE o.job_id!=work_units.job_id "
            "AND o.group_key=work_units.group_key AND o.ref_id=work_units.ref_id AND o.page_no=work_units.page_no AND oj.kind=? AND o.status IN ('queued','running'))"
            + (" AND id=?" if unit_id else ""),
            *[db.now(), jid, j["kind"], *([unit_id] if unit_id else [])],
        ).rowcount
        if n:
            patch = {"updated_at": db.now()}
            if j["status"] != "paused":
                patch.update(status="running", error="", message="正在重试")
            db.update("jobs", jid, patch)
            _refresh(db.q1("SELECT * FROM jobs WHERE id=?", jid))
    pump()
    return db.q1("SELECT * FROM jobs WHERE id=?", jid)


def drop_group(group_key: str, ref_id: int | None = None) -> None:
    """对象被删除时，撤掉它还没处理的条目；给了 ref_id 就只撤那一页。"""
    one, args = (" AND ref_id=?", [group_key, ref_id]) if ref_id else ("", [group_key])
    with _lock:
        jids = [r["job_id"] for r in db.q("SELECT DISTINCT job_id FROM work_units WHERE group_key=? AND status='queued'" + one, *args)]
        db.execute("UPDATE work_units SET status='canceled', updated_at=? WHERE group_key=? AND status='queued'" + one, db.now(), *args)
        for jid in jids:
            if (j := db.q1("SELECT * FROM jobs WHERE id=?", jid)) and j["status"] in OPEN:
                _refresh(j)


def pending_pages(group_key: str) -> set[int]:
    return {
        r["page_no"]
        for r in db.q(
            "SELECT page_no FROM work_units WHERE group_key=? AND status IN ('queued','running')",
            group_key,
        )
    }


def recover() -> None:
    """启动时：上次没处理完的退回等待，任务标为暂停，由老师决定是否继续。"""
    db.execute("UPDATE work_units SET status='queued', updated_at=? WHERE status='running'", db.now())
    db.execute(
        "UPDATE jobs SET status='paused', pause_reason='restart', message='服务重启过，已暂停', updated_at=? "
        "WHERE status IN ('queued','running') AND id IN (SELECT job_id FROM work_units WHERE status='queued')",
        db.now(),
    )
    with _lock:  # 最后一页刚存完就被关掉的任务，补上收尾
        for j in db.q("SELECT * FROM jobs WHERE status IN ('queued','running') AND id IN (SELECT job_id FROM work_units)"):
            _refresh(j)


def snapshot() -> dict:
    """给页面看的队列：未结束的任务，加最近一天结束的拆题任务。"""
    rows = db.q("SELECT * FROM jobs WHERE id IN (SELECT job_id FROM work_units) AND status IN ('queued','running','paused') ORDER BY id DESC")
    rows += db.q(
        "SELECT * FROM jobs WHERE id IN (SELECT job_id FROM work_units) AND status NOT IN ('queued','running','paused') "
        "AND kind IN ('book_parse','books_batch_parse') AND updated_at>=? ORDER BY id DESC LIMIT 6",
        db.ago(hours=24),
    )
    out = []
    for j in rows:
        groups: dict[str, dict] = {}
        for u in db.q("SELECT * FROM work_units WHERE job_id=? AND status!='canceled' ORDER BY page_no, id", j["id"]):
            g = groups.setdefault(u["group_key"], {"key": u["group_key"], "title": u["title"], "questions": 0, "units": []})
            g["questions"] += int((u.get("result") or {}).get("count") or 0)
            waiting = u["status"] == "queued" and u["not_before"] > time.time()
            g["units"].append({"id": u["id"], "page": u["page_no"], "status": u["status"], "retrying": waiting, "error": u["error"] or ""})
        out.append({**{k: j[k] for k in ("id", "kind", "ref_id", "status", "progress", "total", "message", "error", "pause_reason", "updated_at")}, "engine": _engine_of(j), "groups": list(groups.values())})
    avg = db.q1("SELECT AVG(duration_ms) ms FROM (SELECT duration_ms FROM work_units WHERE status='done' AND duration_ms>0 ORDER BY id DESC LIMIT 40)")
    return {"concurrency": concurrency(), "limit": min(concurrency(), int(_cap["value"])), "running": len(_active), "avg_seconds": round((avg["ms"] or 0) / 1000) or None, "jobs": out}
