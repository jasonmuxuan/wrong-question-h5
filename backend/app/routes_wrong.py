"""错题结构化与错因分析接口（只对手动勾选的错题执行，不做作业批改打分）。"""
from __future__ import annotations

import io
import re
import time
import zipfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse

from . import db, export, figure_enhance, jobs, kpgraph, pdfutil, reports, telemetry, workqueue
from .config import FILES_DIR, load_settings
from .engines import get_engine
from .engines.base import EngineError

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
        "figure_orig_url": pdfutil.file_url(w.get("figure_orig_rel_path")),
        "figure_source": w.get("figure_source") or "",
    }


STRUCTURE_BUSY = "这批错题正在分析，请等这次完成"


def _parse_engine(engine_name: str | None):
    eng = get_engine(engine_name, purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"解析引擎 {eng.label} 未配置：{err}")
    return eng


def _structure_one(eng, run, cyc: dict, c: dict) -> dict:
    if not c.get("crop_rel_path"):
        raise EngineError("缺少题目裁剪图，请重新画框")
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

    with db.tx():  # 读归属和写错题要一气呵成，否则老师这时改归属会被盖掉
        cur = db.q1("SELECT student_id FROM question_cuts WHERE id=? AND crop_rel_path=?", c["id"], c["crop_rel_path"])
        if not cur:
            raise EngineError("分析期间这个题目框被删除或改动了，结果没有保存")

        existing = db.q1("SELECT id, figure_rel_path, figure_orig_rel_path FROM wrong_items WHERE cut_id=?", c["id"])
        prev_figs = (existing.get("figure_rel_path"), existing.get("figure_orig_rel_path")) if existing else (None, None)
        data = {
            "cut_id": c["id"],
            "cycle_id": cyc["id"],
            "class_id": cyc["class_id"],
            "student_id": cur["student_id"],  # 分析期间老师可能改过归属，以现在的为准
            "page_id": c["page_id"],
            "subject": res.get("subject") or cyc.get("subject") or "数学",
            "stem_text": res["stem_text"],
            "qtype": res["qtype"],
            "options": res.get("options") or [],
            "knowledge_points": res.get("knowledge_points") or [],
            "crop_rel_path": c["crop_rel_path"],
            "figure_rel_path": fig_rel,
            "figure_orig_rel_path": None,
            "figure_source": "",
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
            if kpgraph.edited_by_teacher(existing["id"]):
                data.pop("subject")
                data.pop("knowledge_points")
            db.update("wrong_items", existing["id"], data)
            wid = existing["id"]
        else:
            data["created_at"] = db.now()
            wid = db.insert("wrong_items", data)
        kpgraph.sync_item(wid, cross=res.get("cross_subject_kps") or [], subject_known=bool(res.get("subject")))
        db.update("question_cuts", c["id"], {"structured_status": "done"})
    protect = {p for p in (c.get("crop_rel_path"), fig_rel) if p}
    for old_p in prev_figs:
        _unlink_unreferenced_figure(old_p, protect)
    return wrong_out(db.q1("SELECT * FROM wrong_items WHERE id=?", wid))


def _run_structure(cyc: dict, cuts: list[dict], engine_name: str | None = None) -> tuple[list[dict], list[str]]:
    """逐题结构化。单题失败不影响其余题；全部失败才抛错。返回（错题，失败原因）。"""
    eng = _parse_engine(engine_name)
    out: list[dict] = []
    errors: list[str] = []
    with telemetry.track_run("错题结构化+错因", eng.name, eng.label, eng.model_display(), total_items=len(cuts)) as run:
        for idx, c in enumerate(cuts, 1):
            run.advance(idx, eng.model_display())
            try:
                out.append(_structure_one(eng, run, cyc, c))
            except Exception as e:  # noqa: BLE001
                errors.append(f"第 {c['seq_no']} 题：{str(e)[:200] or type(e).__name__}")
        if errors and not out:
            raise EngineError(f"错题分析失败，{errors[0]}")
        if errors:
            run.error = f"{len(errors)} 题失败，{errors[0]}"

    return out, errors


def _structure_unit(unit: dict, job: dict, eng, run) -> dict:
    c, cyc = db.q1("SELECT * FROM question_cuts WHERE id=?", unit["ref_id"]), db.q1("SELECT * FROM cycles WHERE id=?", job["ref_id"])
    if not c or not cyc:
        raise EngineError("这个题目框已被删除")
    _structure_one(eng, run, cyc, c)
    return {"count": 1}


def _structure_finish(job: dict, units: list[dict]) -> tuple[dict, str]:
    bad = [u for u in units if u["status"] == "failed"]
    return (
        {"count": sum(u["status"] == "done" for u in units), "failed": len(bad), "error": f"第 {bad[0]['page_no']} 题：{bad[0]['error']}" if bad else ""},
        "错题分析完成",
    )


workqueue.HANDLERS["structure_wrong"] = workqueue.Handler("parse", "错题结构化+错因", _structure_unit, _structure_finish)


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
        if db.q1("SELECT id FROM question_cuts WHERE cycle_id=? AND is_selected_wrong=1", cyc_id):
            raise HTTPException(400, "已勾选的错题都分析过了，没有需要处理的题")
        raise HTTPException(400, "请先在切题页勾选至少一道错题")

    eng = _parse_engine(engine)
    key = f"structure:{cyc_id}"
    try:
        with jobs.exclusive(key, STRUCTURE_BUSY):
            if body.get("async"):
                units = [{"group_key": f"cuts:{cyc_id}", "title": cyc["title"], "ref_id": c["id"], "page_no": c["seq_no"]} for c in cuts]
                return {"job_id": workqueue.submit("structure_wrong", "cycle", cyc_id, units, eng.name, unique_msg=STRUCTURE_BUSY)}
            if workqueue.open_job("structure_wrong", cyc_id):
                raise jobs.Busy(STRUCTURE_BUSY)
            items, errors = _run_structure(cyc, cuts, engine)
    except jobs.Busy as e:
        raise HTTPException(409, str(e)) from e
    except EngineError as e:
        raise HTTPException(502, str(e)) from e
    return {"items": items, "count": len(items), "failed": len(errors), "error": errors[0] if errors else ""}


def _safe_filename(name: str, fallback: str = "未命名") -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (name or "").strip()).strip(" .")
    return (s or fallback)[:60]


def _cycle_wrongs_for_export(cyc_id: int, student: str = "") -> tuple[dict, list[dict]]:
    cyc = db.q1("SELECT * FROM cycles WHERE id=?", cyc_id)
    if not cyc:
        raise HTTPException(404, "周期不存在")
    cls = db.q1("SELECT name FROM classes WHERE id=?", cyc["class_id"])
    cyc_out = {**cyc, "class_name": cls["name"] if cls else ""}
    rows = [wrong_out(r) for r in db.q("SELECT * FROM wrong_items WHERE cycle_id=? ORDER BY student_id, id", cyc_id)]
    st_filter = (student or "").strip()
    if st_filter and st_filter != "__ALL__":
        rows = [w for w in rows if ((w.get("student_name") or "").strip() or "未指定学生") == st_filter]
    return cyc_out, rows


def _content_disposition(filename: str) -> dict[str, str]:
    encoded = quote(filename)
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"}


@router.get("/cycles/{cyc_id}/wrong-items/export.html", response_class=HTMLResponse)
def export_cycle_wrong_html(
    cyc_id: int,
    group_mode: str = "by_student",
    student: str = "",
    teacher: int = 0,
    download: int = 0,
):
    cyc, wrongs = _cycle_wrongs_for_export(cyc_id, student=student)
    if not wrongs:
        raise HTTPException(404, "当前筛选下暂无已结构化的错题")
    st_title = "" if (not student or student == "__ALL__") else student.strip()
    html_text = export.render_wrong_items_html(
        cycle=cyc,
        wrongs=wrongs,
        group_mode=group_mode,
        teacher_default=bool(teacher),
        student_title=st_title,
    )
    headers = {}
    if download:
        fname = f"{_safe_filename(cyc.get('title') or '错题重排')}{f'_{_safe_filename(st_title)}' if st_title else ''}.html"
        headers = _content_disposition(fname)
    return HTMLResponse(html_text, headers=headers)


@router.get("/cycles/{cyc_id}/wrong-items/mistake-report.html", response_class=HTMLResponse)
def export_cycle_mistake_report_html(
    cyc_id: int,
    student: str = "",
    download: int = 0,
):
    cyc, wrongs = _cycle_wrongs_for_export(cyc_id, student=student)
    if not wrongs:
        raise HTTPException(404, "当前筛选下暂无已结构化的错题")
    items = [{"included": True, "wrong_item": w} for w in wrongs]
    st_title = "" if (not student or student == "__ALL__") else student.strip()
    handout_meta = {
        "title": f"{cyc.get('title') or '本周错题'}{f' · {st_title}' if st_title else ''}",
        "class_name": cyc.get("class_name") or "",
        "cycle_title": cyc.get("title") or "",
    }
    html_text = reports.render_mistake_analysis_report(handout_meta, items, cycle=cyc)
    headers = {}
    if download:
        fname = f"{_safe_filename(cyc.get('title') or '错题分析报告')}{f'_{_safe_filename(st_title)}' if st_title else ''}_错题分析报告.html"
        headers = _content_disposition(fname)
    return HTMLResponse(html_text, headers=headers)


@router.get("/cycles/{cyc_id}/wrong-items/export-by-student.zip")
def export_cycle_wrong_by_student_zip(cyc_id: int, student: str = ""):
    cyc, wrongs = _cycle_wrongs_for_export(cyc_id, student=student)
    if not wrongs:
        raise HTTPException(404, "当前筛选下暂无已结构化的错题")

    by_stu: dict[str, list[dict]] = defaultdict(list)
    for w in wrongs:
        sn = (w.get("student_name") or "").strip() or "未指定学生"
        by_stu[sn].append(w)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if len(by_stu) > 1 or not student or student == "__ALL__":
            all_html = export.render_wrong_items_html(cycle=cyc, wrongs=wrongs, group_mode="by_student", teacher_default=False)
            zf.writestr("00_全部学生_错题重排练习（可打印PDF）.html", all_html.encode("utf-8"))
            all_items = [{"included": True, "wrong_item": w} for w in wrongs]
            all_rep = reports.render_mistake_analysis_report(
                {"title": cyc.get("title") or "本周错题", "class_name": cyc.get("class_name") or "", "cycle_title": cyc.get("title") or ""},
                all_items,
                cycle=cyc,
            )
            zf.writestr("00_全部学生_错题分析报告.html", all_rep.encode("utf-8"))

        for sn, group in by_stu.items():
            folder = _safe_filename(sn, "未指定学生")
            stu_html = export.render_wrong_items_html(
                cycle=cyc, wrongs=group, group_mode="flat", teacher_default=False, student_title=sn
            )
            zf.writestr(f"{folder}/{folder}_错题重排练习（可打印PDF）.html", stu_html.encode("utf-8"))
            stu_rep = reports.render_mistake_analysis_report(
                {"title": f"{cyc.get('title') or '本周错题'} · {sn}", "class_name": cyc.get("class_name") or "", "cycle_title": cyc.get("title") or ""},
                [{"included": True, "wrong_item": w} for w in group],
                cycle=cyc,
            )
            zf.writestr(f"{folder}/{folder}_错题分析报告.html", stu_rep.encode("utf-8"))

            for idx, w in enumerate(group, 1):
                rel = w.get("crop_rel_path")
                if not rel:
                    continue
                img_path = pdfutil.abs_path(rel)
                if not img_path.is_file():
                    continue
                qtype = _safe_filename(w.get("qtype") or "错题", "错题")
                kp = _safe_filename((w.get("knowledge_points") or [""])[0] or "", "原题")
                ext = img_path.suffix.lower() or ".png"
                zf.write(img_path, arcname=f"{folder}/原题截图/{idx:02d}_{qtype}_{kp}{ext}")

    buf.seek(0)
    st_suffix = f"_{_safe_filename(student)}" if student and student != "__ALL__" else "_按学生分类"
    zip_name = f"{_safe_filename(cyc.get('title') or '本周错题')}{st_suffix}.zip"
    return StreamingResponse(buf, media_type="application/zip", headers=_content_disposition(zip_name))


@router.get("/wrong-items")
def list_wrong_items(
    cycle_id: int | None = None,
    class_id: int | None = None,
    student_id: int | None = None,
    status: str | None = None,
    ids: str | None = None,
):
    where, args = ["1=1"], []
    if ids is not None:
        try:
            id_list = [int(x) for x in ids.split(",") if x.strip()]
        except ValueError:
            id_list = None
        if id_list is None or any(not 0 < x < 2**63 for x in id_list):
            raise HTTPException(400, "ids 应为逗号分隔的错题编号")
        where.append(f"id IN ({','.join('?' * len(id_list))})")
        args += id_list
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
    if "knowledge_points" in patch and patch["knowledge_points"] != w.get("knowledge_points"):
        kpgraph.sync_item(wid, source="manual")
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
    keep = kpgraph.edited_by_teacher(wid)
    subject = None if keep else res.get("subject")
    db.update(
        "wrong_items",
        wid,
        {
            **({"subject": subject} if subject else {}),
            "stem_text": res["stem_text"],
            "qtype": res["qtype"],
            "options": res.get("options") or [],
            "correct_answer": res.get("correct_answer") or "",
            "knowledge_points": w.get("knowledge_points") if keep else res.get("knowledge_points") or [],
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
    kpgraph.sync_item(wid, cross=res.get("cross_subject_kps") or [], subject_known=bool(subject))
    return wrong_out(db.q1("SELECT * FROM wrong_items WHERE id=?", wid))


def _unlink_unreferenced_figure(rel_path: str | None, protect_paths: set[str]) -> None:
    if not rel_path or rel_path in protect_paths:
        return
    ref = db.q1(
        "SELECT id FROM wrong_items WHERE figure_rel_path=? OR figure_orig_rel_path=? LIMIT 1",
        rel_path,
        rel_path,
    )
    if not ref:
        try:
            p = pdfutil.abs_path(rel_path)
            if p.is_file():
                p.unlink()
        except Exception:  # noqa: BLE001
            pass


def _delete_wrong_item_row(w: dict) -> None:
    with db.tx():
        if w.get("cut_id"):
            db.update("question_cuts", w["cut_id"], {"structured_status": "pending", "is_selected_wrong": 0})
        db.execute("DELETE FROM wrong_items WHERE id=?", w["id"])
    protect = {p for p in (w.get("crop_rel_path"),) if p}
    _unlink_unreferenced_figure(w.get("figure_rel_path"), protect)
    _unlink_unreferenced_figure(w.get("figure_orig_rel_path"), protect)


@router.post("/wrong-items/{wid}/figure/enhance")
def enhance_wrong_item_figure(wid: int, body: dict = Body(default={})):
    s = load_settings()
    fe_conf = s.get("figure_enhance") or {}
    mode = str(body.get("mode") or fe_conf.get("mode") or "ai_svg").strip()
    if mode not in ("ai_svg", "ai_image", "local_clean"):
        raise HTTPException(400, f"不支持的配图增强模式：{mode}")
    instruction = str(body.get("instruction") or "").strip()[:500]
    svg_engine = str(body.get("svg_engine") or "").strip() or None

    dst_path: Path | None = None
    committed = False
    try:
        with jobs.exclusive(f"fig:{wid}", "这道题正在重绘/增强配图，请稍候"):
            w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
            if not w:
                raise HTTPException(404, "错题记录不存在")

            # 始终优先从最初原配图出发（若原题未截出配图则从整题裁剪图提取），避免反复增强累积失真
            src_rel = None
            if w.get("figure_orig_rel_path") and pdfutil.abs_path(w["figure_orig_rel_path"]).is_file():
                src_rel = w["figure_orig_rel_path"]
            elif not w.get("figure_source") and w.get("figure_rel_path") and pdfutil.abs_path(w["figure_rel_path"]).is_file():
                src_rel = w["figure_rel_path"]
            elif w.get("figure_rel_path") and pdfutil.abs_path(w["figure_rel_path"]).is_file():
                src_rel = w["figure_rel_path"]
            elif w.get("crop_rel_path") and pdfutil.abs_path(w["crop_rel_path"]).is_file():
                src_rel = w["crop_rel_path"]
            if not src_rel:
                raise HTTPException(400, "缺少可用的题目图片或配图，无法重绘增强")

            src_path = pdfutil.abs_path(src_rel)
            ts = int(time.time() * 1000)
            dst_path = FILES_DIR / "cuts" / str(w["cycle_id"]) / f"fig_w{wid}_{mode}_{ts}.png"

            if mode == "local_clean":
                meta = figure_enhance.enhance_local_clean(src_path, dst_path)
            elif mode == "ai_svg":
                with telemetry.track_run("配图AI矢量重绘", svg_engine or "auto", "配图AI矢量重绘", "auto", total_items=1) as run:
                    meta = figure_enhance.enhance_ai_svg(
                        src_path,
                        dst_path,
                        stem_text=w.get("stem_text") or "",
                        subject=w.get("subject") or "数学",
                        instruction=instruction,
                        svg_engine=svg_engine,
                    )
                    run.engine = meta["engine"]
                    run.engine_label = meta["engine_label"]
                    run.model = meta["model"]
                    run.record_usage(meta.get("usage") or {}, images=1)
            else:
                with telemetry.track_run("配图AI生图重绘", "figure_image", "配图AI生图重绘", fe_conf.get("image_model") or "image", total_items=1) as run:
                    meta = figure_enhance.enhance_ai_image(
                        src_path,
                        dst_path,
                        stem_text=w.get("stem_text") or "",
                        subject=w.get("subject") or "数学",
                        instruction=instruction,
                    )
                    run.engine = meta["engine"]
                    run.engine_label = meta["engine_label"]
                    run.model = meta["model"]
                    run.record_usage(meta.get("usage") or {}, images=1)

            new_rel = pdfutil.rel(dst_path)
            with db.tx():
                cur = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
                if not cur:
                    raise HTTPException(404, "错题记录在重绘期间已被删除")
                orig_rel = cur.get("figure_orig_rel_path")
                if not orig_rel and not cur.get("figure_source") and cur.get("figure_rel_path"):
                    orig_rel = cur["figure_rel_path"]
                prev_fig = cur.get("figure_rel_path")
                db.update(
                    "wrong_items",
                    wid,
                    {
                        "figure_rel_path": new_rel,
                        "figure_orig_rel_path": orig_rel,
                        "figure_source": mode,
                        "updated_at": db.now(),
                    },
                )
            committed = True
            protect = {p for p in (orig_rel, cur.get("crop_rel_path"), new_rel) if p}
            _unlink_unreferenced_figure(prev_fig, protect)
    except jobs.Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    except EngineError as exc:
        msg = str(exc)
        status_code = 400 if any(k in msg for k in ("未配置", "尚未填写", "尚未配置", "不是视觉对话大模型")) else 502
        raise HTTPException(status_code, msg) from exc
    finally:
        if dst_path and not committed:
            try:
                dst_path.unlink(missing_ok=True)
            except OSError:
                pass

    return {
        "item": wrong_out(db.q1("SELECT * FROM wrong_items WHERE id=?", wid)),
        "meta": {k: v for k, v in meta.items() if k != "usage"},
    }


@router.post("/wrong-items/{wid}/figure/restore")
def restore_wrong_item_figure(wid: int):
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        raise HTTPException(404, "错题记录不存在")
    try:
        with jobs.exclusive(f"fig:{wid}", "这道题正在重绘/增强配图，请稍候"):
            with db.tx():
                cur = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
                if not cur:
                    raise HTTPException(404, "错题记录不存在")
                if not cur.get("figure_source") and not cur.get("figure_orig_rel_path"):
                    return {"item": wrong_out(cur), "restored": False}
                prev_fig = cur.get("figure_rel_path")
                orig_rel = cur.get("figure_orig_rel_path")
                db.update(
                    "wrong_items",
                    wid,
                    {
                        "figure_rel_path": orig_rel,
                        "figure_orig_rel_path": None,
                        "figure_source": "",
                        "updated_at": db.now(),
                    },
                )
            protect = {p for p in (orig_rel, cur.get("crop_rel_path")) if p}
            _unlink_unreferenced_figure(prev_fig, protect)
    except jobs.Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"item": wrong_out(db.q1("SELECT * FROM wrong_items WHERE id=?", wid)), "restored": True}


@router.delete("/wrong-items/{wid}")
def delete_wrong_item(wid: int):
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        raise HTTPException(404, "错题记录不存在")
    _delete_wrong_item_row(w)
    return {"ok": True}


@router.post("/wrong-items/batch-delete")
def batch_delete_wrong_items(body: dict = Body(...)):
    raw_ids = body.get("ids")
    if not isinstance(raw_ids, list):
        raise HTTPException(400, "ids 应为错题编号列表")
    ids: list[int] = []
    for x in raw_ids:
        if isinstance(x, bool) or isinstance(x, float):
            raise HTTPException(400, "ids 必须为正整数错题编号")
        try:
            v = int(x)
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, "ids 必须为正整数错题编号") from exc
        if not 0 < v < 2**63:
            raise HTTPException(400, "ids 必须为正整数错题编号")
        if v not in ids:
            ids.append(v)
    if not ids:
        raise HTTPException(400, "请先选择要删除的错题")
    deleted: list[int] = []
    for wid in ids:
        w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
        if not w:
            continue
        _delete_wrong_item_row(w)
        deleted.append(wid)
    return {"ok": True, "deleted": deleted, "deleted_count": len(deleted)}
