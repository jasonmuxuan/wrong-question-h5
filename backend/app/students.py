"""学生名册与作业归属：AI 只读作业上写了什么，匹配在本机做，拿不准的一律交给老师。"""
from __future__ import annotations

import re

from . import db

BLANK = "□"
ROLES = {"parent", "student", "teacher", "any", ""}


def norm_name(s: str | None) -> str:
    s = re.sub(r"[\s·•.．,，:：_\-—*]+", "", str(s or ""))
    return re.sub(r"[?？○〇◻◯]", BLANK, s)


def norm_no(s: str | None) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(s or "")).upper()


def mask_phone(p: str | None) -> str:
    p = str(p or "")
    return p[:3] + "****" + p[-4:] if len(p) >= 8 else ("****" if p else "")


def _fits(read: str, name: str) -> bool:
    """带 □ 的姓名能否对上；至少要有一个字是看清的。"""
    return len(read) == len(name) and read.strip(BLANK) != "" and all(a in (BLANK, b) for a, b in zip(read, name))


def _close(read: str, name: str) -> bool:
    return len(read) == len(name) >= 2 and sum(a != b for a, b in zip(read, name)) == 1


def match(class_id: int, name_read: str, no_read: str) -> dict:
    """返回 {status: auto/need, student_id, reason, code, candidates:[id]}。

    自动归属只有两种：学号和姓名都对得上；没写学号，而姓名完全一致且全班唯一。
    """
    roster = db.q("SELECT id, name, student_no FROM students WHERE class_id=?", class_id)
    name, no = norm_name(name_read), norm_no(no_read)

    def need(code: str, reason: str, cands=()):
        return {"status": "need", "student_id": None, "code": code, "reason": reason, "candidates": [s["id"] for s in cands]}

    def auto(s: dict, reason: str):
        return {"status": "auto", "student_id": s["id"], "code": "", "reason": reason, "candidates": []}

    if not name and not no:
        return need("没写姓名", "这一页没写姓名")
    same = [s for s in roster if norm_name(s["name"]) == name] if name and BLANK not in name else []
    by_no = [s for s in roster if no and norm_no(s["student_no"]) == no]
    if by_no:
        s = by_no[0]
        if name and (norm_name(s["name"]) == name or _fits(name, norm_name(s["name"]))):
            return auto(s, "学号和姓名一致")
        if not name:
            return need("只有学号", f"只写了学号 {no}，名册里是 {s['name']}", [s])
        return need("对不上", f"学号 {no} 在名册里是 {s['name']}，和写的姓名不一样", [s, *[x for x in same if x["id"] != s["id"]]])
    if not name:
        return need("不在名册", f"名册里没有学号 {no}")
    if BLANK in name:
        c = [s for s in roster if _fits(name, norm_name(s["name"]))]
        return need("看不清", "姓名有字看不清" + (f"，名册里有 {len(c)} 位可能是" if c else ""), c)
    if len(same) > 1:
        return need("同名", f"名册里有 {len(same)} 位{name}" + ("，写的学号也对不上" if no else "，作业上没写学号"), same)
    if same:
        if no and norm_no(same[0]["student_no"]):
            return need("对不上", f"姓名对得上，但写的学号 {no} 和名册不一样", same)
        return auto(same[0], "姓名在班里唯一")
    c = [s for s in roster if _close(name, norm_name(s["name"]))]
    return need("不在名册", f"名册里没有{name}" + ("，下面这位只差一个字" if len(c) == 1 else "，下面几位只差一个字" if c else ""), c)


def assign(page_ids: list[int], student_id: int | None, status: str, reason: str) -> None:
    """改一页的归属；这页切出的框和错题一起转，举一反三记录跟着错题走。"""
    with db.tx():
        for pid in page_ids:
            db.update("pages", pid, {"student_id": student_id, "match_status": status, "match_reason": reason})
            db.execute("UPDATE question_cuts SET student_id=? WHERE page_id=?", student_id, pid)
            db.execute("UPDATE wrong_items SET student_id=? WHERE page_id=?", student_id, pid)


UNASSIGNED = "老师取消了归属"


def record_read(page_id: int, read: dict) -> None:
    """记下 AI 读到的姓名并尝试归属。上传时已选学生、老师选过的不动。"""
    p = db.q1("SELECT p.*, c.class_id FROM pages p JOIN cycles c ON c.id=p.cycle_id WHERE p.id=?", page_id)
    if not p:
        return
    db.update("pages", page_id, {"name_read": norm_name(read.get("name")), "no_read": norm_no(read.get("student_no")), "name_bbox": read.get("bbox")})
    m = match(p["class_id"], read.get("name") or "", read.get("student_no") or "")
    with db.tx():
        p = db.q1("SELECT * FROM pages WHERE id=?", page_id)  # 识别期间老师可能改过，以现在的为准
        if not p or p["match_status"] == "manual" or p["match_reason"] == UNASSIGNED or (p["student_id"] and p["match_status"] != "auto"):
            return
        if p["student_id"] and m["status"] != "auto":
            return  # 之前认准了，这次没读清，不推翻
        assign([page_id], m["student_id"], m["status"], m["reason"])


def rematch(class_id: int) -> int:
    """名册变动后，把还没定的页重新对一遍。只处理待确认的，不改已经定下来的。"""
    n = 0
    for p in db.q(
        "SELECT p.* FROM pages p JOIN cycles c ON c.id=p.cycle_id WHERE c.class_id=? AND p.match_status='need' AND p.student_id IS NULL "
        "AND (p.name_read!='' OR p.no_read!='') AND COALESCE(p.match_reason,'')!=?",
        class_id,
        UNASSIGNED,
    ):
        m = match(class_id, p["name_read"], p["no_read"])
        if m["status"] == "auto":
            assign([p["id"]], m["student_id"], "auto", m["reason"])
            n += 1
    return n
