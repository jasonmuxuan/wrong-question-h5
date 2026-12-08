"""题卡格式（question-card-extractor-chat v1.4.6 .qcards / .json / .zip）转换、历史记录与下载接口。"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response

from . import qcards

router = APIRouter(prefix="/api/qcards")


def _extract_scope_kwargs(body: dict) -> dict:
    raw_pages = body.get("book_pages")
    parsed_pages: list[int] | None = None
    if isinstance(raw_pages, list) and raw_pages:
        parsed_pages = sorted({int(x) for x in raw_pages if str(x).isdigit() and int(x) > 0}) or None
    elif isinstance(raw_pages, str) and raw_pages.strip():
        from .routes_books import _expand_pages

        parsed_pages = _expand_pages(raw_pages.strip(), 999999) or None
    return {
        "source_type": str(body.get("source_type") or "").strip(),
        "cycle_id": int(body["cycle_id"]) if body.get("cycle_id") is not None else None,
        "wrong_item_ids": [int(x) for x in body["wrong_item_ids"]] if body.get("wrong_item_ids") else None,
        "book_id": int(body["book_id"]) if body.get("book_id") is not None else None,
        "book_pages": parsed_pages,
        "book_question_ids": [int(x) for x in body["book_question_ids"]] if body.get("book_question_ids") else None,
        "handout_id": int(body["handout_id"]) if body.get("handout_id") is not None else None,
        "handout_scope": str(body.get("handout_scope") or "wrong_and_variants"),
        "ai_variant_ids": [int(x) for x in body["ai_variant_ids"]] if body.get("ai_variant_ids") else None,
    }


def _run_convert(body: dict, *, default_include_images: bool) -> dict:
    kw = _extract_scope_kwargs(body)
    if not kw["source_type"]:
        raise HTTPException(400, "缺少 source_type")
    try:
        return qcards.convert_to_qcards(
            **kw,
            course_name=body.get("course_name"),
            paper_name=body.get("paper_name"),
            include_images=bool(body.get("include_images", default_include_images)),
            include_crop_fallback=bool(body.get("include_crop_fallback", False)),
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def _download_response(filename: str, fmt: str, content: bytes) -> Response:
    media_type = {
        "qcards": "application/x-ndjson; charset=utf-8",
        "json": "application/json; charset=utf-8",
        "zip": "application/zip",
    }[fmt]
    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename=\"export.{fmt}\"; filename*=UTF-8''{encoded}"},
    )


@router.get("/courses")
def list_qcard_courses():
    return {"courses": qcards.COURSES_WHITELIST}


@router.get("/history")
def list_history(source_key: str | None = None, limit: int = 40):
    return {"items": qcards.list_qcard_history(source_key=source_key, limit=limit)}


@router.get("/history/{hid}")
def get_history_item(hid: int):
    row = qcards.get_qcard_history(hid)
    if not row:
        raise HTTPException(404, "题卡历史记录不存在")
    return row


@router.delete("/history/{hid}")
def delete_history_item(hid: int):
    if not qcards.delete_qcard_history(hid):
        raise HTTPException(404, "题卡历史记录不存在")
    return {"ok": True}


@router.get("/history/{hid}/download")
def download_history_item(hid: int, format: str = "qcards"):  # noqa: A002
    fmt = (format or "qcards").strip().lower()
    if fmt not in ("qcards", "json", "zip"):
        raise HTTPException(400, "format 仅支持 qcards / json / zip")
    row = qcards.get_qcard_history(hid)
    if not row:
        raise HTTPException(404, "题卡历史记录不存在")
    base = row["filename_base"]
    if fmt == "qcards":
        return _download_response(f"{base}.qcards", fmt, row["qcards_text"].encode("utf-8"))
    if fmt == "json":
        return _download_response(f"{base}.json", fmt, row["json_text"].encode("utf-8"))
    return _download_response(f"{base}_题卡包.zip", fmt, qcards.build_qcards_zip_from_history(row))


@router.post("/lookup")
def lookup_or_init_qcards(body: dict = Body(...)):
    """优先读取本组已有历史记录（不重复转换）；仅当尚无记录且 auto_create=true 时首次转换并保存历史。"""
    kw = _extract_scope_kwargs(body)
    if not kw["source_type"]:
        raise HTTPException(400, "缺少 source_type")
    source_key = qcards.make_source_key(**kw)
    history = qcards.list_qcard_history(source_key=source_key, limit=30)
    latest = qcards.get_qcard_history(history[0]["id"]) if history else None
    created_now = False

    if latest is None and body.get("auto_create", True):
        res = _run_convert(body, default_include_images=False)
        latest = qcards.save_qcard_history(
            res,
            source_type=kw["source_type"],
            source_key=source_key,
            handout_scope=kw["handout_scope"] if kw["source_type"] == "handout" else "",
            has_ai_enrich=False,
            request_params={
                "course_name": body.get("course_name") or "",
                "paper_name": body.get("paper_name") or "",
                "include_images": bool(body.get("include_images", False)),
            },
        )
        history = qcards.list_qcard_history(source_key=source_key, limit=30)
        created_now = True

    return {
        "source_key": source_key,
        "created_now": created_now,
        "latest": latest,
        "history": history,
    }


@router.post("/convert")
def convert_qcards(body: dict = Body(...)):
    kw = _extract_scope_kwargs(body)
    res = _run_convert(body, default_include_images=False)
    if body.get("save_history", True) is False:
        return {
            "paper_name": res["paper_name"],
            "filename_base": res["filename_base"],
            "course_name": res["course_name"],
            "count": res["count"],
            "media_count": len(res["media_files"]),
            "qcards_text": res["qcards_text"],
            "json_text": res["json_text"],
            "json_payload": res["json_payload"],
        }
    source_key = qcards.make_source_key(**kw)
    saved = qcards.save_qcard_history(
        res,
        source_type=kw["source_type"],
        source_key=source_key,
        handout_scope=kw["handout_scope"] if kw["source_type"] == "handout" else "",
        has_ai_enrich=False,
        request_params={
            "course_name": body.get("course_name") or "",
            "paper_name": body.get("paper_name") or "",
            "include_images": bool(body.get("include_images", False)),
        },
    )
    return saved


@router.post("/enrich")
def enrich_qcards_route(body: dict = Body(...)):
    kw = _extract_scope_kwargs(body)
    if not kw["source_type"]:
        raise HTTPException(400, "缺少 source_type")
    try:
        res = qcards.enrich_qcards(
            **kw,
            course_name=body.get("course_name"),
            paper_name=body.get("paper_name"),
            include_images=bool(body.get("include_images", False)),
            include_crop_fallback=bool(body.get("include_crop_fallback", False)),
            engine_name=body.get("engine") or None,
            force=bool(body.get("force", True)),
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from e

    source_key = qcards.make_source_key(**kw)
    saved = qcards.save_qcard_history(
        res,
        source_type=kw["source_type"],
        source_key=source_key,
        handout_scope=kw["handout_scope"] if kw["source_type"] == "handout" else "",
        has_ai_enrich=True,
        enriched_count=res.get("enriched_count") or 0,
        engine=res.get("engine") or "",
        model_name=res.get("model") or "",
        request_params={
            "course_name": body.get("course_name") or "",
            "paper_name": body.get("paper_name") or "",
            "include_images": bool(body.get("include_images", False)),
        },
    )
    return saved


@router.post("/download")
def download_qcards(body: dict = Body(...)):
    fmt = str(body.get("format") or "qcards").strip().lower()
    if fmt not in ("qcards", "json", "zip"):
        raise HTTPException(400, "format 仅支持 qcards / json / zip")
    if body.get("history_id") is not None:
        return download_history_item(int(body["history_id"]), format=fmt)

    res = _run_convert(body, default_include_images=(fmt == "zip"))
    base = res["filename_base"]
    if fmt == "qcards":
        return _download_response(f"{base}.qcards", fmt, res["qcards_text"].encode("utf-8"))
    if fmt == "json":
        return _download_response(f"{base}.json", fmt, res["json_text"].encode("utf-8"))
    return _download_response(f"{base}_题卡包.zip", fmt, qcards.build_qcards_zip_bytes(res))
