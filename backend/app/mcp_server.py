"""错题周集与举一反三工作台 MCP Server（stdio JSON-RPC 2.0，供 WorkBuddy 等客户端接入）。"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

# 允许通过 --data-dir 在导入 config/db 前覆盖 WQH_DATA_DIR
for _i, _arg in enumerate(sys.argv[1:], 1):
    if _arg == "--data-dir" and _i + 1 < len(sys.argv):
        os.environ["WQH_DATA_DIR"] = str(Path(sys.argv[_i + 1]).expanduser().resolve())
        break
    if _arg.startswith("--data-dir="):
        os.environ["WQH_DATA_DIR"] = str(Path(_arg.split("=", 1)[1]).expanduser().resolve())
        break

from PIL import Image

from . import db, export, matching, pdfutil, qcards, reports
from .config import DATA_DIR, DB_PATH, FILES_DIR, VERSION
from .routes_books import book_out, bq_out, search_book_questions
from .routes_collect import cycle_out
from .routes_handouts import handout_out
from .routes_wrong import wrong_out

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


class ToolError(Exception):
    """可控的工具调用业务错误。"""


def _abs_if_exists(rel_path: str | None) -> str | None:
    if not rel_path:
        return None
    p = pdfutil.abs_path(rel_path)
    return str(p) if p.exists() else None


def _enrich_wrong(w: dict) -> dict:
    out = wrong_out(w)
    out["crop_abs_path"] = _abs_if_exists(out.get("crop_rel_path"))
    out["figure_abs_path"] = _abs_if_exists(out.get("figure_rel_path"))
    return out


def _enrich_bq(r: dict, book: dict | None = None) -> dict:
    out = bq_out(r, book=book)
    out["crop_abs_path"] = _abs_if_exists(out.get("crop_rel_path"))
    out["figure_abs_path"] = _abs_if_exists(out.get("figure_rel_path"))
    return out


def _encode_png_b64(path: Path, max_side: int = 1400) -> tuple[str, int, int]:
    max_side = max(200, min(3200, int(max_side or 1400)))
    with Image.open(path) as img:
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        w, h = img.size
        if max(w, h) > max_side:
            scale = max_side / max(w, h)
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
            w, h = img.size
        buf = io.BytesIO()
        img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii"), w, h


def _text_result(payload: Any, *, extra_blocks: list[dict] | None = None) -> dict:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
    blocks: list[dict] = [{"type": "text", "text": text}]
    if extra_blocks:
        blocks.extend(extra_blocks)
    return {"content": blocks, "isError": False}


def _handout_markdown(h: dict) -> str:
    lines = [f"# {h.get('title') or '错题讲义'}"]
    if h.get("subtitle"):
        lines.append(f"> {h['subtitle']}")
    meta = [x for x in (h.get("class_name"), h.get("cycle_title")) if x]
    if meta:
        lines.append(f"\n- 班级/周期：{' / '.join(meta)}")
    lines.append(f"- 讲义 ID：{h['id']}（收录题目：{h.get('item_count', 0)} 题）\n")

    active = [it for it in (h.get("items") or []) if it.get("included", True)]
    for idx, it in enumerate(active, 1):
        w = it.get("wrong_item") or {}
        bq = it.get("book_question") or {}
        origin = it.get("origin") or "book_match"
        lines.append(f"## 第 {idx} 题")
        if w:
            kps = "、".join(w.get("knowledge_points") or []) or "未标注"
            tags = "、".join(w.get("error_tags") or []) or "无"
            lines.append(f"- **知识点**：{kps} | **错因标签**：{tags}")
            if w.get("stem_text"):
                lines.append(f"- **原错题**：{w['stem_text']}")
            if w.get("options"):
                lines.append(f"- **原题选项**：{'  '.join(w['options'])}")
            if w.get("handwritten_summary"):
                lines.append(f"- **作答痕迹**：{w['handwritten_summary']}")
            if w.get("error_analysis"):
                lines.append(f"- **错因剖析**：{w['error_analysis']}")
            if w.get("teach_tip"):
                lines.append(f"- **讲评提示**：{w['teach_tip']}")

        if origin == "original_only":
            lines.append("- **本讲安排**：原错题重练")
            if w.get("correct_answer"):
                lines.append(f"- **参考答案**：{w['correct_answer']}")
        else:
            stem = it.get("custom_stem") or bq.get("stem_text") or ""
            opts = it.get("custom_options") or bq.get("options") or []
            ans = it.get("custom_answer") or bq.get("answer_text") or ""
            ana = it.get("custom_analysis") or bq.get("analysis_text") or ""
            src_label = "AI 变式题" if origin == "ai_variant" else (bq.get("book_title") or "教辅匹配变式")
            lines.append(f"- **变式题（{src_label}）**：{stem}")
            if opts:
                lines.append(f"- **选项**：{'  '.join(opts)}")
            if ans:
                lines.append(f"- **答案**：{ans}")
            if ana:
                lines.append(f"- **解析**：{ana}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _tool_overview(_args: dict) -> dict:
    tables = (
        "classes",
        "students",
        "cycles",
        "uploads",
        "pages",
        "question_cuts",
        "wrong_items",
        "books",
        "book_questions",
        "handouts",
        "handout_items",
    )
    counts = {t: db.q1(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in tables}
    counts["selected_wrong_cuts"] = db.q1("SELECT COUNT(*) AS n FROM question_cuts WHERE is_selected_wrong=1")["n"]
    return _text_result(
        {
            "version": VERSION,
            "data_dir": str(DATA_DIR),
            "db_path": str(DB_PATH),
            "counts": counts,
            "recent_cycles": [cycle_out(c) for c in db.q("SELECT * FROM cycles ORDER BY id DESC LIMIT 5")],
            "recent_books": [book_out(b) for b in db.q("SELECT * FROM books ORDER BY id DESC LIMIT 5")],
            "recent_handouts": [handout_out(h, with_items=False) for h in db.q("SELECT * FROM handouts ORDER BY id DESC LIMIT 5")],
        }
    )


def _tool_list_cycles(args: dict) -> dict:
    class_id = args.get("class_id")
    classes = db.q("SELECT * FROM classes ORDER BY id DESC")
    cols = "id, class_id, name, student_no, note"  # 电话不给 AI
    students = (
        db.q(f"SELECT {cols} FROM students WHERE class_id=? ORDER BY id", int(class_id))
        if class_id is not None
        else db.q(f"SELECT {cols} FROM students ORDER BY id")
    )
    cycles_sql = "SELECT * FROM cycles WHERE class_id=? ORDER BY id DESC" if class_id is not None else "SELECT * FROM cycles ORDER BY id DESC"
    cycles = db.q(cycles_sql, *([int(class_id)] if class_id is not None else []))
    return _text_result(
        {
            "classes": classes,
            "students": students,
            "cycles": [cycle_out(c) for c in cycles],
        }
    )


def _tool_list_wrong_items(args: dict) -> dict:
    where, params = ["1=1"], []
    for key in ("cycle_id", "class_id", "student_id"):
        if args.get(key) is not None:
            where.append(f"{key}=?")
            params.append(int(args[key]))
    if args.get("status"):
        where.append("status=?")
        params.append(str(args["status"]).strip())

    rows = [_enrich_wrong(r) for r in db.q(f"SELECT * FROM wrong_items WHERE {' AND '.join(where)} ORDER BY id DESC", *params)]

    kw = str(args.get("keyword") or "").strip().lower()
    kp = str(args.get("knowledge_point") or "").strip().lower()
    tag = str(args.get("error_tag") or "").strip().lower()
    if kw:
        rows = [
            r
            for r in rows
            if kw in (r.get("stem_text") or "").lower()
            or kw in (r.get("error_analysis") or "").lower()
            or kw in (r.get("teach_tip") or "").lower()
            or kw in " ".join(r.get("knowledge_points") or []).lower()
        ]
    if kp:
        rows = [r for r in rows if kp in " ".join(r.get("knowledge_points") or []).lower()]
    if tag:
        rows = [r for r in rows if tag in " ".join(r.get("error_tags") or []).lower()]

    limit = max(1, min(200, int(args.get("limit") or 50)))
    offset = max(0, int(args.get("offset") or 0))
    return _text_result({"total": len(rows), "items": rows[offset : offset + limit]})


def _tool_get_wrong_item(args: dict) -> dict:
    wid = int(args["wrong_item_id"])
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        raise ToolError(f"错题记录不存在：wrong_item_id={wid}")
    out = _enrich_wrong(w)
    out["ai_variants"] = db.q("SELECT * FROM ai_variant_history WHERE wrong_item_id=? ORDER BY id DESC", wid)
    out["handout_refs"] = db.q(
        "SELECT hi.id AS handout_item_id, hi.handout_id, h.title AS handout_title, hi.origin, hi.book_question_id, hi.included "
        "FROM handout_items hi LEFT JOIN handouts h ON h.id=hi.handout_id WHERE hi.wrong_item_id=? ORDER BY hi.id DESC",
        wid,
    )
    extra_blocks = []
    if args.get("include_image") and out.get("crop_abs_path"):
        b64, img_w, img_h = _encode_png_b64(Path(out["crop_abs_path"]))
        out["image_size"] = {"width": img_w, "height": img_h}
        extra_blocks.append({"type": "image", "data": b64, "mimeType": "image/png"})
    return _text_result(out, extra_blocks=extra_blocks)


def _tool_list_books(args: dict) -> dict:
    include_toc = bool(args.get("include_toc", False))
    books = []
    for b in db.q("SELECT * FROM books ORDER BY id DESC"):
        item = book_out(b)
        item["pdf_abs_path"] = _abs_if_exists(item.get("rel_path"))
        if include_toc:
            item["toc"] = db.q("SELECT * FROM book_toc WHERE book_id=? ORDER BY sort_key, id", b["id"])
        books.append(item)
    return _text_result({"total": len(books), "books": books})


def _tool_search_book_questions(args: dict) -> dict:
    book_id = int(args["book_id"]) if args.get("book_id") is not None else None
    q = str(args.get("query") or "")
    kp = str(args.get("knowledge_point") or "")
    qtype = str(args.get("qtype") or "")
    chapter = str(args.get("chapter") or "").strip().lower()
    limit = max(1, min(100, int(args.get("limit") or 20)))
    offset = max(0, int(args.get("offset") or 0))

    res = search_book_questions(
        book_id=book_id,
        q=q,
        kp=kp,
        qtype=qtype,
        limit=200 if chapter else limit,
        offset=0 if chapter else offset,
    )
    items = res["items"]
    if chapter:
        items = [it for it in items if chapter in (it.get("chapter") or "").lower()]
        total = len(items)
        items = items[offset : offset + limit]
    else:
        total = res["total"]

    for it in items:
        it["crop_abs_path"] = _abs_if_exists(it.get("crop_rel_path"))
        it["figure_abs_path"] = _abs_if_exists(it.get("figure_rel_path"))
    return _text_result({"total": total, "items": items})


def _tool_match_book_questions(args: dict) -> dict:
    wid = int(args["wrong_item_id"])
    w = db.q1("SELECT * FROM wrong_items WHERE id=?", wid)
    if not w:
        raise ToolError(f"错题记录不存在：wrong_item_id={wid}")
    book_ids = [int(x) for x in args["book_ids"]] if args.get("book_ids") else None
    top = max(1, min(20, int(args.get("top") or 6)))
    cands = matching.rank_candidates(w, book_ids=book_ids, top=top)
    matches = []
    for c in cands:
        bq = db.q1("SELECT * FROM book_questions WHERE id=?", c["id"])
        if bq:
            matches.append({"score": c["score"], "question": _enrich_bq(bq)})
    return _text_result({"wrong_item": _enrich_wrong(w), "matches": matches})


def _tool_list_handouts(args: dict) -> dict:
    cyc_id = args.get("cycle_id")
    rows = (
        db.q("SELECT * FROM handouts WHERE cycle_id=? ORDER BY id DESC", int(cyc_id))
        if cyc_id is not None
        else db.q("SELECT * FROM handouts ORDER BY id DESC")
    )
    items = [handout_out(h, with_items=False) for h in rows]
    return _text_result({"total": len(items), "handouts": items})


def _tool_get_handout(args: dict) -> dict:
    hid = int(args["handout_id"])
    h = db.q1("SELECT * FROM handouts WHERE id=?", hid)
    if not h:
        raise ToolError(f"讲义不存在：handout_id={hid}")
    out = handout_out(h, with_items=True)
    if args.get("only_included"):
        out["items"] = [it for it in out["items"] if it.get("included", True)]
    for it in out["items"]:
        if it.get("wrong_item"):
            it["wrong_item"]["crop_abs_path"] = _abs_if_exists(it["wrong_item"].get("crop_rel_path"))
            it["wrong_item"]["figure_abs_path"] = _abs_if_exists(it["wrong_item"].get("figure_rel_path"))
        if it.get("book_question"):
            it["book_question"]["crop_abs_path"] = _abs_if_exists(it["book_question"].get("crop_rel_path"))
            it["book_question"]["figure_abs_path"] = _abs_if_exists(it["book_question"].get("figure_rel_path"))
    if out.get("setter_report_json"):
        try:
            out["setter_report"] = json.loads(out["setter_report_json"])
        except Exception:
            pass
    return _text_result(out)


def _tool_export_handout(args: dict) -> dict:
    hid = int(args["handout_id"])
    h_row = db.q1("SELECT * FROM handouts WHERE id=?", hid)
    if not h_row:
        raise ToolError(f"讲义不存在：handout_id={hid}")
    h = handout_out(h_row, with_items=True)
    fmt = str(args.get("format") or "markdown").strip()
    teacher_default = bool(args.get("teacher_default", False))

    if fmt == "markdown":
        content = _handout_markdown(h)
    elif fmt == "gddoc_md":
        content = export.render_gddoc_md(h, h["items"])
    elif fmt == "handout_html":
        content = export.render_handout_html(h, h["items"], teacher_default=teacher_default)
    elif fmt == "mistake_report_html":
        cyc = db.q1("SELECT * FROM cycles WHERE id=?", h["cycle_id"]) if h.get("cycle_id") else None
        content = reports.render_mistake_analysis_report(h, h["items"], cyc)
    elif fmt == "exam_report_html":
        content = reports.render_exam_paper_report(h, h["items"])
    else:
        raise ToolError(f"不支持的导出格式：{fmt}")

    save_to = str(args.get("save_to") or "").strip()
    if save_to:
        dst = Path(save_to).expanduser().resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")
        return _text_result(
            {
                "ok": True,
                "handout_id": hid,
                "format": fmt,
                "saved_path": str(dst),
                "bytes": len(content.encode("utf-8")),
            }
        )
    return _text_result(content)


def _tool_get_question_image(args: dict) -> dict:
    kind = str(args.get("kind") or "crop").strip()
    if kind not in ("crop", "figure"):
        raise ToolError("kind 仅支持 'crop' 或 'figure'")
    field = "figure_rel_path" if kind == "figure" else "crop_rel_path"

    rel_path = str(args.get("rel_path") or "").strip()
    if not rel_path and args.get("wrong_item_id") is not None:
        w = db.q1("SELECT * FROM wrong_items WHERE id=?", int(args["wrong_item_id"]))
        if not w:
            raise ToolError(f"错题记录不存在：wrong_item_id={args['wrong_item_id']}")
        rel_path = w.get(field) or ""
    elif not rel_path and args.get("book_question_id") is not None:
        bq = db.q1("SELECT * FROM book_questions WHERE id=?", int(args["book_question_id"]))
        if not bq:
            raise ToolError(f"教辅题目不存在：book_question_id={args['book_question_id']}")
        rel_path = bq.get(field) or ""

    if not rel_path:
        raise ToolError("未找到对应的图片路径，请传入 rel_path、wrong_item_id 或 book_question_id")

    base = FILES_DIR.resolve()
    target = (base / rel_path).resolve()
    if not target.is_relative_to(base):
        raise ToolError("非法图片路径（越界访问被拒绝）")
    if not target.is_file():
        raise ToolError(f"图片文件不存在：{target}")

    b64, w, h = _encode_png_b64(target, max_side=int(args.get("max_side") or 1400))
    return _text_result(
        {"rel_path": rel_path, "abs_path": str(target), "width": w, "height": h},
        extra_blocks=[{"type": "image", "data": b64, "mimeType": "image/png"}],
    )


def _tool_export_qcards(args: dict) -> dict:
    source_type = str(args.get("source_type") or "").strip()
    if not source_type:
        raise ToolError("缺少 source_type")
    save_dir = str(args.get("save_dir") or "").strip()
    include_images = bool(args.get("include_images", bool(save_dir)))
    fmt = str(args.get("format") or "qcards").strip().lower()
    if fmt not in ("qcards", "json", "both"):
        raise ToolError("format 仅支持 qcards / json / both")
    do_enrich = bool(args.get("enrich", False))
    try:
        fn = qcards.enrich_qcards if do_enrich else qcards.convert_to_qcards
        extra_kw = {"engine_name": args.get("engine") or None, "force": bool(args.get("force", True))} if do_enrich else {}
        res = fn(
            source_type=source_type,
            cycle_id=int(args["cycle_id"]) if args.get("cycle_id") is not None else None,
            wrong_item_ids=[int(x) for x in args["wrong_item_ids"]] if args.get("wrong_item_ids") else None,
            book_id=int(args["book_id"]) if args.get("book_id") is not None else None,
            book_question_ids=[int(x) for x in args["book_question_ids"]] if args.get("book_question_ids") else None,
            handout_id=int(args["handout_id"]) if args.get("handout_id") is not None else None,
            handout_scope=str(args.get("handout_scope") or "wrong_and_variants"),
            ai_variant_ids=[int(x) for x in args["ai_variant_ids"]] if args.get("ai_variant_ids") else None,
            course_name=args.get("course_name"),
            paper_name=args.get("paper_name"),
            include_images=include_images,
            include_crop_fallback=bool(args.get("include_crop_fallback", False)),
            **extra_kw,
        )
    except Exception as e:  # noqa: BLE001
        raise ToolError(str(e)) from e

    if args.get("save_history", True):
        source_key = qcards.make_source_key(
            source_type=source_type,
            cycle_id=int(args["cycle_id"]) if args.get("cycle_id") is not None else None,
            wrong_item_ids=[int(x) for x in args["wrong_item_ids"]] if args.get("wrong_item_ids") else None,
            book_id=int(args["book_id"]) if args.get("book_id") is not None else None,
            book_question_ids=[int(x) for x in args["book_question_ids"]] if args.get("book_question_ids") else None,
            handout_id=int(args["handout_id"]) if args.get("handout_id") is not None else None,
            handout_scope=str(args.get("handout_scope") or "wrong_and_variants"),
            ai_variant_ids=[int(x) for x in args["ai_variant_ids"]] if args.get("ai_variant_ids") else None,
        )
        qcards.save_qcard_history(
            res,
            source_type=source_type,
            source_key=source_key,
            handout_scope=str(args.get("handout_scope") or "wrong_and_variants") if source_type == "handout" else "",
            has_ai_enrich=do_enrich,
            enriched_count=res.get("enriched_count") or 0,
            engine=res.get("engine") or "",
            model_name=res.get("model") or "",
        )

    if save_dir:
        written = qcards.write_qcards_dir(res, Path(save_dir).expanduser().resolve())
        return _text_result(
            {
                "ok": True,
                "paper_name": res["paper_name"],
                "course_name": res["course_name"],
                "count": res["count"],
                **written,
            }
        )

    if fmt == "qcards":
        return _text_result(res["qcards_text"])
    if fmt == "json":
        return _text_result(res["json_text"])
    return _text_result(
        {
            "paper_name": res["paper_name"],
            "filename_base": res["filename_base"],
            "course_name": res["course_name"],
            "count": res["count"],
            "qcards_text": res["qcards_text"],
            "json_payload": res["json_payload"],
        }
    )


TOOL_DEFS: list[tuple[dict, Any]] = [
    (
        {
            "name": "wqh_overview",
            "description": "获取错题工作台本地数据库与已处理数据的总览统计（班级、周期、错题数、教辅数与拆题数、讲义数及最近记录）。",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        _tool_overview,
    ),
    (
        {
            "name": "wqh_list_cycles",
            "description": "列出班级、学生以及各采集周期的统计信息（上传数、切题页数、勾选错题数、已结构化错题数）。",
            "inputSchema": {
                "type": "object",
                "properties": {"class_id": {"type": "integer", "description": "可选，按班级 ID 筛选"}},
                "additionalProperties": False,
            },
        },
        _tool_list_cycles,
    ),
    (
        {
            "name": "wqh_list_wrong_items",
            "description": "查询已结构化分析的错题列表（含题干、选项、知识点、手写摘要、错因标签、错因剖析、教学提示与裁剪图路径）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cycle_id": {"type": "integer"},
                    "class_id": {"type": "integer"},
                    "student_id": {"type": "integer"},
                    "status": {"type": "string", "description": "如 draft / reviewed"},
                    "keyword": {"type": "string", "description": "按题干、剖析、提示或知识点关键词过滤"},
                    "knowledge_point": {"type": "string"},
                    "error_tag": {"type": "string"},
                    "limit": {"type": "integer", "default": 50},
                    "offset": {"type": "integer", "default": 0},
                },
                "additionalProperties": False,
            },
        },
        _tool_list_wrong_items,
    ),
    (
        {
            "name": "wqh_get_wrong_item",
            "description": "获取单道错题的完整详情（含关联讲义引用、AI 变式历史与图片路径；可选直接返回题目截图供看图分析）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "wrong_item_id": {"type": "integer"},
                    "include_image": {"type": "boolean", "default": False, "description": "是否同时返回题目裁剪图"},
                },
                "required": ["wrong_item_id"],
                "additionalProperties": False,
            },
        },
        _tool_get_wrong_item,
    ),
    (
        {
            "name": "wqh_list_books",
            "description": "列出已导入的教辅 PDF 及其拆解进度、题目数量，可选包含目录（TOC）。",
            "inputSchema": {
                "type": "object",
                "properties": {"include_toc": {"type": "boolean", "default": False}},
                "additionalProperties": False,
            },
        },
        _tool_list_books,
    ),
    (
        {
            "name": "wqh_search_book_questions",
            "description": "使用 FTS5 全文检索与知识点/题型/章节条件查询已拆解的教辅题库。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词（支持中文短语与数学表达式片段）"},
                    "book_id": {"type": "integer"},
                    "knowledge_point": {"type": "string"},
                    "qtype": {"type": "string"},
                    "chapter": {"type": "string"},
                    "limit": {"type": "integer", "default": 20},
                    "offset": {"type": "integer", "default": 0},
                },
                "additionalProperties": False,
            },
        },
        _tool_search_book_questions,
    ),
    (
        {
            "name": "wqh_match_book_questions",
            "description": "根据指定错题（wrong_item_id）的知识点与题干，从已拆解教辅题库中自动匹配排序最相近的举一反三变式题。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "wrong_item_id": {"type": "integer"},
                    "book_ids": {"type": "array", "items": {"type": "integer"}},
                    "top": {"type": "integer", "default": 6},
                },
                "required": ["wrong_item_id"],
                "additionalProperties": False,
            },
        },
        _tool_match_book_questions,
    ),
    (
        {
            "name": "wqh_list_handouts",
            "description": "列出已组卷生成的上课讲义列表。",
            "inputSchema": {
                "type": "object",
                "properties": {"cycle_id": {"type": "integer"}},
                "additionalProperties": False,
            },
        },
        _tool_list_handouts,
    ),
    (
        {
            "name": "wqh_get_handout",
            "description": "获取指定讲义的完整结构化内容（所有组合单元、原错题、匹配/AI变式题、候选题目、命题者剖析报告等）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "handout_id": {"type": "integer"},
                    "only_included": {"type": "boolean", "default": False},
                },
                "required": ["handout_id"],
                "additionalProperties": False,
            },
        },
        _tool_get_handout,
    ),
    (
        {
            "name": "wqh_export_handout",
            "description": "导出指定讲义为 Markdown 摘要、讲义编辑器 .gddoc.md、A4 讲义 HTML、错因学情报告 HTML 或命题者出卷报告 HTML；可选保存到本地文件。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "handout_id": {"type": "integer"},
                    "format": {
                        "type": "string",
                        "enum": ["markdown", "gddoc_md", "handout_html", "mistake_report_html", "exam_report_html"],
                        "default": "markdown",
                    },
                    "teacher_default": {"type": "boolean", "default": False},
                    "save_to": {"type": "string", "description": "可选，导出保存的本地文件路径"},
                },
                "required": ["handout_id"],
                "additionalProperties": False,
            },
        },
        _tool_export_handout,
    ),
    (
        {
            "name": "wqh_get_question_image",
            "description": "读取错题或教辅题目的裁剪图/配图，以标准 MCP 图像形式返回给支持看图的 AI。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "wrong_item_id": {"type": "integer"},
                    "book_question_id": {"type": "integer"},
                    "rel_path": {"type": "string", "description": "相对于 data/files 的图片路径"},
                    "kind": {"type": "string", "enum": ["crop", "figure"], "default": "crop"},
                    "max_side": {"type": "integer", "default": 1400},
                },
                "additionalProperties": False,
            },
        },
        _tool_get_question_image,
    ),
    (
        {
            "name": "wqh_export_qcards",
            "description": "将错题原题(wrong_items)、教辅题目(book_questions)、讲义举一反三(handout)或AI变式(ai_variants)转换为 question-card-extractor-chat v1.4.6 规范的 .qcards (JSONL) 与 .json 题卡格式；传入 save_dir 可连同 media/ 题图一起落盘。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_type": {"type": "string", "enum": ["wrong_items", "book_questions", "handout", "ai_variants"]},
                    "format": {"type": "string", "enum": ["qcards", "json", "both"], "default": "qcards"},
                    "cycle_id": {"type": "integer"},
                    "wrong_item_ids": {"type": "array", "items": {"type": "integer"}},
                    "book_id": {"type": "integer"},
                    "book_question_ids": {"type": "array", "items": {"type": "integer"}},
                    "handout_id": {"type": "integer"},
                    "handout_scope": {
                        "type": "string",
                        "enum": ["wrong_and_variants", "variants_only", "wrong_only"],
                        "default": "wrong_and_variants",
                    },
                    "ai_variant_ids": {"type": "array", "items": {"type": "integer"}},
                    "course_name": {"type": "string", "description": "可选，指定24门白名单课程名（如 初中化学、高中数学）"},
                    "paper_name": {"type": "string", "description": "可选，自定义卷名/题卡文件名"},
                    "include_images": {"type": "boolean", "description": "是否写入相对路径题图（save_dir 时默认开启）"},
                    "include_crop_fallback": {"type": "boolean", "default": False},
                    "enrich": {"type": "boolean", "default": False, "description": "是否先用 AI 重新生成标准答案与纯净解题解析并匹配知识点"},
                    "force": {"type": "boolean", "default": True, "description": "enrich=true 时是否强制重新生成已有答案/解析"},
                    "engine": {"type": "string", "description": "可选，指定算力引擎名称"},
                    "save_dir": {"type": "string", "description": "可选，保存目录路径（如 QuestionCard-Skill/本周错题）；同时生成 .qcards、.json 与 media/"},
                },
                "required": ["source_type"],
                "additionalProperties": False,
            },
        },
        _tool_export_qcards,
    ),
]

TOOL_MAP = {schema["name"]: fn for schema, fn in TOOL_DEFS}
TOOL_SCHEMAS = [schema for schema, _ in TOOL_DEFS]


def _send(msg: dict) -> None:
    line = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()


def handle_request(req: dict) -> dict | None:
    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    if req_id is None:
        return None

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or "")
        proto = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[-1]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "wrong-question-h5", "version": VERSION},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_SCHEMAS}}
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        fn = TOOL_MAP.get(name)
        if not fn:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"未知工具：{name}"}], "isError": True},
            }
        try:
            result = fn(args)
        except ToolError as e:
            result = {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(traceback.format_exc())
            result = {"content": [{"type": "text", "text": f"工具执行失败：{e}"}], "isError": True}
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> None:
    db.init()
    while True:
        raw = sys.stdin.buffer.readline()
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}})
            continue
        resp = handle_request(req)
        if resp is not None:
            _send(resp)


def main() -> None:
    p = argparse.ArgumentParser(description="错题周集与举一反三工作台 MCP Server (stdio)")
    p.add_argument("--data-dir", default="", help="覆盖数据目录（默认读取 WQH_DATA_DIR 或 wrong-question-h5/data）")
    args = p.parse_args()
    if args.data_dir:
        os.environ["WQH_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())
    serve_stdio()


if __name__ == "__main__":
    main()
