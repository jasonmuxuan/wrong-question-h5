"""Docling 本地开源版面解析引擎：0 Token 完成扫描版教辅拆题、配图定位与只切题。"""
from __future__ import annotations

import importlib.util
import re
import threading
from pathlib import Path

from .. import layout_grounding
from .base import QuestionPipelineAdapter, _bbox

_conv_lock = threading.Lock()
_converter = None


def _get_converter():
    global _converter
    if _converter is not None:
        return _converter
    with _conv_lock:
        if _converter is not None:
            return _converter
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption

        opts = PdfPipelineOptions()
        opts.do_ocr = True
        opts.do_table_structure = False
        _converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=opts),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=opts),
            }
        )
        return _converter


def _norm_bbox(bbox_obj, page_w: float, page_h: float) -> list[float] | None:
    if not bbox_obj or page_w <= 0 or page_h <= 0:
        return None
    l = float(bbox_obj.l)
    r = float(bbox_obj.r)
    t = float(bbox_obj.t)
    b = float(bbox_obj.b)
    origin = str(getattr(bbox_obj, "coord_origin", "")).upper()
    if "BOTTOMLEFT" in origin:
        y0 = page_h - t
        y1 = page_h - b
    else:
        y0 = t
        y1 = b
    if y1 < y0:
        y0, y1 = y1, y0
    if r < l:
        l, r = r, l
    return _bbox([l / page_w * 1000, y0 / page_h * 1000, r / page_w * 1000, y1 / page_h * 1000])


def _extract_layout_blocks(path: Path) -> tuple[list[dict], list[dict]]:
    conv = _get_converter()
    res = conv.convert(str(path))
    doc = res.document
    page = doc.pages.get(1) if getattr(doc, "pages", None) else None
    pw = float(page.size.width) if page and page.size else 1000.0
    ph = float(page.size.height) if page and page.size else 1000.0

    texts: list[dict] = []
    for item in getattr(doc, "texts", []) or []:
        lbl = str(getattr(item, "label", "")).lower()
        if lbl in ("page_header", "page_footer"):
            continue
        txt = str(getattr(item, "text", "") or "").strip()
        if not txt:
            continue
        prov = getattr(item, "prov", None) or []
        nb = _norm_bbox(prov[0].bbox, pw, ph) if prov else None
        if not nb:
            continue
        xc = (nb[0] + nb[2]) / 2.0
        texts.append({"text": txt, "label": lbl, "bbox": nb, "xc": xc, "y0": nb[1], "y1": nb[3]})

    pics: list[dict] = []
    for pic in getattr(doc, "pictures", []) or []:
        prov = getattr(pic, "prov", None) or []
        nb = _norm_bbox(prov[0].bbox, pw, ph) if prov else None
        if nb:
            pics.append({"bbox": nb, "xc": (nb[0] + nb[2]) / 2.0, "y0": nb[1], "y1": nb[3]})

    return texts, pics


def _group_into_questions(texts: list[dict], pics: list[dict], subject: str) -> list[dict]:
    return layout_grounding.group_layout_blocks(texts, pics, subject)


class DoclingEngine(QuestionPipelineAdapter):
    """本地 Docling 开源引擎（0 Token 版面切块、配图定位与 OCR）。"""

    name = "docling"
    label = "本地 Docling 开源解析（0 Token 切题/拆教辅）"
    kind = "local"

    def __init__(self, conf: dict | None = None):
        self.conf = conf or {}

    def model_display(self) -> str:
        return "docling-heron+rapidocr"

    def configured(self) -> tuple[bool, str]:
        ok = importlib.util.find_spec("docling") is not None
        return ok, "本地开源版面+OCR（0 Token）" if ok else "未安装 docling"

    def test(self) -> str:
        ok, note = self.configured()
        if not ok:
            raise RuntimeError(note)
        _get_converter()
        return "Docling 本地引擎与版面/OCR 模型已就绪（0 Token 消耗）"

    def detect_question_cuts(self, image: Path, subject: str) -> list[dict]:
        texts, pics = _extract_layout_blocks(image)
        grouped = _group_into_questions(texts, pics, subject)
        self.last_usage = {"model": self.model_display(), "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        raw = [{"seq_no": g["seq_no"], "bbox": g["bbox"], "preview_text": g["preview_text"]} for g in grouped]
        refined = layout_grounding.refine_question_cuts(raw, image)
        if not refined:
            return [{"seq_no": 1, "bbox": [30.0, 30.0, 970.0, 970.0], "preview_text": f"[{subject}] 整图区域"}]
        return refined

    def parse_book_page(self, image: Path, subject: str, page_text: str | None = None) -> list[dict]:
        texts, pics = _extract_layout_blocks(image)
        grouped = _group_into_questions(texts, pics, subject)
        self.last_usage = {"model": self.model_display(), "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        return [
            {
                "label": g["label"],
                "stem_text": g["stem_text"],
                "qtype": g["qtype"],
                "options": g["options"],
                "difficulty": 3,
                "knowledge_points": g["knowledge_points"],
                "answer_text": g.get("answer_text") or "",
                "analysis_text": g.get("analysis_text") or "",
                "bbox": g["bbox"],
                "figure_bbox": g["figure_bbox"],
                "chapter": "",
            }
            for g in grouped
        ]

    def structure_and_diagnose(self, cut_image: Path, subject: str, note: str = "") -> dict:
        texts, pics = _extract_layout_blocks(cut_image)
        grouped = _group_into_questions(texts, pics, subject)
        extracted = "\n".join(g["stem_text"] for g in grouped).strip()

        # 若同时配置了视觉大模型（HaoAI / Codex / Antigravity / Gemini），用 Docling 题干打底 + VLM 识别手写错因
        from . import get_configured_vlm

        vlm = get_configured_vlm()
        if vlm is not None:
            # 视觉模型出错就如实报失败，不用固定套话冒充错因分析
            res = vlm.structure_and_diagnose(
                cut_image,
                subject,
                note=f"{note}\nDocling 本地提取参考文本：{extracted[:800]}" if extracted else note,
            )
            self.last_usage = vlm.last_usage
            if grouped and grouped[0].get("figure_bbox") and not res.get("figure_bbox"):
                res["figure_bbox"] = grouped[0]["figure_bbox"]
            return res

        self.last_usage = {"model": self.model_display(), "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        g0 = grouped[0] if grouped else {}
        return {
            "stem_text": extracted or "（Docling 已提取区域，请人工核对）",
            "qtype": g0.get("qtype") or "解答题",
            "options": g0.get("options") or [],
            "correct_answer": "",
            "knowledge_points": g0.get("knowledge_points") or [f"{subject}错题"],
            "figure_bbox": g0.get("figure_bbox"),
            "handwritten_summary": f"已由本地 Docling 开源提取文本（0 Token）；备注：{note}" if note else "已由本地 Docling 开源提取文本（0 Token）",
            "error_tags": ["概念不清"],
            "error_analysis": "Docling 专注本地零消耗版面/OCR 解析；如需 AI 自动推理手写错因，可在设置中选用 HaoAI GPT / Codex / Antigravity。",
            "teach_tip": "可先核对题干，再配合右侧搜题匹配同类教辅题。",
        }

    def read_toc(self, images: list[Path]) -> list[dict]:
        from . import get_configured_vlm

        vlm = get_configured_vlm()
        if vlm is not None:
            res = vlm.read_toc(images)
            self.last_usage = vlm.last_usage
            return res
        return []

    def generate_variant(self, wrong_item: dict, subject: str) -> dict:
        from . import get_configured_vlm

        vlm = get_configured_vlm()
        if vlm is not None:
            res = vlm.generate_variant(wrong_item, subject)
            self.last_usage = vlm.last_usage
            return res
        raise RuntimeError("Docling 专注本地文档解析；生成 AI 变式题请先配置大模型算力")

    def generate_setter_report(self, handout_title: str, items_payload: list[dict], subject: str) -> list[dict]:
        from . import get_configured_vlm

        vlm = get_configured_vlm()
        if vlm is not None:
            res = vlm.generate_setter_report(handout_title, items_payload, subject)
            self.last_usage = vlm.last_usage
            return res
        raise RuntimeError("Docling 专注本地文档解析；生成命题者剖析请先配置大模型算力")
