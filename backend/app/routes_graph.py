"""知识星云接口：图谱、改知识点关联、知识点搜索、教辅举一反三。"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Query

from . import db, kpgraph, matching
from .routes_books import bq_out

router = APIRouter(prefix="/api")


def _wrong(wid: int) -> dict:
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        raise HTTPException(404, "错题记录不存在")
    return w


@router.get("/knowledge-graph")
def knowledge_graph(
    class_id: int | None = None,
    student_id: int | None = None,
    cycle_id: list[int] | None = Query(default=None),
    include_neighbors: bool = True,
):
    return kpgraph.build_graph(class_id=class_id, student_id=student_id, cycle_ids=cycle_id, neighbors=include_neighbors)


@router.get("/knowledge-points")
def knowledge_points(course: str, q: str = "", limit: int = Query(default=20, ge=1, le=100)):
    try:
        return kpgraph.search_kps(course, q, limit)
    except kpgraph.KpError as e:
        raise HTTPException(400, str(e))


@router.get("/wrong-items/{wid}/kps")
def get_item_kps(wid: int):
    w = _wrong(wid)
    stage = kpgraph._stage(w)
    course = kpgraph.course_of(stage, w.get("subject") or "")
    raw = [str(k) for k in (w.get("knowledge_points") or [])]
    return {
        "course": course,
        "courses": kpgraph.stage_courses(stage),
        "kps": kpgraph.refs_of(wid),
        "raw": raw,
        "unmatched": [k for k in raw if not (course and kpgraph.locate(course, k))],
    }


@router.put("/wrong-items/{wid}/kps")
def put_item_kps(wid: int, body: dict = Body(...)):
    """body: {"course": 本题课程, "kps": [{"course","kp_path","status"}]}，为完整列表。"""
    _wrong(wid)
    try:
        kpgraph.replace_refs(wid, str(body.get("course") or ""), list(body.get("kps") or []))
    except kpgraph.KpError as e:
        raise HTTPException(400, str(e))
    return get_item_kps(wid)


@router.get("/wrong-items/{wid}/practice")
def item_practice(wid: int, focus: str = "", limit: int = Query(default=12, ge=1, le=50)):
    """教辅里与这道错题考同一（或相近）知识点的题；只列有明确关联依据的，没有就返回空。"""
    w = _wrong(wid)
    names = [r["name"] for r in kpgraph.refs_of(wid)] + [str(k) for k in (w.get("knowledge_points") or [])]
    names = list(dict.fromkeys(n for n in names if n))
    if focus in names:
        names = [focus, *[n for n in names if n != focus]]
    courses = list(dict.fromkeys(r["course"] for r in kpgraph.refs_of(wid)))

    def canon(name: str) -> str:
        for c in courses:
            if found := kpgraph.locate(c, name):
                return found[0][-1]
        return matching.norm_kp(name)

    links = matching.linked_questions(wid, names, qtype=w.get("qtype") or "", canon=canon)
    out = []
    for link in links[:limit]:
        q = db.q1("SELECT * FROM book_questions WHERE id=?", link["id"])
        if q:
            out.append({**bq_out(q), "link": {k: link[k] for k in ("type", "kp", "matched")}})
    cov = db.q1("SELECT COUNT(*) books, COALESCE(SUM(page_count),0) pages FROM books") or {}
    return {
        "total": len(links),
        "items": out,
        "coverage": {
            "books": cov["books"],
            "pages": cov["pages"],
            "parsed_pages": db.q1("SELECT COUNT(*) n FROM book_pages WHERE status='done'")["n"],
            "questions": db.q1("SELECT COUNT(*) n FROM book_questions")["n"],
        },
    }
