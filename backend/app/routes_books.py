"""教辅 PDF 上传、探测、目录、按页拆题与 FTS5 题目检索。"""
from __future__ import annotations

import re
import secrets
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps

from . import db, layout_grounding, matching, mathfmt, pdfutil, telemetry, workqueue
from .config import CACHE_DIR, FILES_DIR, load_settings
from .engines import get_engine
from .engines.base import EngineError, QuotaExceeded

router = APIRouter(prefix="/api")
_PAPER = re.compile(r"试卷|月考|期中|期末|模拟|真题|测试|测评|评价|联考|考试|[中高]考")


def _book(bid: int) -> dict:
    b = db.q1("SELECT * FROM books WHERE id=?", bid)
    if not b:
        raise HTTPException(404, "教辅不存在")
    return b


def book_out(b: dict) -> dict:
    c = db.q1(
        """SELECT
             (SELECT COUNT(*) FROM book_pages WHERE book_id=? AND status='done') parsed_pages,
             (SELECT COUNT(*) FROM book_pages WHERE book_id=? AND status='failed') failed_pages,
             (SELECT COUNT(*) FROM book_questions WHERE book_id=?) question_count""",
        *([b["id"]] * 3),
    )
    return {**b, "has_text_layer": bool(b["has_text_layer"]), "has_outline": bool(b["has_outline"]), **c}


def bq_out(r: dict, book: dict | None = None) -> dict:
    book = book or db.q1("SELECT title, page_offset FROM books WHERE id=?", r["book_id"]) or {}
    return {
        **r,
        "verified": bool(r.get("verified")),
        "book_title": book.get("title") or "",
        "book_page": (r["pdf_page"] - (book.get("page_offset") or 0)) if r.get("pdf_page") else None,
        "crop_url": pdfutil.file_url(r.get("crop_rel_path")),
        "figure_url": pdfutil.file_url(r.get("figure_rel_path")),
        "page_url": f"/api/books/{r['book_id']}/pages/{r['pdf_page']}/image",
    }


@router.get("/books")
def list_books():
    return [book_out(b) for b in db.q("SELECT * FROM books ORDER BY id DESC")]


@router.post("/books")
def upload_book(
    file: UploadFile = File(...),
    title: str = Form(""),
    subject: str = Form("数学"),
    grade: str = Form(""),
    edition: str = Form(""),
    kind: str = Form(""),
):
    ext = Path(file.filename or "").suffix.lower()
    if ext != ".pdf" and ext not in pdfutil.IMAGE_EXT:
        raise HTTPException(400, "只支持 PDF 或图片文件")
    d = FILES_DIR / "books"
    with tempfile.NamedTemporaryFile(dir=d, delete=False, suffix=".pdf") as tmp:
        shutil.copyfileobj(file.file, tmp, length=4 << 20)
        tmp_path = Path(tmp.name)
    if ext != ".pdf":  # 图片转成单页 PDF，后面的流程一样
        try:
            with Image.open(tmp_path) as im:
                ImageOps.exif_transpose(im).convert("RGB").save(tmp_path, "PDF", resolution=160.0)
        except Exception as e:  # noqa: BLE001
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(400, f"图片无法打开：{e}") from e
    sha = pdfutil.sha256_file(tmp_path)
    dup = db.q1("SELECT * FROM books WHERE sha256=?", sha)
    if dup:
        tmp_path.unlink(missing_ok=True)
        return book_out(dup)
    dst = d / f"{sha[:16]}.pdf"
    tmp_path.replace(dst)
    try:
        info = pdfutil.probe_pdf(dst)
    except Exception as e:  # noqa: BLE001
        dst.unlink(missing_ok=True)
        raise HTTPException(400, f"PDF 无法打开：{e}") from e

    bid = db.insert(
        "books",
        {
            "title": title or Path(file.filename or "未命名教辅").stem,
            "kind": kind if kind in ("book", "paper") else ("paper" if _PAPER.search(title or file.filename or "") else "book"),
            "subject": subject or "数学",
            "grade": grade,
            "edition": edition,
            "original_name": file.filename,
            "rel_path": pdfutil.rel(dst),
            "sha256": sha,
            "page_count": info["page_count"],
            "has_text_layer": int(info["has_text_layer"]),
            "has_outline": int(bool(info["outline"])),
            "page_offset": 0,
            "status": "ready",
            "created_at": db.now(),
        },
    )
    for idx, (lvl, t, pg) in enumerate(info["outline"][:400], 1):
        db.insert("book_toc", {"book_id": bid, "title": t, "level": lvl, "book_page": pg, "pdf_page": pg, "sort_key": idx})
    return book_out(_book(bid))


@router.get("/books/{bid}")
def get_book(bid: int):
    return book_out(_book(bid))


@router.patch("/books/{bid}")
def patch_book(bid: int, body: dict = Body(...)):
    b = _book(bid)
    data = {k: body[k] for k in ("title", "subject", "grade", "edition", "page_offset") if k in body}
    if body.get("kind") in ("book", "paper"):
        data["kind"] = body["kind"]
    db.update("books", bid, data)
    if "page_offset" in data:
        off = int(data["page_offset"] or 0)
        for t in db.q("SELECT * FROM book_toc WHERE book_id=? AND book_page IS NOT NULL", bid):
            db.update("book_toc", t["id"], {"pdf_page": min(b["page_count"], max(1, t["book_page"] + off))})
    return book_out(_book(bid))


@router.delete("/books/{bid}")
def delete_book(bid: int):
    b = _book(bid)
    workqueue.drop_group(f"book:{bid}")
    for r in db.q("SELECT id FROM book_questions WHERE book_id=?", bid):
        matching.unindex_question(r["id"])
    for t in ("book_questions", "book_pages", "book_toc", "book_parse_batches"):
        db.execute(f"DELETE FROM {t} WHERE book_id=?", bid)
    if b.get("rel_path"):
        pdfutil.abs_path(b["rel_path"]).unlink(missing_ok=True)
    db.execute("DELETE FROM books WHERE id=?", bid)
    shutil.rmtree(FILES_DIR / "crops" / str(bid), ignore_errors=True)
    shutil.rmtree(CACHE_DIR / "books" / str(bid), ignore_errors=True)
    return {"ok": True}


@router.get("/books/{bid}/pages/{pdf_page}/image")
def book_page_image(bid: int, pdf_page: int, dpi: int = 120):
    b = _book(bid)
    if pdf_page < 1 or pdf_page > b["page_count"]:
        raise HTTPException(404, "页码超出范围")
    dpi = max(60, min(220, dpi))
    img = CACHE_DIR / "books" / str(bid) / f"p{pdf_page:04d}_{dpi}.png"
    if not img.exists():
        pdfutil.render_pdf_page(pdfutil.abs_path(b["rel_path"]), pdf_page - 1, img, dpi=dpi)
    return FileResponse(img)


@router.get("/books/{bid}/toc")
def get_toc(bid: int):
    _book(bid)
    return db.q("SELECT * FROM book_toc WHERE book_id=? ORDER BY sort_key, id", bid)


@router.post("/books/{bid}/toc/extract")
def extract_toc(bid: int, body: dict = Body(default={})):
    b = _book(bid)
    eng = get_engine(body.get("engine"), purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"引擎未配置：{err}")
    n = min(int(body.get("scan_pages") or 8), b["page_count"])
    imgs = []
    for pno in range(1, n + 1):
        img = CACHE_DIR / "books" / str(bid) / f"p{pno:04d}_120.png"
        if not img.exists():
            pdfutil.render_pdf_page(pdfutil.abs_path(b["rel_path"]), pno - 1, img, dpi=120)
        imgs.append(img)
    toc = eng.read_toc(imgs)
    db.execute("DELETE FROM book_toc WHERE book_id=?", bid)
    off = b.get("page_offset") or 0
    for idx, t in enumerate(toc, 1):
        bp = t.get("book_page")
        db.insert(
            "book_toc",
            {
                "book_id": bid,
                "title": t["title"],
                "level": t.get("level") or 1,
                "book_page": bp,
                "pdf_page": (min(b["page_count"], max(1, bp + off)) if bp is not None else None),
                "sort_key": idx,
            },
        )
    return get_toc(bid)


def _expand_pages(spec: str, max_p: int) -> list[int]:
    pages = set()
    for part in re.split(r"[,，\s]+", spec or ""):
        if not part:
            continue
        m = re.match(r"^(\d+)-(\d+)$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            for x in range(min(a, b), max(a, b) + 1):
                if 1 <= x <= max_p:
                    pages.add(x)
        elif part.isdigit():
            x = int(part)
            if 1 <= x <= max_p:
                pages.add(x)
    return sorted(pages)


def _format_pages_spec(pages: list[int]) -> str:
    nums = sorted({int(p) for p in pages if int(p) > 0})
    if not nums:
        return ""
    ranges: list[str] = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = n
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(ranges)


def _record_parse_batch(bid: int, pages: list[int], q_cnt: int, eng) -> None:
    clean_pages = sorted({int(p) for p in pages if int(p) > 0})
    if not clean_pages:
        return
    db.insert(
        "book_parse_batches",
        {
            "book_id": bid,
            "pages_spec": _format_pages_spec(clean_pages),
            "pages_json": clean_pages,
            "page_count": len(clean_pages),
            "question_count": q_cnt,
            "engine": eng.name,
            "model_name": eng.model_display(),
            "created_at": db.now(),
        },
    )


def _count_questions_in_pages(bid: int, pages: list[int]) -> int:
    clean = sorted({int(p) for p in pages if int(p) > 0})
    if not clean:
        return 0
    row = db.q1(
        f"SELECT COUNT(*) n FROM book_questions WHERE book_id=? AND pdf_page IN ({','.join('?' * len(clean))})",
        bid,
        *clean,
    )
    return int((row or {}).get("n") or 0)


@router.get("/books/{bid}/pages")
def list_book_pages(bid: int):
    _book(bid)
    return db.q("SELECT * FROM book_pages WHERE book_id=? ORDER BY pdf_page", bid)


@router.get("/books/{bid}/parse-batches")
def list_parse_batches(bid: int):
    _book(bid)
    recorded = db.q("SELECT * FROM book_parse_batches WHERE book_id=? ORDER BY id DESC", bid)
    batches: list[dict] = []
    covered_pages: set[int] = set()
    for r in recorded:
        pgs = [int(p) for p in (r.get("pages_json") or [])]
        covered_pages.update(pgs)
        q_cnt = _count_questions_in_pages(bid, pgs)
        batches.append(
            {
                "id": r["id"],
                "pages_spec": r.get("pages_spec") or _format_pages_spec(pgs),
                "pages": pgs,
                "page_count": len(pgs),
                "question_count": q_cnt,
                "engine": r.get("engine") or "",
                "model_name": r.get("model_name") or "",
                "created_at": r.get("created_at") or "",
                "synthetic": False,
            }
        )

    # 兼容历史拆题记录：将尚未记入 book_parse_batches 的已拆页面按拆解时间分段聚合
    done_rows = db.q(
        "SELECT pdf_page, updated_at, question_count FROM book_pages WHERE book_id=? AND status='done' ORDER BY updated_at, pdf_page",
        bid,
    )
    orphan_rows = [r for r in done_rows if int(r["pdf_page"]) not in covered_pages]
    if orphan_rows:
        groups: list[list[dict]] = []
        last_dt: datetime | None = None
        for r in orphan_rows:
            cur_dt: datetime | None = None
            try:
                cur_dt = datetime.fromisoformat(str(r.get("updated_at") or ""))
            except Exception:
                cur_dt = None
            if not groups or (cur_dt and last_dt and (cur_dt - last_dt).total_seconds() > 900):
                groups.append([r])
            else:
                groups[-1].append(r)
            if cur_dt:
                last_dt = cur_dt

        synthetic_batches: list[dict] = []
        for idx, grp in enumerate(groups, 1):
            pgs = sorted(int(x["pdf_page"]) for x in grp)
            synthetic_batches.append(
                {
                    "id": -idx,
                    "pages_spec": _format_pages_spec(pgs),
                    "pages": pgs,
                    "page_count": len(pgs),
                    "question_count": _count_questions_in_pages(bid, pgs),
                    "engine": "",
                    "model_name": "",
                    "created_at": str(grp[-1].get("updated_at") or ""),
                    "synthetic": True,
                }
            )
        batches.extend(reversed(synthetic_batches))

    batches.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    parsed_pages = db.q(
        "SELECT pdf_page, question_count, updated_at FROM book_pages WHERE book_id=? AND status='done' ORDER BY pdf_page",
        bid,
    )
    return {"batches": batches, "parsed_pages": parsed_pages}


def _resolve_target_pages(b: dict, body: dict) -> list[int]:
    if body.get("all"):
        pages = list(range(1, b["page_count"] + 1))
    elif body.get("pages"):
        pages = _expand_pages(str(body["pages"]), b["page_count"])
    else:
        pages = list(range(1, min(b["page_count"], 5) + 1))
    if not body.get("force"):
        done = {r["pdf_page"] for r in db.q("SELECT pdf_page FROM book_pages WHERE book_id=? AND status='done'", b["id"])}
        pages = [p for p in pages if p not in done]
    return pages


def _mark_page(bid: int, pno: int, status: str, error: str, count: int) -> None:
    db.execute(
        "INSERT INTO book_pages(book_id, pdf_page, status, error, question_count, updated_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(book_id, pdf_page) DO UPDATE SET status=excluded.status, error=excluded.error, "
        "question_count=excluded.question_count, updated_at=excluded.updated_at",
        bid,
        pno,
        status,
        error[:300],
        count,
        db.now(),
    )


def _ensure_book_page_image(b: dict, pno: int) -> Path:
    pdf_path = pdfutil.abs_path(b["rel_path"])
    dpi = int(load_settings().get("render_dpi", 160))
    pimg = CACHE_DIR / "books" / str(b["id"]) / f"p{pno:04d}_{dpi}.png"
    if not pimg.exists():
        pdfutil.render_pdf_page(pdf_path, pno - 1, pimg, dpi=dpi)
    return pimg


def _parse_one_page(b: dict, pno: int, eng, run) -> int:
    """识别一页并入库，返回题数。题目、索引、页状态一次提交，中途失败不留半页。"""
    pdf_path = pdfutil.abs_path(b["rel_path"])
    pimg = _ensure_book_page_image(b, pno)
    page_layout = pdfutil.extract_page_layout(pdf_path, pno - 1) if b.get("has_text_layer") else None
    txt = (page_layout or {}).get("reading_text") or ""
    qs = eng.parse_book_page(pimg, b.get("subject") or "数学", txt)
    qs = layout_grounding.postprocess_book_questions(qs, pimg, page_layout=page_layout)
    run.record_usage(eng.last_usage, images=1)
    if not db.q1("SELECT id FROM books WHERE id=? AND sha256 IS ?", b["id"], b["sha256"]):  # 编号会复用，比对内容
        raise EngineError("这份文件已被删除")
    tag = secrets.token_hex(3)
    rows = []
    for qno, q in enumerate(qs, 1):
        crop_rel = fig_rel = None
        if q.get("bbox"):
            cdst = FILES_DIR / "crops" / str(b["id"]) / f"p{pno}_q{qno}_{tag}.png"
            pdfutil.crop_bbox(pimg, q["bbox"], cdst)
            crop_rel = pdfutil.rel(cdst)
        if q.get("figure_bbox"):
            fdst = FILES_DIR / "crops" / str(b["id"]) / f"p{pno}_q{qno}_fig_{tag}.png"
            pdfutil.crop_bbox(pimg, q["figure_bbox"], fdst, pad=6)
            fig_rel = pdfutil.rel(fdst)
        rows.append((q, crop_rel, fig_rel))
    old_files: list[str] = []
    with db.tx():
        old_rows = db.q(
            "SELECT id, label, stem_text, options, answer_text, analysis_text, crop_rel_path, figure_rel_path "
            "FROM book_questions WHERE book_id=? AND pdf_page=?",
            b["id"],
            pno,
        )
        old_by_id = {r["id"]: r for r in old_rows}
        ref_items = []
        if old_by_id:
            placeholders = ",".join("?" * len(old_by_id))
            ref_items = db.q(
                f"SELECT id, book_question_id, custom_stem, custom_options, custom_answer, custom_analysis "
                f"FROM handout_items WHERE book_question_id IN ({placeholders})",
                *old_by_id.keys(),
            )
        for old in old_rows:
            matching.unindex_question(old["id"])
            if old.get("crop_rel_path"):
                old_files.append(old["crop_rel_path"])
            if old.get("figure_rel_path"):
                old_files.append(old["figure_rel_path"])
        db.execute("DELETE FROM book_questions WHERE book_id=? AND pdf_page=?", b["id"], pno)
        new_by_label: dict[str, int] = {}
        for q, crop_rel, fig_rel in rows:
            qid = db.insert(
                "book_questions",
                {
                    "book_id": b["id"],
                    "pdf_page": pno,
                    "label": q["label"],
                    "stem_text": q["stem_text"],
                    "qtype": q["qtype"],
                    "options": q.get("options") or [],
                    "difficulty": q.get("difficulty") or 3,
                    "knowledge_points": q.get("knowledge_points") or [],
                    "answer_text": q.get("answer_text") or "",
                    "analysis_text": q.get("analysis_text") or "",
                    "bbox": q.get("bbox"),
                    "figure_bbox": q.get("figure_bbox"),
                    "crop_rel_path": crop_rel,
                    "figure_rel_path": fig_rel,
                    "chapter": q.get("chapter") or "",
                    "verified": 0,
                    "created_at": db.now(),
                },
            )
            matching.index_question(qid, q["stem_text"], q.get("knowledge_points") or [], q.get("chapter") or "")
            lbl_key = (q.get("label") or "").strip()
            if lbl_key and lbl_key not in new_by_label:
                new_by_label[lbl_key] = qid
        # 保护已有讲义引用：同题号自动重绑新题，否则保留快照避免讲义出现空白题
        for hi in ref_items:
            old_q = old_by_id.get(hi["book_question_id"])
            if not old_q:
                continue
            matched_new = new_by_label.get((old_q.get("label") or "").strip())
            if matched_new:
                db.update("handout_items", hi["id"], {"book_question_id": matched_new})
            else:
                db.update(
                    "handout_items",
                    hi["id"],
                    {
                        "book_question_id": None,
                        "custom_stem": hi.get("custom_stem") or old_q.get("stem_text") or "",
                        "custom_options": hi.get("custom_options") or old_q.get("options") or [],
                        "custom_answer": hi.get("custom_answer") or old_q.get("answer_text") or "",
                        "custom_analysis": hi.get("custom_analysis") or old_q.get("analysis_text") or "",
                    },
                )
        _mark_page(b["id"], pno, "done", "", len(rows))
    for rp in old_files:
        try:
            pdfutil.abs_path(rp).unlink(missing_ok=True)
        except OSError:
            pass
    return len(rows)


def _parse_engine(name: str | None):
    eng = get_engine(name, purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"拆题引擎 {eng.label} 未配置：{err}")
    return eng


def _run_unit(unit: dict, job: dict, eng, run) -> dict:
    b = db.q1("SELECT * FROM books WHERE id=?", unit["ref_id"])
    if not b:
        raise EngineError("这份文件已被删除")
    return {"count": _parse_one_page(b, unit["page_no"], eng, run)}


def _unit_failed(unit: dict, job: dict, msg: str, engine: str) -> None:
    if db.q1("SELECT id FROM books WHERE id=?", unit["ref_id"]):
        # 重拆失败时，原来已拆好的题还在，不改成失败
        if not db.q1("SELECT 1 x FROM book_pages WHERE book_id=? AND pdf_page=? AND status='done'", unit["ref_id"], unit["page_no"]):
            _mark_page(unit["ref_id"], unit["page_no"], "failed", msg, 0)


def _finish_parse(job: dict, units: list[dict]) -> tuple[dict, str]:
    eng = get_engine((job.get("payload") or {}).get("engine"), purpose="parse")
    recorded = set((job.get("result") or {}).get("recorded") or [])
    results, total_qs, total_pages = [], 0, 0
    for bid in dict.fromkeys(u["ref_id"] for u in units):
        mine = [u for u in units if u["ref_id"] == bid and u["status"] == "done"]
        n = sum(int((u.get("result") or {}).get("count") or 0) for u in mine)
        fresh = [u for u in mine if u["id"] not in recorded]  # 重试后再次收尾时，不重复记录上次的页
        if fresh and db.q1("SELECT id FROM books WHERE id=?", bid):
            _record_parse_batch(bid, [u["page_no"] for u in fresh], sum(int((u.get("result") or {}).get("count") or 0) for u in fresh), eng)
        results.append({"book_id": bid, "title": next(u["title"] for u in units if u["ref_id"] == bid), "pages": len(mine), "questions": n})
        total_qs += n
        total_pages += len(mine)
    failed = sum(u["status"] == "failed" for u in units)
    msg = f"拆完 {total_pages} 页，入库 {total_qs} 题" + (f"，{failed} 页失败" if failed else "")
    return (
        {"books": len(results), "pages": total_pages, "questions": total_qs, "failed": failed, "results": results,
         "recorded": [u["id"] for u in units if u["status"] == "done"]},
        msg,
    )


_handler = workqueue.Handler("parse", "多本教辅批量拆题", _run_unit, _finish_parse, _unit_failed)
workqueue.HANDLERS["books_batch_parse"] = _handler
workqueue.HANDLERS["book_parse"] = _handler


def _parse_now(plan: list[tuple[dict, list[int]]], eng) -> dict:
    """同步逐页处理，供脚本和测试调用；页面上一律走并行队列。"""
    total = sum(len(ps) for _, ps in plan)
    results, step, errors = [], 0, []
    with telemetry.track_run("多本教辅批量拆题", eng.name, eng.label, eng.model_display(), total_items=total) as run:
        for b, ps in plan:
            qs, ok = 0, []
            for pno in ps:
                step += 1
                run.advance(step, eng.model_display())
                try:
                    qs += _parse_one_page(b, pno, eng, run)
                    ok.append(pno)
                except Exception as e:  # noqa: BLE001
                    errors.append(str(e)[:300])
                    _unit_failed({"ref_id": b["id"], "page_no": pno}, {}, errors[-1], eng.name)
                    if isinstance(e, QuotaExceeded):
                        raise HTTPException(429, errors[-1]) from e
            _record_parse_batch(b["id"], ok, qs, eng)
            results.append({"book_id": b["id"], "title": b["title"], "pages": len(ps), "questions": qs})
        run.error = f"{len(errors)} 页失败：{errors[0]}" if errors else ""
    return {"books": len(plan), "pages": total, "questions": sum(r["questions"] for r in results), "failed": len(errors), "results": results}


def _start_parse(kind: str, ref: tuple[str, int], plan: list[tuple[dict, list[int]]], body: dict) -> dict:
    eng = _parse_engine(body.get("engine"))
    if not body.get("async"):
        return _parse_now(plan, eng)
    # 已经在排队或处理中的页不重复提交
    plan = [(b, [p for p in ps if p not in workqueue.pending_pages(f"book:{b['id']}")]) for b, ps in plan]
    plan = [(b, ps) for b, ps in plan if ps]
    units = [{"group_key": f"book:{b['id']}", "title": b["title"], "ref_id": b["id"], "page_no": p} for b, ps in plan for p in ps]
    if not units:
        return {"books": 0, "pages": 0, "questions": 0, "message": "这些页已经在处理中"}
    jid = workqueue.submit(kind, *ref, units, eng.name, {"book_ids": [b["id"] for b, _ in plan]})
    return {"job_id": jid, "queued_books": len(plan), "queued_pages": len(units)}


@router.post("/books/batch-parse")
def batch_parse_books(body: dict = Body(default={})):
    """books: [{id, pages}] 可给每份指定页码；或 book_ids + 统一的 pages / all。"""
    per = {int(x["id"]): str(x.get("pages") or "") for x in (body.get("books") or []) if x.get("id")}
    raw_ids = list(per) or [int(x) for x in (body.get("book_ids") or [])]
    if not raw_ids:
        raise HTTPException(400, "请先选择至少一本教辅")
    plan = []
    for bid in dict.fromkeys(raw_ids):
        b = _book(bid)
        spec = {**body, "pages": per[bid], "all": not per[bid].strip()} if per else body
        if per and per[bid].strip() and not _expand_pages(per[bid], b["page_count"]):
            raise HTTPException(400, f"《{b['title']}》的页码“{per[bid]}”不对，应写成 1-20 或 3,5,8")
        plan.append((b, _resolve_target_pages(b, spec)))
    plan = [(b, ps) for b, ps in plan if ps]
    if not plan:
        return {"books": len(raw_ids), "pages": 0, "questions": 0, "results": [], "message": "所选教辅的目标页均已拆题"}
    return _start_parse("books_batch_parse", ("books", 0), plan, body)


@router.post("/books/{bid}/parse")
def parse_book(bid: int, body: dict = Body(default={})):
    b = _book(bid)
    pages = _resolve_target_pages(b, body)
    if not pages:
        return {"pages": 0, "questions": 0, "message": "所选页均已拆题"}
    return _start_parse("book_parse", ("book", bid), [(b, pages)], body)


@router.get("/book-questions")
def search_book_questions(
    book_id: int | None = None,
    book_ids: str = "",
    pages: str = "",
    q: str = "",
    kp: str = "",
    qtype: str = "",
    limit: int = 50,
    offset: int = 0,
):
    parsed_book_ids: list[int] | None = None
    if book_ids.strip():
        parsed_book_ids = [int(x) for x in re.split(r"[,\s]+", book_ids.strip()) if x.strip().isdigit()]
    elif book_id:
        parsed_book_ids = [book_id]

    parsed_pages: list[int] | None = None
    if pages.strip():
        parsed_pages = _expand_pages(pages.strip(), 999999)

    if q.strip():
        hits = matching.search_ids(q.strip(), book_ids=parsed_book_ids, limit=300)
        ids = [i for i, _ in hits]
        if not ids:
            return {"total": 0, "items": []}
        rows = {
            r["id"]: r
            for r in db.q(f"SELECT * FROM book_questions WHERE id IN ({','.join('?' * len(ids))})", *ids)
        }
        ordered = [rows[i] for i in ids if i in rows]
        if parsed_pages is not None:
            page_set = set(parsed_pages)
            ordered = [r for r in ordered if int(r.get("pdf_page") or 0) in page_set]
        if kp.strip():
            ordered = [r for r in ordered if kp.strip() in " ".join(r.get("knowledge_points") or [])]
        if qtype.strip():
            ordered = [r for r in ordered if (r.get("qtype") or "") == qtype.strip()]
        return {"total": len(ordered), "items": [bq_out(r) for r in ordered[offset : offset + limit]]}

    where, args = ["1=1"], []
    if parsed_book_ids is not None:
        if not parsed_book_ids:
            return {"total": 0, "items": []}
        where.append(f"book_id IN ({','.join('?' * len(parsed_book_ids))})")
        args.extend(parsed_book_ids)
    if parsed_pages is not None:
        if not parsed_pages:
            return {"total": 0, "items": []}
        where.append(f"pdf_page IN ({','.join('?' * len(parsed_pages))})")
        args.extend(parsed_pages)
    if kp.strip():
        where.append("knowledge_points LIKE ?")
        args.append(f"%{kp.strip()}%")
    if qtype.strip():
        where.append("qtype=?")
        args.append(qtype.strip())
    total = db.q1(f"SELECT COUNT(*) n FROM book_questions WHERE {' AND '.join(where)}", *args)["n"]
    items = db.q(
        f"SELECT * FROM book_questions WHERE {' AND '.join(where)} ORDER BY book_id DESC, pdf_page, id LIMIT ? OFFSET ?",
        *args,
        limit,
        offset,
    )
    return {"total": total, "items": [bq_out(r) for r in items]}


@router.get("/books/{bid}/pages/{pdf_page}/impact")
def book_page_reparse_impact(bid: int, pdf_page: int):
    """查询强制重拆单页前的影响范围（已人工校对题数、被讲义引用的题数）。"""
    _book(bid)
    qrows = db.q("SELECT id, verified FROM book_questions WHERE book_id=? AND pdf_page=?", bid, pdf_page)
    qids = [r["id"] for r in qrows]
    verified_cnt = sum(1 for r in qrows if r.get("verified"))
    handout_refs = 0
    if qids:
        row = db.q1(
            f"SELECT COUNT(*) n FROM handout_items WHERE book_question_id IN ({','.join('?' * len(qids))})",
            *qids,
        )
        handout_refs = int((row or {}).get("n") or 0)
    return {
        "question_count": len(qids),
        "verified_count": verified_cnt,
        "handout_refs": handout_refs,
    }


@router.patch("/book-questions/{qid}")
def patch_book_question(qid: int, body: dict = Body(...)):
    q = db.q1("SELECT * FROM book_questions WHERE id=?", qid)
    if not q:
        raise HTTPException(404, "教辅题不存在")
    allowed = {"label", "stem_text", "qtype", "options", "difficulty", "knowledge_points", "answer_text", "analysis_text", "chapter", "verified"}
    patch = {k: v for k, v in body.items() if k in allowed}
    for k in ("stem_text", "answer_text", "analysis_text"):
        if k in patch and isinstance(patch[k], str):
            patch[k] = mathfmt.repair_latex_text(patch[k])
    if "options" in patch and isinstance(patch["options"], list):
        patch["options"] = [mathfmt.repair_latex_text(str(o).strip()) for o in patch["options"] if str(o).strip()]

    old_files: list[str] = []
    b = None
    pimg = None

    def _get_page_img() -> Path:
        nonlocal b, pimg
        if pimg is None:
            b = _book(q["book_id"])
            pimg = _ensure_book_page_image(b, int(q["pdf_page"]))
        return pimg

    if "bbox" in body:
        raw_b = body["bbox"]
        if raw_b is None:
            patch["bbox"] = None
            patch["crop_rel_path"] = None
            if q.get("crop_rel_path"):
                old_files.append(q["crop_rel_path"])
        elif isinstance(raw_b, list) and len(raw_b) == 4:
            nb = [round(max(0.0, min(1000.0, float(v))), 1) for v in raw_b]
            if nb[2] > nb[0] and nb[3] > nb[1]:
                src = _get_page_img()
                tag = secrets.token_hex(3)
                cdst = FILES_DIR / "crops" / str(q["book_id"]) / f"p{q['pdf_page']}_q{qid}_{tag}.png"
                pdfutil.crop_bbox(src, nb, cdst)
                patch["bbox"] = nb
                patch["crop_rel_path"] = pdfutil.rel(cdst)
                patch.setdefault("verified", 1)
                if q.get("crop_rel_path"):
                    old_files.append(q["crop_rel_path"])

    if "figure_bbox" in body:
        raw_fb = body["figure_bbox"]
        if raw_fb is None:
            patch["figure_bbox"] = None
            patch["figure_rel_path"] = None
            patch.setdefault("verified", 1)
            if q.get("figure_rel_path"):
                old_files.append(q["figure_rel_path"])
        elif isinstance(raw_fb, list) and len(raw_fb) == 4:
            nfb = [round(max(0.0, min(1000.0, float(v))), 1) for v in raw_fb]
            if nfb[2] > nfb[0] and nfb[3] > nfb[1]:
                src = _get_page_img()
                tag = secrets.token_hex(3)
                fdst = FILES_DIR / "crops" / str(q["book_id"]) / f"p{q['pdf_page']}_q{qid}_fig_{tag}.png"
                pdfutil.crop_bbox(src, nfb, fdst, pad=6)
                patch["figure_bbox"] = nfb
                patch["figure_rel_path"] = pdfutil.rel(fdst)
                patch.setdefault("verified", 1)
                if q.get("figure_rel_path"):
                    old_files.append(q["figure_rel_path"])

    db.update("book_questions", qid, patch)
    for rp in old_files:
        try:
            pdfutil.abs_path(rp).unlink(missing_ok=True)
        except OSError:
            pass
    nq = db.q1("SELECT * FROM book_questions WHERE id=?", qid)
    matching.index_question(qid, nq["stem_text"], nq.get("knowledge_points") or [], nq.get("chapter") or "")
    return bq_out(nq)


@router.delete("/book-questions/{qid}")
def delete_book_question(qid: int):
    matching.unindex_question(qid)
    db.execute("DELETE FROM book_questions WHERE id=?", qid)
    return {"ok": True}
