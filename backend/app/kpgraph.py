"""知识星云：知识点树路径、错题↔知识点关联（含跨学科）与图谱数据。"""
from __future__ import annotations

import logging
import re
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import combinations

from . import db
from .qcards import COURSE_MAP, COURSES_WHITELIST, _find_kp_dir, infer_course

log = logging.getLogger(__name__)
SEP = " / "
MAX_SIBLINGS = 5
MAX_NODES = 400
_NORM = re.compile(r"[\s（）()·:：、，,。.\-—]|的|与|和|及其|及|有关")


class KpError(ValueError):
    """课程或知识点路径不存在等可直接展示给用户的错误。"""


# ───────────── 知识点树 ─────────────

@lru_cache(maxsize=32)
def course_paths(course: str) -> tuple[tuple[str, ...], ...]:
    """按文件顺序返回每个节点从根到自身的完整路径；同名节点靠路径区分。"""
    kp_dir = _find_kp_dir()
    f = kp_dir / f"{course}.md" if kp_dir and course in COURSE_MAP else None
    if not f or not f.is_file():
        return ()
    out: dict[tuple[str, ...], None] = {}
    stack: list[str] = []
    for raw in f.read_text("utf-8").splitlines():
        m = re.match(r"^(\s*)-\s+(.+?)\s*$", raw)
        if not m:
            continue
        depth = min(len(m.group(1)) // 2, len(stack))
        stack = [*stack[:depth], m.group(2)]
        out[tuple(stack)] = None
    return tuple(out)


@lru_cache(maxsize=32)
def _index(course: str) -> tuple[dict[str, list[tuple[str, ...]]], dict[str, list[tuple[str, ...]]], dict[tuple[str, ...], list[tuple[str, ...]]]]:
    by_name: dict[str, list[tuple[str, ...]]] = {}
    by_norm: dict[str, list[tuple[str, ...]]] = {}
    children: dict[tuple[str, ...], list[tuple[str, ...]]] = {}
    for p in course_paths(course):
        by_name.setdefault(p[-1], []).append(p)
        by_norm.setdefault(_NORM.sub("", p[-1]).lower(), []).append(p)
        children.setdefault(p[:-1], []).append(p)
    return by_name, by_norm, children


def _changes_meaning(m: SequenceMatcher, a: str, b: str) -> bool:
    """只容许多字或少字；换了字（一次/二次）、多少了否定或数量词，就不是同一知识点。"""
    for op, i1, i2, j1, j2 in m.get_opcodes():
        if op == "replace" or (op != "equal" and re.search(r"[不非无未反逆一二两三四五六七八九十0-9]|方程|分数", a[i1:i2] + b[j1:j2])):
            return True
    return False


@lru_cache(maxsize=4096)
def locate(course: str, name: str) -> tuple[tuple[str, ...], ...]:
    """把一个知识点名称对到课程树：先同名，再取足够接近的唯一最佳名称；拿不准就返回空。"""
    by_name, by_norm, _ = _index(course)
    if name in by_name:
        return tuple(by_name[name])
    n = _NORM.sub("", name or "").lower()
    if len(n) < 2:
        return ()
    if n in by_norm:
        return tuple(by_norm[n])
    # 开头的主体词不同（海水/水、氧分子/分子）不算接近
    best: list[tuple[float, str]] = []
    for t in by_norm:
        if t[:1] != n[0]:
            continue
        m = SequenceMatcher(None, n, t, autojunk=False)
        s = m.ratio()
        if s >= 0.7 and not _changes_meaning(m, n, t):
            best.append((s, t))
    best.sort(reverse=True)
    if not best or (len(best) > 1 and best[0][0] - best[1][0] < 0.03):
        return ()
    return tuple(by_norm[best[0][1]])


def _pick(paths: tuple[tuple[str, ...], ...], context: list[tuple[str, ...]]) -> tuple[str, ...]:
    """重名时选与本题其他知识点共享上级最多的一条。"""
    def shared(p: tuple[str, ...]) -> int:
        return sum(sum(1 for a, b in zip(p, c) if a == b) for c in context)

    return max(paths, key=shared)


def locate_all(course: str, names: list[str]) -> list[tuple[str, ...]]:
    cands = [c for c in (locate(course, str(n)) for n in names or []) if c]
    sure = [c[0] for c in cands if len(c) == 1]
    return list(dict.fromkeys(_pick(c, sure) for c in cands))


def _stage(item: dict) -> str:
    cls = db.q1("SELECT name, grade FROM classes WHERE id=?", item.get("class_id")) or {}
    return infer_course("数学", f"{cls.get('grade') or ''} {cls.get('name') or ''}")["stageName"]


def course_of(stage: str, subject: str) -> str | None:
    subject = (subject or "").strip()
    if "政治" in subject or "道德" in subject or "法治" in subject:
        subject = "政治" if stage == "高中" else "道德与法治"
    name = f"{stage}{subject}"
    return name if name in COURSE_MAP else None


def stage_courses(stage: str) -> list[str]:
    return [c["courseName"] for c in COURSES_WHITELIST if c["stageName"] == stage]


def detect_course(stage: str, kps: list[str], fallback: str) -> str | None:
    """已登记学科一个知识点都对不上、而另一门课同名命中最多且唯一（至少 2 个）时，改判为那门课。"""
    current = course_of(stage, fallback)
    names = set(kps or [])
    hits = {c: len(names & _index(c)[0].keys()) for c in stage_courses(stage)}
    if current and hits.get(current):
        return current
    best = max(hits.values(), default=0)
    tops = [c for c, n in hits.items() if n == best] if best >= 2 else []
    if len(tops) > 1:  # “科学”与理化生大量重名，并列时不取它
        tops = [c for c in tops if not c.endswith("科学")]
    return tops[0] if len(tops) == 1 else current


# ───────────── 写入关联 ─────────────

def _put(wid: int, course: str, path: tuple[str, ...], primary: bool, source: str, status: str) -> None:
    db.execute(
        "INSERT OR IGNORE INTO wrong_item_kps(wrong_item_id,course,kp_path,kp_name,is_primary,source,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
        wid, course, SEP.join(path), path[-1], int(primary), source, status, db.now(),
    )


def edited_by_teacher(wid: int) -> bool:
    """老师手动改过知识点关联的题，AI 重新识别时保留老师定的学科与关联。"""
    return bool(db.q1("SELECT 1 x FROM wrong_item_kps WHERE wrong_item_id=? AND source='manual' LIMIT 1", wid))


def sync_item(wid: int, *, cross: list[dict] | None = None, source: str = "ai", subject_known: bool = False) -> None:
    """按 wrong_items 当前的学科与知识点重建星云关联。

    - 老师手动改过关联的题不会被 AI 结果覆盖；
    - cross 传入识别引擎给出的跨学科知识点，一律先存为待确认；传 None 时保留原有跨学科记录。
    """
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        return
    if source == "ai" and edited_by_teacher(wid):
        return
    stage = _stage(w)
    kps = [str(k) for k in (w.get("knowledge_points") or [])]
    course = course_of(stage, w.get("subject") or "") if subject_known else detect_course(stage, kps, w.get("subject") or "")
    if course and COURSE_MAP[course]["subjectName"] != w.get("subject"):
        db.update("wrong_items", wid, {"subject": COURSE_MAP[course]["subjectName"]})

    if cross is None:
        db.execute("DELETE FROM wrong_item_kps WHERE wrong_item_id=? AND is_primary=1", wid)
        db.execute("DELETE FROM wrong_item_kps WHERE wrong_item_id=? AND course=?", wid, course or "")
    else:
        db.execute("DELETE FROM wrong_item_kps WHERE wrong_item_id=?", wid)
    if course:
        for p in locate_all(course, kps):
            _put(wid, course, p, True, source, "confirmed")
    for c in (cross or [])[:2]:
        cc = course_of(stage, str(c.get("subject") or ""))
        found = locate(cc, str(c.get("name") or "")) if cc else ()
        if not found or cc == course:
            log.warning("错题 %s 的跨学科知识点未采用：%s", wid, c)
            continue
        _put(wid, cc, _pick(found, []), False, "ai", "pending")


def refs_of(wid: int) -> list[dict]:
    return [
        {
            "id": f"{r['course']}|{r['kp_path']}",
            "course": r["course"],
            "subject": COURSE_MAP[r["course"]]["subjectName"],
            "kp_path": r["kp_path"],
            "name": r["kp_name"],
            "is_primary": bool(r["is_primary"]),
            "status": r["status"],
        }
        for r in db.q("SELECT * FROM wrong_item_kps WHERE wrong_item_id=? ORDER BY is_primary DESC, id", wid)
        if r["course"] in COURSE_MAP
    ]


def check_ref(course: str, kp_path: str) -> tuple[str, ...]:
    if course not in COURSE_MAP:
        raise KpError(f"没有这门课程：{course}")
    p = tuple(kp_path.split(SEP))
    if p not in _index(course)[0].get(p[-1], []):
        raise KpError(f"{course} 里没有这个知识点：{kp_path}")
    return p


def replace_refs(wid: int, course: str, refs: list[dict]) -> None:
    """老师保存的完整关联列表。course 为本题学科；先全部校验，再一次性写入。"""
    if course not in COURSE_MAP:
        raise KpError(f"没有这门课程：{course}")
    rows = []
    for r in refs:
        if not isinstance(r, dict):
            raise KpError("知识点格式不正确")
        c, status = str(r.get("course") or ""), str(r.get("status") or "confirmed")
        if status not in ("confirmed", "pending"):
            raise KpError(f"未知的确认状态：{status}")
        rows.append((c, check_ref(c, str(r.get("kp_path") or "")), status))
    old = {(r["course"], r["kp_path"]) for r in db.q("SELECT course, kp_path FROM wrong_item_kps WHERE wrong_item_id=? AND is_primary=1", wid)}
    own = {(c, SEP.join(p)) for c, p, _ in rows if c == course}
    if old and not own:
        raise KpError(f"至少保留一个{course}的知识点")
    patch: dict = {"subject": COURSE_MAP[course]["subjectName"], "updated_at": db.now()}
    # 只确认或去掉跨学科关联时，不动原来识别出的知识点文字
    if own != old:
        patch["knowledge_points"] = list(dict.fromkeys(p[-1] for c, p, _ in rows if c == course))
    conn = db.conn()
    conn.execute("BEGIN IMMEDIATE")
    try:
        db.execute("DELETE FROM wrong_item_kps WHERE wrong_item_id=?", wid)
        for c, p, status in rows:
            _put(wid, c, p, c == course, "manual", status if c != course else "confirmed")
        db.update("wrong_items", wid, patch)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


# ───────────── 图谱 ─────────────

def build_graph(*, class_id: int | None = None, student_id: int | None = None, cycle_ids: list[int] | None = None, neighbors: bool = True) -> dict:
    where, args = ["1=1"], []
    for col, v in (("w.class_id", class_id), ("w.student_id", student_id)):
        if v is not None:
            where.append(f"{col}=?")
            args.append(v)
    if cycle_ids:
        where.append(f"w.cycle_id IN ({','.join('?' * len(cycle_ids))})")
        args += cycle_ids
    items = db.q(
        "SELECT w.id, w.student_id, w.class_id, w.cycle_id, w.knowledge_points, s.name student_name, c.title cycle_title, k.name class_name "
        "FROM wrong_items w LEFT JOIN students s ON s.id=w.student_id LEFT JOIN cycles c ON c.id=w.cycle_id LEFT JOIN classes k ON k.id=w.class_id "
        f"WHERE {' AND '.join(where)} ORDER BY w.id",
        *args,
    )
    ids = {i["id"] for i in items}
    per_item: dict[int, list[tuple[str, bool]]] = {}
    has_primary: set[int] = set()
    nodes: dict[str, dict] = {}

    def node(course: str, path: tuple[str, ...]) -> dict:
        nid = f"{course}|{SEP.join(path)}"
        return nodes.setdefault(
            nid,
            {
                "id": nid,
                "course": course,
                "subject": COURSE_MAP[course]["subjectName"],
                "name": path[-1],
                "path": list(path[:-1]),
                "wrong_item_ids": [],
                "pending_item_ids": [],
            },
        )

    for r in db.q("SELECT * FROM wrong_item_kps ORDER BY wrong_item_id, is_primary DESC, id"):
        if r["wrong_item_id"] not in ids or r["course"] not in COURSE_MAP:
            continue
        n = node(r["course"], tuple(r["kp_path"].split(SEP)))
        pending = r["status"] == "pending"
        if r["is_primary"]:
            has_primary.add(r["wrong_item_id"])
        n["wrong_item_ids"].append(r["wrong_item_id"])
        if pending:
            n["pending_item_ids"].append(r["wrong_item_id"])
        per_item.setdefault(r["wrong_item_id"], []).append((n["id"], pending))

    wrong = [(n["course"], (*n["path"], n["name"])) for n in nodes.values()]
    for course, p in wrong:
        for i in range(1, len(p)):
            node(course, p[:i])
    if neighbors:
        for course, p in wrong:
            if len(nodes) >= MAX_NODES:
                break
            sibs = _index(course)[2].get(p[:-1], [])
            at = sibs.index(p) if p in sibs else 0
            for s in sorted((s for s in sibs if s != p), key=lambda s: abs(sibs.index(s) - at))[:MAX_SIBLINGS]:
                node(course, s)

    edges: list[dict] = []
    for n in nodes.values():
        parent = f"{n['course']}|{SEP.join(n['path'])}"
        if n["path"] and parent in nodes:
            edges.append({"a": parent, "b": n["id"], "type": "tree", "weight": 1, "wrong_item_ids": [], "status": "confirmed"})
    shared: dict[tuple[str, str], dict] = {}
    for wid, refs in per_item.items():
        for (a, pa), (b, pb) in combinations(sorted(refs), 2):
            e = shared.setdefault(
                (a, b),
                {"a": a, "b": b, "type": "co" if nodes[a]["course"] == nodes[b]["course"] else "cross", "weight": 0, "wrong_item_ids": [], "status": "pending"},
            )
            e["weight"] += 1
            e["wrong_item_ids"].append(wid)
            if not (pa or pb):
                e["status"] = "confirmed"
    edges += shared.values()
    for n in nodes.values():
        n["wrong_count"] = len(n["wrong_item_ids"])

    cross = sum(1 for refs in per_item.values() if len({i.split("|", 1)[0] for i, _ in refs}) > 1)
    unmapped = [{"wrong_item_id": i["id"], "raw": i["knowledge_points"] or []} for i in items if i["id"] not in has_primary]
    return {
        "stats": {
            "wrong_items": len(items),
            "kps": sum(1 for n in nodes.values() if n["wrong_count"]),
            "cross_items": cross,
            "unmapped_items": len(unmapped),
        },
        "nodes": list(nodes.values()),
        "edges": edges,
        "items": [
            {k: i[k] for k in ("id", "student_id", "class_id", "cycle_id", "class_name", "cycle_title")}
            | {"student_name": i["student_name"] or "未指定学生"}
            for i in items
        ],
        "unmapped": unmapped,
    }


def search_kps(course: str, q: str, limit: int = 20) -> list[dict]:
    if course not in COURSE_MAP:
        raise KpError(f"没有这门课程：{course}")
    key = _NORM.sub("", q or "").lower()
    hits = [p for p in course_paths(course) if key in _NORM.sub("", p[-1]).lower()]
    hits.sort(key=lambda p: (len(p[-1]), p) if key else (0, ()))
    return [{"course": course, "kp_path": SEP.join(p), "name": p[-1], "path": list(p[:-1])} for p in hits[:limit]]
