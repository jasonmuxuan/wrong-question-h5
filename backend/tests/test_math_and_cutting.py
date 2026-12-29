"""专项测试：公式提取/修复/KaTeX离线渲染 + 切题与教辅拆题定位优化。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TD = tempfile.mkdtemp(prefix="wqh-math-cut-test-")
os.environ.setdefault("WQH_DATA_DIR", _TD)

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import pymupdf
from fastapi.testclient import TestClient
from PIL import Image

from app import db, export, layout_grounding, mathfmt, pdfutil, qcards, reports
from app.engines.base import extract_json
from app.main import app

client = TestClient(app)


# ─────────────────────────────────────────────────────────────────────────────
# 1. 公式提取、JSON 保护、修复与离线 KaTeX 渲染测试
# ─────────────────────────────────────────────────────────────────────────────

def test_extract_json_preserves_unescaped_latex_and_keeps_normal_newlines():
    # 模拟 VLM 在 JSON 字符串里忘了双写反斜杠：\frac, \alpha, \begin{cases}, \sqrt, \ce, \times
    raw = (
        '{"stem_text": "第一行\\n第二行：已知 $\\alpha = \\frac{2\\pi}{3}$，'
        '则 $\\begin{cases} n+3=-4 \\ m=3n \\end{cases}$，化学式 $\\ce{H2O}$ 与 $2\\times 3=\\sqrt{36}$",'
        '"note": "普通多行文本\\nnew line\\ttab\\rreturn"}'
    )
    # 构造真正含单反斜杠的原始模型输出
    raw_unescaped = (
        '{"stem_text": "第一行\\n第二行：已知 $\\alpha = \x5cfrac{2\x5cpi}{3}$，'
        '则 $\x5cbegin{cases} n+3=-4 \x5c\x5c m=3n \x5cend{cases}$，'
        '化学式 $\x5cce{H2O}$ 与 $2\x5ctimes 3=\x5csqrt{36}$",'
        '"note": "普通文本\\nnext\\titem"}'
    )
    parsed = extract_json(raw_unescaped)
    stem = parsed["stem_text"]
    assert "\x0c" not in stem and "\x08" not in stem
    assert r"\frac{2\pi}{3}" in stem
    assert r"\begin{cases}" in stem
    assert r"\end{cases}" in stem
    assert r"\ce{H2O}" in stem
    assert r"\times" in stem
    assert r"\sqrt{36}" in stem
    # 普通文本里的 \n 和 \t 保持真实换行与制表符，不被误改
    assert parsed["note"] == "普通文本\nnext\titem"

    # 已合法双写反斜杠的 JSON 绝不被重复转义
    valid_json = r'{"stem_text": "求 $\\frac{1}{2}$ 与 $\\begin{cases} a=1 \\\\ b=2 \\end{cases}$"}'
    parsed2 = extract_json(valid_json)
    assert r"\frac{1}{2}" in parsed2["stem_text"]
    assert r"\\frac" not in parsed2["stem_text"]


def test_repair_latex_fixes_all_customer_screenshot_bugs_idempotently():
    # 1) 截图5：\x0c 吃掉 \f -> racα2 / -↑racα2
    corrupted = "如果 $\\alpha$ 是第三象限角，则 $-\x0crac{\\alpha}{2}$ 是（）"
    fixed = mathfmt.repair_latex_text(corrupted)
    assert r"$-\frac{\alpha}{2}$" in fixed
    assert "\x0c" not in fixed
    assert mathfmt.repair_latex_text(fixed) == fixed

    # 2) 截图1/2：cases 内单反斜杠被吃成 \
    cases_broken = r"则 $x^2-4x+m=x^2+(n+3)x+3n$，$\therefore \begin{cases} n+3=-4 \ m=3n \end{cases}$。"
    cases_fixed = mathfmt.repair_latex_text(cases_broken)
    assert r"\\" in cases_fixed
    rendered = mathfmt.render(cases_fixed)
    assert "begincases" not in rendered
    assert "endcases" not in rendered
    assert 'class="wqh-math' in rendered
    assert 'data-latex="' in rendered
    assert mathfmt.repair_latex_text(cases_fixed) == cases_fixed

    # 3) 截图4：未包 $...$ 的裸 \frac{2π}{3}
    bare = r"（多选）已知α=\frac{2\pi}{3}，β的终边与α的终边关于y轴对称"
    bare_fixed = mathfmt.repair_latex_text(bare)
    assert r"$α=\frac{2\pi}{3}$" in bare_fixed or r"$\frac{2\pi}{3}$" in bare_fixed
    assert mathfmt.repair_latex_text(bare_fixed) == bare_fixed

    # 4) 嵌套分式不产生双层 $$
    nested = r"求 \frac{1}{1+\frac{1}{x}} 的值"
    nested_fixed = mathfmt.repair_latex_text(nested)
    assert "$$" not in nested_fixed
    assert r"$\frac{1}{1+\frac{1}{x}}$" in nested_fixed
    assert mathfmt.repair_latex_text(nested_fixed) == nested_fixed

    # 5) 英语题货币符号 $5 ... $10 不被误判为数学公式
    eng = "Tom paid $5 for a pen and $10 for a notebook."
    eng_html = mathfmt.render(eng)
    assert 'class="wqh-math' not in eng_html
    assert "$5" in eng_html and "$10" in eng_html


def test_offline_html_export_inlines_katex_on_demand_with_no_relative_fonts():
    handout = {"title": "二次函数与方程组", "subtitle": "测试讲义", "group_mode": "flat"}
    items = [
        {
            "id": 1,
            "included": True,
            "origin": "original_only",
            "wrong_item": {
                "student_name": "张三",
                "qtype": "解答题",
                "stem_text": r"解方程组 $\therefore \begin{cases} n+3=-4 \\ m=3n \end{cases}$",
                "options": [],
                "knowledge_points": ["二元一次方程组"],
                "error_tags": ["计算失误"],
                "error_analysis": "移项变号错误",
                "teach_tip": "注意符号",
            },
        }
    ]
    html_out = export.render_handout_html(handout, items)
    assert "katex.render" in html_out
    assert "data:font/woff2;base64," in html_out
    assert "url(fonts/" not in html_out
    assert "wqhPrint()" in html_out
    assert "begincases" not in html_out

    # 纯无公式文科报告不应注入重型 KaTeX 包
    plain_items = [
        {
            "id": 2,
            "included": True,
            "origin": "original_only",
            "wrong_item": {
                "student_name": "李四",
                "qtype": "简答题",
                "stem_text": "请背诵《岳阳楼记》第一段。",
                "options": [],
                "knowledge_points": ["古诗文默写"],
                "error_tags": ["记忆混淆"],
                "error_analysis": "字形写错",
                "teach_tip": "多默写",
            },
        }
    ]
    plain_html = reports.render_mistake_analysis_report({"title": "语文测试"}, plain_items)
    assert "data:font/woff2;base64," not in plain_html
    assert "wqhPrint()" in plain_html


def test_qcards_inline_html_repairs_legacy_corrupted_formula():
    out = qcards._inline_to_html("求 $-\x0crac{\\alpha}{2}$ 与 \\frac{2\\pi}{3}")
    assert 'data-latex="-\\frac{\\alpha}{2}"' in out
    assert 'data-latex="\\frac{2\\pi}{3}"' in out
    assert "\x0c" not in out


def test_split_options_ignores_geometry_point_a():
    geo = "如图，在△ABC中，点A. 到边BC的距离为3，求面积。"
    s, opts = mathfmt.split_options(geo)
    assert opts == [] and s == geo

    mcq = "下列运算正确的是（ ） A. $a^2+a^3=a^5$ B. $a^2\\cdot a^3=a^6$ C. $(a^2)^3=a^6$ D. $a^6\\div a^2=a^3$"
    s2, opts2 = mathfmt.split_options(mcq)
    assert len(opts2) == 4
    assert opts2[0].startswith("A. ")
    assert "A." not in s2


# ─────────────────────────────────────────────────────────────────────────────
# 2. 切题、双栏排序、坐标系纠偏、物理坐标回锚与假配图过滤测试
# ─────────────────────────────────────────────────────────────────────────────

def test_normalize_page_bboxes_page_level_pixel_and_gemini_swap():
    # 同页既有上半部 (<=1000) 又有下半部 (>1000) 的像素坐标，必须整页统一按图像宽高缩放
    boxes = [[100, 120, 900, 480], [100, 520, 900, 1400]]
    normed = layout_grounding.normalize_page_bboxes(boxes, img_w=1000, img_h=2000)
    assert normed[0] == [100.0, 60.0, 900.0, 240.0]
    assert normed[1] == [100.0, 260.0, 900.0, 700.0]

    # 0~1 归一化小数坐标
    unit = layout_grounding.normalize_page_bboxes([[0.1, 0.2, 0.9, 0.4]], img_w=1000, img_h=1500)
    assert unit[0] == [100.0, 200.0, 900.0, 400.0]

    # Gemini [ymin, xmin, ymax, xmax] 整页轴序反转自动纠正
    swapped = [[100, 50, 220, 920], [260, 50, 400, 920], [440, 50, 580, 920]]
    fixed = layout_grounding.normalize_page_bboxes(swapped, img_w=1000, img_h=1400)
    assert fixed[0] == [50.0, 100.0, 920.0, 220.0]
    assert fixed[2] == [50.0, 440.0, 920.0, 580.0]


def test_group_layout_blocks_dual_column_brackets_and_solution_separation():
    blocks = [
        # 页首通栏标题
        {"text": "第一章 三角函数", "type": "title", "bbox": [120, 30, 880, 70]},
        # 左栏：知识点标题（应丢弃，不当成题1）
        {"text": "2. 象限角的集合表示", "type": "text", "bbox": [50, 90, 340, 120]},
        {"text": "③ α是任意角，可以是正角或负角", "type": "text", "bbox": [50, 125, 450, 155]},
        # 左栏：【例5】及答案解析
        {"text": "【例5】设角α与-24°角终边相同，则角α构成的集合是____。", "type": "text", "bbox": [50, 180, 460, 240]},
        {"text": "【答案】{α|α=-24°+k·360°,k∈Z}", "type": "text", "bbox": [50, 250, 460, 280]},
        {"text": "【解析】由终边相同角的定义直接写出集合即可。", "type": "text", "bbox": [50, 290, 460, 350]},
        # 右栏：【变式2】选择题
        {"text": "【变式2】（多选）已知α=\\frac{2\\pi}{3}，则β可以为（ ）", "type": "text", "bbox": [530, 100, 940, 160]},
        {"text": "A. \\frac{\\pi}{3}", "type": "text", "bbox": [530, 170, 720, 200]},
        {"text": "B. -\\frac{5\\pi}{3}", "type": "text", "bbox": [740, 170, 930, 200]},
        {"text": "C. \\frac{4\\pi}{3}", "type": "text", "bbox": [530, 210, 720, 240]},
        {"text": "D. -\\frac{\\pi}{3}", "type": "text", "bbox": [740, 210, 930, 240]},
        {"text": "答案：AC", "type": "text", "bbox": [530, 255, 700, 280]},
    ]
    qs = layout_grounding.group_layout_blocks(blocks, [], "数学")
    assert len(qs) == 2
    assert qs[0]["label"] == "【例5】"
    assert "象限角的集合表示" not in qs[0]["stem_text"]
    assert "终边相同角的定义" in qs[0]["analysis_text"]
    # 解析框绝不能撑大题目 bbox（例5 题干底边 240，解析底边 350）
    assert qs[0]["bbox"][3] <= 245.0
    assert qs[1]["label"] == "【变式2】"
    assert qs[1]["qtype"] == "选择题"
    assert len(qs[1]["options"]) == 4
    assert qs[1]["answer_text"] == "AC"


def test_pymupdf_layout_grounding_fixes_tiny_vlm_bbox_and_filters_fake_figure(tmp_path: Path):
    # 生成真原生文字层 PDF，包含两道题且无配图
    pdf_path = tmp_path / "native_book.pdf"
    pdfutil.make_test_pdf(
        [
            [
                "【例5】设角a与-24度角终边相同，则角a构成的集合是____。",
                "【解析】根据终边相同角的定义可得。",
                "15. 如果a是第三象限角，则-a/2是（） A.第一象限 B.第二象限 C.第三象限 D.第四象限",
            ]
        ],
        pdf_path,
    )
    img_path = tmp_path / "p1.png"
    pdfutil.render_pdf_page(pdf_path, 0, img_path, dpi=150)

    layout = pdfutil.extract_page_layout(pdf_path, 0)
    assert layout["is_scanned_ocr"] is False
    assert len(layout["blocks"]) >= 3

    # 模拟 VLM 返回严重漂移的微小 bbox（就像客户截图3的“相同，”）和假配图（“5π/3”）
    bad_vlm_qs = [
        {
            "label": "【例5】",
            "stem_text": "设角a与-24度角终边相同，则角a构成的集合是____。",
            "qtype": "填空题",
            "options": [],
            "answer_text": "",
            "analysis_text": "",
            "bbox": [120, 120, 160, 145],  # 仅 40x25 的碎片框
            "figure_bbox": [120, 120, 170, 155],  # 假配图
        },
        {
            "label": "15",
            "stem_text": "如果a是第三象限角，则-a/2是（） A.第一象限 B.第二象限 C.第三象限 D.第四象限",
            "qtype": "选择题",
            "options": [],
            "answer_text": "",
            "analysis_text": "",
            "bbox": [80, 120, 800, 160],
            "figure_bbox": [80, 120, 790, 158],  # 直接重复整题文本冒充配图
        },
    ]
    fixed = layout_grounding.postprocess_book_questions(bad_vlm_qs, img_path, page_layout=layout)
    assert len(fixed) == 2
    # 例5 碎片框被原生 PyMuPDF 文本块精确拉回完整宽度
    assert (fixed[0]["bbox"][2] - fixed[0]["bbox"][0]) > 250
    assert fixed[0]["figure_bbox"] is None
    # 第15题自动补拆出 4 个选项且清除重复整题的假配图
    assert len(fixed[1]["options"]) == 4
    assert fixed[1]["figure_bbox"] is None


def test_scanned_ocr_pdf_triggers_fuse(tmp_path: Path):
    # 生成“整页扫描背景图 + 隐藏 OCR 文字层”的双层 PDF
    bg_img = tmp_path / "scan.png"
    Image.new("RGB", (600, 840), (250, 250, 250)).save(bg_img)
    pdf_path = tmp_path / "scanned_ocr.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, filename=str(bg_img))
    page.insert_text((50, 80), "OCR hidden layer text 1. test", fontsize=12)
    doc.save(pdf_path)
    doc.close()

    layout = pdfutil.extract_page_layout(pdf_path, 0)
    assert layout["is_scanned_ocr"] is True
    assert layout["blocks"] == []
    assert layout["reading_text"] == ""


def test_refine_question_cuts_drops_noise_and_dedups_fragments(tmp_path: Path):
    p = tmp_path / "hw.png"
    Image.new("RGB", (1000, 1400), "white").save(p)
    raw_cuts = [
        {"seq_no": 1, "bbox": [50, 100, 460, 400], "preview_text": "1. 第一题"},
        {"seq_no": 2, "bbox": [80, 130, 420, 380], "preview_text": "重复碎片"},  # >85% 被包含
        {"seq_no": 3, "bbox": [10, 10, 25, 22], "preview_text": "噪点"},  # 极小噪点
        {"seq_no": 4, "bbox": [520, 100, 950, 400], "preview_text": "2. 右栏题"},
    ]
    cuts = layout_grounding.refine_question_cuts(raw_cuts, p)
    assert len(cuts) == 2
    assert cuts[0]["seq_no"] == 1
    assert cuts[1]["seq_no"] == 2


def test_api_patch_book_question_recrop_clear_figure_and_repair_formulas(tmp_path: Path):
    pdf_path = tmp_path / "book_api.pdf"
    pdfutil.make_test_pdf([["【例1】求 $1+1$ 的值。"]], pdf_path)
    with open(pdf_path, "rb") as f:
        up = client.post("/api/books", files={"file": ("book_api.pdf", f, "application/pdf")}, data={"subject": "数学"})
    assert up.status_code == 200
    bid = up.json()["id"]

    # 直接插入一条带历史损坏公式的教辅题，测试 repair-formulas 与 PATCH 重框/清配图
    qid = db.insert(
        "book_questions",
        {
            "book_id": bid,
            "pdf_page": 1,
            "label": "例12",
            "stem_text": "（多选）已知α=\\frac{2\\pi}{3}，则$-\x0crac{\\alpha}{2}$为（ ） A. 1 B. 2 C. 3 D. 4",
            "qtype": "选择题",
            "options": [],
            "difficulty": 3,
            "knowledge_points": ["任意角"],
            "answer_text": "AC",
            "analysis_text": r"$\begin{cases} x=1 \ y=2 \end{cases}$",
            "bbox": [50.0, 50.0, 400.0, 200.0],
            "figure_bbox": [50.0, 50.0, 200.0, 120.0],
            "chapter": "",
            "verified": 0,
            "created_at": db.now(),
        },
    )

    # 1) 历史公式一键修复
    rep = client.post("/api/system/repair-formulas")
    assert rep.status_code == 200
    assert rep.json()["fixed_book_questions"] >= 1

    # 2) PATCH 更新 bbox 重裁图（带随机后缀防缓存），同时清空假配图 figure_bbox=null
    patched = client.patch(
        f"/api/book-questions/{qid}",
        json={"bbox": [60, 60, 500, 240], "figure_bbox": None},
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["verified"] is True
    assert body["figure_bbox"] is None and body["figure_url"] is None
    assert body["crop_url"] and "_q" in body["crop_url"]
    assert len(body["options"]) == 4
    assert "\x0c" not in body["stem_text"]
    assert r"\\" in body["analysis_text"]

    # 3) 影响评估接口
    imp = client.get(f"/api/books/{bid}/pages/1/impact")
    assert imp.status_code == 200
    assert imp.json()["verified_count"] == 1


def test_audit_regressions_mineru_1000_multiline_cases_space_and_figure_preserve(tmp_path: Path):
    from app.engines.remote import _split_mineru_blocks

    # 1) MinerU Cloud v4 0~1000 坐标在 1600x2200 图上不得被二次缩放
    tb, _ = _split_mineru_blocks([{"type": "text", "text": "【例1】求值", "bbox": [50, 100, 950, 300]}], 1600, 2200)
    assert tb[0]["bbox"] == [50.0, 100.0, 950.0, 300.0]

    # 2) 多行裸 \begin{cases} 幂等且能正常渲染
    ml = "解：\n\\begin{cases}\nx=1 \\\\\ny=2\n\\end{cases}"
    f1 = mathfmt.repair_latex_text(ml)
    f2 = mathfmt.repair_latex_text(f1)
    assert f1 == f2
    assert "$$\\begin{cases}" in f1
    assert 'class="wqh-math' in mathfmt.render(f1)

    # 3) 已有 \\ 的 cases 内合法显式空格 "\ " 不被错拆为换行
    good_cases = r"$\begin{cases} x>0,\ x\in\mathbb{R} \\ y=1 \end{cases}$"
    assert mathfmt.repair_latex_text(good_cases) == good_cases

    # 4) VLM 未回锚前不应因 h_gap 误删真实配图（prune_unanchored_figures=False 保留给 routes_books 带 layout 处理）
    img = tmp_path / "p.png"
    Image.new("RGB", (1000, 1400), "white").save(img)
    qs = [
        {
            "label": "1",
            "stem_text": "如图，求阴影面积",
            "qtype": "解答题",
            "options": [],
            "answer_text": "",
            "analysis_text": "",
            "bbox": [100, 100, 160, 130],
            "figure_bbox": [500, 100, 800, 320],
        }
    ]
    kept = layout_grounding.postprocess_book_questions(qs, img, page_layout=None, prune_unanchored_figures=False)
    assert kept[0]["figure_bbox"] == [500.0, 100.0, 800.0, 320.0]

    # 5) 20 个 KaTeX woff2 字体均已离线内联
    css, _, _ = mathfmt._load_katex_bundle()
    assert css.count("data:font/woff2;base64,") == 20

