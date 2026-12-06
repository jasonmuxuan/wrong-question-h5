"""错题结构化与错因分析接口（只对手动勾选的错题执行，不做作业批改打分）。"""
from __future__ import annotations

import time
from fastapi import APIRouter, Body, HTTPException

from . import db, jobs, pdfutil, telemetry
from .config import FILES_DIR
from .engines import get_engine

router = APIRouter(prefix="/api")


def wrong_out(w: dict) -> dict:
    st = db.q1("SELECT name FROM students WHERE id=?", w["student_id"]) if w.get("student_id") else None
    cls = db.q1("SELECT name FROM classes WHERE id=?", w["class_id"]) if w.get("class_id") else None
    cyc = db.q1("SELECT title FROM cycles WHERE id=?", w["cycle_id"]) if w.get("cycle_id") else None
    return {
        **w,
        "student_name": st["name"] if st else "未指定学生",
        "class_name": cls["name"] if cls else "",
        "cycle_title": cyc["title"] if cyc else "",
        "crop_url": pdfutil.file_url(w.get("crop_rel_path")),
        "figure_url": pdfutil.file_url(w.get("figure_rel_path")),
    }


def _run_structure(cyc: dict, cuts: list[dict], engine_name: str | None = None, jid: int | None = None) -> list[dict]:
    eng = get_engine(engine_name, purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"解析引擎 {eng.label} 未配置：{err}")

    out = []
    with telemetry.track_run("错题结构化+错因", eng.name, eng.label, eng.model_display(), total_items=len(cuts)) as run:
        for idx, c in enumerate(cuts, 1):
            run.advance(idx, eng.model_display())
            if jid is not None:
                jobs.update(jid, progress=idx - 1, total=len(cuts), message=f"正在结构化与分析错因 {idx}/{len(cuts)}")
            if not c.get("crop_rel_path"):
                continue
            crop_path = pdfutil.abs_path(c["crop_rel_path"])
            p = db.q1("SELECT upload_id FROM pages WHERE id=?", c["page_id"])
            u = db.q1("SELECT note FROM uploads WHERE id=?", p["upload_id"]) if p else None
            note = (u or {}).get("note") or ""
            t0 = time.time()
            res = eng.structure_and_diagnose(crop_path, cyc.get("subject") or "数学", note=note)
            item_dur = max(1, int((time.time() - t0) * 1000))
            usage = eng.last_usage or {}
            run.record_usage(usage, images=1)

            fig_rel = None
            if res.get("figure_bbox"):
                fig_dst = FILES_DIR / "cuts" / str(cyc["id"]) / f"fig_c{c['id']}.png"
                pdfutil.crop_bbox(crop_path, res["figure_bbox"], fig_dst, pad=6)
                fig_rel = pdfutil.rel(fig_dst)

            existing = db.q1("SELECT id FROM wrong_items WHERE cut_id=?", c["id"])
            data = {
                "cut_id": c["id"],
                "cycle_id": cyc["id"],
                "class_id": cyc["class_id"],
                "student_id": c.get("student_id"),
                "subject": cyc.get("subject") or "数学",
                "stem_text": res["stem_text"],
                "qtype": res["qtype"],
                "options": res.get("options") or [],
                "knowledge_points": res.get("knowledge_points") or [],
                "crop_rel_path": c["crop_rel_path"],
                "figure_rel_path": fig_rel,
                "handwritten_summary": res.get("handwritten_summary") or "",
                "correct_answer": res.get("correct_answer") or "",
                "error_tags": res.get("error_tags") or [],
                "error_analysis": res.get("error_analysis") or "",
                "teach_tip": res.get("teach_tip") or "",
                "status": "draft",
                "engine": eng.name,
                "model_name": str(usage.get("model") or eng.model_display()),
                "duration_ms": item_dur,
                "tokens_used": int(usage.get("total_tokens") or 0),
                "updated_at": db.now(),
            }
            if existing:
                db.update("wrong_items", existing["id"], data)
                wid = existing["id"]
            else:
                data["created_at"] = db.now()
                wid = db.insert("wrong_items", data)
            db.update("question_cuts", c["id"], {"structured_status": "done"})
            out.append(wrong_out(db.q1("SELECT * FROM wrong_items WHERE id=?", wid)))

    if jid is not None:
        jobs.update(jid, progress=len(cuts), total=len(cuts), message="错题结构化与错因分析完成")
    return out


@router.post("/cycles/{cyc_id}/structure-wrong")
def structure_wrong_cuts(cyc_id: int, body: dict = Body(default={})):
    cyc = db.q1("SELECT * FROM cycles WHERE id=?", cyc_id)
    if not cyc:
        raise HTTPException(404, "周期不存在")
    cut_ids = body.get("cut_ids")
    force = bool(body.get("force", False))
    engine = body.get("engine")

    if cut_ids:
        cuts = db.q(
            f"SELECT * FROM question_cuts WHERE cycle_id=? AND id IN ({','.join('?' * len(cut_ids))}) ORDER BY id",
            cyc_id,
            *[int(x) for x in cut_ids],
        )
    elif force:
        cuts = db.q("SELECT * FROM question_cuts WHERE cycle_id=? AND is_selected_wrong=1 ORDER BY id", cyc_id)
    else:
        cuts = db.q(
            "SELECT * FROM question_cuts WHERE cycle_id=? AND is_selected_wrong=1 AND structured_status!='done' ORDER BY id",
            cyc_id,
        )

    if not cuts:
        raise HTTPException(400, "请先在切题页勾选至少一道错题")

    if body.get("async"):
        jid = jobs.submit(
            "structure_wrong",
            "cycle",
            cyc_id,
            lambda j: {"count": len(_run_structure(cyc, cuts, engine, j))},
            total=len(cuts),
        )
        return {"job_id": jid}
    items = _run_structure(cyc, cuts, engine)
    return {"items": items, "count": len(items)}


@router.get("/wrong-items")
def list_wrong_items(
    cycle_id: int | None = None,
    class_id: int | None = None,
    student_id: int | None = None,
    status: str | None = None,
):
    where, args = ["1=1"], []
    for k, v in (("cycle_id", cycle_id), ("class_id", class_id), ("student_id", student_id), ("status", status)):
        if v is not None:
            where.append(f"{k}=?")
            args.append(v)
    return [wrong_out(r) for r in db.q(f"SELECT * FROM wrong_items WHERE {' AND '.join(where)} ORDER BY id DESC", *args)]


@router.patch("/wrong-items/{wid}")
def patch_wrong_item(wid: int, body: dict = Body(...)):
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        raise HTTPException(404, "错题记录不存在")
    allowed = {
        "stem_text",
        "qtype",
        "options",
        "knowledge_points",
        "handwritten_summary",
        "correct_answer",
        "solution_analysis",
        "error_tags",
        "error_analysis",
        "teach_tip",
        "status",
    }
    patch = {k: v for k, v in body.items() if k in allowed}
    patch["updated_at"] = db.now()
    db.update("wrong_items", wid, patch)
    return wrong_out(db.q1("SELECT * FROM wrong_items WHERE id=?", wid))


@router.post("/wrong-items/{wid}/reanalyze")
def reanalyze_wrong_item(wid: int, body: dict = Body(default={})):
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        raise HTTPException(404, "错题记录不存在")
    if not w.get("crop_rel_path"):
        raise HTTPException(400, "缺少错题裁剪图")
    eng = get_engine(body.get("engine"), purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"解析引擎 {eng.label} 未配置：{err}")
    with telemetry.track_run("单题AI重判", eng.name, eng.label, eng.model_display(), total_items=1) as run:
        t0 = time.time()
        res = eng.structure_and_diagnose(pdfutil.abs_path(w["crop_rel_path"]), w.get("subject") or "数学")
        item_dur = max(1, int((time.time() - t0) * 1000))
        usage = eng.last_usage or {}
        run.record_usage(usage, images=1)
    db.update(
        "wrong_items",
        wid,
        {
            "stem_text": res["stem_text"],
            "qtype": res["qtype"],
            "options": res.get("options") or [],
            "correct_answer": res.get("correct_answer") or "",
            "knowledge_points": res.get("knowledge_points") or [],
            "handwritten_summary": res.get("handwritten_summary") or "",
            "error_tags": res.get("error_tags") or [],
            "error_analysis": res.get("error_analysis") or "",
            "teach_tip": res.get("teach_tip") or "",
            "engine": eng.name,
            "model_name": str(usage.get("model") or eng.model_display()),
            "duration_ms": item_dur,
            "tokens_used": int(usage.get("total_tokens") or 0),
            "updated_at": db.now(),
        },
    )
    return wrong_out(db.q1("SELECT * FROM wrong_items WHERE id=?", wid))


@router.delete("/wrong-items/{wid}")
def delete_wrong_item(wid: int):
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        raise HTTPException(404, "错题记录不存在")
    if w.get("cut_id"):
        db.update("question_cuts", w["cut_id"], {"structured_status": "pending", "is_selected_wrong": 0})
    db.execute("DELETE FROM wrong_items WHERE id=?", wid)
    return {"ok": True}
