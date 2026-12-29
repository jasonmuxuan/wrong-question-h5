"""统一版面定位、坐标系纠偏、双栏切题与教辅物理坐标回锚模块。

解决以下高频切题问题：
1. VLM 坐标系混用（0~1 小数、0~1000 归一化、像素坐标 >1005、Gemini [ymin,xmin,ymax,xmax] 轴序反转）；
2. 教辅双栏错乱、不识别【例5】/【变式2】、把“2. 象限角的集合表示”误切为题、把解析/知识点吸进题框；
3. 原生文字层 PDF 物理坐标保守回锚 + 扫描-OCR 伪文字层自动熔断；
4. 过滤“相同，”“5π/3”等纯文本/单公式假配图，以及作业切题碎片去重。
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from PIL import Image

from . import mathfmt

# ─────────────────────────────────────────────────────────────────────────────
# 题号与非题干边界正则（供 MinerU / Docling / PyMuPDF 共享）
# ─────────────────────────────────────────────────────────────────────────────

_BRACKET_Q_START_RE = re.compile(
    r"^\s*[【\[（(]\s*(?:例|典例|变式|变式训练|针对训练|跟踪训练|追踪训练|即时检测|即时训练|巩固练习|素养提升|题型训练|迁移应用|对点训练|拓展训练)\s*\d*(?:-\d+)?\s*[】\]）)]"
)
_PLAIN_Q_START_RE = re.compile(
    r"^\s*(?:"
    r"第\s*\d+\s*题(?!\s*[图表])|"
    r"(?:例|典例|变式|变式训练|针对训练|跟踪训练|追踪训练)\s*\d+(?:-\d+)?(?:\s|$|[.．、:：)）])|"
    r"\d{1,2}\s*(?:[\.、．](?!\d)|[\)）])"
    r")"
)
_SECTION_HEADER_RE = re.compile(
    r"^\s*(?:"
    r"[【\[（(]?\s*(?:知识点|考点|题型|知识梳理|概念辨析|方法总结|规律方法|规律总结|易错警示|易错提醒|核心归纳|教材梳理|典例精析|重难突破|归纳总结|小结|注意|提示|温故知新|自主预习)\s*[一二三四五六七八九十\d]*\s*[】\]）)]?|"
    r"[一二三四五六七八九十]+\s*[、.．]|"
    r"（[一二三四五六七八九十]+）"
    r")"
)
_ANSWER_START_RE = re.compile(
    r"^\s*(?:[【\[（(]?\s*(?:参考答案|答案|答)\s*[】\]）)]?\s*[:：]|[【\[]\s*(?:参考答案|答案)\s*[】\]])"
)
_ANALYSIS_START_RE = re.compile(
    r"^\s*(?:[【\[（(]?\s*(?:解析|详解|解答|思路点拨|名师点评|剖析|点拨|分析|方法指导)\s*[】\]）)]?\s*[:：]?|[【\[]\s*(?:解析|详解|解答|思路点拨|名师点评)\s*[】\]]|解\s*[:：])"
)
_OPT_LINE_RE = re.compile(r"^\s*([A-H])\s*[\.．、\)]\s*(.+)$")
_FIGURE_CUE_RE = re.compile(
    r"如图|如图所示|图中|下图|上图|左图|右图|附图|阴影|坐标系|数轴|电路|光路|装置|曲线|图象|图像|统计图|扇形|条形|折线|表格|下表|示意图|结构图|网格|方格|△|∠|⊙"
)
_SHORT_TITLE_RE = re.compile(r"^\s*\d{1,2}\s*[\.、．]\s*([^\n]{2,18})$")
_QUESTION_VERB_RE = re.compile(r"[?？_=＝<>≤≥]|求|已知|下列|判断|计算|证明|化简|若|设|如图|选择|填空|则|那么|其中|\$|（\s*）|\(\s*\)")


def _clean_label(text: str, fallback: str) -> str:
    s = (text or "").strip()
    m = _BRACKET_Q_START_RE.match(s)
    if m:
        return m.group(0).strip()
    m = _PLAIN_Q_START_RE.match(s)
    if m:
        return m.group(0).strip().rstrip(".:：、")
    return fallback


def is_section_header_block(text: str, block_type: str = "", font_size: float = 0.0, body_font_size: float = 0.0) -> bool:
    """判断文本块是否为知识点/小节标题（而非题目）。"""
    s = (text or "").strip()
    if not s:
        return False
    btype = (block_type or "").lower()
    if btype in ("title", "section_header", "header", "footer", "page_header", "page_footer", "page_number"):
        # 若明确以【例5】/【变式2】开头，即便版面标为 title 也仍视为题目
        if _BRACKET_Q_START_RE.match(s):
            return False
        return True
    if _SECTION_HEADER_RE.match(s):
        # 防止“注意：...”误杀完整题干（仅短行或明显标题视为章节边界）
        if len(s) <= 45 and not _QUESTION_VERB_RE.search(s):
            return True
        if re.match(r"^\s*[【\[（(]?\s*(?:知识点|考点|题型|知识梳理|方法总结|规律方法|规律总结|易错警示|核心归纳)", s):
            return True
    # 如 "2. 象限角的集合表示"、"1. 任意角的概念"
    m = _SHORT_TITLE_RE.match(s)
    if m:
        tail = m.group(1).strip()
        if not _QUESTION_VERB_RE.search(tail) and not re.search(r"[。；;!！,，]", tail):
            if body_font_size > 0 and font_size >= body_font_size * 1.06:
                return True
            if len(tail) <= 14:
                return True
    return False


def is_question_start(text: str, block_type: str = "", font_size: float = 0.0, body_font_size: float = 0.0) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    if _BRACKET_Q_START_RE.match(s):
        return True
    if is_section_header_block(s, block_type, font_size, body_font_size):
        return False
    if _ANSWER_START_RE.match(s) or _ANALYSIS_START_RE.match(s):
        return False
    return bool(_PLAIN_Q_START_RE.match(s))


# ─────────────────────────────────────────────────────────────────────────────
# 几何与坐标系工具（整页级规范化 + 轴序反转检测）
# ─────────────────────────────────────────────────────────────────────────────

def box_area(b: list[float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def box_iou(a: list[float], b: list[float]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    denom = box_area(a) + box_area(b) - inter
    return inter / denom if denom > 0 else 0.0


def box_contain_ratio(small: list[float], big: list[float]) -> float:
    sa = box_area(small)
    if sa <= 0:
        return 0.0
    w = min(small[2], big[2]) - max(small[0], big[0])
    h = min(small[3], big[3]) - max(small[1], big[1])
    if w <= 0 or h <= 0:
        return 0.0
    return (w * h) / sa


def merge_boxes(boxes: list[list[float]]) -> list[float] | None:
    valid = [b for b in boxes if b and len(b) == 4 and b[2] > b[0] and b[3] > b[1]]
    if not valid:
        return None
    return [
        round(min(b[0] for b in valid), 1),
        round(min(b[1] for b in valid), 1),
        round(max(b[2] for b in valid), 1),
        round(max(b[3] for b in valid), 1),
    ]


def _raw_4floats(v: Any) -> list[float] | None:
    if isinstance(v, (list, tuple)) and len(v) == 4:
        try:
            x0, y0, x1, y1 = [float(x) for x in v]
            if x1 < x0:
                x0, x1 = x1, x0
            if y1 < y0:
                y0, y1 = y1, y0
            if x1 > x0 and y1 > y0:
                return [x0, y0, x1, y1]
        except (TypeError, ValueError):
            return None
    return None


def _clamp_1000(b: list[float]) -> list[float] | None:
    x0 = max(0.0, min(1000.0, b[0]))
    y0 = max(0.0, min(1000.0, b[1]))
    x1 = max(0.0, min(1000.0, b[2]))
    y1 = max(0.0, min(1000.0, b[3]))
    if x1 <= x0 or y1 <= y0:
        return None
    return [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]


def normalize_single_bbox(raw: Any, img_w: int | float, img_h: int | float) -> list[float] | None:
    """单框归一化（用于单题裁剪图的 figure_bbox，传入裁剪图自身宽高）。"""
    b = _raw_4floats(raw)
    if not b:
        return None
    mx = max(b)
    if mx <= 1.05 and min(b) >= -0.05:
        b = [v * 1000.0 for v in b]
    elif mx > 1005.0 and img_w > 0 and img_h > 0:
        b = [b[0] / img_w * 1000.0, b[1] / img_h * 1000.0, b[2] / img_w * 1000.0, b[3] / img_h * 1000.0]
    return _clamp_1000(b)


def normalize_page_bboxes(
    raw_boxes: list[Any],
    img_w: int | float,
    img_h: int | float,
    *,
    allow_axis_swap: bool = True,
) -> list[list[float] | None]:
    """整页级坐标系统一判定（严禁逐框 >1005 导致同页坐标系撕裂），并检测 Gemini [ymin,xmin,ymax,xmax] 转置。"""
    parsed = [_raw_4floats(r) for r in raw_boxes]
    valid = [b for b in parsed if b is not None]
    if not valid:
        return [None for _ in raw_boxes]

    global_max = max(max(b) for b in valid)
    global_min = min(min(b) for b in valid)

    mode = "1000"
    if global_max <= 1.05 and global_min >= -0.05:
        mode = "unit"
    elif global_max > 1005.0 and img_w > 0 and img_h > 0:
        mode = "pixel"

    normed: list[list[float] | None] = []
    for b in parsed:
        if b is None:
            normed.append(None)
            continue
        if mode == "unit":
            c = _clamp_1000([v * 1000.0 for v in b])
        elif mode == "pixel":
            c = _clamp_1000([b[0] / img_w * 1000.0, b[1] / img_h * 1000.0, b[2] / img_w * 1000.0, b[3] / img_h * 1000.0])
        else:
            c = _clamp_1000(b)
        normed.append(c)

    # 检测整页是否整体被 Gemini 输出为 [ymin, xmin, ymax, xmax]
    # 典型特征：题目块通常是横长条（w > h），若整页绝大多数块表现为竖长条（h > w * 1.4）且按 x0 单调递增但 y0 几乎重叠
    if allow_axis_swap and mode in ("1000", "unit"):
        non_null = [b for b in normed if b is not None]
        if len(non_null) >= 2:
            tall_cnt = sum(1 for b in non_null if (b[3] - b[1]) > (b[2] - b[0]) * 1.45 and (b[3] - b[1]) >= 280)
            # 原序列 y 跨度很窄但 x 依次递增（实际是 y0, y1 被写进了 x0, x1）
            x_mono = sum(1 for i in range(len(non_null) - 1) if non_null[i + 1][0] >= non_null[i][0] + 40)
            y_mono = sum(1 for i in range(len(non_null) - 1) if non_null[i + 1][1] >= non_null[i][1] + 40)
            if tall_cnt >= max(2, int(len(non_null) * 0.7)) and x_mono >= len(non_null) - 1 and y_mono == 0:
                normed = [[b[1], b[0], b[3], b[2]] if b is not None else None for b in normed]

    return normed


# ─────────────────────────────────────────────────────────────────────────────
# 双栏 + 通栏带阅读顺序排序与共享块聚合（MinerU / Docling / PyMuPDF 复用）
# ─────────────────────────────────────────────────────────────────────────────

def sort_blocks_reading_order(blocks: list[dict]) -> tuple[list[dict], bool]:
    """先按通栏带切分，再对每个带内做双栏检测与左栏->右栏排序。

    每个 block 需含 bbox:[x0,y0,x1,y1]，可选 text/type/label/font_size。
    """
    if not blocks:
        return [], False

    # 剔除选项行干扰后再统计左右栏窄块数量（防止单栏 2x2 选项被误判双栏：单栏页右半区几乎没有非选项块）
    non_opt = [b for b in blocks if not _OPT_LINE_RE.match(str(b.get("text") or ""))]
    narrow_non_opt = [b for b in non_opt if (b["bbox"][2] - b["bbox"][0]) < 480]
    narrow_all = [b for b in blocks if (b["bbox"][2] - b["bbox"][0]) < 480]
    left_non_opt = sum(1 for b in narrow_non_opt if b["bbox"][2] <= 535)
    right_non_opt = sum(1 for b in narrow_non_opt if b["bbox"][0] >= 465)
    left_all = [b for b in narrow_all if b["bbox"][2] <= 535]
    right_all = [b for b in narrow_all if b["bbox"][0] >= 465]

    # 统计垂直方向左右栏是否有实质重叠（真正双栏左右两列 y 范围高度重叠）
    y_overlap = False
    if left_all and right_all:
        ly0, ly1 = min(b["bbox"][1] for b in left_all), max(b["bbox"][3] for b in left_all)
        ry0, ry1 = min(b["bbox"][1] for b in right_all), max(b["bbox"][3] for b in right_all)
        y_overlap = (min(ly1, ry1) - max(ly0, ry0)) > 100

    two_col = (
        len(narrow_all) >= 6
        and left_non_opt >= 2
        and right_non_opt >= 2
        and len(left_all) >= 3
        and len(right_all) >= 3
        and y_overlap
    )

    if not two_col:
        ordered = sorted(blocks, key=lambda b: (round(b["bbox"][1] / 6.0), b["bbox"][0]))
        for b in ordered:
            b["col"] = 0
        return ordered, False

    # 区分通栏块（跨越中线且宽度 >= 520）与分栏块
    full_blocks = []
    col_blocks = []
    for b in blocks:
        x0, y0, x1, y1 = b["bbox"]
        w = x1 - x0
        if w >= 520 and x0 < 430 and x1 > 570:
            b["col"] = -1  # 通栏
            full_blocks.append(b)
        else:
            xc = (x0 + x1) / 2.0
            b["col"] = 0 if xc < 500.0 else 1
            col_blocks.append(b)

    full_blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))

    # 按通栏块的 y 坐标切分页面为若干垂直带（band）
    cut_ys = [b["bbox"][1] for b in full_blocks] + [1001.0]
    ordered: list[dict] = []
    prev_y = -1.0
    used_cols: set[int] = set()

    for idx_f, cy in enumerate(cut_ys):
        band_left = []
        band_right = []
        for idx_c, b in enumerate(col_blocks):
            if idx_c in used_cols:
                continue
            yc = (b["bbox"][1] + b["bbox"][3]) / 2.0
            if prev_y <= yc < cy:
                used_cols.add(idx_c)
                if b["col"] == 0:
                    band_left.append(b)
                else:
                    band_right.append(b)
        band_left.sort(key=lambda b: (round(b["bbox"][1] / 6.0), b["bbox"][0]))
        band_right.sort(key=lambda b: (round(b["bbox"][1] / 6.0), b["bbox"][0]))
        ordered.extend(band_left)
        ordered.extend(band_right)
        if idx_f < len(full_blocks):
            ordered.append(full_blocks[idx_f])
            prev_y = full_blocks[idx_f]["bbox"][1]
        else:
            prev_y = cy

    # 兜底收集剩余块
    leftover = [b for idx_c, b in enumerate(col_blocks) if idx_c not in used_cols]
    leftover.sort(key=lambda b: (b["col"], b["bbox"][1], b["bbox"][0]))
    ordered.extend(leftover)
    return ordered, True


def group_layout_blocks(
    text_blocks: list[dict],
    pic_blocks: list[dict],
    subject: str,
    *,
    body_font_size: float = 0.0,
) -> list[dict]:
    """将版面文本块与图片块按双栏阅读顺序聚合成结构化题目列表（供 MinerU / Docling 共享）。"""
    all_texts = [dict(b) for b in text_blocks if b.get("bbox") and str(b.get("text") or "").strip()]
    all_pics = [dict(p) for p in pic_blocks if p.get("bbox")]

    # 过滤整页背景图与极小噪点图
    clean_pics = []
    for p in all_pics:
        pb = p["bbox"]
        pw, ph = pb[2] - pb[0], pb[3] - pb[1]
        if pw < 28 or ph < 28:
            continue
        if (pw * ph) / 1_000_000.0 > 0.65:
            continue
        clean_pics.append(p)

    ordered, two_col = sort_blocks_reading_order(all_texts)

    def _inside_any_pic(b: list[float]) -> bool:
        xc, yc = (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0
        return any(
            p["bbox"][0] - 8 <= xc <= p["bbox"][2] + 8 and p["bbox"][1] - 8 <= yc <= p["bbox"][3] + 8
            for p in clean_pics
        )

    groups: list[dict] = []
    cur: dict | None = None
    in_solution = False  # 当前是否已进入本题答案/解析区（解析块不扩大题干 bbox）

    for blk in ordered:
        txt = str(blk.get("text") or "").strip()
        btype = str(blk.get("type") or blk.get("label") or "")
        fsize = float(blk.get("font_size") or 0.0)
        bbox = blk["bbox"]
        col = int(blk.get("col", 0))
        in_pic = _inside_any_pic(bbox)

        if in_pic:
            # 图内标注文字不触发新题、不入正文
            continue

        # 遇到显式章节/知识点标题：关闭当前题组并跳过（不把知识点当成题目或吸进上一题解析）
        if is_section_header_block(txt, btype, fsize, body_font_size):
            if cur is not None:
                groups.append(cur)
                cur = None
                in_solution = False
            continue

        starts_q = is_question_start(txt, btype, fsize, body_font_size)
        is_ans = bool(_ANSWER_START_RE.match(txt))
        is_ana = bool(_ANALYSIS_START_RE.match(txt))
        is_opt = bool(_OPT_LINE_RE.match(txt))

        if starts_q:
            if cur is not None:
                groups.append(cur)
            cur = {
                "col": col,
                "label": _clean_label(txt, f"题 {len(groups) + 1}"),
                "stem_lines": [txt],
                "opt_lines": [],
                "ans_lines": [],
                "ana_lines": [],
                "boxes": [bbox],
                "pics": [],
            }
            in_solution = False
            continue

        if cur is None:
            # 首题前的纯知识点/导语文字丢弃，不再强行当成第 1 题
            continue

        # 答案/解析归属到当前题，但不把解析文字框并入题目截图 bbox
        if is_ans:
            cleaned = _ANSWER_START_RE.sub("", txt).strip()
            if cleaned:
                cur["ans_lines"].append(cleaned)
            in_solution = True
            continue
        if is_ana or in_solution:
            cleaned = _ANALYSIS_START_RE.sub("", txt).strip() if is_ana else txt
            if cleaned:
                cur["ana_lines"].append(cleaned)
            in_solution = True
            continue

        # 换栏续接处理：若从左栏换到右栏，只有首块是选项或无题号短续接才合并，且不跨栏把 bbox 撑满全页
        col_changed = two_col and cur["col"] >= 0 and col >= 0 and cur["col"] != col
        if is_opt:
            cur["opt_lines"].append(txt)
            if not col_changed:
                cur["boxes"].append(bbox)
        else:
            cur["stem_lines"].append(txt)
            if not col_changed:
                cur["boxes"].append(bbox)

    if cur is not None:
        groups.append(cur)

    # 若页面上完全没有匹配到标准题号（例如整页单道截图或无题号大题），退回把全部有效非标题块合成 1 题
    if not groups and ordered:
        fallback_texts = [b for b in ordered if not is_section_header_block(str(b.get("text") or ""), str(b.get("type") or b.get("label") or ""))]
        if fallback_texts:
            groups.append(
                {
                    "col": 0,
                    "label": "题 1",
                    "stem_lines": [str(b["text"]).strip() for b in fallback_texts],
                    "opt_lines": [],
                    "ans_lines": [],
                    "ana_lines": [],
                    "boxes": [b["bbox"] for b in fallback_texts],
                    "pics": [],
                }
            )

    # 配图归属：匹配同栏且纵坐标紧邻/包含的题目组
    for pic in clean_pics:
        pb = pic["bbox"]
        pxc = (pb[0] + pb[2]) / 2.0
        pcol = (0 if pxc < 500.0 else 1) if two_col else 0
        best_g = None
        best_dist = 1e9
        for g in groups:
            if two_col and g["col"] >= 0 and g["col"] != pcol:
                continue
            gb = merge_boxes(g["boxes"])
            if not gb:
                continue
            if gb[1] - 25 <= pb[1] <= gb[3] + 150:
                dist = abs((gb[1] + gb[3]) / 2.0 - (pb[1] + pb[3]) / 2.0)
                if dist < best_dist:
                    best_dist = dist
                    best_g = g
        if best_g is not None:
            best_g["pics"].append(pb)
            best_g["boxes"].append(pb)

    out: list[dict] = []
    for idx, g in enumerate(groups, 1):
        merged_box = merge_boxes(g["boxes"])
        if not merged_box:
            continue
        stem = mathfmt.repair_latex_text("\n".join(g["stem_lines"]).strip())
        opts = [mathfmt.repair_latex_text(o) for o in g["opt_lines"] if o.strip()]
        if not opts:
            stem, opts = mathfmt.split_options(stem)
        ans = mathfmt.repair_latex_text(" ".join(g["ans_lines"]).strip())
        ana = mathfmt.repair_latex_text("\n".join(g["ana_lines"]).strip())
        fig_box = merge_boxes(g["pics"]) if g["pics"] else None
        qtype = (
            "选择题"
            if (len(opts) >= 2 or "（多选）" in stem or "(多选)" in stem)
            else ("填空题" if ("____" in stem or "___" in stem or "（　" in stem) else "解答题")
        )
        out.append(
            {
                "seq_no": idx,
                "label": g["label"] or f"题 {idx}",
                "stem_text": stem,
                "preview_text": stem[:55],
                "qtype": qtype,
                "options": opts,
                "difficulty": 3,
                "knowledge_points": [f"{subject}教辅题"],
                "answer_text": ans,
                "analysis_text": ana,
                "bbox": merged_box,
                "figure_bbox": fig_box,
                "chapter": "",
            }
        )
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 教辅拆题后处理：公式修复 + 选项补拆 + 物理坐标保守回锚 + 假配图过滤
# ─────────────────────────────────────────────────────────────────────────────

def _norm_match_str(s: str) -> str:
    return re.sub(r"[\s\$\\{}\[\]()（）【】.,，。:：;；?？!！'\"`~_\-—·]+", "", (s or "")).lower()


def _is_suspicious_q_bbox(bbox: list[float] | None, stem_text: str) -> bool:
    """检测明显漂移/碎裂的题框（例如只框出“相同，”“5π/3”）。"""
    if not bbox:
        return True
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    if w < 55 or h < 16:
        return True
    text_len = len(_norm_match_str(stem_text))
    if text_len >= 12 and (w < 110 or (w * h) < 4200):
        return True
    if text_len >= 35 and (w * h) < 9500:
        return True
    return False


def _find_anchor_range(
    q: dict,
    blocks: list[dict],
    start_from: int,
    next_label: str = "",
) -> tuple[int, int] | None:
    """在阅读顺序排好的 PyMuPDF 文本块中定位当前题的 [start_idx, end_idx]（含）。"""
    label = (q.get("label") or "").strip()
    stem = (q.get("stem_text") or "").strip()
    stem_norm = _norm_match_str(stem)
    if not stem_norm and not label:
        return None

    label_norm = _norm_match_str(label)
    stem_head = stem_norm[:20]

    best_start = -1
    best_score = 0.0
    for i in range(start_from, len(blocks)):
        b = blocks[i]
        bn = _norm_match_str(b.get("text") or "")
        if not bn:
            continue
        score = 0.0
        if label_norm and (bn.startswith(label_norm) or (len(label_norm) >= 2 and label_norm in bn[:12])):
            score += 0.55
        if stem_head:
            probe = stem_head[: min(len(stem_head), max(8, len(bn)))]
            if probe and probe in bn:
                score += 0.75
            else:
                sim = SequenceMatcher(None, stem_head[:16], bn[:24]).ratio()
                if sim >= 0.52:
                    score += sim * 0.7
        if score > best_score:
            best_score = score
            best_start = i
            if score >= 1.1:
                break

    if best_start < 0 or best_score < 0.55:
        return None

    # 向后延伸，直到遇到下一题号、答案/解析区、章节标题，或文本不再属于本题
    all_target = _norm_match_str(stem + " " + " ".join(q.get("options") or []))
    next_lbl_norm = _norm_match_str(next_label)
    end_idx = best_start
    start_col = int(blocks[best_start].get("col", 0))

    for j in range(best_start + 1, min(len(blocks), best_start + 16)):
        b = blocks[j]
        txt = str(b.get("text") or "").strip()
        bn = _norm_match_str(txt)
        if not bn:
            continue
        # 遇下一题明确编号、答案、解析、章节标题即停止
        if _ANSWER_START_RE.match(txt) or _ANALYSIS_START_RE.match(txt):
            break
        if is_section_header_block(txt, str(b.get("type") or ""), float(b.get("font_size") or 0), float(b.get("body_font_size") or 0)):
            break
        if next_lbl_norm and len(next_lbl_norm) >= 2 and bn.startswith(next_lbl_norm):
            break
        if is_question_start(txt) and not _OPT_LINE_RE.match(txt):
            break
        # 跨栏且不匹配本题内容则停止
        if int(b.get("col", 0)) != start_col and bn[:10] not in all_target:
            break
        # 检查块文本是否命中本题题干或选项
        hit = (len(bn) >= 4 and bn[: min(12, len(bn))] in all_target) or _OPT_LINE_RE.match(txt)
        if hit:
            end_idx = j
        else:
            # 连续不命中则停止，防止把无关行吸进来
            sim = SequenceMatcher(None, bn[:20], all_target).ratio() if all_target else 0.0
            if sim < 0.25:
                break
            end_idx = j

    return best_start, end_idx


def validate_figure_bbox(
    fig_bbox: list[float] | None,
    q_bbox: list[float] | None,
    stem_text: str,
    page_layout: dict | None = None,
    *,
    check_gap: bool = True,
) -> list[float] | None:
    """严格过滤纯文本/单公式假配图，必要时在真原生文字层 PDF 中对齐真实图元。"""
    has_cue = bool(_FIGURE_CUE_RE.search(stem_text or ""))
    use_layout = bool(page_layout and not page_layout.get("is_scanned_ocr"))
    fig_regions: list[list[float]] = list((page_layout or {}).get("figure_regions") or []) if use_layout else []
    text_blocks: list[dict] = list((page_layout or {}).get("blocks") or []) if use_layout else []

    if fig_bbox is not None:
        fw = fig_bbox[2] - fig_bbox[0]
        fh = fig_bbox[3] - fig_bbox[1]
        # 1) 硬几何过滤：极小噪点、极扁单行文字条（如“相同，”“5π/3”）
        if fw < 32 or fh < 32:
            fig_bbox = None
        elif fh < 42 and fw < 150 and not has_cue:
            fig_bbox = None
        elif fh < 36 and (fw / max(1.0, fh)) > 5.5:
            fig_bbox = None
        # 2) 与整题框几乎完全重合（直接拿题干截图冒充配图，如图4变式2、图5第15题）
        elif q_bbox is not None and box_iou(fig_bbox, q_bbox) > 0.82:
            fig_bbox = None
        # 3) 完全脱离本题区域（框到了别处知识点/上一题）
        elif check_gap and q_bbox is not None:
            v_gap = max(0.0, fig_bbox[1] - q_bbox[3], q_bbox[1] - fig_bbox[3])
            h_gap = max(0.0, fig_bbox[0] - q_bbox[2], q_bbox[0] - fig_bbox[2])
            if v_gap > 160 or h_gap > 220:
                fig_bbox = None

    # 4) 真原生文字层 PDF：校验是否真有图元（位图/矢量图），过滤纯文本假配图
    if use_layout:
        if fig_bbox is not None:
            # 若与真实图元有交集，直接吸附到匹配的真实图元集合
            matched_regs = [r for r in fig_regions if box_iou(fig_bbox, r) > 0.12 or box_contain_ratio(r, fig_bbox) > 0.5]
            if matched_regs:
                return merge_boxes(matched_regs)
            # 若未命中任何图元，且 fig_bbox 覆盖的文本块占比很高，判定为纯文本误框 -> 清除
            covered_text = sum(
                box_area(tb["bbox"]) for tb in text_blocks if box_contain_ratio(tb["bbox"], fig_bbox) > 0.55
            )
            if covered_text > box_area(fig_bbox) * 0.25 or not has_cue:
                fig_bbox = None

        # 若 VLM 未标出或标歪被清掉，但题干明确说“如图/图中/阴影/下图”且题框附近存在真实图元，自动补锚
        if fig_bbox is None and has_cue and q_bbox is not None and fig_regions:
            cands = []
            for r in fig_regions:
                v_gap = max(0.0, r[1] - q_bbox[3], q_bbox[1] - r[3])
                h_gap = max(0.0, r[0] - q_bbox[2], q_bbox[0] - r[2])
                if v_gap <= 90 and h_gap <= 120:
                    cands.append(r)
            if cands:
                return merge_boxes(cands)

    return fig_bbox


def postprocess_book_questions(
    questions: list[dict],
    img_path: Path,
    page_layout: dict | None = None,
    *,
    prune_unanchored_figures: bool = True,
) -> list[dict]:
    """教辅拆题统一后处理：整页坐标规范化 -> 公式修复 -> 选项补拆 -> 保守物理回锚 -> 假配图过滤。"""
    if not questions:
        return []
    with Image.open(img_path) as im:
        img_w, img_h = im.size

    # 1) 整页级坐标规范化（同时归一化 bbox 与 figure_bbox，保证同页尺度一致）
    all_raw = []
    for q in questions:
        all_raw.append(q.get("bbox"))
        all_raw.append(q.get("figure_bbox"))
    all_norm = normalize_page_bboxes(all_raw, img_w, img_h, allow_axis_swap=True)

    use_layout = bool(page_layout and not page_layout.get("is_scanned_ocr") and page_layout.get("blocks"))
    layout_blocks: list[dict] = list((page_layout or {}).get("blocks") or []) if use_layout else []
    body_fs = float((page_layout or {}).get("body_font_size") or 0.0)
    for b in layout_blocks:
        b.setdefault("body_font_size", body_fs)

    out: list[dict] = []
    cursor = 0

    for idx, q in enumerate(questions):
        item = dict(q)
        item["bbox"] = all_norm[2 * idx]
        item["figure_bbox"] = all_norm[2 * idx + 1]

        # 2) 公式修复（历史控制字符 + cases 单斜杠 + 裸 LaTeX）
        item["stem_text"] = mathfmt.repair_latex_text(str(item.get("stem_text") or "").strip())
        item["options"] = [mathfmt.repair_latex_text(str(o).strip()) for o in (item.get("options") or []) if str(o).strip()]
        item["answer_text"] = mathfmt.repair_latex_text(str(item.get("answer_text") or "").strip())
        item["analysis_text"] = mathfmt.repair_latex_text(str(item.get("analysis_text") or "").strip())

        # 3) 补拆留在 stem_text 里的 A/B/C/D 选项
        if not item["options"] and item["stem_text"]:
            new_stem, split_opts = mathfmt.split_options(item["stem_text"])
            if split_opts:
                item["stem_text"] = new_stem
                item["options"] = split_opts
                if item.get("qtype") in ("", "解答题", "计算题"):
                    item["qtype"] = "选择题"

        # 4) 真原生文字层 PDF 物理坐标保守回锚
        if use_layout:
            next_lbl = str(questions[idx + 1].get("label") or "") if idx + 1 < len(questions) else ""
            rng = _find_anchor_range(item, layout_blocks, cursor, next_label=next_lbl)
            if rng is not None:
                s_i, e_i = rng
                anchor_box = merge_boxes([layout_blocks[k]["bbox"] for k in range(s_i, e_i + 1)])
                if anchor_box:
                    vlm_box = item.get("bbox")
                    suspicious = _is_suspicious_q_bbox(vlm_box, item["stem_text"])
                    if suspicious or vlm_box is None or box_iou(vlm_box, anchor_box) < 0.30:
                        item["bbox"] = anchor_box
                    else:
                        # 若 VLM 框大致正确，仅扩展确保不裁断已锚定的题干文字
                        item["bbox"] = merge_boxes([vlm_box, anchor_box])
                cursor = e_i + 1

        # 5) 过滤假配图并确保有效配图包含在题框内
        item["figure_bbox"] = validate_figure_bbox(
            item.get("figure_bbox"),
            item.get("bbox"),
            item["stem_text"],
            page_layout=page_layout,
            check_gap=prune_unanchored_figures,
        )
        if item["figure_bbox"] and item["bbox"]:
            # 若配图在题框紧邻位置，合并进整题截图框，避免原题截图缺图
            v_gap = max(0.0, item["figure_bbox"][1] - item["bbox"][3], item["bbox"][1] - item["figure_bbox"][3])
            if v_gap <= 90:
                item["bbox"] = merge_boxes([item["bbox"], item["figure_bbox"]])

        # 最终检查：若依然无题干且无有效框，跳过空壳
        if not item["stem_text"] and not item["bbox"]:
            continue
        out.append(item)

    return out


# ─────────────────────────────────────────────────────────────────────────────
# 作业切题后处理：整页坐标规范化 + 噪点过滤 + 重叠碎片吸收 + 双栏阅读顺序重排
# ─────────────────────────────────────────────────────────────────────────────

def refine_question_cuts(raw_cuts: list[dict], img_path: Path) -> list[dict]:
    """清洗并优化作业/试卷切题框，消除极小噪点、坐标偏移与高重叠碎片。"""
    if not raw_cuts:
        return []
    with Image.open(img_path) as im:
        img_w, img_h = im.size

    normed = normalize_page_bboxes([c.get("bbox") for c in raw_cuts], img_w, img_h, allow_axis_swap=True)
    cands: list[dict] = []
    for idx, (c, nb) in enumerate(zip(raw_cuts, normed), 1):
        if nb is None:
            continue
        w, h = nb[2] - nb[0], nb[3] - nb[1]
        # 丢弃极小噪点框（不回退整页）
        if w < 35 or h < 25:
            continue
        cands.append(
            {
                "seq_no": int(c.get("seq_no") or idx),
                "bbox": nb,
                "preview_text": mathfmt.repair_latex_text(str(c.get("preview_text") or f"第 {idx} 题区域"))[:60],
            }
        )

    if not cands:
        return []

    # 按面积从大到小去重：吸收 IoU > 0.65 或被大框 >85% 包含的碎片框
    by_area = sorted(cands, key=lambda x: box_area(x["bbox"]), reverse=True)
    kept: list[dict] = []
    for cand in by_area:
        dup = False
        for k in kept:
            if box_iou(cand["bbox"], k["bbox"]) > 0.65 or box_contain_ratio(cand["bbox"], k["bbox"]) > 0.85:
                dup = True
                break
        if not dup:
            kept.append(cand)

    # 按双栏/通栏阅读顺序重排并重新编排 seq_no
    ordered, _ = sort_blocks_reading_order(kept)
    return [
        {
            "seq_no": idx,
            "bbox": item["bbox"],
            "preview_text": item["preview_text"] or f"第 {idx} 题区域",
        }
        for idx, item in enumerate(ordered, 1)
    ]
