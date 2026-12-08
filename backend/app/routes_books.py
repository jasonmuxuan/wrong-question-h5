"""教辅 PDF 上传、探测、目录、按页拆题与 FTS5 题目检索。"""
from __future__ import annotations

import re
import shutil
import tempfile
from datetime import datetime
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


def _run_parse_book_pages(
    b: dict,
    pages: list[int],
    eng,
    run,
    jid: int | None = None,
    progress_offset: int = 0,
    progress_total: int | None = None,
    label_prefix: str = "",
) -> int:
    pdf_path = pdfutil.abs_path(b["rel_path"])
    dpi = int(load_settings().get("render_dpi", 160))
    total_all = progress_total if progress_total is not None else len(pages)
    total_qs = 0
    for idx, pno in enumerate(pages, 1):
        cur_step = progress_offset + idx
        run.advance(cur_step, eng.model_display())
        if jid is not None:
            jobs.update(
                jid,
                progress=cur_step - 1,
                total=total_all,
                message=f"{label_prefix}正在拆解第 {pno} 页（{cur_step}/{total_all}）",
            )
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
    return total_qs


def _parse_pages(b: dict, pages: list[int], engine_name: str | None = None, jid: int | None = None) -> dict:
    eng = get_engine(engine_name, purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"拆题引擎 {eng.label} 未配置：{err}")
    with telemetry.track_run("教辅PDF拆题", eng.name, eng.label, eng.model_display(), total_items=len(pages)) as run:
        total_qs = _run_parse_book_pages(b, pages, eng, run, jid=jid)
    _record_parse_batch(b["id"], pages, total_qs, eng)
    if jid is not None:
        jobs.update(jid, progress=len(pages), total=len(pages), message="教辅拆题完成")
    return {"pages": len(pages), "questions": total_qs}


@router.post("/books/batch-parse")
def batch_parse_books(body: dict = Body(default={})):
    raw_ids = [int(x) for x in (body.get("book_ids") or [])]
    if not raw_ids:
        raise HTTPException(400, "请先选择至少一本教辅")
    eng = get_engine(body.get("engine"), purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"拆题引擎 {eng.label} 未配置：{err}")

    books = [_book(bid) for bid in dict.fromkeys(raw_ids)]
    plan = [(b, _resolve_target_pages(b, body)) for b in books]
    active_plan = [(b, ps) for b, ps in plan if ps]
    total_pages = sum(len(ps) for _, ps in active_plan)
    if total_pages == 0:
        return {"books": len(books), "pages": 0, "questions": 0, "results": [], "message": "所选教辅的目标页均已拆题"}

    def _run_batch(jid: int | None = None) -> dict:
        total_qs = 0
        offset = 0
        results = []
        with telemetry.track_run("多本教辅批量拆题", eng.name, eng.label, eng.model_display(), total_items=total_pages) as run:
            for b, ps in active_plan:
                q_cnt = _run_parse_book_pages(
                    b,
                    ps,
                    eng,
                    run,
                    jid=jid,
                    progress_offset=offset,
                    progress_total=total_pages,
                    label_prefix=f"《{b['title']}》",
                )
                offset += len(ps)
                total_qs += q_cnt
                _record_parse_batch(b["id"], ps, q_cnt, eng)
                results.append({"book_id": b["id"], "title": b["title"], "pages": len(ps), "questions": q_cnt})
        if jid is not None:
            jobs.update(
                jid,
                progress=total_pages,
                total=total_pages,
                message=f"已完成 {len(active_plan)} 本教辅拆题，共 {total_pages} 页、入库 {total_qs} 题",
            )
        return {"books": len(active_plan), "pages": total_pages, "questions": total_qs, "results": results}

    if body.get("async"):
        jid = jobs.submit(
            "books_batch_parse",
            "books",
            0,
            _run_batch,
            payload={"book_ids": [b["id"] for b, _ in active_plan]},
            total=total_pages,
        )
        return {"job_id": jid, "queued_books": len(active_plan), "queued_pages": total_pages}
    return _run_batch()


@router.post("/books/{bid}/parse")
def parse_book(bid: int, body: dict = Body(default={})):
    b = _book(bid)
    pages = _resolve_target_pages(b, body)
    if not pages:
        return {"pages": 0, "questions": 0, "message": "所选页均已拆题"}
    if body.get("async"):
        jid = jobs.submit("book_parse", "book", bid, lambda j: _parse_pages(b, pages, body.get("engine"), j), total=len(pages))
        return {"job_id": jid, "queued_pages": len(pages)}
    return _parse_pages(b, pages, body.get("engine"))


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
