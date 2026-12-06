"""Mock 引擎：无需任何外部 Key，确定性跑通切题、错题结构化、错因分析与教辅拆题。"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pymupdf

from .base import QuestionPipelineAdapter

_SAMPLE_STEMS = [
    (
        "已知二次根式 $\\sqrt{2x-4}$ 在实数范围内有意义，则 $x$ 的取值范围是（　）",
        "选择题",
        ["A. $x > 2$", "B. $x \\ge 2$", "C. $x < 2$", "D. $x \\le 2$"],
        ["二次根式有意义的条件", "一元一次不等式"],
        ["概念不清", "审题错误"],
        "学生漏掉了被开方数可以为 0 的边界条件，误选成了严格大于。",
        "强调 $\\sqrt{a}$ 有意义的条件是 $a \\ge 0$，分母含根号时才要求 $>0$。",
    ),
    (
        "计算：$\\sqrt{18} - \\sqrt{8} + \\sqrt{\\frac{1}{2}}$。",
        "计算题",
        [],
        ["二次根式的加减", "最简二次根式", "分母有理化"],
        ["计算失误", "步骤缺失"],
        "将 $\\sqrt{\\frac{1}{2}}$ 化简时分子分母未同乘 $\\sqrt{2}$，直接写成 $\\frac{1}{2}$。",
        "先统一化为最简二次根式，再合并同类二次根式，分数根式先有理化。",
    ),
    (
        "如图，在 $\\triangle ABC$ 中，$\\angle C=90^\\circ$，$AC=6$，$BC=8$，斜边 $AB$ 上的高 $CD$ 的长为多少？",
        "解答题",
        [],
        ["勾股定理", "等面积法求高"],
        ["公式误用", "思路卡壳"],
        "用勾股定理算出 $AB=10$ 后，误把中线公式当高使用，没想到用面积相等 $AC\\cdot BC=AB\\cdot CD$。",
        "直角三角形斜边上的高优先用等面积法：$CD = \\frac{AC\\cdot BC}{AB}$。",
    ),
]


def _seed(p: Path) -> int:
    if p and p.exists():
        return int(hashlib.md5(p.read_bytes()[:4096]).hexdigest()[:8], 16)
    return 1


class MockEngine(QuestionPipelineAdapter):
    name = "mock"
    label = "Mock 演示引擎（免配置，可跑通全流程）"
    kind = "mock"

    def model_display(self) -> str:
        return "mock-local"

    def test(self) -> str:
        return "Mock 引擎就绪（仅用于流程演示与端到端校验）"

    def detect_question_cuts(self, image: Path, subject: str) -> list[dict]:
        s = _seed(image)
        # 模拟整页切出 3 道题的区域，方便老师手动勾选其中 1~2 道错题
        return [
            {
                "seq_no": 1,
                "bbox": [55.0, 70.0, 945.0, 325.0],
                "preview_text": f"[{subject}] 1. 已知二次根式（含边界条件判断）...",
            },
            {
                "seq_no": 2,
                "bbox": [55.0, 355.0, 945.0, 635.0],
                "preview_text": f"[{subject}] 2. 计算：根号化简与分母有理化...",
            },
            {
                "seq_no": 3,
                "bbox": [55.0, 665.0, 945.0, 935.0],
                "preview_text": f"[{subject}] 3. 解答题：勾股定理与等面积法（第{(s % 9) + 1}题）...",
            },
        ]

    def structure_and_diagnose(self, cut_image: Path, subject: str, note: str = "") -> dict:
        s = _seed(cut_image)
        stem, qtype, opts, kps, tags, analysis, tip = _SAMPLE_STEMS[s % len(_SAMPLE_STEMS)]
        return {
            "stem_text": stem,
            "qtype": qtype,
            "options": opts,
            "correct_answer": "参考答案：注意边界条件与关键公式推导",
            "knowledge_points": kps,
            "figure_bbox": [640.0, 120.0, 930.0, 620.0] if qtype == "解答题" else None,
            "handwritten_summary": f"手写草稿有涂改；备注：{note}" if note else "手写草稿在关键步骤处出现符号/边界偏差",
            "error_tags": tags,
            "error_analysis": analysis,
            "teach_tip": tip,
        }

    def read_toc(self, images: list[Path]) -> list[dict]:
        return [
            {"title": "第一章 二次根式与化简", "level": 1, "book_page": 1},
            {"title": "第二章 勾股定理与面积法", "level": 1, "book_page": 3},
        ]

    def parse_book_page(self, image: Path, subject: str, page_text: str | None = None) -> list[dict]:
        # 若教辅 PDF 有真实文字层，尽量从文字层拆题，让测试和本地文本 PDF 拆题非常真实！
        txt = (page_text or "").strip()
        if txt:
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            blocks: list[str] = []
            cur: list[str] = []
            for ln in lines:
                if re.match(r"^(例\s*\d+|变式\s*\d+|\d+[\.、\)])", ln) and cur:
                    blocks.append(" ".join(cur))
                    cur = [ln]
                else:
                    cur.append(ln)
            if cur:
                blocks.append(" ".join(cur))
            items = []
            n = max(1, len(blocks))
            for idx, b in enumerate(blocks[:6], 1):
                y0 = round(60 + (idx - 1) * (860 / n), 1)
                y1 = round(min(960, y0 + (820 / n)), 1)
                kps = []
                for kw, kp in (
                    ("二次根式", "二次根式有意义的条件"),
                    ("最简", "最简二次根式"),
                    ("有理化", "分母有理化"),
                    ("勾股", "勾股定理"),
                    ("面积", "等面积法求高"),
                    ("不等式", "一元一次不等式"),
                ):
                    if kw in b:
                        kps.append(kp)
                if not kps:
                    kps = [f"{subject}综合训练"]
                qtype = "选择题" if ("A." in b or "A．" in b) else ("计算题" if "计算" in b else "解答题")
                items.append(
                    {
                        "label": f"教辅题 {idx}",
                        "stem_text": b,
                        "qtype": qtype,
                        "options": [],
                        "difficulty": 3,
                        "knowledge_points": kps,
                        "answer_text": "参考答案：详见解析步骤",
                        "analysis_text": f"考点提示：围绕 {'、'.join(kps)} 展开。",
                        "bbox": [45.0, y0, 955.0, y1],
                        "figure_bbox": None,
                        "chapter": "教辅同步专题",
                    }
                )
            if items:
                return items

        s = _seed(image)
        stem, qtype, opts, kps, _, _, tip = _SAMPLE_STEMS[(s + 1) % len(_SAMPLE_STEMS)]
        return [
            {
                "label": f"变式 {(s % 8) + 1}",
                "stem_text": stem,
                "qtype": qtype,
                "options": opts,
                "difficulty": 3,
                "knowledge_points": kps,
                "answer_text": "参考答案：详见讲评",
                "analysis_text": tip,
                "bbox": [50.0, 80.0, 950.0, 460.0],
                "figure_bbox": None,
                "chapter": "同步巩固",
            }
        ]

    def generate_variant(self, wrong_item: dict, subject: str) -> dict:
        kps = "、".join(wrong_item.get("knowledge_points") or [subject])
        return {
            "stem_text": f"【AI 举一反三变式】针对「{kps}」，若将原题条件中的边界数值调整为 $2x-6 \\ge 0$（或直角边改为 $5$ 和 $12$），求解对应结果并说明依据。",
            "qtype": wrong_item.get("qtype") or "解答题",
            "options": [],
            "answer_text": "请结合对应知识点核对边界条件与关键公式。",
            "analysis_text": f"本题针对错因「{'、'.join(wrong_item.get('error_tags') or ['思路卡壳'])}」命制，先写判断依据再代入计算。",
        }

    def generate_setter_report(self, handout_title: str, items_payload: list[dict], subject: str) -> list[dict]:
        out = []
        for it in items_payload:
            kps = "、".join(it.get("knowledge_points") or [subject])
            tags = "、".join(it.get("error_tags") or ["概念不清"])
            out.append(
                {
                    "item_id": int(it["item_id"]),
                    "interpretation": f"本题围绕「{kps}」展开，属于{it.get('qtype') or '解答题'}，主要检验学生从题干条件提取约束关系并完成规范作答的能力。",
                    "thinking_chain": f"审清题设限制条件 → 识别核心考点（{kps}） → 建立关键关系/公式并逐步检验结果。",
                    "possible_design": f"从题面推测，本题通过调整数字或情境与原错题呼应，重点复测学生此前暴露出的「{tags}」问题。",
                    "traps": f"常见诱因：{it.get('error_analysis') or '易在边界条件、概念辨析或符号运算环节出错'}；做完需回代题干核对限制条件。",
                    "teaching_advice": it.get("teach_tip") or f"讲评时先让学生口述「{kps}」的适用条件，再对比原错题和变式题的异同。",
                    "knowledge_links": f"基础概念回顾 → {kps} → 同类变式迁移训练",
                }
            )
        return out

    def generate_qcard_solutions(self, items_payload: list[dict], course_name: str, kp_candidates: list[str]) -> list[dict]:
        out = []
        for it in items_payload:
            opts = it.get("options") or []
            qtype = str(it.get("qtype") or "")
            existing_ans = str(it.get("existing_answer") or "").strip()
            ans = existing_ans or ("B" if opts or "选择" in qtype else ("正确" if "判断" in qtype else "详见解析步骤"))
            kps = [k for k in (it.get("existing_kps") or []) if k in kp_candidates][:5]
            if not kps and kp_candidates:
                stem = str(it.get("stem_text") or "")
                kps = [kp for kp in kp_candidates if kp in stem][:3] or kp_candidates[:1]
            out.append(
                {
                    "item_key": str(it["item_key"]),
                    "answer": ans,
                    "explanation": f"审题提取已知条件，围绕「{'、'.join(kps) or course_name}」逐步推导求解，核验单位与条件约束即可得出结果。",
                    "knowledge_points": kps[:5],
                }
            )
        return out
