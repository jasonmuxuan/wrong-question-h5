"""错题搜题匹配、讲义组合排版与导出（A4 HTML / .gddoc.md）。"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse

from . import db, matching, reports, telemetry
from .config import load_settings
from .engines import get_engine
from .export import render_gddoc_md, render_handout_html
from .routes_books import bq_out
from .routes_wrong import wrong_out

router = APIRouter(prefix="/api")


def _handout(hid: int) -> dict:
    h = db.q1("SELECT * FROM handouts WHERE id=?", hid)
    if not h:
        raise HTTPException(404, "讲义不存在")
    return h


def _item(iid: int) -> dict:
    it = db.q1("SELECT * FROM handout_items WHERE id=?", iid)
    if not it:
        raise HTTPException(404, "组合项不存在")
    return it


def _variant_history(wrong_item_id: int | None, handout_item_id: int | None) -> list[dict]:
    if wrong_item_id and handout_item_id:
        return db.q(
            "SELECT * FROM ai_variant_history WHERE wrong_item_id=? OR handout_item_id=? ORDER BY id DESC",
            wrong_item_id,
            handout_item_id,
        )
    if wrong_item_id:
        return db.q("SELECT * FROM ai_variant_history WHERE wrong_item_id=? ORDER BY id DESC", wrong_item_id)
    if handout_item_id:
        return db.q("SELECT * FROM ai_variant_history WHERE handout_item_id=? ORDER BY id DESC", handout_item_id)
    return []


def item_out(it: dict) -> dict:
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", it["wrong_item_id"]) if it.get("wrong_item_id") else None
    bq = db.q1("SELECT * FROM book_questions WHERE id=?", it["book_question_id"]) if it.get("book_question_id") else None
    cands = []
    for c in it.get("candidates") or []:
        r = db.q1(
            "SELECT b.id, b.book_id, b.label, b.pdf_page, b.stem_text, k.title book_title FROM book_questions b "
            "LEFT JOIN books k ON k.id=b.book_id WHERE b.id=?",
            c["id"],
        )
        if r:
            cands.append({**r, "score": c["score"]})
    return {
        **it,
        "included": bool(it.get("included", 1)),
        "wrong_item": wrong_out(w) if w else None,
        "book_question": bq_out(bq) if bq else None,
        "candidates": cands,
        "ai_variants": _variant_history(it.get("wrong_item_id"), it.get("id")),
    }


def handout_out(h: dict, with_items: bool = True) -> dict:
    its = db.q("SELECT * FROM handout_items WHERE handout_id=? ORDER BY sort_key, id", h["id"])
    cyc = db.q1("SELECT title FROM cycles WHERE id=?", h["cycle_id"]) if h.get("cycle_id") else None
    cls = db.q1("SELECT name FROM classes WHERE id=?", h["class_id"]) if h.get("class_id") else None
    book_ids = [int(x) for x in (h.get("book_ids") or [])]
    bound_books: list[dict] = []
    if book_ids:
        rows = {
            r["id"]: r
            for r in db.q(f"SELECT id, title, subject FROM books WHERE id IN ({','.join('?' * len(book_ids))})", *book_ids)
        }
        bound_books = [rows[bid] for bid in book_ids if bid in rows]
    out = {
        **h,
        "book_ids": book_ids,
        "books": bound_books,
        "match_strategy": h.get("match_strategy") or "best",
        "match_threshold": h.get("match_threshold"),
        "include_original": bool(h.get("include_original", 1)),
        "include_error_analysis": bool(h.get("include_error_analysis", 1)),
        "cycle_title": cyc["title"] if cyc else "",
        "class_name": cls["name"] if cls else "",
        "item_count": sum(1 for i in its if i.get("included", 1)),
    }
    if with_items:
        out["items"] = [item_out(i) for i in its]
    return out


def _resolve_match_config(body: dict, cyc: dict | None, fallback_books: list[int] | None = None) -> tuple[list[int], str, float]:
    if "book_ids" in body and body["book_ids"] is not None:
        book_ids = list(dict.fromkeys(int(x) for x in body["book_ids"]))
    elif fallback_books is not None:
        book_ids = list(dict.fromkeys(int(x) for x in fallback_books))
    elif cyc and cyc.get("book_ids"):
        book_ids = list(dict.fromkeys(int(x) for x in cyc["book_ids"]))
    else:
        book_ids = [int(b["id"]) for b in db.q("SELECT id FROM books ORDER BY id DESC")]
    strategy = str(body.get("match_strategy") or "best")
    if strategy not in ("best", "priority", "balanced"):
        strategy = "best"
    th = float(body["match_threshold"]) if body.get("match_threshold") is not None else float(load_settings().get("match_threshold", 0.30))
    return book_ids, strategy, th


def _match_wrong_item(
    w: dict,
    book_ids: list[int],
    strategy: str,
    th: float,
    used_bq: set[int],
    book_usage: dict[int, int],
) -> dict:
    if not book_ids:
        return {
            "origin": "original_only",
            "book_question_id": None,
            "match_score": 0.0,
            "match_reason": "未选择匹配教辅，暂保留原错题重练（可手动搜题或 AI 生成变式）",
            "candidates": [],
        }
    cands = matching.rank_candidates(
        w,
        book_ids=book_ids,
        exclude=used_bq,
        top=6,
        strategy=strategy,
        threshold=th,
        book_usage=book_usage,
    )
    if cands and cands[0]["score"] >= th:
        top_id = cands[0]["id"]
        used_bq.add(top_id)
        top_bid = cands[0].get("book_id")
        if top_bid:
            book_usage[int(top_bid)] = book_usage.get(int(top_bid), 0) + 1
        return {
            "origin": "book_match",
            "book_question_id": top_id,
            "match_score": cands[0]["score"],
            "match_reason": f"知识点/题干匹配度 {int(cands[0]['score'] * 100)}%",
            "candidates": cands,
        }
    return {
        "origin": "original_only",
        "book_question_id": None,
        "match_score": cands[0]["score"] if cands else 0.0,
        "match_reason": "教辅库暂无高匹配变式题，暂保留原错题重练（可手动搜题或 AI 生成变式）",
        "candidates": cands,
    }


def record_practice(hid: int) -> None:
    """排给学生的练习记到对应错题名下，老师之后标记会没会。"""
    from .routes_students import save_practice

    for it in db.q("SELECT * FROM handout_items WHERE handout_id=? AND wrong_item_id IS NOT NULL AND book_question_id IS NOT NULL AND included=1", hid):
        q = db.q1("SELECT q.*, b.title book_title FROM book_questions q JOIN books b ON b.id=q.book_id WHERE q.id=?", it["book_question_id"])
        if q:
            title = f"{q['book_title']} 第 {q['pdf_page']} 页 {q['label']}".strip()
            save_practice(it["wrong_item_id"], {**q, "source_key": f"bq:{q['id']}", "title": title}, None)


@router.post("/handouts/compose")
def compose_handout(body: dict = Body(...)):
    cycle_id = body.get("cycle_id")
    wrong_ids = [int(x) for x in (body.get("wrong_item_ids") or [])]
    if wrong_ids:
        wrongs = db.q(
            f"SELECT * FROM wrong_items WHERE id IN ({','.join('?' * len(wrong_ids))}) ORDER BY id",
            *wrong_ids,
        )
    elif cycle_id:
        wrongs = db.q("SELECT * FROM wrong_items WHERE cycle_id=? ORDER BY id", int(cycle_id))
    else:
        raise HTTPException(400, "请指定周期 cycle_id 或错题 wrong_item_ids")

    if not wrongs:
        raise HTTPException(400, "当前没有已结构化的错题，请先完成错题结构化")

    cyc = db.q1("SELECT * FROM cycles WHERE id=?", wrongs[0]["cycle_id"]) if wrongs else None
    book_ids, strategy, th = _resolve_match_config(body, cyc)
    if cyc and body.get("save_cycle_books", True) and "book_ids" in body and body["book_ids"] is not None:
        db.update("cycles", cyc["id"], {"book_ids": book_ids})

    title = str(body.get("title") or f"{(cyc or {}).get('title') or '本周'} · 错题精讲与举一反三").strip()
    subtitle = str(body.get("subtitle") or "先复盘错因，再做同类变式巩固").strip()
    hid = db.insert(
        "handouts",
        {
            "title": title,
            "subtitle": subtitle,
            "cycle_id": (cyc or {}).get("id"),
            "class_id": wrongs[0]["class_id"],
            "group_mode": str(body.get("group_mode") or "by_knowledge"),
            "include_original": int(bool(body.get("include_original", True))),
            "include_error_analysis": int(bool(body.get("include_error_analysis", True))),
            "book_ids": book_ids,
            "match_strategy": strategy,
            "match_threshold": th,
            "status": "draft",
            "created_at": db.now(),
            "updated_at": db.now(),
        },
    )

    used_bq: set[int] = set()
    book_usage: dict[int, int] = {}
    for idx, w in enumerate(wrongs, 1):
        m = _match_wrong_item(w, book_ids, strategy, th, used_bq, book_usage)
        db.insert(
            "handout_items",
            {
                "handout_id": hid,
                "wrong_item_id": w["id"],
                "sort_key": idx,
                "included": 1,
                **m,
            },
        )
    if body.get("record_practice"):
        record_practice(hid)
    return handout_out(_handout(hid))


@router.post("/handouts/{hid}/rematch")
def rematch_handout(hid: int, body: dict = Body(default={})):
    h = _handout(hid)
    cyc = db.q1("SELECT * FROM cycles WHERE id=?", h["cycle_id"]) if h.get("cycle_id") else None
    fallback_books = h.get("book_ids") if "book_ids" not in body else None
    merged_body = {
        **body,
        "match_strategy": body.get("match_strategy") or h.get("match_strategy") or "best",
        "match_threshold": body["match_threshold"] if "match_threshold" in body else h.get("match_threshold"),
    }
    book_ids, strategy, th = _resolve_match_config(merged_body, cyc, fallback_books=fallback_books)
    if cyc and body.get("save_cycle_books", True) and "book_ids" in body and body["book_ids"] is not None:
        db.update("cycles", cyc["id"], {"book_ids": book_ids})

    preserve_manual = body.get("preserve_manual", True) is not False
    its = db.q("SELECT * FROM handout_items WHERE handout_id=? ORDER BY sort_key, id", hid)
    used_bq: set[int] = set()
    book_usage: dict[int, int] = {}
    if preserve_manual:
        for it in its:
            if it.get("origin") in ("manual_search", "ai_variant") and it.get("book_question_id"):
                bq_id = int(it["book_question_id"])
                used_bq.add(bq_id)
                bq = db.q1("SELECT book_id FROM book_questions WHERE id=?", bq_id)
                if bq:
                    book_usage[int(bq["book_id"])] = book_usage.get(int(bq["book_id"]), 0) + 1

    for it in its:
        if preserve_manual and it.get("origin") in ("manual_search", "ai_variant"):
            continue
        w = db.q1("SELECT * FROM wrong_items WHERE id=?", it["wrong_item_id"]) if it.get("wrong_item_id") else None
        if not w:
            continue
        m = _match_wrong_item(w, book_ids, strategy, th, used_bq, book_usage)
        db.update("handout_items", it["id"], m)

    db.update(
        "handouts",
        hid,
        {"book_ids": book_ids, "match_strategy": strategy, "match_threshold": th, "updated_at": db.now()},
    )
    return handout_out(_handout(hid))


@router.get("/handouts")
def list_handouts(cycle_id: int | None = None):
    if cycle_id:
        rows = db.q("SELECT * FROM handouts WHERE cycle_id=? ORDER BY id DESC", cycle_id)
    else:
        rows = db.q("SELECT * FROM handouts ORDER BY id DESC")
    return [handout_out(h, with_items=False) for h in rows]


@router.get("/handouts/{hid}")
def get_handout(hid: int):
    return handout_out(_handout(hid))


@router.patch("/handouts/{hid}")
def patch_handout(hid: int, body: dict = Body(...)):
    _handout(hid)
    allowed = {"title", "subtitle", "group_mode", "include_original", "include_error_analysis", "status"}
    patch = {k: v for k, v in body.items() if k in allowed}
    for bk in ("include_original", "include_error_analysis"):
        if bk in patch:
            patch[bk] = int(bool(patch[bk]))
    patch["updated_at"] = db.now()
    db.update("handouts", hid, patch)
    return handout_out(_handout(hid))


@router.delete("/handouts/{hid}")
def delete_handout(hid: int):
    _handout(hid)
    db.execute("DELETE FROM handout_items WHERE handout_id=?", hid)
    db.execute("DELETE FROM handouts WHERE id=?", hid)
    return {"ok": True}


@router.patch("/handout-items/{iid}")
def patch_handout_item(iid: int, body: dict = Body(...)):
    it = _item(iid)
    action = body.get("action")
    if action == "toggle":
        db.update("handout_items", iid, {"included": int(not bool(it.get("included", 1)))})
    elif action == "original_only":
        db.update("handout_items", iid, {"origin": "original_only", "book_question_id": None, "match_reason": "教师切换为原错题重练"})
    elif action == "use_book":
        bq_id = int(body.get("book_question_id") or 0)
        bq = db.q1("SELECT * FROM book_questions WHERE id=?", bq_id)
        if not bq:
            raise HTTPException(404, "教辅题目不存在")
        db.update(
            "handout_items",
            iid,
            {"origin": "manual_search", "book_question_id": bq_id, "match_reason": "教师手动搜题选定", "included": 1},
        )
    elif action == "swap":
        cands = it.get("candidates") or []
        if not cands:
            raise HTTPException(400, "暂无其他候选变式题，请使用搜题检索")
        cur_id = it.get("book_question_id")
        ids = [c["id"] for c in cands]
        nxt_idx = (ids.index(cur_id) + 1) % len(ids) if cur_id in ids else 0
        nxt = cands[nxt_idx]
        db.update(
            "handout_items",
            iid,
            {"origin": "book_match", "book_question_id": nxt["id"], "match_score": nxt["score"], "match_reason": f"候选切换（匹配度 {int(nxt['score']*100)}%）"},
        )
    elif action == "ai_variant":
        w = db.q1("SELECT * FROM wrong_items WHERE id=?", it["wrong_item_id"]) if it.get("wrong_item_id") else None
        if not w:
            raise HTTPException(400, "缺少原错题上下文")
        eng = get_engine(body.get("engine"), purpose="parse")
        with telemetry.track_run("AI举一反三变式", eng.name, eng.label, eng.model_display(), total_items=1) as run:
            var = eng.generate_variant(w, w.get("subject") or "数学")
            run.record_usage(eng.last_usage, images=0)
        used_model = str((eng.last_usage or {}).get("model") or eng.model_display() or eng.name)
        vid = db.insert(
            "ai_variant_history",
            {
                "wrong_item_id": it.get("wrong_item_id"),
                "handout_item_id": iid,
                "stem_text": var["stem_text"],
                "options": var.get("options") or [],
                "answer_text": var.get("answer_text") or "",
                "analysis_text": var.get("analysis_text") or "",
                "engine": eng.name,
                "model_name": used_model,
                "created_at": db.now(),
            },
        )
        should_apply = body.get("apply", True) is not False
        if should_apply:
            db.update(
                "handout_items",
                iid,
                {
                    "origin": "ai_variant",
                    "book_question_id": None,
                    "custom_stem": var["stem_text"],
                    "custom_options": var.get("options") or [],
                    "custom_answer": var.get("answer_text") or "",
                    "custom_analysis": var.get("analysis_text") or "",
                    "match_reason": f"由 {eng.label} 生成举一反三变式（需复核）",
                    "included": 1,
                },
            )
        out = item_out(_item(iid))
        out["generated_variant"] = db.q1("SELECT * FROM ai_variant_history WHERE id=?", vid)
        return out
    elif action == "apply_ai_variant":
        vid = int(body.get("variant_id") or 0)
        v = db.q1("SELECT * FROM ai_variant_history WHERE id=?", vid)
        if not v:
            raise HTTPException(404, "AI 变式历史记录不存在")
        db.update(
            "handout_items",
            iid,
            {
                "origin": "ai_variant",
                "book_question_id": None,
                "custom_stem": v.get("stem_text") or "",
                "custom_options": v.get("options") or [],
                "custom_answer": v.get("answer_text") or "",
                "custom_analysis": v.get("analysis_text") or "",
                "match_reason": f"已选用 AI 变式记录（{v.get('model_name') or v.get('engine') or 'AI'}）",
                "included": 1,
            },
        )
    elif action == "edit":
        allowed = {"custom_stem", "custom_options", "custom_answer", "custom_analysis"}
        db.update("handout_items", iid, {k: v for k, v in body.items() if k in allowed})
    else:
        raise HTTPException(400, "不支持的操作类型")
    return item_out(_item(iid))


@router.delete("/ai-variants/{vid}")
def delete_ai_variant(vid: int):
    db.execute("DELETE FROM ai_variant_history WHERE id=?", vid)
    return {"ok": True}


@router.post("/handouts/{hid}/reorder")
def reorder_handout(hid: int, body: dict = Body(...)):
    _handout(hid)
    ids = [int(x) for x in (body.get("item_ids") or [])]
    for idx, iid in enumerate(ids, 1):
        db.execute("UPDATE handout_items SET sort_key=? WHERE id=? AND handout_id=?", idx, iid, hid)
    return handout_out(_handout(hid))


@router.get("/handouts/{hid}/export.html", response_class=HTMLResponse)
def export_handout_html(hid: int, teacher: int = 0):
    h = handout_out(_handout(hid))
    return HTMLResponse(render_handout_html(h, h["items"], teacher_default=bool(teacher)))


@router.get("/handouts/{hid}/export.gddoc.md", response_class=PlainTextResponse)
def export_handout_gddoc(hid: int):
    h = handout_out(_handout(hid))
    md = render_gddoc_md(h, h["items"])
    return PlainTextResponse(
        md,
        headers={"Content-Disposition": f'attachment; filename="handout_{hid}.gddoc.md"'},
    )


@router.get("/handouts/{hid}/mistake-report.html", response_class=HTMLResponse)
def export_mistake_report_html(hid: int, download: int = 0):
    h = handout_out(_handout(hid))
    cyc = db.q1("SELECT * FROM cycles WHERE id=?", h["cycle_id"]) if h.get("cycle_id") else None
    html_str = reports.render_mistake_analysis_report(h, h["items"], cyc)
    headers = {"Content-Disposition": f'attachment; filename="mistake_report_{hid}.html"'} if download else {}
    return HTMLResponse(html_str, headers=headers)


@router.get("/handouts/{hid}/exam-report.html", response_class=HTMLResponse)
def export_exam_report_html(hid: int, download: int = 0):
    h = handout_out(_handout(hid))
    html_str = reports.render_exam_paper_report(h, h["items"])
    headers = {"Content-Disposition": f'attachment; filename="exam_report_{hid}.html"'} if download else {}
    return HTMLResponse(html_str, headers=headers)


@router.post("/handouts/{hid}/exam-report/enrich")
def enrich_exam_report(hid: int, body: dict = Body(default={})):
    import json

    h = handout_out(_handout(hid))
    active = [it for it in h["items"] if it.get("included", True)]
    if not active:
        raise HTTPException(400, "当前讲义没有纳入任何题目")
    eng = get_engine(body.get("engine"), purpose="parse")
    ok, err = eng.configured()
    if not ok:
        raise HTTPException(400, f"引擎 {eng.label} 未配置：{err}")

    payload = []
    subject = "数学"
    for idx, it in enumerate(active, 1):
        w = it.get("wrong_item") or {}
        bq = it.get("book_question") or {}
        subject = w.get("subject") or subject
        stem = (
            w.get("stem_text")
            if it.get("origin") == "original_only"
            else (it.get("custom_stem") or bq.get("stem_text") or "")
        )
        opts = (
            w.get("options")
            if it.get("origin") == "original_only"
            else (it.get("custom_options") or bq.get("options") or [])
        )
        payload.append(
            {
                "item_id": it["id"],
                "seq": idx,
                "qtype": (bq.get("qtype") or w.get("qtype") or "解答题"),
                "stem_text": stem,
                "options": opts,
                "answer_text": (it.get("custom_answer") or bq.get("answer_text") or w.get("correct_answer") or ""),
                "knowledge_points": (w.get("knowledge_points") or bq.get("knowledge_points") or []),
                "error_tags": w.get("error_tags") or [],
                "error_analysis": w.get("error_analysis") or "",
                "teach_tip": w.get("teach_tip") or "",
            }
        )

    with telemetry.track_run("命题者视角出卷剖析", eng.name, eng.label, eng.model_display(), total_items=len(payload)) as run:
        items_out = eng.generate_setter_report(h["title"], payload, subject)
        run.record_usage(eng.last_usage, images=0)

    db.update(
        "handouts",
        hid,
        {
            "setter_report_json": json.dumps({"engine": eng.name, "model": eng.model_display(), "items": items_out}, ensure_ascii=False),
            "updated_at": db.now(),
        },
    )
    return {"ok": True, "count": len(items_out), "engine": eng.name, "model": eng.model_display()}
