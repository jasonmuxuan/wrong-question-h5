"""班级、学生、周期汇总、三端 H5 采集入口、只切题与手动勾选错题。"""
from __future__ import annotations

import secrets
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile

from . import db, jobs, pdfutil, telemetry
from .config import FILES_DIR, load_settings
from .engines import get_engine

router = APIRouter(prefix="/api")


def _cls(cid: int) -> dict:
    c = db.q1("SELECT * FROM classes WHERE id=?", cid)
    if not c:
        raise HTTPException(404, "班级不存在")
    return c


def _cycle(cyc_id: int) -> dict:
    c = db.q1("SELECT * FROM cycles WHERE id=?", cyc_id)
    if not c:
        raise HTTPException(404, "周期不存在")
    return c


def _page(pid: int) -> dict:
    p = db.q1("SELECT * FROM pages WHERE id=?", pid)
    if not p:
        raise HTTPException(404, "页面不存在")
    return p


def _cut(cut_id: int) -> dict:
    c = db.q1("SELECT * FROM question_cuts WHERE id=?", cut_id)
    if not c:
        raise HTTPException(404, "切题框不存在")
    return c


def cycle_out(c: dict) -> dict:
    cls = db.q1("SELECT name, grade FROM classes WHERE id=?", c["class_id"]) or {}
    counts = db.q1(
        """SELECT
             (SELECT COUNT(*) FROM uploads WHERE cycle_id=?) uploads_count,
             (SELECT COUNT(*) FROM pages WHERE cycle_id=?) pages_count,
             (SELECT COUNT(*) FROM pages WHERE cycle_id=? AND cut_status='done') cut_pages_count,
             (SELECT COUNT(*) FROM question_cuts WHERE cycle_id=?) total_cuts,
             (SELECT COUNT(*) FROM question_cuts WHERE cycle_id=? AND is_selected_wrong=1) selected_wrong_cuts,
             (SELECT COUNT(*) FROM wrong_items WHERE cycle_id=?) wrong_items_count""",
        *([c["id"]] * 6),
    )
    return {
        **c,
        "book_ids": [int(x) for x in (c.get("book_ids") or [])],
        "class_name": cls.get("name", ""),
        "grade": cls.get("grade", ""),
        "counts": counts,
    }


def cut_out(c: dict) -> dict:
    st = db.q1("SELECT name FROM students WHERE id=?", c["student_id"]) if c.get("student_id") else None
    wi = db.q1("SELECT id, status FROM wrong_items WHERE cut_id=?", c["id"])
    return {
        **c,
        "is_selected_wrong": bool(c.get("is_selected_wrong")),
        "crop_url": pdfutil.file_url(c.get("crop_rel_path")),
        "student_name": st["name"] if st else "未指定学生",
        "wrong_item_id": wi["id"] if wi else None,
        "wrong_item_status": wi["status"] if wi else None,
    }


def page_out(p: dict) -> dict:
    u = db.q1("SELECT uploader_name, note, original_name FROM uploads WHERE id=?", p["upload_id"]) or {}
    st = db.q1("SELECT name FROM students WHERE id=?", p["student_id"]) if p.get("student_id") else None
    cuts = [cut_out(c) for c in db.q("SELECT * FROM question_cuts WHERE page_id=? ORDER BY seq_no, id", p["id"])]
    return {
        **p,
        "url": pdfutil.file_url(p.get("rel_path")),
        "student_name": st["name"] if st else (u.get("uploader_name") or "未指定学生"),
        "note": u.get("note") or "",
        "original_name": u.get("original_name") or "",
        "cuts": cuts,
    }


# ───────────── 班级 & 学生 ─────────────

@router.get("/classes")
def list_classes():
    out = []
    for c in db.q("SELECT * FROM classes ORDER BY id DESC"):
        sc = db.q1("SELECT COUNT(*) n FROM students WHERE class_id=?", c["id"])["n"]
        out.append({**c, "auto_trigger": bool(c.get("auto_trigger")), "student_count": sc})
    return out


@router.post("/classes")
def create_class(body: dict = Body(...)):
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "请输入班级名称")
    cid = db.insert(
        "classes",
        {
            "name": name,
            "grade": str(body.get("grade") or "").strip(),
            "subject": str(body.get("subject") or "数学").strip(),
            "schedule_weekday": int(body.get("schedule_weekday") if body.get("schedule_weekday") is not None else 4),
            "schedule_time": str(body.get("schedule_time") or "20:00"),
            "auto_trigger": int(bool(body.get("auto_trigger", True))),
            "created_at": db.now(),
        },
    )
    return db.q1("SELECT * FROM classes WHERE id=?", cid)


@router.patch("/classes/{cid}")
def update_class(cid: int, body: dict = Body(...)):
    _cls(cid)
    allowed = {"name", "grade", "subject", "schedule_weekday", "schedule_time", "auto_trigger"}
    patch = {k: v for k, v in body.items() if k in allowed}
    if "auto_trigger" in patch:
        patch["auto_trigger"] = int(bool(patch["auto_trigger"]))
    db.update("classes", cid, patch)
    return db.q1("SELECT * FROM classes WHERE id=?", cid)


@router.delete("/classes/{cid}")
def delete_class(cid: int):
    _cls(cid)
    db.execute("DELETE FROM students WHERE class_id=?", cid)
    db.execute("DELETE FROM classes WHERE id=?", cid)
    return {"ok": True}


@router.get("/students")
def list_students(class_id: int | None = None):
    if class_id:
        return db.q("SELECT * FROM students WHERE class_id=? ORDER BY id", class_id)
    return db.q("SELECT s.*, c.name class_name FROM students s LEFT JOIN classes c ON c.id=s.class_id ORDER BY s.id DESC")


@router.post("/students")
def create_student(body: dict = Body(...)):
    name = str(body.get("name") or "").strip()
    class_id = body.get("class_id")
    if not name or not class_id:
        raise HTTPException(400, "需要学生姓名和所属班级")
    _cls(int(class_id))
    sid = db.insert("students", {"name": name, "class_id": int(class_id), "note": str(body.get("note") or ""), "created_at": db.now()})
    return db.q1("SELECT * FROM students WHERE id=?", sid)


@router.post("/students/bulk")
def bulk_students(body: dict = Body(...)):
    class_id = int(body.get("class_id") or 0)
    _cls(class_id)
    names = body.get("names") or [x.strip() for x in str(body.get("text") or "").splitlines() if x.strip()]
    existing = {r["name"] for r in db.q("SELECT name FROM students WHERE class_id=?", class_id)}
    created = []
    for n in names:
        n = str(n).strip()
        if not n or n in existing:
            continue
        existing.add(n)
        sid = db.insert("students", {"name": n, "class_id": class_id, "note": "", "created_at": db.now()})
        created.append(db.q1("SELECT * FROM students WHERE id=?", sid))
    return created


@router.delete("/students/{sid}")
def delete_student(sid: int):
    db.execute("DELETE FROM students WHERE id=?", sid)
    return {"ok": True}


# ───────────── 周期 & 采集链接 ─────────────

@router.get("/cycles")
def list_cycles(class_id: int | None = None):
    if class_id:
        rows = db.q("SELECT * FROM cycles WHERE class_id=? ORDER BY id DESC", class_id)
    else:
        rows = db.q("SELECT * FROM cycles ORDER BY id DESC")
    return [cycle_out(c) for c in rows]


@router.post("/cycles")
def create_cycle(body: dict = Body(...)):
    class_id = int(body.get("class_id") or 0)
    cls = _cls(class_id)
    today = datetime.now().date()
    monday = today - timedelta(days=today.weekday())
    friday = monday + timedelta(days=4)
    title = str(body.get("title") or f"{today.year}年第{today.isocalendar().week}周错题收集").strip()
    cyc_id = db.insert(
        "cycles",
        {
            "title": title,
            "class_id": class_id,
            "subject": str(body.get("subject") or cls.get("subject") or "数学"),
            "start_date": str(body.get("start_date") or monday.isoformat()),
            "end_date": str(body.get("end_date") or (monday + timedelta(days=6)).isoformat()),
            "trigger_at": str(body.get("trigger_at") or f"{friday.isoformat()}T{cls.get('schedule_time') or '20:00'}"),
            "auto_trigger": int(bool(body.get("auto_trigger", True))),
            "book_ids": [int(x) for x in (body.get("book_ids") or [])],
            "status": "collecting",
            "created_at": db.now(),
        },
    )
    return cycle_out(_cycle(cyc_id))


@router.get("/cycles/{cyc_id}")
def get_cycle(cyc_id: int):
    return cycle_out(_cycle(cyc_id))


@router.patch("/cycles/{cyc_id}")
def update_cycle(cyc_id: int, body: dict = Body(...)):
    _cycle(cyc_id)
    allowed = {"title", "subject", "start_date", "end_date", "trigger_at", "auto_trigger", "status", "book_ids"}
    patch = {k: v for k, v in body.items() if k in allowed}
    if "auto_trigger" in patch:
        patch["auto_trigger"] = int(bool(patch["auto_trigger"]))
    if "book_ids" in patch:
        patch["book_ids"] = list(dict.fromkeys(int(x) for x in (patch["book_ids"] or [])))
    db.update("cycles", cyc_id, patch)
    return cycle_out(_cycle(cyc_id))


@router.delete("/cycles/{cyc_id}")
def delete_cycle(cyc_id: int):
    _cycle(cyc_id)
    for t in ("wrong_items", "question_cuts", "pages", "uploads", "collect_links"):
        db.execute(f"DELETE FROM {t} WHERE cycle_id=?", cyc_id)
    db.execute("DELETE FROM cycles WHERE id=?", cyc_id)
    shutil.rmtree(FILES_DIR / "pages" / str(cyc_id), ignore_errors=True)
    shutil.rmtree(FILES_DIR / "cuts" / str(cyc_id), ignore_errors=True)
    return {"ok": True}


@router.get("/collect-links")
def list_collect_links(cycle_id: int | None = None):
    if cycle_id:
        return db.q("SELECT * FROM collect_links WHERE cycle_id=? ORDER BY id DESC", cycle_id)
    return db.q("SELECT * FROM collect_links ORDER BY id DESC")


@router.post("/collect-links")
def create_collect_link(body: dict = Body(...)):
    cyc_id = int(body.get("cycle_id") or 0)
    cyc = _cycle(cyc_id)
    role = str(body.get("role") or "any")
    if role not in ("parent", "student", "teacher", "any"):
        role = "any"
    token = secrets.token_urlsafe(8)
    exp = (datetime.now() + timedelta(days=int(body.get("days") or 30))).isoformat(timespec="seconds")
    lid = db.insert(
        "collect_links",
        {
            "token": token,
            "class_id": cyc["class_id"],
            "cycle_id": cyc_id,
            "role": role,
            "label": str(body.get("label") or f"{cyc['title']} 采集码"),
            "active": 1,
            "expires_at": exp,
            "created_at": db.now(),
        },
    )
    return db.q1("SELECT * FROM collect_links WHERE id=?", lid)


# ───────────── 三端上传实现（图片 / PDF 拆页） ─────────────

def _ingest_files(
    cyc: dict,
    files: list[UploadFile],
    student_id: int | None,
    student_name: str,
    uploader_role: str,
    uploader_name: str,
    note: str,
    direct_wrong: bool = False,
) -> dict:
    if uploader_role not in ("parent", "student", "teacher"):
        uploader_role = "student"
    if not student_id and student_name.strip():
        st = db.q1("SELECT id FROM students WHERE class_id=? AND name=?", cyc["class_id"], student_name.strip())
        if st:
            student_id = st["id"]
        else:
            student_id = db.insert(
                "students",
                {"name": student_name.strip(), "class_id": cyc["class_id"], "note": "H5上传自动建档", "created_at": db.now()},
            )

    dpi = int(load_settings().get("render_dpi", 160))
    created_pages = []
    skipped = []
    for f in files:
        fname = f.filename or "upload.png"
        ext = Path(fname).suffix.lower()
        if ext not in pdfutil.IMAGE_EXT and ext != ".pdf":
            skipped.append({"name": fname, "reason": "仅支持图片或 PDF"})
            continue

        with tempfile.NamedTemporaryFile(dir=FILES_DIR / "uploads", delete=False, suffix=ext) as tmp:
            shutil.copyfileobj(f.file, tmp, length=4 << 20)
            tmp_path = Path(tmp.name)

        sha = pdfutil.sha256_file(tmp_path)
        dst_raw = FILES_DIR / "uploads" / f"{sha[:16]}{ext}"
        if not dst_raw.exists():
            tmp_path.replace(dst_raw)
        else:
            tmp_path.unlink(missing_ok=True)

        kind = "pdf" if ext == ".pdf" else "image"
        pcount = pdfutil.pdf_page_count(dst_raw) if kind == "pdf" else 1
        uid = db.insert(
            "uploads",
            {
                "cycle_id": cyc["id"],
                "class_id": cyc["class_id"],
                "student_id": student_id,
                "uploader_role": uploader_role,
                "uploader_name": uploader_name or student_name or uploader_role,
                "note": note,
                "original_name": fname,
                "rel_path": pdfutil.rel(dst_raw),
                "sha256": sha,
                "kind": kind,
                "page_count": pcount,
                "status": "split",
                "created_at": db.now(),
            },
        )

        page_dir = FILES_DIR / "pages" / str(cyc["id"])
        for pno in range(1, pcount + 1):
            pimg = page_dir / f"u{uid}_p{pno}.png"
            if kind == "pdf":
                w, h = pdfutil.render_pdf_page(dst_raw, pno - 1, pimg, dpi=dpi)
            else:
                w, h = pdfutil.normalize_image(dst_raw, pimg)
            pid = db.insert(
                "pages",
                {
                    "upload_id": uid,
                    "cycle_id": cyc["id"],
                    "student_id": student_id,
                    "uploader_role": uploader_role,
                    "source_page": pno,
                    "rel_path": pdfutil.rel(pimg),
                    "width": w,
                    "height": h,
                    "rotation": 0,
                    "cut_status": "done" if direct_wrong else "pending",
                    "cut_engine": "manual" if direct_wrong else "",
                    "created_at": db.now(),
                },
            )
            # 若上传人直接勾选「单图即单道错题」，免切题直接生成 1 个已勾选的错题框
            if direct_wrong:
                crop_path = FILES_DIR / "cuts" / str(cyc["id"]) / f"p{pid}_c1.png"
                pdfutil.crop_bbox(pimg, [15, 15, 985, 985], crop_path)
                db.insert(
                    "question_cuts",
                    {
                        "page_id": pid,
                        "cycle_id": cyc["id"],
                        "student_id": student_id,
                        "seq_no": 1,
                        "bbox": [15.0, 15.0, 985.0, 985.0],
                        "crop_rel_path": pdfutil.rel(crop_path),
                        "preview_text": note[:40] if note else "整图单道错题（直接采集）",
                        "is_selected_wrong": 1,
                        "structured_status": "pending",
                        "created_at": db.now(),
                    },
                )
            created_pages.append(page_out(_page(pid)))
    return {"pages": created_pages, "skipped": skipped}


@router.get("/h5/{token}")
def h5_info(token: str):
    link = db.q1("SELECT * FROM collect_links WHERE token=? AND active=1", token)
    if not link:
        raise HTTPException(404, "采集链接无效或已停用")
    if link.get("expires_at") and link["expires_at"] < db.now():
        raise HTTPException(410, "采集链接已过期")
    cyc = _cycle(link["cycle_id"])
    cls = _cls(link["class_id"])
    students = db.q("SELECT id, name FROM students WHERE class_id=? ORDER BY id", cls["id"])
    recent = db.q(
        "SELECT u.id, u.uploader_role, u.uploader_name, u.note, u.original_name, u.created_at, s.name student_name "
        "FROM uploads u LEFT JOIN students s ON s.id=u.student_id WHERE u.cycle_id=? ORDER BY u.id DESC LIMIT 12",
        cyc["id"],
    )
    return {
        "token": token,
        "role_lock": link["role"],
        "class": cls,
        "cycle": cycle_out(cyc),
        "students": students,
        "recent_uploads": recent,
    }


@router.post("/h5/{token}/uploads")
def h5_upload(
    token: str,
    files: list[UploadFile] = File(...),
    student_id: int | None = Form(None),
    student_name: str = Form(""),
    uploader_role: str = Form("student"),
    uploader_name: str = Form(""),
    note: str = Form(""),
    direct_wrong: bool = Form(False),
):
    link = db.q1("SELECT * FROM collect_links WHERE token=? AND active=1", token)
    if not link:
        raise HTTPException(404, "采集链接无效或已停用")
    cyc = _cycle(link["cycle_id"])
    return _ingest_files(cyc, files, student_id, student_name, uploader_role, uploader_name, note, direct_wrong)


@router.post("/cycles/{cyc_id}/uploads")
def cycle_upload(
    cyc_id: int,
    files: list[UploadFile] = File(...),
    student_id: int | None = Form(None),
    student_name: str = Form(""),
    uploader_role: str = Form("teacher"),
    uploader_name: str = Form(""),
    note: str = Form(""),
    direct_wrong: bool = Form(False),
):
    cyc = _cycle(cyc_id)
    return _ingest_files(cyc, files, student_id, student_name, uploader_role, uploader_name, note, direct_wrong)


@router.get("/cycles/{cyc_id}/pages")
def list_cycle_pages(cyc_id: int):
    _cycle(cyc_id)
    return [page_out(p) for p in db.q("SELECT * FROM pages WHERE cycle_id=? ORDER BY id DESC", cyc_id)]


@router.patch("/pages/{pid}")
def patch_page(pid: int, body: dict = Body(...)):
    p = _page(pid)
    if "rotation" in body and int(body["rotation"]) in (90, 180, 270):
        deg = int(body["rotation"])
        w, h = pdfutil.rotate_image(pdfutil.abs_path(p["rel_path"]), deg)
        db.update("pages", pid, {"rotation": (p["rotation"] + deg) % 360, "width": w, "height": h})
    if "student_id" in body:
        sid = int(body["student_id"]) if body["student_id"] else None
        db.update("pages", pid, {"student_id": sid})
        db.execute("UPDATE question_cuts SET student_id=? WHERE page_id=?", sid, pid)
    return page_out(_page(pid))


@router.delete("/pages/{pid}")
def delete_page(pid: int):
    _page(pid)
    db.execute("DELETE FROM question_cuts WHERE page_id=?", pid)
    db.execute("DELETE FROM pages WHERE id=?", pid)
    return {"ok": True}


# ───────────── 只切题 & 手动选错 ─────────────

def run_cut_for_pages(cyc: dict, page_rows: list[dict], engine_name: str | None = None, jid: int | None = None) -> dict:
    eng = get_engine(engine_name, purpose="cut")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"切题引擎 {eng.label} 未配置：{err}")

    cut_dir = FILES_DIR / "cuts" / str(cyc["id"])
    done_pages = 0
    total_cuts = 0
    with telemetry.track_run("汇总只切题", eng.name, eng.label, eng.model_display(), total_items=len(page_rows)) as run:
        for idx, p in enumerate(page_rows, 1):
            run.advance(idx, eng.model_display())
            if jid is not None:
                jobs.update(jid, progress=idx - 1, total=len(page_rows), message=f"正在切题第 {idx}/{len(page_rows)} 页")
            src = pdfutil.abs_path(p["rel_path"])
            try:
                cuts = eng.detect_question_cuts(src, cyc.get("subject") or "数学")
                run.record_usage(eng.last_usage, images=1)
                db.execute("DELETE FROM question_cuts WHERE page_id=?", p["id"])
                for c in cuts:
                    cno = int(c["seq_no"])
                    crop_path = cut_dir / f"p{p['id']}_c{cno}.png"
                    pdfutil.crop_bbox(src, c["bbox"], crop_path)
                    db.insert(
                        "question_cuts",
                        {
                            "page_id": p["id"],
                            "cycle_id": cyc["id"],
                            "student_id": p.get("student_id"),
                            "seq_no": cno,
                            "bbox": c["bbox"],
                            "crop_rel_path": pdfutil.rel(crop_path),
                            "preview_text": c.get("preview_text") or "",
                            "is_selected_wrong": 0,
                            "structured_status": "pending",
                            "created_at": db.now(),
                        },
                    )
                    total_cuts += 1
                db.update("pages", p["id"], {"cut_status": "done", "cut_engine": eng.name, "cut_error": ""})
                done_pages += 1
            except Exception as e:  # noqa: BLE001
                db.update("pages", p["id"], {"cut_status": "failed", "cut_engine": eng.name, "cut_error": str(e)[:300]})
    db.update("cycles", cyc["id"], {"status": "summarized", "last_summarized_at": db.now()})
    if jid is not None:
        jobs.update(jid, progress=len(page_rows), total=len(page_rows), message="切题汇总完成")
    return {"done_pages": done_pages, "total_cuts": total_cuts, "engine": eng.name, "model": eng.model_display()}


@router.post("/cycles/{cyc_id}/summarize")
@router.post("/cycles/{cyc_id}/cut")
def cut_cycle_pages(cyc_id: int, body: dict = Body(default={})):
    cyc = _cycle(cyc_id)
    force = bool(body.get("force", False))
    page_ids = body.get("page_ids")
    engine = body.get("engine")
    if page_ids:
        rows = db.q(
            f"SELECT * FROM pages WHERE cycle_id=? AND id IN ({','.join('?' * len(page_ids))}) ORDER BY id",
            cyc_id,
            *[int(x) for x in page_ids],
        )
    elif force:
        rows = db.q("SELECT * FROM pages WHERE cycle_id=? ORDER BY id", cyc_id)
    else:
        rows = db.q("SELECT * FROM pages WHERE cycle_id=? AND cut_status IN ('pending','failed') ORDER BY id", cyc_id)

    if not rows:
        db.update("cycles", cyc_id, {"status": "summarized", "last_summarized_at": db.now()})
        return {"done_pages": 0, "total_cuts": 0, "message": "本周期页面均已切题"}

    if body.get("async"):
        jid = jobs.submit("cut_pages", "cycle", cyc_id, lambda j: run_cut_for_pages(cyc, rows, engine, j), total=len(rows))
        return {"job_id": jid}
    return run_cut_for_pages(cyc, rows, engine)


@router.post("/pages/{pid}/cuts")
def add_manual_cut(pid: int, body: dict = Body(...)):
    p = _page(pid)
    bbox = body.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        raise HTTPException(400, "需要 4 个坐标 [x0,y0,x1,y1]")
    bbox = [max(0.0, min(1000.0, float(v))) for v in bbox]
    seq = (db.q1("SELECT COALESCE(MAX(seq_no),0) m FROM question_cuts WHERE page_id=?", pid)["m"]) + 1
    crop_path = FILES_DIR / "cuts" / str(p["cycle_id"]) / f"p{pid}_c{seq}_{secrets.token_hex(2)}.png"
    pdfutil.crop_bbox(pdfutil.abs_path(p["rel_path"]), bbox, crop_path)
    cid = db.insert(
        "question_cuts",
        {
            "page_id": pid,
            "cycle_id": p["cycle_id"],
            "student_id": p.get("student_id"),
            "seq_no": seq,
            "bbox": bbox,
            "crop_rel_path": pdfutil.rel(crop_path),
            "preview_text": str(body.get("preview_text") or f"手动画框第 {seq} 题"),
            "is_selected_wrong": int(bool(body.get("is_selected_wrong", True))),
            "structured_status": "pending",
            "created_at": db.now(),
        },
    )
    return cut_out(_cut(cid))


@router.patch("/cuts/{cut_id}")
def patch_cut(cut_id: int, body: dict = Body(...)):
    c = _cut(cut_id)
    patch: dict = {}
    if "is_selected_wrong" in body:
        patch["is_selected_wrong"] = int(bool(body["is_selected_wrong"]))
    if "preview_text" in body:
        patch["preview_text"] = str(body["preview_text"])
    if "bbox" in body and isinstance(body["bbox"], list) and len(body["bbox"]) == 4:
        bbox = [max(0.0, min(1000.0, float(v))) for v in body["bbox"]]
        p = _page(c["page_id"])
        crop_path = FILES_DIR / "cuts" / str(c["cycle_id"]) / f"p{p['id']}_c{c['seq_no']}_{secrets.token_hex(2)}.png"
        pdfutil.crop_bbox(pdfutil.abs_path(p["rel_path"]), bbox, crop_path)
        patch["bbox"] = bbox
        patch["crop_rel_path"] = pdfutil.rel(crop_path)
    db.update("question_cuts", cut_id, patch)
    return cut_out(_cut(cut_id))


@router.delete("/cuts/{cut_id}")
def delete_cut(cut_id: int):
    _cut(cut_id)
    db.execute("DELETE FROM question_cuts WHERE id=?", cut_id)
    return {"ok": True}


@router.post("/cycles/{cyc_id}/cuts/batch-select")
def batch_select_cuts(cyc_id: int, body: dict = Body(...)):
    _cycle(cyc_id)
    cut_ids = [int(x) for x in (body.get("cut_ids") or [])]
    val = int(bool(body.get("selected", True)))
    if cut_ids:
        db.execute(
            f"UPDATE question_cuts SET is_selected_wrong=? WHERE cycle_id=? AND id IN ({','.join('?' * len(cut_ids))})",
            val,
            cyc_id,
            *cut_ids,
        )
    return {"ok": True, "updated": len(cut_ids)}
