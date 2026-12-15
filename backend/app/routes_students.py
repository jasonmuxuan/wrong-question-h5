"""学生名册、作业归属、学生的错题与举一反三记录。"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Query, Request

from . import db, jobs, pdfutil, students, workqueue
from .engines import get_engine
from .routes_collect import _cls, _cycle, page_units
from .routes_graph import item_practice
from .routes_wrong import wrong_out

router = APIRouter(prefix="/api")
PRACTICE = {"todo": "没做", "weak": "还不会", "ok": "会了"}


def _student(sid: int) -> dict:
    s = db.q1("SELECT * FROM students WHERE id=?", sid)
    if not s:
        raise HTTPException(404, "学生不存在")
    return s


def _is_local(request: Request) -> bool:
    """完整电话只给本机；开了局域网访问时，别的设备只能看到打码的。"""
    return (request.client.host if request.client else "") in ("127.0.0.1", "::1", "testclient")


def student_out(s: dict, full: bool = False) -> dict:
    out = {k: v for k, v in s.items() if k != "phone"}
    out["phone_masked"] = students.mask_phone(s.get("phone"))
    if full:
        out["phone"] = s.get("phone") or ""
    return out


_COUNTS = """,
  (SELECT COUNT(*) FROM wrong_items w WHERE w.student_id=s.id) wrong_count,
  (SELECT COUNT(*) FROM student_practice p JOIN wrong_items w ON w.id=p.wrong_item_id WHERE w.student_id=s.id) practice_count,
  (SELECT COUNT(*) FROM student_practice p JOIN wrong_items w ON w.id=p.wrong_item_id WHERE w.student_id=s.id AND p.status='ok') practice_ok,
  (SELECT COUNT(*) FROM pages g WHERE g.student_id=s.id) page_count"""


def _fields(body: dict, class_id: int, sid: int | None = None) -> dict:
    out = {}
    if "name" in body:
        out["name"] = " ".join(str(body["name"] or "").split())[:30]
        if not out["name"]:
            raise HTTPException(400, "请填写学生姓名")
    if "student_no" in body:
        out["student_no"] = students.norm_no(body["student_no"])[:30]
        dup = out["student_no"] and db.q1(
            "SELECT id, name FROM students WHERE class_id=? AND student_no=? AND id!=?", class_id, out["student_no"], sid or 0
        )
        if dup:
            raise HTTPException(409, f"学号 {out['student_no']} 已经是 {dup['name']} 的")
    if "phone" in body:
        out["phone"] = "".join(c for c in str(body["phone"] or "") if c.isdigit() or c in "+-")[:20]
    if "note" in body:
        out["note"] = str(body["note"] or "")[:200]
    return out


@router.get("/students")
def list_students(class_id: int | None = None):
    sql = f"SELECT s.*, c.name class_name{_COUNTS} FROM students s LEFT JOIN classes c ON c.id=s.class_id"
    rows = db.q(sql + " WHERE s.class_id=? ORDER BY s.student_no='', s.student_no, s.id", class_id) if class_id else db.q(sql + " ORDER BY s.id DESC")
    return [student_out(s) for s in rows]


@router.post("/students")
def create_student(body: dict = Body(...)):
    class_id = int(body.get("class_id") or 0)
    _cls(class_id)
    data = _fields({"name": "", **body}, class_id)
    sid = db.insert("students", {**data, "class_id": class_id, "created_at": db.now()})
    return {**student_out(_student(sid)), "rematched": students.rematch(class_id)}


@router.post("/students/bulk")
def bulk_students(body: dict = Body(...)):
    """rows: [{name, student_no, phone}]；也兼容只有姓名的 names / text。学号已有则更新，没学号且已有同名则跳过。"""
    class_id = int(body.get("class_id") or 0)
    _cls(class_id)
    rows = body.get("rows")
    if rows is None:
        rows = [{"name": x} for x in (body.get("names") or str(body.get("text") or "").splitlines())]
    created, updated, skipped = [], 0, []
    with db.tx():
        for r in rows:
            name, no = " ".join(str(r.get("name") or "").split())[:30], students.norm_no(r.get("student_no"))[:30]
            if not name:
                continue
            cur = db.q1("SELECT * FROM students WHERE class_id=? AND student_no=?", class_id, no) if no else None
            same = db.q("SELECT * FROM students WHERE class_id=? AND name=?", class_id, name)
            blank = [s for s in same if not s["student_no"]]
            if not cur and no and len(same) == 1 and blank:
                cur = same[0]  # 原来只有姓名，这次补上学号
            if cur:
                data = _fields({"name": name, "student_no": no, **({"phone": r["phone"]} if r.get("phone") else {})}, class_id, cur["id"])
                db.update("students", cur["id"], data)
                updated += 1
            elif not no and same:
                skipped.append(name)
            else:
                data = _fields({"name": name, "student_no": no, "phone": r.get("phone") or ""}, class_id)
                created.append(db.insert("students", {**data, "class_id": class_id, "created_at": db.now()}))
    rematched = students.rematch(class_id)
    if body.get("rows") is None:
        return [student_out(_student(i)) for i in created]
    return {"created": len(created), "updated": updated, "skipped": skipped, "rematched": rematched}


@router.get("/students/{sid}")
def get_student(sid: int, request: Request):
    s = db.q1(f"SELECT s.*, c.name class_name{_COUNTS} FROM students s LEFT JOIN classes c ON c.id=s.class_id WHERE s.id=?", sid)
    if not s:
        raise HTTPException(404, "学生不存在")
    return student_out(s, full=_is_local(request))


@router.patch("/students/{sid}")
def patch_student(sid: int, body: dict = Body(...)):
    s = _student(sid)
    db.update("students", sid, _fields(body, s["class_id"], sid))
    return {**student_out(_student(sid)), "rematched": students.rematch(s["class_id"])}


@router.delete("/students/{sid}")
def delete_student(sid: int, move_to: int | None = None, unassign: bool = False):
    s = _student(sid)
    n = db.q1("SELECT (SELECT COUNT(*) FROM pages WHERE student_id=?) p, (SELECT COUNT(*) FROM wrong_items WHERE student_id=?) w", sid, sid)
    if (n["p"] or n["w"]) and not move_to and not unassign:
        raise HTTPException(409, f"{s['name']} 名下有 {n['p']} 页作业、{n['w']} 道错题，请先选择转给谁")
    if move_to:
        t = _student(move_to)
        if t["class_id"] != s["class_id"] or t["id"] == sid:
            raise HTTPException(400, "只能转给同班的另一位学生")
        with db.tx():
            db.execute("UPDATE pages SET match_status='manual', match_reason=? WHERE student_id=?", f"从{s['name']}转来", sid)
            for table in ("pages", "question_cuts", "wrong_items", "uploads"):
                db.execute(f"UPDATE {table} SET student_id=? WHERE student_id=?", move_to, sid)
    db.execute("DELETE FROM students WHERE id=?", sid)  # 剩下的由触发器改成未指定
    return {"ok": True}


# ───────────── 认学生 ─────────────

def _blank_after(page: dict, rows: list[dict]) -> list[int]:
    """同一份文件里，紧跟在后面、没写姓名也没定下来的页。"""
    out, want = [], (page["source_page"] or 1) + 1
    for p in rows:
        if p["upload_id"] != page["upload_id"] or (p["source_page"] or 1) < want:
            continue
        if (p["source_page"] or 1) != want or p["student_id"] or p["match_status"] != "need" or p["name_read"] or p["no_read"]:
            break
        out.append(p["id"])
        want += 1
    return out


@router.get("/cycles/{cyc_id}/assignments")
def cycle_assignments(cyc_id: int):
    cyc = _cycle(cyc_id)
    rows = db.q(
        "SELECT p.*, u.original_name, s.name student_name, s.student_no FROM pages p LEFT JOIN uploads u ON u.id=p.upload_id "
        "LEFT JOIN students s ON s.id=p.student_id WHERE p.cycle_id=? ORDER BY p.upload_id, p.source_page, p.id",
        cyc_id,
    )
    out, prev = [], None
    for p in rows:
        item = {
            "id": p["id"],
            "file": p["original_name"] or "作业",
            "page_no": p["source_page"] or 1,
            "url": pdfutil.file_url(p["rel_path"]),
            "width": p["width"],
            "height": p["height"],
            "name_read": p["name_read"] or "",
            "no_read": p["no_read"] or "",
            "name_bbox": p["name_bbox"],
            "status": p["match_status"] or "",
            "reason": p["match_reason"] or "",
            "student_id": p["student_id"],
            "student_name": p["student_name"] or "",
            "student_no": p["student_no"] or "",
            "code": "",
            "candidates": [],
            "blank_after": [],
        }
        if not p["student_id"]:
            if p["match_status"] == "need":
                m = students.match(cyc["class_id"], p["name_read"], p["no_read"])
                item.update(code=m["code"], candidates=m["candidates"], reason=m["reason"])
                if m["code"] == "没写姓名" and prev and prev["upload_id"] == p["upload_id"] and prev["student_id"]:
                    item["candidates"] = [prev["student_id"]]
                    item["reason"] = f"这一页没写姓名，上一页是{prev['student_name']}"
                item["blank_after"] = _blank_after(p, rows)
            else:
                item["code"], item["reason"] = "还没识别", "还没读过这一页的姓名"
        out.append(item)
        prev = p
    return {"class_id": cyc["class_id"], "items": out, "pending": sum(not x["student_id"] for x in out)}


@router.post("/cycles/{cyc_id}/assignments")
def set_assignment(cyc_id: int, body: dict = Body(...)):
    """page_ids + student_id（老师选）；或 page_ids + new_student（新建后归属）。"""
    cyc = _cycle(cyc_id)
    ids = [int(x) for x in (body.get("page_ids") or [])]
    ok = {r["id"] for r in db.q("SELECT id FROM pages WHERE cycle_id=?", cyc_id)}
    if not ids or not set(ids) <= ok:
        raise HTTPException(400, "请选择本周期里的作业页")
    rematched = 0
    with db.tx():
        if body.get("new_student"):
            data = _fields({"name": "", **body["new_student"]}, cyc["class_id"])
            sid = db.insert("students", {**data, "class_id": cyc["class_id"], "created_at": db.now()})
        else:
            sid = int(body.get("student_id") or 0)
            if _student(sid)["class_id"] != cyc["class_id"]:
                raise HTTPException(400, "这位学生不在本班")
        students.assign(ids, sid, "manual", "老师选择")
    if body.get("new_student"):
        rematched = students.rematch(cyc["class_id"])
    return {"student": student_out(_student(sid)), "pages": len(ids), "rematched": rematched}


@router.post("/cycles/{cyc_id}/read-names")
def read_names(cyc_id: int, body: dict = Body(default={})):
    """只读姓名，不动切题框。默认处理还没读过的页；force 时重读所有没定下来的页。"""
    _cycle(cyc_id)
    where = "match_status IN ('','need')" if body.get("force") else "match_status=''"
    rows = db.q(f"SELECT * FROM pages WHERE cycle_id=? AND student_id IS NULL AND {where} ORDER BY id", cyc_id)
    if not rows:
        return {"message": "没有需要识别的作业"}
    eng = get_engine(body.get("engine"), purpose="parse")
    good, err = eng.configured()
    if not good:
        raise HTTPException(400, f"识别引擎 {eng.label} 未配置：{err}")
    try:
        return {"job_id": workqueue.submit("read_names", "cycle", cyc_id, page_units(rows), eng.name, unique_msg="正在识别姓名，请等这次完成"), "pages": len(rows)}
    except jobs.Busy as e:
        raise HTTPException(409, str(e)) from e


# ───────────── 学生的错题与举一反三 ─────────────

@router.get("/students/{sid}/wrong-items")
def student_wrong_items(sid: int):
    _student(sid)
    cnt = {
        r["wrong_item_id"]: r
        for r in db.q(
            "SELECT p.wrong_item_id, COUNT(*) total, SUM(p.status='ok') ok, SUM(p.status='weak') weak FROM student_practice p "
            "JOIN wrong_items w ON w.id=p.wrong_item_id WHERE w.student_id=? GROUP BY p.wrong_item_id",
            sid,
        )
    }
    out = []
    for w in db.q("SELECT * FROM wrong_items WHERE student_id=? ORDER BY id DESC", sid):
        c = cnt.get(w["id"]) or {}
        out.append({**wrong_out(w), "practice": {k: int(c.get(k) or 0) for k in ("total", "ok", "weak")}})
    return out


def _variants(wid: int) -> list[dict]:
    # 错题编号会复用，早于本题的变式属于已删除的旧题
    return db.q(
        "SELECT v.* FROM ai_variant_history v JOIN wrong_items w ON w.id=v.wrong_item_id WHERE v.wrong_item_id=? AND v.created_at>=w.created_at ORDER BY v.id",
        wid,
    )


def _sources(wid: int, limit: int) -> list[dict]:
    """这道错题目前能找到的举一反三：教辅里同考点的题 + 生成过的 AI 变式。"""
    out = []
    for q in item_practice(wid, focus="", limit=limit)["items"]:
        out.append({
            "source_key": f"bq:{q['id']}", "title": f"{q['book_title']} 第 {q['pdf_page']} 页 {q['label']}".strip(), "stem_text": q["stem_text"],
            "options": q["options"], "answer_text": q["answer_text"], "analysis_text": q["analysis_text"], "crop_url": q["crop_url"],
        })
    for i, v in enumerate(_variants(wid), 1):
        out.append({"source_key": f"ai:{v['id']}", "title": f"AI 变式 {i}", "crop_url": None, **{k: v[k] for k in ("stem_text", "options", "answer_text", "analysis_text")}})
    return out


@router.get("/wrong-items/{wid}/practice-records")
def practice_records(wid: int, limit: int = Query(default=6, ge=1, le=20)):
    if not db.q1("SELECT id FROM wrong_items WHERE id=?", wid):
        raise HTTPException(404, "错题记录不存在")
    live = {x["source_key"]: x for x in _sources(wid, limit)}
    saved = db.q("SELECT * FROM student_practice WHERE wrong_item_id=? ORDER BY id", wid)
    out = [{**r, "crop_url": (live.pop(r["source_key"], None) or {}).get("crop_url"), "recorded": True} for r in saved]
    return out + [{**x, "status": "todo", "recorded": False} for x in live.values()]


def save_practice(wid: int, src: dict, status: str | None) -> None:
    """记录一道举一反三，保存题目快照；教辅以后删了也还看得到。status 为 None 时不改已有状态。"""
    db.execute(
        "INSERT INTO student_practice(wrong_item_id, source_key, title, stem_text, options, answer_text, analysis_text, status, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(wrong_item_id, source_key) DO UPDATE SET "
        "status=CASE WHEN ? THEN excluded.status ELSE status END, updated_at=excluded.updated_at",
        wid, src["source_key"], src["title"], src["stem_text"], db._enc(src.get("options") or []), src.get("answer_text") or "",
        src.get("analysis_text") or "", status or "todo", db.now(), db.now(), int(status is not None),
    )


@router.put("/wrong-items/{wid}/practice-records")
def mark_practice(wid: int, body: dict = Body(...)):
    key, status = str(body.get("source_key") or ""), str(body.get("status") or "")
    if status not in PRACTICE:
        raise HTTPException(400, "掌握情况只能是没做、还不会、会了")
    if not db.q1("SELECT id FROM wrong_items WHERE id=?", wid):
        raise HTTPException(404, "错题记录不存在")
    src = db.q1("SELECT * FROM student_practice WHERE wrong_item_id=? AND source_key=?", wid, key) or next(
        (x for x in _sources(wid, 20) if x["source_key"] == key), None
    )
    if not src:
        raise HTTPException(404, "这道举一反三已经不在了")
    save_practice(wid, src, status)
    return {"ok": True}
