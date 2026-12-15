"""知识点归一、FTS5 全文检索与错题→教辅变式题匹配打分。"""
from __future__ import annotations

import re
from collections.abc import Callable

from . import db

_STRIP = re.compile(r"[\s（）()·:：、，,。.\-—]|的|计算|应用|问题|综合|练习|专题")
_NOISE_PHRASES = re.compile(
    r"下列说法错误的是|下列说法正确的是|下列有关|下列关于|下列叙述|下列表述|说法错误的是|说法正确的是|错误的是|正确的是|如图所示|请回答|据此回答|在括号内"
)


def norm_kp(s: str) -> str:
    return _STRIP.sub("", s or "")


def kp_score(a: list[str], b: list[str]) -> float:
    na = {norm_kp(x) for x in a if norm_kp(x)}
    nb = {norm_kp(x) for x in b if norm_kp(x)}
    if not na or not nb:
        return 0.0
    hit = 0.0
    for x in na:
        if x in nb:
            hit += 1.0
        elif any(x in y or y in x for y in nb):
            hit += 0.7
    return min(1.0, hit / len(na | nb) + (0.25 if hit else 0.0))


def _clean_text_for_fts(text: str) -> str:
    return _NOISE_PHRASES.sub(" ", text or "")


def fts_query(texts: list[str]) -> str | None:
    """trigram 分词：过滤模板噪声词后，抽取长度 >=3 的中英文片段构造 OR 查询。"""
    terms: list[str] = []
    for t in texts:
        cleaned = _clean_text_for_fts(t)
        for seg in re.findall(r"[一-鿿A-Za-z0-9√²³]{3,}", cleaned):
            for i in range(0, max(1, len(seg) - 2), 2):
                terms.append(seg[i : i + 4] if len(seg) >= i + 4 else seg[i : i + 3])
    terms = [x for x in dict.fromkeys(terms) if len(x) >= 3][:24]
    if not terms:
        return None
    return " OR ".join('"' + x.replace('"', "") + '"' for x in terms)


def index_question(qid: int, stem: str, kps: list[str], chapter: str) -> None:
    db.execute("DELETE FROM book_questions_fts WHERE rowid=?", qid)
    db.execute(
        "INSERT INTO book_questions_fts(rowid, stem_text, knowledge_points, chapter) VALUES(?,?,?,?)",
        qid,
        stem or "",
        " ".join(kps or []),
        chapter or "",
    )


def unindex_question(qid: int) -> None:
    db.execute("DELETE FROM book_questions_fts WHERE rowid=?", qid)


def _expand_query_terms(q: str) -> tuple[list[str], list[str]]:
    """把用户输入拆分为完整词（高精度）与 2~3 字子词（中文短语兜底）。"""
    raw_tokens = [t.strip() for t in re.split(r"[\s,，、；;/]+", q or "") if t.strip()]
    exact_terms: list[str] = []
    sub_terms: list[str] = []
    for tok in raw_tokens:
        exact_terms.append(tok)
        nk = norm_kp(tok)
        if nk and nk != tok and len(nk) >= 2:
            exact_terms.append(nk)
        # 长中文词自动切 2~3 字连续词块兜底（如“化学发展史”->“化学”“发展”“化学史”等）
        for zh in re.findall(r"[一-鿿]{3,}", tok):
            if len(zh) >= 4:
                for i in range(len(zh) - 1):
                    sub_terms.append(zh[i : i + 2])
                for i in range(len(zh) - 2):
                    sub_terms.append(zh[i : i + 3])
            elif len(zh) == 3:
                sub_terms.extend([zh[:2], zh[1:]])
    exact_terms = list(dict.fromkeys(x for x in exact_terms if x))
    sub_terms = list(dict.fromkeys(x for x in sub_terms if len(x) >= 2 and x not in exact_terms and x not in ("发展", "问题", "应用", "计算", "概念", "定义")))
    return exact_terms[:10], sub_terms[:12]


def search_ids(q: str, book_ids: list[int] | None = None, limit: int = 100) -> list[tuple[int, float]]:
    """检索教辅题 ID 与 0~1 相关度：同时支持整词、多关键词空格组合、2字短词与长词模糊兜底。"""
    q_clean = (q or "").strip()
    if not q_clean:
        return []
    hits: dict[int, float] = {}

    # 1) FTS5 trigram 检索
    query = fts_query([q_clean])
    if query:
        try:
            rs = db.q(
                "SELECT rowid AS id, bm25(book_questions_fts) AS r FROM book_questions_fts "
                "WHERE book_questions_fts MATCH ? ORDER BY r LIMIT ?",
                query,
                limit,
            )
            if rs:
                best = min(r["r"] for r in rs)
                worst = max(r["r"] for r in rs)
                span = (worst - best) or 1
                for r in rs:
                    hits[r["id"]] = max(hits.get(r["id"], 0.0), 0.90 - 0.50 * (r["r"] - best) / span)
        except Exception:
            pass

    # 2) 整词与多词组合 LIKE 精确命中（支持 1~2 字单字/短词，以及多空格组合）
    exact_terms, sub_terms = _expand_query_terms(q_clean)
    if len(q_clean) >= 2:
        for r in db.q(
            "SELECT id FROM book_questions WHERE stem_text LIKE ? OR knowledge_points LIKE ? OR chapter LIKE ? OR answer_text LIKE ? LIMIT ?",
            f"%{q_clean}%",
            f"%{q_clean}%",
            f"%{q_clean}%",
            f"%{q_clean}%",
            limit,
        ):
            hits[r["id"]] = max(hits.get(r["id"], 0.0), 1.0)

    if exact_terms:
        token_hit_counts: dict[int, int] = {}
        for tok in exact_terms:
            like = f"%{tok}%"
            for r in db.q(
                "SELECT id FROM book_questions WHERE stem_text LIKE ? OR knowledge_points LIKE ? OR chapter LIKE ? OR answer_text LIKE ? LIMIT ?",
                like,
                like,
                like,
                like,
                limit,
            ):
                token_hit_counts[r["id"]] = token_hit_counts.get(r["id"], 0) + 1
        denom = max(1, len(exact_terms))
        for qid, cnt in token_hit_counts.items():
            hits[qid] = max(hits.get(qid, 0.0), 0.55 + 0.40 * (cnt / denom))

    # 3) 若精确命中不足 8 条且存在拆解出的 2~3 字子词，自动做长词语义兜底扩展（避免 0 结果空白弹窗）
    if len(hits) < 8 and sub_terms:
        sub_counts: dict[int, int] = {}
        for sub in sub_terms:
            like = f"%{sub}%"
            for r in db.q(
                "SELECT id FROM book_questions WHERE stem_text LIKE ? OR knowledge_points LIKE ? OR chapter LIKE ? LIMIT ?",
                like,
                like,
                like,
                limit,
            ):
                sub_counts[r["id"]] = sub_counts.get(r["id"], 0) + 1
        for qid, cnt in sub_counts.items():
            hits.setdefault(qid, min(0.50, 0.22 + 0.12 * cnt))

    if book_ids and hits:
        allowed = {
            r["id"]
            for r in db.q(
                f"SELECT id FROM book_questions WHERE book_id IN ({','.join('?' * len(book_ids))})",
                *book_ids,
            )
        }
        hits = {k: v for k, v in hits.items() if k in allowed}
    return sorted(hits.items(), key=lambda x: (-x[1], x[0]))


def rank_candidates(
    wrong_item: dict,
    book_ids: list[int] | None = None,
    exclude: set[int] | None = None,
    top: int = 5,
    strategy: str = "best",
    threshold: float | None = None,
    book_usage: dict[int, int] | None = None,
) -> list[dict]:
    """根据知识点、错因关键词与题干相似度从教辅库打分匹配（支持一对多教辅与顺位/均衡策略）。"""
    if book_ids is not None and len(book_ids) == 0:
        return []
    exclude = exclude or set()
    kps = wrong_item.get("knowledge_points") or []
    tags = wrong_item.get("error_tags") or []
    where, args = "", []
    if book_ids:
        where = f" AND book_id IN ({','.join('?' * len(book_ids))})"
        args = list(book_ids)
    book_order = {int(bid): idx for idx, bid in enumerate(book_ids or [])}

    cand: dict[int, dict] = {}
    for kp in kps:
        key = norm_kp(kp)[:6]
        if not key:
            continue
        for r in db.q(
            f"SELECT * FROM book_questions WHERE knowledge_points LIKE ?{where}",
            f"%{key}%",
            *args,
        ):
            cand[r["id"]] = r

    query_text = " ".join([wrong_item.get("stem_text") or "", wrong_item.get("error_analysis") or ""] + kps)
    fts = dict(search_ids(query_text, book_ids=book_ids))
    if fts:
        ids = list(fts)[:150]
        for r in db.q(
            f"SELECT * FROM book_questions WHERE id IN ({','.join('?' * len(ids))}){where}",
            *ids,
            *args,
        ):
            cand[r["id"]] = r

    scored = []
    for cid, r in cand.items():
        if cid in exclude:
            continue
        kp_s = kp_score(kps, r.get("knowledge_points") or [])
        fts_s = fts.get(cid, 0.0)
        qtype_s = 1.0 if wrong_item.get("qtype") and wrong_item.get("qtype") == r.get("qtype") else 0.0
        # 若教辅解析或题干中呼应错因关键词（如 边界/有理化/符号/面积），给微弱加分
        analysis_blob = f"{r.get('stem_text') or ''} {r.get('analysis_text') or ''}"
        tag_bonus = 0.1 if any(t[:2] in analysis_blob for t in tags if len(t) >= 2) else 0.0
        score = round(min(1.0, 0.55 * kp_s + 0.30 * fts_s + 0.10 * qtype_s + tag_bonus), 3)
        bid = int(r["book_id"])
        if strategy == "priority" and book_order:
            meets = 1 if (threshold is not None and score >= threshold) else 0
            sort_key = (-meets, book_order.get(bid, 9999), -score, cid)
        elif strategy == "balanced" and book_usage is not None:
            adj = score - 0.04 * book_usage.get(bid, 0)
            sort_key = (-adj, -score, cid)
        else:
            sort_key = (-score, cid)
        scored.append((sort_key, {"id": cid, "book_id": bid, "score": score}))
    scored.sort(key=lambda x: x[0])
    return [item for _, item in scored[:top]]


_GENERIC_KP = re.compile(r"性质|用途|概念|定义|判断|认识|方法|原理|特点|意义|分类|有关|实验|基本|操作|[与和及其]")


def _kp_link(a: str, b: str, canon: Callable[[str], str]) -> str | None:
    """两个知识点名称的关系：same 同一知识点 / near 一个包含另一个；只靠“性质与用途”这类泛词相同不算。"""
    na, nb = norm_kp(a), norm_kp(b)
    if not na or not nb:
        return None
    if na == nb or canon(a) == canon(b):
        return "same"
    short, long = sorted((na, nb), key=len)
    if len(short) >= 3 and short in long and len(_GENERIC_KP.sub("", short)) >= 2:
        return "near"
    return None


def linked_questions(
    wrong_item_id: int, kps: list[str], qtype: str = "", canon: Callable[[str], str] = norm_kp
) -> list[dict]:
    """教辅中与错题有明确关联依据的题，kps 越靠前越优先。

    与 rank_candidates 不同：这里不使用题干文字相似度，宁可少列，也不把无关题当成举一反三。
    canon 把名称归到课程知识点树上的标准名，用来识别写法不同的同一知识点。
    依据 type：picked 老师在讲义里选过 / same 同一知识点 / near 相近知识点 / text 题干直接提到该知识点。
    """
    picked = {
        r["book_question_id"]
        for r in db.q(
            # 错题删除后编号会被复用，早于本题的讲义记录属于已删除的旧题
            "SELECT i.book_question_id FROM handout_items i JOIN handouts h ON h.id=i.handout_id JOIN wrong_items w ON w.id=i.wrong_item_id "
            "WHERE i.wrong_item_id=? AND i.origin='manual_search' AND i.book_question_id IS NOT NULL AND h.created_at>=w.created_at",
            wrong_item_id,
        )
    }
    rows = db.q("SELECT id, stem_text, options, knowledge_points, qtype, answer_text FROM book_questions")
    texts = {r["id"]: f"{r['stem_text'] or ''} {' '.join(str(o) for o in (r['options'] or []))}" for r in rows}
    # “氯化钠”这类在很多题里都出现的词不能作为关联依据
    cap = max(3, len(rows) * 0.04)
    rare = {k for k in kps if len(k) >= 3 and 0 < sum(k in t for t in texts.values()) <= cap}
    weight = {"picked": 4, "same": 3, "near": 2, "text": 1}
    out = []
    for r in rows:
        best = None
        for i, k in enumerate(kps):
            cands = [(t, b) for b in (r["knowledge_points"] or []) if (t := _kp_link(k, str(b), canon))]
            if k in rare and k in texts[r["id"]]:
                cands.append(("text", k))
            for t, b in cands:
                key = (-weight[t], i)
                if best is None or key < best[0]:
                    best = (key, {"type": t, "kp": k, "matched": b})
        if r["id"] in picked:
            best = ((-weight["picked"], 0), {"type": "picked", "kp": best[1]["kp"] if best else "", "matched": ""})
        if best:
            (neg, i), link = best
            out.append(((i != 0, neg, i, r["qtype"] != qtype, not r["answer_text"], r["id"]), {"id": r["id"], **link}))
    out.sort(key=lambda x: x[0])
    return [x for _, x in out]
