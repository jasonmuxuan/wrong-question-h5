"""将错题原题、教辅题目与举一反三变式题转换为 question-card-extractor-chat v1.4.6 规范的 .qcards (JSONL) 与 .json。"""
from __future__ import annotations

import html
import io
import json
import os
import re
import shutil
import time
import zipfile
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import db, matching, pdfutil, telemetry
from .engines import get_engine

COURSES_WHITELIST: list[dict[str, str]] = [
    {"courseName": "小学语文", "stageName": "小学", "subjectName": "语文"},
    {"courseName": "小学数学", "stageName": "小学", "subjectName": "数学"},
    {"courseName": "小学英语", "stageName": "小学", "subjectName": "英语"},
    {"courseName": "小学道德与法治", "stageName": "小学", "subjectName": "道德与法治"},
    {"courseName": "小学科学", "stageName": "小学", "subjectName": "科学"},
    {"courseName": "初中语文", "stageName": "初中", "subjectName": "语文"},
    {"courseName": "初中数学", "stageName": "初中", "subjectName": "数学"},
    {"courseName": "初中英语", "stageName": "初中", "subjectName": "英语"},
    {"courseName": "初中物理", "stageName": "初中", "subjectName": "物理"},
    {"courseName": "初中化学", "stageName": "初中", "subjectName": "化学"},
    {"courseName": "初中生物", "stageName": "初中", "subjectName": "生物"},
    {"courseName": "初中道德与法治", "stageName": "初中", "subjectName": "道德与法治"},
    {"courseName": "初中历史", "stageName": "初中", "subjectName": "历史"},
    {"courseName": "初中地理", "stageName": "初中", "subjectName": "地理"},
    {"courseName": "初中科学", "stageName": "初中", "subjectName": "科学"},
    {"courseName": "高中语文", "stageName": "高中", "subjectName": "语文"},
    {"courseName": "高中数学", "stageName": "高中", "subjectName": "数学"},
    {"courseName": "高中英语", "stageName": "高中", "subjectName": "英语"},
    {"courseName": "高中物理", "stageName": "高中", "subjectName": "物理"},
    {"courseName": "高中化学", "stageName": "高中", "subjectName": "化学"},
    {"courseName": "高中生物", "stageName": "高中", "subjectName": "生物"},
    {"courseName": "高中政治", "stageName": "高中", "subjectName": "政治"},
    {"courseName": "高中历史", "stageName": "高中", "subjectName": "历史"},
    {"courseName": "高中地理", "stageName": "高中", "subjectName": "地理"},
]
COURSE_MAP = {c["courseName"]: c for c in COURSES_WHITELIST}

DIFFICULTY_MAP: dict[int, tuple[str, int]] = {
    1: ("容易", 17),
    2: ("较易", 18),
    3: ("中等", 19),
    4: ("较难", 20),
    5: ("困难", 21),
}

_MATH_RE = re.compile(r"\$\$(.+?)\$\$|\$(.+?)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]", re.S)
_OPT_PREFIX_RE = re.compile(r"^([A-Ha-h])\s*[.．、:：)\]]\s*(.+)$", re.S)
_CHEM_HINTS = (
    "化学", "元素", "分子", "原子", "离子", "方程式", "制碱", "烧碱", "纯碱",
    "拉瓦锡", "道尔顿", "门捷列夫", "空气成分", "铁钉", "蒸馏水", "试管", "氧气", "二氧化碳",
)
_PHYS_HINTS = ("凸透镜", "焦距", "光屏", "电路", "电阻", "电流", "电压", "压强", "浮力", "滑轮", "受力", "欧姆定律")
_MATH_STRONG_HINTS = ("方程", "函数", "抛物线", "二次根式", "三角形", "勾股定理", "不等式", "几何", "圆锥", "坐标")
_KP_STOP_RE = re.compile(r"[\s（）()·:：、，,。.\-—]|的|与|和|及|及其|有关|认识|理解|概念|应用|判断|分析")

_KP_SYNONYMS: dict[str, tuple[str, ...]] = {
    "化学发展史": ("化学发展史", "化学研究对象"),
    "中国化学史": ("化学发展史",),
    "化学科学家及其贡献": ("化学发展史", "元素符号书写及含义"),
    "徐寿": ("化学发展史",),
    "化学元素中文命名": ("常见元素名称及符号", "元素符号书写及含义"),
    "原子学说": ("原子论观点发展", "分子、原子的区别与联系"),
    "分子学说": ("分子、原子的区别与联系", "原子论观点发展"),
    "空气成分": ("空气的组成", "测定空气中氧气含量"),
    "侯氏制碱法": ("纯碱（碳酸钠）", "酸碱盐在生活中的常见应用"),
    "纯碱与烧碱": ("纯碱（碳酸钠）", "常见的碱"),
    "天然物质与化学加工制品": ("化学研究对象", "合成材料", "材料的分类"),
    "常见燃料": ("燃料与能源", "化石燃料", "燃烧与能源"),
    "化学对社会生活与环境": ("化学与环境", "绿色化学", "化学研究对象"),
    "铁生锈": ("金属资源的保护", "铁的冶炼与腐蚀"),
    "控制变量法": ("控制变量法在实验设计中的应用",),
}


def _find_kp_dir() -> Path | None:
    bundled = Path(__file__).resolve().parent / "assets" / "knowledge-points"
    candidates = [
        os.environ.get("QCARD_SKILL_DIR", ""),
        str(Path.home() / ".agents/skills/question-card-extractor-chat"),
        str(Path.home() / ".tikuagent/agent/skills/question-card-extractor-chat"),
    ]
    for c in candidates:
        if not c:
            continue
        p = Path(c).expanduser() / "references" / "knowledge-points"
        if p.is_dir():
            return p
    if bundled.is_dir():
        return bundled
    return None


@lru_cache(maxsize=32)
def load_course_kp_tree(course_name: str) -> list[tuple[str, int, str]]:
    """读取 skill 中的课程知识点树：返回 [(精确名, 深度, 归一化名), ...]。"""
    kp_dir = _find_kp_dir()
    if not kp_dir or not course_name:
        return []
    f = kp_dir / f"{course_name}.md"
    if not f.is_file():
        return []
    nodes: list[tuple[str, int, str]] = []
    seen: set[str] = set()
    for raw in f.read_text("utf-8").splitlines():
        m = re.match(r"^(\s*)-\s+(.+?)\s*$", raw)
        if not m:
            continue
        name = m.group(2).strip()
        if not name or name in seen:
            continue
        seen.add(name)
        depth = len(m.group(1)) // 2
        norm = _KP_STOP_RE.sub("", name).lower()
        nodes.append((name, depth, norm))
    return nodes


def _char_bigrams(s: str) -> set[str]:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i : i + 2] for i in range(len(s) - 1)}


def match_course_kps(
    course_name: str,
    raw_kps: list | None,
    *,
    stem_text: str = "",
    options: list | None = None,
    answer: str = "",
    analysis: str = "",
    limit: int = 5,
) -> list[str]:
    """将原始知识点与题干文本尽可能匹配到课程知识点树的精确名称（最多 limit 个）。"""
    tree = load_course_kp_tree(course_name)
    cleaned_raw = []
    for x in raw_kps or []:
        t = str(x or "").strip()
        if t and t not in cleaned_raw:
            cleaned_raw.append(t)

    if not tree:
        return cleaned_raw[:limit]

    node_by_name = {name: (name, depth, norm) for name, depth, norm in tree}
    scored: dict[str, float] = {}

    def _add(name: str, score: float) -> None:
        if score > scored.get(name, 0.0):
            scored[name] = score

    full_text = "\n".join(
        [
            " ".join(cleaned_raw),
            stem_text or "",
            " ".join(str(o) for o in (options or [])),
            answer or "",
            analysis or "",
        ]
    )
    full_norm = _KP_STOP_RE.sub("", full_text).lower()

    # 1) 同义词引导匹配
    for hint_key, targets in _KP_SYNONYMS.items():
        if hint_key in full_text:
            for tgt in targets:
                if tgt in node_by_name:
                    _add(tgt, 86.0 + node_by_name[tgt][1] * 0.5)

    # 2) 对每条已有知识点在树内做精确/包含/相似度匹配
    for rk in cleaned_raw:
        if rk in node_by_name:
            _add(rk, 120.0 + node_by_name[rk][1] * 0.5)
            continue
        r_norm = _KP_STOP_RE.sub("", rk).lower()
        r_bi = _char_bigrams(r_norm)
        best_for_rk: list[tuple[float, str]] = []
        for name, depth, n_norm in tree:
            if not n_norm:
                continue
            if r_norm and r_norm == n_norm:
                best_for_rk.append((110.0 + depth * 0.5, name))
                continue
            if r_norm and len(r_norm) >= 2 and (r_norm in n_norm or n_norm in r_norm):
                overlap = min(len(r_norm), len(n_norm)) / max(len(r_norm), len(n_norm))
                best_for_rk.append((72.0 + overlap * 24.0 + depth * 0.6, name))
                continue
            if r_bi:
                n_bi = _char_bigrams(n_norm)
                jacc = len(r_bi & n_bi) / max(1, len(r_bi | n_bi))
                seq = SequenceMatcher(None, r_norm, n_norm).ratio()
                sim = 0.55 * jacc + 0.45 * seq
                if sim >= 0.42:
                    best_for_rk.append((45.0 + sim * 45.0 + depth * 0.5, name))
        best_for_rk.sort(reverse=True)
        for sc, nm in best_for_rk[:2]:
            _add(nm, sc)

    # 3) 从题干/选项/解析全文扫描树节点精确命中（补充遗漏考点）
    for name, depth, n_norm in tree:
        if len(name) >= 3 and name in full_text:
            _add(name, 88.0 + depth * 1.2 + min(len(name), 12) * 0.4)
        elif len(n_norm) >= 4 and n_norm in full_norm:
            _add(name, 76.0 + depth * 1.0 + min(len(n_norm), 12) * 0.3)

    if not scored:
        return cleaned_raw[:limit]

    # 优先得分高且更具体的节点，去掉被子串完全包含的低分泛化节点
    ranked = sorted(scored.items(), key=lambda kv: (-kv[1], -node_by_name[kv[0]][1], -len(kv[0])))
    chosen: list[str] = []
    for name, _sc in ranked:
        # 若已有更长/更具体的精确节点且当前节点只是它的一部分或同根，跳过较泛化的父名
        if any(name != c and len(c) > len(name) and name in c for c in chosen):
            continue
        chosen.append(name)
        if len(chosen) >= limit:
            break
    return chosen


def get_kp_candidates_for_prompt(course_name: str, context_text: str, limit: int = 220) -> list[str]:
    """为 LLM 挑选最相关的一批精确知识点候选集（优先叶子节点与关键词命中）。"""
    tree = load_course_kp_tree(course_name)
    if not tree:
        return []
    if len(tree) <= limit:
        return [name for name, _, _ in tree]
    c_norm = _KP_STOP_RE.sub("", context_text or "").lower()
    c_bi = _char_bigrams(c_norm[:800])
    scored: list[tuple[float, str]] = []
    for name, depth, n_norm in tree:
        sc = depth * 1.5
        if name in (context_text or "") or (len(n_norm) >= 3 and n_norm in c_norm):
            sc += 50.0
        else:
            n_bi = _char_bigrams(n_norm)
            if n_bi and c_bi:
                sc += 20.0 * (len(n_bi & c_bi) / max(1, len(n_bi)))
        scored.append((sc, name))
    scored.sort(reverse=True)
    return [name for _, name in scored[:limit]]


def sanitize_filename(name: str, fallback: str = "错题卡片合集") -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "-", (name or "").strip())
    s = re.sub(r"[\s-]+", "-", s).strip("-_ ")
    if not s or s.lower() in {"output", "result", "questions", "qcards"}:
        s = fallback
    return s[:60]


def infer_course(
    subject: str = "",
    grade: str = "",
    sample_text: str = "",
    override_course_name: str | None = None,
) -> dict[str, str]:
    raw = (override_course_name or "").strip()
    if raw in COURSE_MAP:
        return dict(COURSE_MAP[raw])

    hint_src = f"{grade} {sample_text} {raw}"
    stage = "初中"
    if any(k in hint_src for k in ("高一", "高二", "高三", "高中", "高考")):
        stage = "高中"
    elif any(k in hint_src for k in ("小学", "一年级", "二年级", "三年级", "四年级", "五年级", "六年级")):
        stage = "小学"
    elif any(k in hint_src for k in ("初一", "初二", "初三", "初中", "七年级", "八年级", "九年级", "中考")):
        stage = "初中"

    subj = (subject or "").strip()
    if "道德" in subj or "法治" in subj:
        subj = "政治" if stage == "高中" else "道德与法治"
    elif "政治" in subj:
        subj = "政治" if stage == "高中" else "道德与法治"
    elif subj in ("", "数学") and sample_text:
        chem_hits = sum(1 for k in _CHEM_HINTS if k in sample_text)
        phys_hits = sum(1 for k in _PHYS_HINTS if k in sample_text)
        math_hits = sum(1 for k in _MATH_STRONG_HINTS if k in sample_text)
        if chem_hits >= 2 and chem_hits > math_hits:
            subj = "化学"
        elif phys_hits >= 2 and phys_hits > math_hits:
            subj = "物理"

    cand = f"{stage}{subj}" if subj else f"{stage}数学"
    if cand in COURSE_MAP:
        out = dict(COURSE_MAP[cand])
    else:
        matched = next((c for c in COURSES_WHITELIST if c["subjectName"] == subj), None)
        out = dict(matched or COURSE_MAP["初中数学"])
    if raw and raw != out["courseName"]:
        out["courseNameRaw"] = raw
    return out


def _inline_to_html(text: str) -> str:
    """将单行文本与 $..$/$$..$$/\\(..\\)/\\[..\\] 公式转为 v1.4.6 规范 span。"""
    s = (text or "").replace("\r\n", "\n")
    parts: list[str] = []
    pos = 0
    for m in _MATH_RE.finditer(s):
        if m.start() > pos:
            parts.append(html.escape(s[pos : m.start()], quote=False))
        is_display = m.group(1) is not None or m.group(4) is not None
        latex = (m.group(1) or m.group(2) or m.group(3) or m.group(4) or "").strip()
        dtype = "display-math" if is_display else "inline-math"
        esc_latex = html.escape(latex, quote=True)
        parts.append(f'<span data-latex="{esc_latex}" data-type="{dtype}"></span>')
        pos = m.end()
    if pos < len(s):
        parts.append(html.escape(s[pos:], quote=False))
    return "".join(parts)


def _apply_fill_blanks(paragraph_html: str, category: str, start_idx: int) -> tuple[str, int]:
    """按 fill-blank-rules.md 仅在 fill / choice 作答区转换 span.fill（保护标签属性）。"""
    if category not in ("fill", "choice"):
        return paragraph_html, start_idx

    idx = start_idx
    chunks = re.split(r"(<[^>]+>)", paragraph_html)
    out: list[str] = []
    for chunk in chunks:
        if chunk.startswith("<"):
            out.append(chunk)
            continue

        def _rep_line(m: re.Match[str]) -> str:
            nonlocal idx
            n = max(3, min(8, len(m.group(0)) // 2 or 4))
            idx += 1
            spaces = "&#12288;" * n
            return f'<span index="{idx}" size="{n}" class="fill fill-underline">{spaces}</span>'

        chunk = re.sub(r"_{3,}", _rep_line, chunk)

        def _rep_br(m: re.Match[str]) -> str:
            nonlocal idx
            inner = m.group(1)
            n = max(2, min(6, len(inner)))
            idx += 1
            spaces = "&#12288;" * n
            return f'<span index="{idx}" size="{n}" class="fill fill-brackets">（{spaces}）</span>'

        chunk = re.sub(r"[（(]([\s\u3000]{2,})[）)]", _rep_br, chunk)
        out.append(chunk)
    return "".join(out), idx


def to_rich_paragraphs(text: str | None, *, category: str = "shortAnswer", img_srcs: list[str] | None = None) -> str:
    lines = [ln.strip() for ln in (text or "").replace("\r\n", "\n").split("\n") if ln.strip()]
    blank_idx = 0
    paras: list[str] = []
    for ln in lines:
        h = _inline_to_html(ln)
        h, blank_idx = _apply_fill_blanks(h, category, blank_idx)
        paras.append(f"<p>{h}</p>")
    for i, src in enumerate(img_srcs or [], 1):
        esc_src = html.escape(src, quote=True)
        paras.append(f'<p><img src="{esc_src}" data-qimg-index="{i}" /></p>')
    return "".join(paras) if paras else "<p></p>"


def map_qtype(raw_qtype: str | None, options: list | None = None, answer_raw: str = "") -> tuple[str, str]:
    qt = (raw_qtype or "").strip()
    opts = options or []
    if "判断" in qt:
        return "judge", "判断题"
    if "多选" in qt:
        return ("choice", "多选题") if len(opts) >= 2 else ("shortAnswer", "解答题")
    if "选择" in qt or "单选" in qt:
        if len(opts) < 2:
            return "shortAnswer", "解答题"
        letters = re.findall(r"[A-Ha-h]", answer_raw or "")
        return ("choice", "多选题") if len(set(letters)) > 1 else ("choice", "单选题")
    if "填空" in qt:
        return "fill", "填空题"
    if "实验" in qt:
        return "shortAnswer", "实验题"
    if "计算" in qt:
        return "shortAnswer", "计算题"
    if "证明" in qt:
        return "shortAnswer", "证明题"
    if "简答" in qt or "问答" in qt:
        return "shortAnswer", "简答题"
    if "解答" in qt or "综合" in qt or "应用" in qt:
        return "shortAnswer", "解答题"
    if len(opts) >= 2:
        return "choice", "单选题"
    return "shortAnswer", (qt or "解答题")


def parse_options(raw_options: list | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for idx, item in enumerate(raw_options or []):
        if isinstance(item, dict) and "label" in item and "text" in item:
            out.append({"label": str(item["label"]).strip(), "text": _inline_to_html(str(item["text"]).strip())})
            continue
        s = str(item or "").strip()
        if not s:
            continue
        m = _OPT_PREFIX_RE.match(s)
        if m:
            out.append({"label": m.group(1).upper(), "text": _inline_to_html(m.group(2).strip())})
        else:
            lbl = chr(ord("A") + idx) if idx < 26 else str(idx + 1)
            out.append({"label": lbl, "text": _inline_to_html(s)})
    return out


def parse_answer(raw_answer: str | None, category: str) -> list[str]:
    s = (raw_answer or "").strip()
    if not s:
        return []
    if category == "choice":
        # 优先提取开头或独立选项字母（避免把 "依据..." 误判）
        head = s.split("。", 1)[0].split("（", 1)[0].strip()
        m_head = re.match(r"^(?:答案[:：]?\s*)?([A-H](?:\s*[,，、\s]*[A-H])*)$", head.upper())
        if m_head:
            return list(dict.fromkeys(re.findall(r"[A-H]", m_head.group(1))))
        letters = re.findall(r"[A-H]", s.upper())
        if letters and len(s) <= 8:
            return list(dict.fromkeys(letters))
        return [_inline_to_html(s)]
    if category == "judge":
        if any(k in s for k in ("正确", "对", "√")) or s.upper() in ("T", "TRUE"):
            return ["正确"]
        if any(k in s for k in ("错误", "错", "×")) or s.upper() in ("F", "FALSE"):
            return ["错误"]
        return [_inline_to_html(s)]
    if category == "fill":
        parts = [p.strip() for p in re.split(r"[\n；;]+", s) if p.strip()]
        return [_inline_to_html(p) for p in parts]
    return [_inline_to_html(s.replace("\n", " "))]


def _build_question_card(
    *,
    qid: str,
    section_id: str | None,
    sort_order_in_section: int,
    question_no: str,
    raw_qtype: str,
    stem_text: str,
    raw_options: list | None,
    raw_answer: str,
    explanation_text: str,
    knowledge_points: list | None,
    course_name: str,
    difficulty: int = 3,
    label: str = "",
    source: str = "",
    rel_img_paths: list[str | None] | None = None,
    media_files: list[tuple[str, str]] | None = None,
    include_images: bool = False,
) -> dict[str, Any]:
    opts = parse_options(raw_options)
    category, qtype = map_qtype(raw_qtype, opts, raw_answer)
    if category != "choice":
        opts = []

    img_srcs: list[str] = []
    figures: list[dict[str, str]] = []
    if include_images and rel_img_paths:
        for idx, relp in enumerate(rel_img_paths, 1):
            if not relp:
                continue
            abs_p = pdfutil.abs_path(relp)
            if not abs_p.is_file():
                continue
            ext = abs_p.suffix.lower() or ".png"
            media_rel = f"media/{qid}_{idx}{ext}"
            img_srcs.append(media_rel)
            figures.append({"src": media_rel})
            if media_files is not None:
                media_files.append((media_rel, str(abs_p)))

    diff_val = max(1, min(5, int(difficulty or 3)))
    diff_label, diff_id = DIFFICULTY_MAP[diff_val]
    clean_expl = (explanation_text or "").strip()

    matched_kps = match_course_kps(
        course_name,
        knowledge_points,
        stem_text=stem_text,
        options=raw_options,
        answer=raw_answer,
        analysis=clean_expl,
        limit=5,
    )

    card: dict[str, Any] = {
        "id": qid,
        "questionNo": question_no,
        "questionCategory": category,
        "questionType": qtype,
        "stem": to_rich_paragraphs(stem_text, category=category, img_srcs=img_srcs),
        "difficultyLevel": diff_label,
        "difficultyLevelId": diff_id,
        "options": opts,
        "answer": parse_answer(raw_answer, category),
        "explanation": to_rich_paragraphs(clean_expl, category="shortAnswer") if clean_expl else "",
        "knowledgePoints": matched_kps,
        "label": label,
        "figures": figures,
        "subQuestions": [],
    }
    if source:
        card["source"] = source
    if section_id is not None:
        card["sectionId"] = section_id
        card["sortOrderInSection"] = sort_order_in_section
    return card


def _wrong_to_card(
    w: dict,
    *,
    qid: str,
    section_id: str,
    sort_order: int,
    question_no: str,
    course_name: str,
    include_images: bool,
    include_crop_fallback: bool,
    media_files: list[tuple[str, str]],
) -> dict[str, Any]:
    # 严禁将学生错因(error_analysis / error_tags / handwritten_summary / teach_tip)混入题目解析 explanation！
    imgs = [w.get("figure_rel_path")]
    if not w.get("figure_rel_path") and include_crop_fallback:
        imgs = [w.get("crop_rel_path")]

    return _build_question_card(
        qid=qid,
        section_id=section_id,
        sort_order_in_section=sort_order,
        question_no=question_no,
        raw_qtype=w.get("qtype") or "",
        stem_text=w.get("stem_text") or "",
        raw_options=w.get("options") or [],
        raw_answer=w.get("correct_answer") or "",
        explanation_text=w.get("solution_analysis") or "",
        knowledge_points=w.get("knowledge_points") or [],
        course_name=course_name,
        difficulty=3,
        label="原错题",
        rel_img_paths=imgs,
        media_files=media_files,
        include_images=include_images,
    )


def _book_q_to_card(
    bq: dict,
    *,
    qid: str,
    section_id: str,
    sort_order: int,
    question_no: str,
    book_title: str,
    course_name: str,
    include_images: bool,
    include_crop_fallback: bool,
    media_files: list[tuple[str, str]],
) -> dict[str, Any]:
    imgs = [bq.get("figure_rel_path")]
    if not bq.get("figure_rel_path") and include_crop_fallback:
        imgs = [bq.get("crop_rel_path")]

    return _build_question_card(
        qid=qid,
        section_id=section_id,
        sort_order_in_section=sort_order,
        question_no=question_no,
        raw_qtype=bq.get("qtype") or "",
        stem_text=bq.get("stem_text") or "",
        raw_options=bq.get("options") or [],
        raw_answer=bq.get("answer_text") or "",
        explanation_text=bq.get("analysis_text") or "",
        knowledge_points=bq.get("knowledge_points") or [],
        course_name=course_name,
        difficulty=bq.get("difficulty") or 3,
        label=bq.get("label") or "",
        source=book_title,
        rel_img_paths=imgs,
        media_files=media_files,
        include_images=include_images,
    )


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


def _collect_source_context(
    *,
    source_type: str,
    cycle_id: int | None = None,
    wrong_item_ids: list[int] | None = None,
    book_id: int | None = None,
    book_pages: list[int] | None = None,
    book_question_ids: list[int] | None = None,
    handout_id: int | None = None,
    handout_scope: str = "wrong_and_variants",
    ai_variant_ids: list[int] | None = None,
    course_name: str | None = None,
    paper_name: str | None = None,
) -> dict[str, Any]:
    """加载目标记录并推断统一 course_meta 与 default_paper。"""
    sample_texts: list[str] = []
    inferred_subject = ""
    inferred_grade = ""
    inferred_source = ""
    default_paper = "错题题卡合集"

    wrong_rows: list[dict] = []
    book_rows: list[dict] = []
    books_map: dict[int, dict] = {}
    handout_row: dict | None = None
    handout_items: list[dict] = []
    ai_rows: list[dict] = []

    if source_type == "wrong_items":
        if wrong_item_ids:
            wrong_rows = db.q(
                f"SELECT * FROM wrong_items WHERE id IN ({','.join('?' * len(wrong_item_ids))}) ORDER BY id",
                *[int(x) for x in wrong_item_ids],
            )
        elif cycle_id is not None:
            wrong_rows = db.q("SELECT * FROM wrong_items WHERE cycle_id=? ORDER BY id", int(cycle_id))
        else:
            wrong_rows = db.q("SELECT * FROM wrong_items ORDER BY id")
        if not wrong_rows:
            raise ValueError("未找到可转换的错题记录")
        cyc = db.q1("SELECT * FROM cycles WHERE id=?", wrong_rows[0]["cycle_id"]) if wrong_rows[0].get("cycle_id") else None
        cls = db.q1("SELECT * FROM classes WHERE id=?", wrong_rows[0]["class_id"]) if wrong_rows[0].get("class_id") else None
        inferred_subject = wrong_rows[0].get("subject") or (cyc or {}).get("subject") or ""
        inferred_grade = (cls or {}).get("grade") or (cls or {}).get("name") or ""
        default_paper = f"{(cyc or {}).get('title') or '错题集'} · 错题原题题卡"
        for w in wrong_rows:
            sample_texts.append(f"{w.get('stem_text') or ''} {' '.join(w.get('knowledge_points') or [])}")

    elif source_type == "book_questions":
        clean_pages = sorted({int(p) for p in (book_pages or []) if int(p) > 0})
        if book_question_ids:
            book_rows = db.q(
                f"SELECT * FROM book_questions WHERE id IN ({','.join('?' * len(book_question_ids))}) ORDER BY book_id, pdf_page, id",
                *[int(x) for x in book_question_ids],
            )
        elif book_id is not None and clean_pages:
            book_rows = db.q(
                f"SELECT * FROM book_questions WHERE book_id=? AND pdf_page IN ({','.join('?' * len(clean_pages))}) ORDER BY pdf_page, id",
                int(book_id),
                *clean_pages,
            )
        elif book_id is not None:
            book_rows = db.q("SELECT * FROM book_questions WHERE book_id=? ORDER BY pdf_page, id", int(book_id))
        else:
            raise ValueError("请指定 book_id 或 book_question_ids")
        if not book_rows:
            raise ValueError("未找到可转换的教辅题目")
        books_map = {b["id"]: b for b in db.q("SELECT * FROM books")}
        first_book = books_map.get(book_rows[0]["book_id"]) or {}
        inferred_subject = first_book.get("subject") or ""
        inferred_grade = first_book.get("grade") or ""
        inferred_source = first_book.get("title") or ""
        page_label = _format_pages_spec(clean_pages).replace(", ", "_")
        default_paper = (
            f"{inferred_source or '教辅题库'} · P{page_label} 题卡"
            if clean_pages
            else f"{inferred_source or '教辅题库'} · 精选拆题题卡"
        )
        for bq in book_rows[:8]:
            sample_texts.append(f"{bq.get('stem_text') or ''} {' '.join(bq.get('knowledge_points') or [])}")

    elif source_type == "handout":
        if handout_id is None:
            raise ValueError("请指定 handout_id")
        handout_row = db.q1("SELECT * FROM handouts WHERE id=?", int(handout_id))
        if not handout_row:
            raise ValueError(f"讲义不存在：handout_id={handout_id}")
        handout_items = db.q(
            "SELECT * FROM handout_items WHERE handout_id=? AND included=1 ORDER BY sort_key, id",
            int(handout_id),
        )
        if not handout_items:
            raise ValueError("当前讲义没有纳入任何题目")
        cyc = db.q1("SELECT * FROM cycles WHERE id=?", handout_row["cycle_id"]) if handout_row.get("cycle_id") else None
        cls = db.q1("SELECT * FROM classes WHERE id=?", handout_row["class_id"]) if handout_row.get("class_id") else None
        books_map = {b["id"]: b for b in db.q("SELECT * FROM books")}
        inferred_subject = (cyc or {}).get("subject") or (cls or {}).get("subject") or ""
        inferred_grade = (cls or {}).get("grade") or (cls or {}).get("name") or ""
        default_paper = handout_row.get("title") or "举一反三题卡集"
        for it in handout_items[:8]:
            if it.get("wrong_item_id"):
                w = db.q1("SELECT * FROM wrong_items WHERE id=?", it["wrong_item_id"])
                if w:
                    sample_texts.append(f"{w.get('stem_text') or ''} {' '.join(w.get('knowledge_points') or [])}")
            if it.get("book_question_id"):
                bq = db.q1("SELECT * FROM book_questions WHERE id=?", it["book_question_id"])
                if bq:
                    sample_texts.append(f"{bq.get('stem_text') or ''} {' '.join(bq.get('knowledge_points') or [])}")
            if it.get("custom_stem"):
                sample_texts.append(it["custom_stem"])

    elif source_type == "ai_variants":
        if not ai_variant_ids:
            raise ValueError("请指定 ai_variant_ids")
        ai_rows = db.q(
            f"SELECT * FROM ai_variant_history WHERE id IN ({','.join('?' * len(ai_variant_ids))}) ORDER BY id",
            *[int(x) for x in ai_variant_ids],
        )
        if not ai_rows:
            raise ValueError("未找到 AI 变式记录")
        default_paper = "AI举一反三变式题卡"
        for v in ai_rows:
            w = db.q1("SELECT * FROM wrong_items WHERE id=?", v["wrong_item_id"]) if v.get("wrong_item_id") else None
            inferred_subject = inferred_subject or (w or {}).get("subject") or ""
            sample_texts.append(f"{v.get('stem_text') or ''} {' '.join((w or {}).get('knowledge_points') or [])}")
    else:
        raise ValueError(f"不支持的 source_type：{source_type}")

    course_meta = infer_course(
        subject=inferred_subject,
        grade=inferred_grade,
        sample_text="\n".join(sample_texts[:8]),
        override_course_name=course_name,
    )
    final_paper = (paper_name or default_paper).strip()
    return {
        "final_paper": final_paper,
        "filename_base": sanitize_filename(final_paper),
        "course_meta": course_meta,
        "inferred_source": inferred_source,
        "wrong_rows": wrong_rows,
        "book_rows": book_rows,
        "books_map": books_map,
        "handout_row": handout_row,
        "handout_items": handout_items,
        "ai_rows": ai_rows,
        "sample_text": "\n".join(sample_texts[:10]),
    }


def convert_to_qcards(
    *,
    source_type: str,
    cycle_id: int | None = None,
    wrong_item_ids: list[int] | None = None,
    book_id: int | None = None,
    book_pages: list[int] | None = None,
    book_question_ids: list[int] | None = None,
    handout_id: int | None = None,
    handout_scope: str = "wrong_and_variants",
    ai_variant_ids: list[int] | None = None,
    course_name: str | None = None,
    paper_name: str | None = None,
    include_images: bool = False,
    include_crop_fallback: bool = False,
) -> dict[str, Any]:
    """将指定来源数据转为符合 question-card-extractor-chat v1.4.6 的 .qcards 与 .json。"""
    ctx = _collect_source_context(
        source_type=source_type,
        cycle_id=cycle_id,
        wrong_item_ids=wrong_item_ids,
        book_id=book_id,
        book_pages=book_pages,
        book_question_ids=book_question_ids,
        handout_id=handout_id,
        handout_scope=handout_scope,
        ai_variant_ids=ai_variant_ids,
        course_name=course_name,
        paper_name=paper_name,
    )
    course_meta = ctx["course_meta"]
    cname = course_meta["courseName"]
    final_paper = ctx["final_paper"]
    filename_base = ctx["filename_base"]

    media_files: list[tuple[str, str]] = []
    sections: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []

    if source_type == "wrong_items":
        sec_id = "sec-wrong"
        sections.append({"id": sec_id, "title": "一、错题原题", "sortOrder": 0})
        for idx, w in enumerate(ctx["wrong_rows"], 1):
            questions.append(
                _wrong_to_card(
                    w,
                    qid=f"wrong-{w['id']}",
                    section_id=sec_id,
                    sort_order=idx - 1,
                    question_no=str(idx),
                    course_name=cname,
                    include_images=include_images,
                    include_crop_fallback=include_crop_fallback,
                    media_files=media_files,
                )
            )

    elif source_type == "book_questions":
        sec_id = "sec-book"
        sections.append({"id": sec_id, "title": f"一、{ctx['inferred_source'] or '教辅题目'}", "sortOrder": 0})
        books = ctx["books_map"]
        for idx, bq in enumerate(ctx["book_rows"], 1):
            b = books.get(bq["book_id"]) or {}
            questions.append(
                _book_q_to_card(
                    bq,
                    qid=f"book-{bq['id']}",
                    section_id=sec_id,
                    sort_order=idx - 1,
                    question_no=str(idx),
                    book_title=b.get("title") or "",
                    course_name=cname,
                    include_images=include_images,
                    include_crop_fallback=include_crop_fallback,
                    media_files=media_files,
                )
            )

    elif source_type == "handout":
        books = ctx["books_map"]
        sec_idx = 0
        if handout_scope in ("wrong_only", "wrong_and_variants"):
            sec_w = "sec-wrong"
            sections.append({"id": sec_w, "title": "一、错题原题", "sortOrder": sec_idx})
            sec_idx += 1
            w_order = 0
            for it in ctx["handout_items"]:
                if not it.get("wrong_item_id"):
                    continue
                w = db.q1("SELECT * FROM wrong_items WHERE id=?", it["wrong_item_id"])
                if not w:
                    continue
                w_order += 1
                questions.append(
                    _wrong_to_card(
                        w,
                        qid=f"h{handout_id}-wrong-{w['id']}",
                        section_id=sec_w,
                        sort_order=w_order - 1,
                        question_no=str(w_order),
                        course_name=cname,
                        include_images=include_images,
                        include_crop_fallback=include_crop_fallback,
                        media_files=media_files,
                    )
                )

        if handout_scope in ("variants_only", "wrong_and_variants"):
            sec_v = "sec-variants"
            sec_title = "一、举一反三变式题" if handout_scope == "variants_only" else "二、举一反三变式训练"
            sections.append({"id": sec_v, "title": sec_title, "sortOrder": sec_idx})
            v_order = 0
            for it in ctx["handout_items"]:
                origin = it.get("origin") or "book_match"
                w = db.q1("SELECT * FROM wrong_items WHERE id=?", it["wrong_item_id"]) if it.get("wrong_item_id") else None
                if origin in ("book_match", "manual_search") and it.get("book_question_id"):
                    bq = db.q1("SELECT * FROM book_questions WHERE id=?", it["book_question_id"])
                    if bq:
                        v_order += 1
                        b = books.get(bq["book_id"]) or {}
                        questions.append(
                            _book_q_to_card(
                                bq,
                                qid=f"h{handout_id}-var-{it['id']}",
                                section_id=sec_v,
                                sort_order=v_order - 1,
                                question_no=str(v_order),
                                book_title=b.get("title") or "",
                                course_name=cname,
                                include_images=include_images,
                                include_crop_fallback=include_crop_fallback,
                                media_files=media_files,
                            )
                        )
                        continue
                if origin == "ai_variant" or it.get("custom_stem"):
                    v_order += 1
                    questions.append(
                        _build_question_card(
                            qid=f"h{handout_id}-ai-{it['id']}",
                            section_id=sec_v,
                            sort_order_in_section=v_order - 1,
                            question_no=str(v_order),
                            raw_qtype=(w or {}).get("qtype") or "解答题",
                            stem_text=it.get("custom_stem") or "",
                            raw_options=it.get("custom_options") or [],
                            raw_answer=it.get("custom_answer") or "",
                            explanation_text=it.get("custom_analysis") or "",
                            knowledge_points=(w or {}).get("knowledge_points") or [],
                            course_name=cname,
                            difficulty=3,
                            label="AI举一反三变式",
                        )
                    )
                elif origin == "original_only" and w and handout_scope == "variants_only":
                    v_order += 1
                    questions.append(
                        _wrong_to_card(
                            w,
                            qid=f"h{handout_id}-orig-{w['id']}",
                            section_id=sec_v,
                            sort_order=v_order - 1,
                            question_no=str(v_order),
                            course_name=cname,
                            include_images=include_images,
                            include_crop_fallback=include_crop_fallback,
                            media_files=media_files,
                        )
                    )

        sections = [s for s in sections if any(q.get("sectionId") == s["id"] for q in questions)]
        if not questions:
            raise ValueError("当前讲义范围下没有可导出的题目")

    elif source_type == "ai_variants":
        sec_id = "sec-ai"
        sections.append({"id": sec_id, "title": "一、AI 举一反三变式题", "sortOrder": 0})
        for idx, v in enumerate(ctx["ai_rows"], 1):
            w = db.q1("SELECT * FROM wrong_items WHERE id=?", v["wrong_item_id"]) if v.get("wrong_item_id") else None
            questions.append(
                _build_question_card(
                    qid=f"ai-var-{v['id']}",
                    section_id=sec_id,
                    sort_order_in_section=idx - 1,
                    question_no=str(idx),
                    raw_qtype=(w or {}).get("qtype") or "解答题",
                    stem_text=v.get("stem_text") or "",
                    raw_options=v.get("options") or [],
                    raw_answer=v.get("answer_text") or "",
                    explanation_text=v.get("analysis_text") or "",
                    knowledge_points=(w or {}).get("knowledge_points") or [],
                    course_name=cname,
                    difficulty=3,
                    label=f"AI变式({v.get('model_name') or v.get('engine') or 'AI'})",
                )
            )

    recognition_meta: dict[str, Any] = {
        **course_meta,
        "source": ctx["inferred_source"],
        "sourceType": "json",
    }

    meta_line = {
        "type": "meta",
        "schemaVersion": 1,
        "paperName": final_paper,
        "recognitionMeta": recognition_meta,
        "jobId": filename_base,
    }
    qcards_lines: list[str] = [json.dumps(meta_line, ensure_ascii=False)]
    for sec in sections:
        qcards_lines.append(json.dumps({"type": "section", **sec}, ensure_ascii=False))
    for q in questions:
        qcards_lines.append(json.dumps({"type": "question", **q}, ensure_ascii=False))
    qcards_lines.append(json.dumps({"type": "done", "count": len(questions)}, ensure_ascii=False))
    qcards_text = "\n".join(qcards_lines) + "\n"

    json_payload = {
        "recognitionMeta": recognition_meta,
        "paperName": final_paper,
        "sections": sections,
        "questions": questions,
    }

    return {
        "paper_name": final_paper,
        "filename_base": filename_base,
        "course_name": cname,
        "count": len(questions),
        "qcards_text": qcards_text,
        "json_payload": json_payload,
        "json_text": json.dumps(json_payload, ensure_ascii=False, indent=2) + "\n",
        "media_files": media_files,
    }


def enrich_qcards(
    *,
    source_type: str,
    cycle_id: int | None = None,
    wrong_item_ids: list[int] | None = None,
    book_id: int | None = None,
    book_pages: list[int] | None = None,
    book_question_ids: list[int] | None = None,
    handout_id: int | None = None,
    handout_scope: str = "wrong_and_variants",
    ai_variant_ids: list[int] | None = None,
    course_name: str | None = None,
    paper_name: str | None = None,
    include_images: bool = False,
    include_crop_fallback: bool = False,
    engine_name: str | None = None,
    force: bool = True,
) -> dict[str, Any]:
    """用 AI 引擎为错题/教辅题/举一反三重新生成标准答案与纯净解题解析（不含错因），并匹配课程知识点树。"""
    ctx = _collect_source_context(
        source_type=source_type,
        cycle_id=cycle_id,
        wrong_item_ids=wrong_item_ids,
        book_id=book_id,
        book_pages=book_pages,
        book_question_ids=book_question_ids,
        handout_id=handout_id,
        handout_scope=handout_scope,
        ai_variant_ids=ai_variant_ids,
        course_name=course_name,
        paper_name=paper_name,
    )
    cname = ctx["course_meta"]["courseName"]
    tree_names = {n for n, _, _ in load_course_kp_tree(cname)}

    # 收集去重的待补全数据库实体：key -> (kind, row_dict)
    targets: dict[str, tuple[str, dict]] = {}

    def _add_wrong(w: dict) -> None:
        key = f"wrong:{w['id']}"
        if key not in targets:
            targets[key] = ("wrong", w)

    def _add_bq(bq: dict) -> None:
        key = f"book:{bq['id']}"
        if key not in targets:
            targets[key] = ("book", bq)

    if source_type == "wrong_items":
        for w in ctx["wrong_rows"]:
            _add_wrong(w)
    elif source_type == "book_questions":
        for bq in ctx["book_rows"]:
            _add_bq(bq)
    elif source_type == "handout":
        for it in ctx["handout_items"]:
            if handout_scope in ("wrong_only", "wrong_and_variants") and it.get("wrong_item_id"):
                w = db.q1("SELECT * FROM wrong_items WHERE id=?", it["wrong_item_id"])
                if w:
                    _add_wrong(w)
            if handout_scope in ("variants_only", "wrong_and_variants"):
                origin = it.get("origin") or "book_match"
                if origin in ("book_match", "manual_search") and it.get("book_question_id"):
                    bq = db.q1("SELECT * FROM book_questions WHERE id=?", it["book_question_id"])
                    if bq:
                        _add_bq(bq)
                elif origin == "ai_variant" or it.get("custom_stem"):
                    targets[f"handout_item:{it['id']}"] = ("handout_item", it)
                elif origin == "original_only" and it.get("wrong_item_id") and handout_scope == "variants_only":
                    w = db.q1("SELECT * FROM wrong_items WHERE id=?", it["wrong_item_id"])
                    if w:
                        _add_wrong(w)
    elif source_type == "ai_variants":
        for v in ctx["ai_rows"]:
            targets[f"ai_variant:{v['id']}"] = ("ai_variant", v)

    # 过滤需要生成的项
    pending_payloads: list[dict[str, Any]] = []
    for key, (kind, row) in targets.items():
        if kind == "wrong":
            ans = (row.get("correct_answer") or "").strip()
            expl = (row.get("solution_analysis") or "").strip()
            kps = row.get("knowledge_points") or []
            stem = row.get("stem_text") or ""
            opts = row.get("options") or []
            qt = row.get("qtype") or "解答题"
        elif kind == "book":
            ans = (row.get("answer_text") or "").strip()
            expl = (row.get("analysis_text") or "").strip()
            kps = row.get("knowledge_points") or []
            stem = row.get("stem_text") or ""
            opts = row.get("options") or []
            qt = row.get("qtype") or "解答题"
        elif kind == "handout_item":
            ans = (row.get("custom_answer") or "").strip()
            expl = (row.get("custom_analysis") or "").strip()
            w = db.q1("SELECT knowledge_points, qtype FROM wrong_items WHERE id=?", row["wrong_item_id"]) if row.get("wrong_item_id") else None
            kps = (w or {}).get("knowledge_points") or []
            stem = row.get("custom_stem") or ""
            opts = row.get("custom_options") or []
            qt = (w or {}).get("qtype") or "解答题"
        else:
            ans = (row.get("answer_text") or "").strip()
            expl = (row.get("analysis_text") or "").strip()
            w = db.q1("SELECT knowledge_points, qtype FROM wrong_items WHERE id=?", row["wrong_item_id"]) if row.get("wrong_item_id") else None
            kps = (w or {}).get("knowledge_points") or []
            stem = row.get("stem_text") or ""
            opts = row.get("options") or []
            qt = (w or {}).get("qtype") or "解答题"

        kps_in_tree = bool(kps) and (not tree_names or all(k in tree_names for k in kps))
        if force or not ans or not expl or not kps_in_tree:
            pending_payloads.append(
                {
                    "item_key": key,
                    "qtype": qt,
                    "stem_text": stem,
                    "options": opts,
                    "existing_answer": ans,
                    "existing_kps": kps,
                }
            )

    updated_count = 0
    used_engine = ""
    used_model = ""
    if pending_payloads:
        eng = get_engine(engine_name, purpose="parse")
        ok, err = eng.configured()
        if not ok:
            raise ValueError(f"算力引擎 {eng.label} 未配置：{err}")
        used_engine = eng.name
        used_model = eng.model_display()
        kp_candidates = get_kp_candidates_for_prompt(cname, ctx["sample_text"], limit=220)

        with telemetry.track_run("题卡答案解析与考点补全", eng.name, eng.label, eng.model_display(), total_items=len(pending_payloads)) as run:
            batch_size = 6
            for start in range(0, len(pending_payloads), batch_size):
                batch = pending_payloads[start : start + batch_size]
                run.advance(min(start + len(batch), len(pending_payloads)), eng.model_display())
                results = eng.generate_qcard_solutions(batch, cname, kp_candidates)
                run.record_usage(eng.last_usage or {}, images=0)
                by_key = {r["item_key"]: r for r in results}
                for req_item in batch:
                    k = req_item["item_key"]
                    gen = by_key.get(k)
                    if not gen:
                        continue
                    kind, row = targets[k]
                    matched_kps = match_course_kps(
                        cname,
                        gen.get("knowledge_points") or req_item.get("existing_kps"),
                        stem_text=req_item["stem_text"],
                        options=req_item["options"],
                        answer=gen.get("answer") or "",
                        analysis=gen.get("explanation") or "",
                        limit=5,
                    )
                    ans_val = (gen.get("answer") or "").strip()
                    expl_val = (gen.get("explanation") or "").strip()

                    if kind == "wrong":
                        patch: dict[str, Any] = {"updated_at": db.now()}
                        if ans_val:
                            patch["correct_answer"] = ans_val
                        if expl_val:
                            patch["solution_analysis"] = expl_val
                        from . import kpgraph  # kpgraph 依赖本模块的课程表，延迟导入避免循环

                        if matched_kps and not kpgraph.edited_by_teacher(row["id"]):
                            patch["knowledge_points"] = matched_kps
                        db.update("wrong_items", row["id"], patch)
                        if "knowledge_points" in patch:
                            kpgraph.sync_item(row["id"])
                    elif kind == "book":
                        patch = {}
                        if ans_val:
                            patch["answer_text"] = ans_val
                        if expl_val:
                            patch["analysis_text"] = expl_val
                        if matched_kps:
                            patch["knowledge_points"] = matched_kps
                        if patch:
                            db.update("book_questions", row["id"], patch)
                            nbq = db.q1("SELECT * FROM book_questions WHERE id=?", row["id"])
                            if nbq:
                                matching.index_question(
                                    nbq["id"],
                                    nbq.get("stem_text") or "",
                                    nbq.get("knowledge_points") or [],
                                    nbq.get("chapter") or "",
                                )
                    elif kind == "handout_item":
                        patch = {}
                        if ans_val:
                            patch["custom_answer"] = ans_val
                        if expl_val:
                            patch["custom_analysis"] = expl_val
                        if patch:
                            db.update("handout_items", row["id"], patch)
                    elif kind == "ai_variant":
                        patch = {}
                        if ans_val:
                            patch["answer_text"] = ans_val
                        if expl_val:
                            patch["analysis_text"] = expl_val
                        if patch:
                            db.update("ai_variant_history", row["id"], patch)
                    updated_count += 1

    res = convert_to_qcards(
        source_type=source_type,
        cycle_id=cycle_id,
        wrong_item_ids=wrong_item_ids,
        book_id=book_id,
        book_question_ids=book_question_ids,
        handout_id=handout_id,
        handout_scope=handout_scope,
        ai_variant_ids=ai_variant_ids,
        course_name=course_name,
        paper_name=paper_name,
        include_images=include_images,
        include_crop_fallback=include_crop_fallback,
    )
    res["enriched_count"] = updated_count
    res["engine"] = used_engine
    res["model"] = used_model
    return res


def write_qcards_dir(result: dict[str, Any], target_dir: Path) -> dict[str, Any]:
    """将 .qcards、.json 与 media/ 写入可读工作目录（如 QuestionCard-Skill/<可读名>/）。"""
    target_dir.mkdir(parents=True, exist_ok=True)
    base = result["filename_base"]
    qcards_path = target_dir / f"{base}.qcards"
    json_path = target_dir / f"{base}.json"
    qcards_path.write_text(result["qcards_text"], encoding="utf-8")
    json_path.write_text(result["json_text"], encoding="utf-8")

    copied_media: list[str] = []
    for media_rel, abs_src in result.get("media_files") or []:
        dst = target_dir / media_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(abs_src, dst)
        copied_media.append(str(dst))

    return {
        "qcards_path": str(qcards_path),
        "json_path": str(json_path),
        "media_count": len(copied_media),
    }


def build_qcards_zip_bytes(result: dict[str, Any]) -> bytes:
    """构建含 .qcards + .json + media/ 的压缩包字节流。"""
    base = result["filename_base"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{base}/{base}.qcards", result["qcards_text"].encode("utf-8"))
        zf.writestr(f"{base}/{base}.json", result["json_text"].encode("utf-8"))
        for media_rel, abs_src in result.get("media_files") or []:
            p = Path(abs_src)
            if p.is_file():
                zf.write(p, f"{base}/{media_rel}")
    return buf.getvalue()


def make_source_key(
    *,
    source_type: str,
    cycle_id: int | None = None,
    wrong_item_ids: list[int] | None = None,
    book_id: int | None = None,
    book_pages: list[int] | None = None,
    book_question_ids: list[int] | None = None,
    handout_id: int | None = None,
    handout_scope: str = "wrong_and_variants",
    ai_variant_ids: list[int] | None = None,
) -> str:
    if source_type == "wrong_items":
        if wrong_item_ids:
            return "wrong_items:ids:" + ",".join(str(int(x)) for x in sorted(wrong_item_ids))
        if cycle_id is not None:
            return f"wrong_items:cycle:{int(cycle_id)}"
        return "wrong_items:all"
    if source_type == "book_questions":
        if book_question_ids:
            return "book_questions:ids:" + ",".join(str(int(x)) for x in sorted(book_question_ids))
        if book_id is not None and book_pages:
            spec = _format_pages_spec(book_pages).replace(" ", "")
            return f"book_questions:book:{int(book_id)}:pages:{spec}"
        if book_id is not None:
            return f"book_questions:book:{int(book_id)}"
        return "book_questions:all"
    if source_type == "handout":
        return f"handout:{int(handout_id or 0)}:{handout_scope or 'wrong_and_variants'}"
    if source_type == "ai_variants":
        return "ai_variants:ids:" + ",".join(str(int(x)) for x in sorted(ai_variant_ids or []))
    return source_type


def history_summary_out(r: dict) -> dict[str, Any]:
    return {
        "id": r["id"],
        "source_type": r["source_type"],
        "source_key": r["source_key"],
        "paper_name": r["paper_name"],
        "filename_base": r["filename_base"],
        "course_name": r.get("course_name") or "",
        "handout_scope": r.get("handout_scope") or "",
        "count": r.get("question_count") or 0,
        "media_count": r.get("media_count") or 0,
        "has_ai_enrich": bool(r.get("has_ai_enrich")),
        "enriched_count": r.get("enriched_count") or 0,
        "engine": r.get("engine") or "",
        "model": r.get("model_name") or "",
        "created_at": r.get("created_at") or "",
    }


def history_detail_out(r: dict) -> dict[str, Any]:
    out = history_summary_out(r)
    out["qcards_text"] = r["qcards_text"]
    out["json_text"] = r["json_text"]
    try:
        out["json_payload"] = json.loads(r["json_text"])
    except Exception:
        out["json_payload"] = None
    try:
        out["request_params"] = json.loads(r.get("request_params_json") or "{}")
    except Exception:
        out["request_params"] = {}
    try:
        out["media_files"] = json.loads(r.get("media_files_json") or "[]")
    except Exception:
        out["media_files"] = []
    return out


def save_qcard_history(
    result: dict[str, Any],
    *,
    source_type: str,
    source_key: str,
    handout_scope: str = "",
    has_ai_enrich: bool = False,
    enriched_count: int = 0,
    engine: str = "",
    model_name: str = "",
    request_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    media_files = result.get("media_files") or []
    hid = db.insert(
        "qcard_exports",
        {
            "source_type": source_type,
            "source_key": source_key,
            "paper_name": result["paper_name"],
            "filename_base": result["filename_base"],
            "course_name": result.get("course_name") or "",
            "handout_scope": handout_scope or "",
            "question_count": int(result.get("count") or 0),
            "media_count": len(media_files),
            "has_ai_enrich": int(bool(has_ai_enrich)),
            "enriched_count": int(enriched_count or 0),
            "engine": engine or "",
            "model_name": model_name or "",
            "qcards_text": result["qcards_text"],
            "json_text": result["json_text"],
            "media_files_json": json.dumps(media_files, ensure_ascii=False),
            "request_params_json": json.dumps(request_params or {}, ensure_ascii=False),
            "created_at": db.now(),
        },
    )
    return history_detail_out(db.q1("SELECT * FROM qcard_exports WHERE id=?", hid))


def list_qcard_history(source_key: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
    limit = max(1, min(100, int(limit or 40)))
    cols = (
        "id, source_type, source_key, paper_name, filename_base, course_name, handout_scope, "
        "question_count, media_count, has_ai_enrich, enriched_count, engine, model_name, created_at"
    )
    if source_key:
        rows = db.q(f"SELECT {cols} FROM qcard_exports WHERE source_key=? ORDER BY id DESC LIMIT ?", source_key, limit)
    else:
        rows = db.q(f"SELECT {cols} FROM qcard_exports ORDER BY id DESC LIMIT ?", limit)
    return [history_summary_out(r) for r in rows]


def get_qcard_history(history_id: int) -> dict[str, Any] | None:
    r = db.q1("SELECT * FROM qcard_exports WHERE id=?", int(history_id))
    return history_detail_out(r) if r else None


def delete_qcard_history(history_id: int) -> bool:
    r = db.q1("SELECT id FROM qcard_exports WHERE id=?", int(history_id))
    if not r:
        return False
    db.execute("DELETE FROM qcard_exports WHERE id=?", int(history_id))
    return True


def build_qcards_zip_from_history(row: dict[str, Any]) -> bytes:
    return build_qcards_zip_bytes(
        {
            "filename_base": row["filename_base"],
            "qcards_text": row["qcards_text"],
            "json_text": row["json_text"],
            "media_files": row.get("media_files") or [],
        }
    )
