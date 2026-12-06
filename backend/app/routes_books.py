"""教辅 PDF 上传、探测、目录、按页拆题与 FTS5 题目检索。"""
from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from . import db, jobs, matching, pdfutil, telemetry
from .config import CACHE_DIR, FILES_DIR, load_settings
from .engines import get_engine

router = APIRouter(prefix="/api")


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
):
    if Path(file.filename or "").suffix.lower() != ".pdf":
        raise HTTPException(400, "教辅只支持 PDF 文件")
    d = FILES_DIR / "books"
    with tempfile.NamedTemporaryFile(dir=d, delete=False, suffix=".pdf") as tmp:
        shutil.copyfileobj(file.file, tmp, length=4 << 20)
        tmp_path = Path(tmp.name)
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
    db.update("books", bid, data)
    if "page_offset" in data:
        off = int(data["page_offset"] or 0)
        for t in db.q("SELECT * FROM book_toc WHERE book_id=? AND book_page IS NOT NULL", bid):
            db.update("book_toc", t["id"], {"pdf_page": min(b["page_count"], max(1, t["book_page"] + off))})
    return book_out(_book(bid))


@router.delete("/books/{bid}")
def delete_book(bid: int):
    b = _book(bid)
    for r in db.q("SELECT id FROM book_questions WHERE book_id=?", bid):
        matching.unindex_question(r["id"])
    for t in ("book_questions", "book_pages", "book_toc"):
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


@router.get("/books/{bid}/pages")
def list_book_pages(bid: int):
    _book(bid)
    return db.q("SELECT * FROM book_pages WHERE book_id=? ORDER BY pdf_page", bid)


def _parse_pages(b: dict, pages: list[int], engine_name: str | None = None, jid: int | None = None) -> dict:
    eng = get_engine(engine_name, purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"拆题引擎 {eng.label} 未配置：{err}")
    pdf_path = pdfutil.abs_path(b["rel_path"])
    dpi = int(load_settings().get("render_dpi", 160))
    total_qs = 0
    with telemetry.track_run("教辅PDF拆题", eng.name, eng.label, eng.model_display(), total_items=len(pages)) as run:
        for idx, pno in enumerate(pages, 1):
            run.advance(idx, eng.model_display())
            if jid is not None:
                jobs.update(jid, progress=idx - 1, total=len(pages), message=f"正在拆解第 {pno} 页（{idx}/{len(pages)}）")
            pimg = CACHE_DIR / "books" / str(b["id"]) / f"p{pno:04d}_{dpi}.png"
            if not pimg.exists():
                pdfutil.render_pdf_page(pdf_path, pno - 1, pimg, dpi=dpi)
            txt = pdfutil.page_text(pdf_path, pno - 1) if b.get("has_text_layer") else ""
            try:
                qs = eng.parse_book_page(pimg, b.get("subject") or "数学", txt)
                run.record_usage(eng.last_usage, images=1)
                for old in db.q("SELECT id FROM book_questions WHERE book_id=? AND pdf_page=?", b["id"], pno):
                    matching.unindex_question(old["id"])
                db.execute("DELETE FROM book_questions WHERE book_id=? AND pdf_page=?", b["id"], pno)
                for qno, q in enumerate(qs, 1):
                    crop_rel = None
                    if q.get("bbox"):
                        cdst = FILES_DIR / "crops" / str(b["id"]) / f"p{pno}_q{qno}.png"
                        pdfutil.crop_bbox(pimg, q["bbox"], cdst)
                        crop_rel = pdfutil.rel(cdst)
                    fig_rel = None
                    if q.get("figure_bbox"):
                        fdst = FILES_DIR / "crops" / str(b["id"]) / f"p{pno}_q{qno}_fig.png"
                        pdfutil.crop_bbox(pimg, q["figure_bbox"], fdst, pad=6)
                        fig_rel = pdfutil.rel(fdst)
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
                    total_qs += 1
                db.execute(
                    "INSERT INTO book_pages(book_id, pdf_page, status, error, question_count, updated_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(book_id, pdf_page) DO UPDATE SET status=excluded.status, error='', question_count=excluded.question_count, updated_at=excluded.updated_at",
                    b["id"],
                    pno,
                    "done",
                    "",
                    len(qs),
                    db.now(),
                )
            except Exception as e:  # noqa: BLE001
                db.execute(
                    "INSERT INTO book_pages(book_id, pdf_page, status, error, question_count, updated_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(book_id, pdf_page) DO UPDATE SET status='failed', error=excluded.error, updated_at=excluded.updated_at",
                    b["id"],
                    pno,
                    "failed",
                    str(e)[:300],
                    0,
                    db.now(),
                )
    if jid is not None:
        jobs.update(jid, progress=len(pages), total=len(pages), message="教辅拆题完成")
    return {"pages": len(pages), "questions": total_qs}


@router.post("/books/{bid}/parse")
def parse_book(bid: int, body: dict = Body(default={})):
    b = _book(bid)
    if body.get("all"):
        pages = list(range(1, b["page_count"] + 1))
    elif body.get("pages"):
        pages = _expand_pages(str(body["pages"]), b["page_count"])
    else:
        pages = list(range(1, min(b["page_count"], 5) + 1))
    if not body.get("force"):
        done = {r["pdf_page"] for r in db.q("SELECT pdf_page FROM book_pages WHERE book_id=? AND status='done'", bid)}
        pages = [p for p in pages if p not in done]
    if not pages:
        return {"pages": 0, "questions": 0, "message": "所选页均已拆题"}
    if body.get("async"):
        jid = jobs.submit("book_parse", "book", bid, lambda j: _parse_pages(b, pages, body.get("engine"), j), total=len(pages))
        return {"job_id": jid, "queued_pages": len(pages)}
    return _parse_pages(b, pages, body.get("engine"))


@router.get("/book-questions")
def search_book_questions(
    book_id: int | None = None,
    q: str = "",
    kp: str = "",
    qtype: str = "",
    limit: int = 50,
    offset: int = 0,
):
    book_ids = [book_id] if book_id else None
    if q.strip():
        hits = matching.search_ids(q.strip(), book_ids=book_ids, limit=200)
        ids = [i for i, _ in hits]
        if not ids:
            return {"total": 0, "items": []}
        rows = {
            r["id"]: r
            for r in db.q(f"SELECT * FROM book_questions WHERE id IN ({','.join('?' * len(ids))})", *ids)
        }
        ordered = [rows[i] for i in ids if i in rows]
        if kp.strip():
            ordered = [r for r in ordered if kp.strip() in " ".join(r.get("knowledge_points") or [])]
        if qtype.strip():
            ordered = [r for r in ordered if (r.get("qtype") or "") == qtype.strip()]
        return {"total": len(ordered), "items": [bq_out(r) for r in ordered[offset : offset + limit]]}

    where, args = ["1=1"], []
    if book_id:
        where.append("book_id=?")
        args.append(book_id)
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


@router.patch("/book-questions/{qid}")
def patch_book_question(qid: int, body: dict = Body(...)):
    q = db.q1("SELECT * FROM book_questions WHERE id=?", qid)
    if not q:
        raise HTTPException(404, "教辅题不存在")
    allowed = {"label", "stem_text", "qtype", "options", "difficulty", "knowledge_points", "answer_text", "analysis_text", "chapter", "verified"}
    patch = {k: v for k, v in body.items() if k in allowed}
    db.update("book_questions", qid, patch)
    nq = db.q1("SELECT * FROM book_questions WHERE id=?", qid)
    matching.index_question(qid, nq["stem_text"], nq.get("knowledge_points") or [], nq.get("chapter") or "")
    return bq_out(nq)


@router.delete("/book-questions/{qid}")
def delete_book_question(qid: int):
    matching.unindex_question(qid)
    db.execute("DELETE FROM book_questions WHERE id=?", qid)
    return {"ok": True}
