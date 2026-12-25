"""班级、学生、周期汇总、三端 H5 采集入口、只切题与手动勾选错题。"""
from __future__ import annotations

import secrets
import shutil
import tempfile
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile

from . import db, jobs, pdfutil, students, telemetry, workqueue
from .config import FILES_DIR, load_settings
from .engines import get_engine
from .engines.base import EngineError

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
        "student_name": st["name"] if st else (u["uploader_name"] if u.get("uploader_name") not in (*students.ROLES, None) else "未指定学生"),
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
    for kind in ("cut_pages", "structure_wrong", "read_names"):
        if j := workqueue.open_job(kind, cyc_id):
            workqueue.cancel(j["id"])
    # 删周期前同步吊销关联的云端收集链接，避免孤儿链接继续收图
    cloud_links = db.q("SELECT token FROM collect_links WHERE cycle_id=? AND is_cloud=1", cyc_id)
    revoke_warnings: list[str] = []
    if cloud_links:
        from . import cloud_sync

        for lk in cloud_links:
            db.execute(
                "INSERT OR IGNORE INTO deleted_cloud_tokens(token, deleted_at) VALUES (?, ?)",
                lk["token"],
                db.now(),
            )
            try:
                cloud_sync.revoke_cloud_link(lk["token"])
            except Exception as exc:  # noqa: BLE001
                revoke_warnings.append(f"{lk['token'][:6]}…: {exc}")
    for t in ("wrong_items", "question_cuts", "pages", "uploads", "collect_links"):
        db.execute(f"DELETE FROM {t} WHERE cycle_id=?", cyc_id)
    db.execute("DELETE FROM cycles WHERE id=?", cyc_id)
    shutil.rmtree(FILES_DIR / "pages" / str(cyc_id), ignore_errors=True)
    shutil.rmtree(FILES_DIR / "cuts" / str(cyc_id), ignore_errors=True)
    return {"ok": True, **({"warnings": revoke_warnings} if revoke_warnings else {})}


@router.post("/cycles/batch-delete")
def batch_delete_cycles(body: dict = Body(...)):
    raw_ids = body.get("ids") or []
    ids: list[int] = []
    for x in raw_ids:
        try:
            v = int(x)
            if v > 0 and v not in ids:
                ids.append(v)
        except (TypeError, ValueError):
            continue
    if not ids:
        raise HTTPException(400, "请先选择要删除的历史错题收集")
    deleted: list[int] = []
    failed: list[dict] = []
    warnings: list[str] = []
    for cid in ids:
        try:
            res = delete_cycle(cid)
            deleted.append(cid)
            warnings.extend(res.get("warnings") or [])
        except HTTPException as exc:
            failed.append({"id": cid, "error": str(exc.detail)})
        except Exception as exc:  # noqa: BLE001
            failed.append({"id": cid, "error": str(exc)})
    return {
        "ok": len(failed) == 0,
        "deleted": deleted,
        "deleted_count": len(deleted),
        "failed": failed,
        "warnings": warnings,
    }


_H5_MAX_FILES = 12
_H5_MAX_FILE_BYTES = 15 * 1024 * 1024
_H5_RATE_LIMIT = 30
_H5_RATE_WINDOW = 60.0
_h5_hits: dict[str, deque[float]] = defaultdict(deque)
_h5_rate_lock = threading.Lock()


def _check_h5_rate(key: str) -> None:
    now = time.monotonic()
    with _h5_rate_lock:
        if len(_h5_hits) > 2000:
            stale_keys = [k for k, v in _h5_hits.items() if not v or now - v[-1] > _H5_RATE_WINDOW]
            for sk in stale_keys:
                _h5_hits.pop(sk, None)
        dq = _h5_hits[key]
        while dq and now - dq[0] > _H5_RATE_WINDOW:
            dq.popleft()
        if len(dq) >= _H5_RATE_LIMIT:
            raise HTTPException(429, "提交过于频繁，请稍后再试")
        dq.append(now)


def _is_link_expired(expires_at: str | None) -> bool:
    if not expires_at:
        return False
    try:
        exp_dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        now_dt = datetime.now(exp_dt.tzinfo) if exp_dt.tzinfo else datetime.now()
        return exp_dt < now_dt
    except ValueError:
        return str(expires_at) < db.now()


def _validate_collect_link(token: str) -> dict:
    link = db.q1("SELECT * FROM collect_links WHERE token=? AND active=1", token)
    if not link:
        raise HTTPException(404, "采集链接无效或已停用")
    if _is_link_expired(link.get("expires_at")):
        raise HTTPException(410, "采集链接已过期")
    return link


def _link_out(lk: dict) -> dict:
    return {
        **lk,
        "show_roster": bool(lk.get("show_roster")),
        "is_cloud": bool(lk.get("is_cloud")),
        "active": bool(lk.get("active", 1)),
        "expired": _is_link_expired(lk.get("expires_at")),
    }


@router.get("/collect-links")
def list_collect_links(cycle_id: int | None = None):
    if cycle_id:
        rows = db.q("SELECT * FROM collect_links WHERE cycle_id=? ORDER BY id DESC", cycle_id)
    else:
        rows = db.q("SELECT * FROM collect_links ORDER BY id DESC")
    return [_link_out(r) for r in rows]


@router.post("/collect-links")
def create_collect_link(body: dict = Body(...)):
    cyc_id = int(body.get("cycle_id") or 0)
    cyc = _cycle(cyc_id)
    cls = _cls(cyc["class_id"])
    role = str(body.get("role") or "any")
    if role not in ("parent", "student", "teacher", "any"):
        role = "any"
    student_id_raw = body.get("student_id")
    student_id = int(student_id_raw) if student_id_raw not in (None, "", 0, "0") else None
    student_name = ""
    if student_id:
        st = db.q1("SELECT id, name, class_id FROM students WHERE id=?", student_id)
        if not st or int(st["class_id"]) != int(cyc["class_id"]):
            raise HTTPException(400, "指定学生不存在或不在当前班级")
        student_name = st["name"]

    settings = load_settings()
    ci = settings.get("cloud_inbox") or {}
    show_roster = int(bool(body.get("show_roster", ci.get("default_show_roster", False))))
    if student_id:
        show_roster = 0
    days = max(1, min(365, int(body.get("days") or 30)))
    token = secrets.token_urlsafe(12)
    # 统一带本地时区偏移，避免 Docker UTC 容器比较过期时间偏差 8 小时
    exp = (datetime.now().astimezone() + timedelta(days=days)).isoformat(timespec="seconds")
    default_label = f"{student_name} 专属提交码" if student_name else f"{cyc['title']} 采集码"
    lid = db.insert(
        "collect_links",
        {
            "token": token,
            "class_id": cyc["class_id"],
            "cycle_id": cyc_id,
            "role": role,
            "label": str(body.get("label") or default_label).strip()[:80],
            "student_id": student_id,
            "student_name": student_name,
            "show_roster": show_roster,
            "is_cloud": 0,
            "cloud_url": "",
            "active": 1,
            "expires_at": exp,
            "created_at": db.now(),
        },
    )
    lk = db.q1("SELECT * FROM collect_links WHERE id=?", lid)
    if bool(body.get("push_to_cloud")):
        from . import cloud_sync

        try:
            pushed = cloud_sync.push_link_to_cloud(lk, cyc, cls)
            db.update("collect_links", lid, {"is_cloud": 1, "cloud_url": pushed["url"]})
            lk = db.q1("SELECT * FROM collect_links WHERE id=?", lid)
        except Exception as exc:
            db.execute("DELETE FROM collect_links WHERE id=?", lid)
            raise HTTPException(502, f"推送至云端收集箱失败：{exc}") from exc
    return _link_out(lk)


@router.patch("/collect-links/{lid}")
def patch_collect_link(lid: int, body: dict = Body(...)):
    lk = db.q1("SELECT * FROM collect_links WHERE id=?", lid)
    if not lk:
        raise HTTPException(404, "采集链接不存在")
    patch: dict = {}
    if "active" in body:
        patch["active"] = int(bool(body["active"]))
    if "label" in body:
        patch["label"] = str(body["label"] or "").strip()[:80]
    if "show_roster" in body and not lk.get("student_id"):
        patch["show_roster"] = int(bool(body["show_roster"]))
    if patch:
        db.update("collect_links", lid, patch)
    updated = db.q1("SELECT * FROM collect_links WHERE id=?", lid)
    warning = ""
    if updated.get("is_cloud") and ("active" in patch or "show_roster" in patch or "label" in patch):
        from . import cloud_sync

        try:
            if not updated.get("active"):
                cloud_sync.revoke_cloud_link(updated["token"])
            else:
                cyc = db.q1("SELECT * FROM cycles WHERE id=?", updated["cycle_id"])
                cls = db.q1("SELECT * FROM classes WHERE id=?", updated["class_id"])
                if cyc and cls:
                    cloud_sync.push_link_to_cloud(updated, cyc, cls)
        except Exception as exc:  # noqa: BLE001
            warning = f"云端状态同步失败，请稍后重试：{exc}"
    out = _link_out(updated)
    if warning:
        out["warning"] = warning
    return out


@router.delete("/collect-links/{lid}")
def delete_collect_link(lid: int):
    lk = db.q1("SELECT * FROM collect_links WHERE id=?", lid)
    if not lk:
        raise HTTPException(404, "采集链接不存在")
    warning = ""
    if lk.get("is_cloud"):
        from . import cloud_sync

        db.execute(
            "INSERT OR IGNORE INTO deleted_cloud_tokens(token, deleted_at) VALUES (?, ?)",
            lk["token"],
            db.now(),
        )
        try:
            cloud_sync.revoke_cloud_link(lk["token"])
        except Exception as exc:  # noqa: BLE001
            warning = f"云端链接吊销失败，请确认网络后在云端核查：{exc}"
    db.execute("DELETE FROM collect_links WHERE id=?", lid)
    return {"ok": True, **({"warning": warning} if warning else {})}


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
    external_id: str = "",
    file_external_ids: list[str] | None = None,
    auto_create_student: bool = True,
) -> dict:
    if uploader_role not in ("parent", "student", "teacher"):
        uploader_role = "student"
    if not student_id and student_name.strip():
        same = db.q("SELECT id FROM students WHERE class_id=? AND name=?", cyc["class_id"], student_name.strip())
        if len(same) == 1:
            student_id = same[0]["id"]
        elif not same and auto_create_student:
            student_id = db.insert(
                "students",
                {"name": student_name.strip(), "class_id": cyc["class_id"], "note": "H5上传自动建档", "created_at": db.now()},
            )

    dpi = int(load_settings().get("render_dpi", 160))
    created_pages = []
    skipped = []
    errors = []
    dedup_count = 0
    for idx, f in enumerate(files):
        f_ext_id = ""
        if file_external_ids and idx < len(file_external_ids):
            f_ext_id = file_external_ids[idx] or ""
        elif external_id:
            f_ext_id = f"{external_id}:{idx}"
        if f_ext_id and db.q1("SELECT id FROM uploads WHERE external_id=?", f_ext_id):
            dedup_count += 1
            continue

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
        try:
            pcount = pdfutil.pdf_page_count(dst_raw) if kind == "pdf" else 1
        except Exception as exc:  # noqa: BLE001
            errors.append({"name": fname, "reason": f"文件损坏或无法解析：{exc}"})
            continue

        # 先把所有页面渲染/规范化成功，再写 uploads 记录，避免坏图留下残缺行导致误 ACK
        page_dir = FILES_DIR / "pages" / str(cyc["id"])
        rendered_meta: list[tuple[int, Path, int, int]] = []
        render_failed = False
        tmp_rendered: list[Path] = []
        for pno in range(1, pcount + 1):
            pimg_tmp = page_dir / f"tmp_{sha[:12]}_{secrets.token_hex(4)}_p{pno}.png"
            try:
                if kind == "pdf":
                    w, h = pdfutil.render_pdf_page(dst_raw, pno - 1, pimg_tmp, dpi=dpi)
                else:
                    w, h = pdfutil.normalize_image(dst_raw, pimg_tmp)
                tmp_rendered.append(pimg_tmp)
                rendered_meta.append((pno, pimg_tmp, w, h))
            except Exception as exc:  # noqa: BLE001
                render_failed = True
                errors.append({"name": fname, "reason": f"第 {pno} 页渲染失败：{exc}"})
                break
        if render_failed or not rendered_meta:
            for tp in tmp_rendered:
                tp.unlink(missing_ok=True)
            continue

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
                "page_count": len(rendered_meta),
                "status": "split",
                "external_id": f_ext_id,
                "created_at": db.now(),
            },
        )

        for pno, pimg_tmp, w, h in rendered_meta:
            pimg = page_dir / f"u{uid}_p{pno}.png"
            pimg_tmp.replace(pimg)
            pid = db.insert(
                "pages",
                {
                    "upload_id": uid,
                    "cycle_id": cyc["id"],
                    "student_id": student_id,
                    "match_status": "manual" if student_id else "",
                    "match_reason": "上传时已选" if student_id else "",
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
    return {
        "pages": created_pages,
        "skipped": skipped,
        "errors": errors,
        "deduplicated": dedup_count > 0 and len(created_pages) == 0 and len(errors) == 0,
    }


def h5_roster(class_id: int) -> list[dict]:
    """扫码页只给姓名；同名的加学号后三位区分，不给电话。"""
    rows = db.q("SELECT id, name, student_no FROM students WHERE class_id=? ORDER BY id", class_id)
    names = [r["name"] for r in rows]
    return [{"id": r["id"], "name": r["name"] + (f"（{r['student_no'][-3:]}）" if names.count(r["name"]) > 1 and r["student_no"] else "")} for r in rows]


@router.get("/h5/{token}")
def h5_info(token: str, request: Request):
    client_ip = request.client.host if request.client else "unknown"
    _check_h5_rate(f"info:{client_ip}")
    link = _validate_collect_link(token)
    cyc = _cycle(link["cycle_id"])
    cls = _cls(link["class_id"])
    locked_student = None
    if link.get("student_id"):
        st = db.q1("SELECT id, name FROM students WHERE id=?", link["student_id"])
        locked_student = {"id": st["id"], "name": st["name"]} if st else {"id": link["student_id"], "name": link.get("student_name") or ""}
        roster: list[dict] = []
    elif link.get("show_roster"):
        roster = h5_roster(cls["id"])
    else:
        roster = []
    return {
        "token": token,
        "role_lock": link["role"],
        "class": {"id": cls["id"], "name": cls["name"], "subject": cls.get("subject", "")},
        "cycle": {
            "id": cyc["id"],
            "title": cyc["title"],
            "class_name": cls["name"],
            "subject": cyc.get("subject", ""),
            "start_date": cyc.get("start_date", ""),
            "end_date": cyc.get("end_date", ""),
            "trigger_at": cyc.get("trigger_at", ""),
        },
        "locked_student": locked_student,
        "show_roster": bool(link.get("show_roster")) and not locked_student,
        "students": roster,
        "recent_uploads": [],
    }


@router.post("/h5/{token}/uploads")
def h5_upload(
    token: str,
    request: Request,
    files: list[UploadFile] = File(...),
    student_id: int | None = Form(None),
    student_name: str = Form(""),
    uploader_role: str = Form("student"),
    uploader_name: str = Form(""),
    note: str = Form(""),
    direct_wrong: bool = Form(False),
):
    client_ip = request.client.host if request.client else "unknown"
    _check_h5_rate(f"{client_ip}:{token}")
    link = _validate_collect_link(token)
    if len(files) > _H5_MAX_FILES:
        raise HTTPException(400, f"单次最多上传 {_H5_MAX_FILES} 个文件")
    for f in files:
        if f.size is not None and f.size > _H5_MAX_FILE_BYTES:
            raise HTTPException(413, f"单个文件不能超过 {_H5_MAX_FILE_BYTES // (1024 * 1024)}MB")
        f.file.seek(0, 2)
        real_size = f.file.tell()
        f.file.seek(0)
        if real_size > _H5_MAX_FILE_BYTES:
            raise HTTPException(413, f"单个文件不能超过 {_H5_MAX_FILE_BYTES // (1024 * 1024)}MB")
    cyc = _cycle(link["cycle_id"])
    effective_role = link["role"] if link.get("role") in ("parent", "student", "teacher") else uploader_role
    if link.get("student_id"):
        effective_student_id = int(link["student_id"])
        effective_student_name = str(link.get("student_name") or "")[:40]
    elif link.get("show_roster"):
        effective_student_id = None
        effective_student_name = student_name.strip()[:40]
        if student_id:
            st = db.q1("SELECT id, name FROM students WHERE id=? AND class_id=?", int(student_id), int(cyc["class_id"]))
            if not st:
                raise HTTPException(400, "所选学生不属于当前班级")
            effective_student_id = int(st["id"])
            effective_student_name = st["name"]
    else:
        effective_student_id = None
        effective_student_name = student_name.strip()[:40]
    if not effective_student_name:
        raise HTTPException(400, "请填写或选择学生姓名")
    safe_note = note.strip()[:300]
    safe_uploader = (uploader_name or effective_student_name or effective_role).strip()[:40]
    res = _ingest_files(
        cyc,
        files,
        effective_student_id,
        effective_student_name,
        effective_role,
        safe_uploader,
        safe_note,
        direct_wrong,
        auto_create_student=False,
    )
    pages = res.get("pages") or []
    skipped = res.get("skipped") or []
    errors = res.get("errors") or []
    if errors and not pages:
        raise HTTPException(422, f"文件无法识别或已损坏：{errors[0].get('reason') or errors[0].get('name')}")
    return {
        "ok": len(errors) == 0,
        "pages_count": len(pages),
        "skipped": skipped,
        "errors": errors,
    }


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
        try:
            with _cutting(p["cycle_id"]):
                w, h = pdfutil.rotate_image(pdfutil.abs_path(p["rel_path"]), deg)

                def turn(box):  # 已有框跟着图片顺时针转
                    for _ in range(deg // 90):
                        box = [1000 - box[3], box[0], 1000 - box[1], box[2]]
                    return box

                for c in db.q("SELECT id, bbox FROM question_cuts WHERE page_id=?", pid):
                    db.update("question_cuts", c["id"], {"bbox": turn(c["bbox"])})
                if p.get("name_bbox"):
                    db.update("pages", pid, {"name_bbox": turn(p["name_bbox"])})
        except jobs.Busy as e:
            raise HTTPException(409, "本周期正在切题，完成后再旋转") from e
        db.update("pages", pid, {"rotation": (p["rotation"] + deg) % 360, "width": w, "height": h})
    if "student_id" in body:
        sid = int(body["student_id"]) if body["student_id"] else None
        students.assign([pid], sid, "manual" if sid else "need", "老师选择" if sid else students.UNASSIGNED)
    return page_out(_page(pid))


@router.delete("/pages/{pid}")
def delete_page(pid: int):
    p = _page(pid)
    workqueue.drop_group(f"upload:{p['upload_id']}", pid)
    db.execute("UPDATE wrong_items SET cut_id=NULL WHERE cut_id IN (SELECT id FROM question_cuts WHERE page_id=?)", pid)
    db.execute("DELETE FROM question_cuts WHERE page_id=?", pid)
    db.execute("DELETE FROM pages WHERE id=?", pid)
    return {"ok": True}


# ───────────── 只切题 & 手动选错 ─────────────

CUT_BUSY = "本周期正在切题，请等这次完成"

# 重切时保留：已勾选为错题、已结构化、老师手动画或调整过的框（裁剪图文件名以 4 位随机码结尾）
_KEEP_CUT_SQL = (
    "(is_selected_wrong=1 OR structured_status='done' "
    "OR crop_rel_path GLOB '*_c[0-9]*_[0-9a-f][0-9a-f][0-9a-f][0-9a-f].png' "
    "OR EXISTS (SELECT 1 FROM wrong_items w WHERE w.cut_id=question_cuts.id))"
)


def _iou(a: list, b: list) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def _cut_engine(engine_name: str | None):
    eng = get_engine(engine_name, purpose="cut")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"切题引擎 {eng.label} 未配置：{err}")
    return eng


def _cut_key(cyc_id: int) -> str:
    return f"cut:{cyc_id}"


@contextmanager
def _cutting(cyc_id: int):
    """同步切题、旋转页面期间占用本周期；并行队列里正在切也算占用。"""
    with jobs.exclusive(_cut_key(cyc_id), CUT_BUSY):
        if workqueue.open_job("cut_pages", cyc_id):
            raise jobs.Busy(CUT_BUSY)
        yield


def _cut_one_page(cyc: dict, p: dict, eng, run) -> dict:
    """切一页：先裁好全部新图再动旧框，失败时旧框原样保留。顺带记下读到的姓名。"""
    src = pdfutil.abs_path(p["rel_path"])
    cuts = eng.detect_question_cuts(src, cyc.get("subject") or "数学")
    run.record_usage(eng.last_usage, images=1)
    if not db.q1("SELECT id FROM pages WHERE id=?", p["id"]):
        raise EngineError("这一页已被删除")
    if eng.last_student is not None:
        students.record_read(p["id"], eng.last_student)
    if not cuts:
        raise EngineError("没有识别到题目，可换一个切题引擎，或在原图上手动画框")
    cut_dir = FILES_DIR / "cuts" / str(cyc["id"])
    tag = secrets.token_hex(3)
    crops = []
    for c in cuts:
        crop_path = cut_dir / f"p{p['id']}_c{int(c['seq_no'])}_auto{tag}.png"
        pdfutil.crop_bbox(src, c["bbox"], crop_path)
        crops.append(crop_path)
    added = 0
    with db.tx():
        cur = db.q1("SELECT student_id FROM pages WHERE id=?", p["id"])
        db.execute(f"DELETE FROM question_cuts WHERE page_id=? AND NOT {_KEEP_CUT_SQL}", p["id"])
        kept = db.q("SELECT seq_no, bbox FROM question_cuts WHERE page_id=?", p["id"])
        base_no = max((k["seq_no"] for k in kept), default=0)
        for c, crop_path in zip(cuts, crops):
            if any(_iou(c["bbox"], k["bbox"]) > 0.5 for k in kept):
                crop_path.unlink(missing_ok=True)
                continue
            added += 1
            db.insert(
                "question_cuts",
                {
                    "page_id": p["id"],
                    "cycle_id": cyc["id"],
                    "student_id": (cur or {}).get("student_id"),
                    "seq_no": base_no + added if kept else int(c["seq_no"]),
                    "bbox": c["bbox"],
                    "crop_rel_path": pdfutil.rel(crop_path),
                    "preview_text": c.get("preview_text") or "",
                    "is_selected_wrong": 0,
                    "structured_status": "pending",
                    "created_at": db.now(),
                },
            )
        db.update("pages", p["id"], {"cut_status": "done", "cut_engine": eng.name, "cut_error": ""})
    return {"count": added, "kept": len(kept)}


def _cut_failed(page_id: int, msg: str, engine: str) -> None:
    db.update("pages", page_id, {"cut_status": "failed", "cut_engine": engine, "cut_error": msg})


def _summarized(cyc_id: int) -> None:
    db.update("cycles", cyc_id, {"status": "summarized", "last_summarized_at": db.now()})


def _cut_result(done: list[dict], errors: list[str], eng) -> dict:
    return {
        "done_pages": len(done),
        "total_cuts": sum(int(r.get("count") or 0) for r in done),
        "kept_cuts": sum(int(r.get("kept") or 0) for r in done),
        "failed_pages": len(errors),
        "error": errors[0] if errors else "",
        "engine": eng.name,
        "model": eng.model_display(),
    }


def run_cut_for_pages(cyc: dict, page_rows: list[dict], engine_name: str | None = None) -> dict:
    """同步逐页切题，供脚本和测试调用；页面和定时任务走并行队列。"""
    eng = _cut_engine(engine_name)
    done: list[dict] = []
    errors: list[str] = []
    with telemetry.track_run("汇总只切题", eng.name, eng.label, eng.model_display(), total_items=len(page_rows)) as run:
        for idx, p in enumerate(page_rows, 1):
            run.advance(idx, eng.model_display())
            try:
                done.append(_cut_one_page(cyc, p, eng, run))
            except Exception as e:  # noqa: BLE001
                errors.append(str(e)[:300] or type(e).__name__)
                _cut_failed(p["id"], errors[-1], eng.name)
        if errors and not done:
            raise EngineError(f"切题失败（{eng.label}）：{errors[0]}")
        run.error = f"{len(errors)} 页失败：{errors[0]}" if errors else ""
    _summarized(cyc["id"])
    return _cut_result(done, errors, eng)


def _cut_unit(unit: dict, job: dict, eng, run) -> dict:
    p, cyc = db.q1("SELECT * FROM pages WHERE id=?", unit["ref_id"]), db.q1("SELECT * FROM cycles WHERE id=?", job["ref_id"])
    if not p or not cyc:
        raise EngineError("这一页已被删除")
    return _cut_one_page(cyc, p, eng, run)


def _cut_finish(job: dict, units: list[dict]) -> tuple[dict, str]:
    eng = get_engine((job.get("payload") or {}).get("engine"), purpose="cut")
    done = [u.get("result") or {} for u in units if u["status"] == "done"]
    if done:
        _summarized(job["ref_id"])
    return _cut_result(done, [u["error"] for u in units if u["status"] == "failed"], eng), "切题完成"


workqueue.HANDLERS["cut_pages"] = workqueue.Handler(
    "cut", "汇总只切题", _cut_unit, _cut_finish, lambda u, j, msg, engine: _cut_failed(u["ref_id"], msg, engine)
)


def _read_unit(unit: dict, job: dict, eng, run) -> dict:
    p = db.q1("SELECT * FROM pages WHERE id=?", unit["ref_id"])
    if not p:
        raise EngineError("这一页已被删除")
    read = eng.read_student(pdfutil.abs_path(p["rel_path"]))
    run.record_usage(eng.last_usage, images=1)
    students.record_read(p["id"], read)
    return {"count": 1}


def _read_finish(job: dict, units: list[dict]) -> tuple[dict, str]:
    done = sum(u["status"] == "done" for u in units)
    return {"count": done, "failed": len(units) - done}, f"已读完 {done} 页的姓名"


workqueue.HANDLERS["read_names"] = workqueue.Handler("parse", "识别作业姓名", _read_unit, _read_finish)


def page_units(rows: list[dict]) -> list[dict]:
    names = {u["id"]: u["original_name"] for u in db.q("SELECT id, original_name FROM uploads")}
    return [
        {"group_key": f"upload:{p['upload_id']}", "title": names.get(p["upload_id"]) or "作业", "ref_id": p["id"], "page_no": p["source_page"] or 1}
        for p in rows
    ]


def queue_cut(cyc: dict, rows: list[dict], engine: str | None = None) -> int:
    eng = _cut_engine(engine)
    with jobs.exclusive(_cut_key(cyc["id"]), CUT_BUSY):
        return workqueue.submit("cut_pages", "cycle", cyc["id"], page_units(rows), eng.name, unique_msg=CUT_BUSY)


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

    _cut_engine(engine)
    try:
        if body.get("async"):
            return {"job_id": queue_cut(cyc, rows, engine)}
        with _cutting(cyc_id):
            return run_cut_for_pages(cyc, rows, engine)
    except jobs.Busy as e:
        raise HTTPException(409, str(e)) from e
    except EngineError as e:
        raise HTTPException(502, str(e)) from e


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
    # 先解除关联：编号会被新框复用，不解除的话新题分析时会覆盖这道旧错题
    db.execute("UPDATE wrong_items SET cut_id=NULL WHERE cut_id=?", cut_id)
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
