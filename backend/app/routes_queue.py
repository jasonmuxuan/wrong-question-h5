"""并行队列的查看与控制。"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException

from . import db, jobs, workqueue
from .engines import get_engine

router = APIRouter(prefix="/api/queue")


def _job(jid: int) -> dict:
    j = db.q1("SELECT * FROM jobs WHERE id=?", jid)
    if not j or not workqueue.owns(jid):
        raise HTTPException(404, "任务不存在")
    return j


@router.get("")
def get_queue():
    return workqueue.snapshot()


@router.patch("")
def patch_queue(body: dict = Body(...)):
    try:
        n = int(body.get("concurrency"))
    except (TypeError, ValueError):
        raise HTTPException(400, "请填写同时处理的页数") from None
    if not 1 <= n <= workqueue.MAX_CONCURRENCY:
        raise HTTPException(400, f"同时处理页数应在 1 到 {workqueue.MAX_CONCURRENCY} 之间")
    workqueue.set_concurrency(n)
    return workqueue.snapshot()


@router.post("/{jid}/pause")
def pause(jid: int):
    _job(jid)
    workqueue.pause(jid)
    return workqueue.snapshot()


@router.post("/{jid}/resume")
def resume(jid: int, body: dict = Body(default={})):
    j = _job(jid)
    name = str(body.get("engine") or "") or str((j.get("payload") or {}).get("engine") or "")
    eng = get_engine(name or None, purpose=workqueue.HANDLERS[j["kind"]].purpose)
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"引擎 {eng.label} 未配置：{err}")
    workqueue.resume(jid, eng.name)
    return workqueue.snapshot()


@router.post("/{jid}/cancel")
def cancel(jid: int):
    _job(jid)
    workqueue.cancel(jid)
    return workqueue.snapshot()


@router.post("/{jid}/retry")
def retry(jid: int, body: dict = Body(default={})):
    _job(jid)
    try:
        workqueue.retry_failed(jid, int(body["unit_id"]) if body.get("unit_id") else None)
    except jobs.Busy as e:
        raise HTTPException(409, str(e)) from e
    return workqueue.snapshot()
