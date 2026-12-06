"""MCP Streamable HTTP 端点（/mcp）及 WorkBuddy 接入配置接口（/api/mcp/*）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from . import config
from .mcp_server import TOOL_SCHEMAS, handle_request
from .routes_system import lan_ips

router = APIRouter()

BACKEND_DIR = Path(__file__).resolve().parents[1]
WORKBUDDY_DIR = Path.home() / ".workbuddy"
WORKBUDDY_MCP_PATH = WORKBUDDY_DIR / "mcp.json"


def _http_mcp_url(request: Request | None = None) -> str:
    if request is not None:
        base = str(request.base_url).rstrip("/")
        if base:
            return f"{base}/mcp"
    return f"http://127.0.0.1:{config.PORT}/mcp"


def _stdio_entry() -> dict:
    return {
        "command": sys.executable,
        "args": ["-m", "app.mcp_server"],
        "env": {
            "PYTHONPATH": str(BACKEND_DIR),
            "WQH_DATA_DIR": str(config.DATA_DIR),
        },
    }


def _http_entry(http_url: str) -> dict:
    return {
        "type": "streamableHttp",
        "url": http_url,
        "timeout": 30000,
    }


def _read_workbuddy_mcp() -> dict:
    if not WORKBUDDY_MCP_PATH.exists():
        return {"mcpServers": {}}
    try:
        data = json.loads(WORKBUDDY_MCP_PATH.read_text("utf-8"))
        if isinstance(data, dict):
            data.setdefault("mcpServers", {})
            return data
    except Exception:
        pass
    return {"mcpServers": {}}


def _build_mcp_info(request: Request | None = None) -> dict:
    http_url = _http_mcp_url(request)
    port = (request.url.port if request and request.url.port else config.PORT)
    lan_urls = [f"http://{ip}:{port}/mcp" for ip in lan_ips()] if config.LAN_ENABLED else []

    wb_cfg = _read_workbuddy_mcp()
    wb_entry = (wb_cfg.get("mcpServers") or {}).get("wrong-question-h5")
    wb_mode = None
    if isinstance(wb_entry, dict):
        if wb_entry.get("type") == "streamableHttp" or wb_entry.get("url"):
            wb_mode = "streamableHttp"
        elif wb_entry.get("command"):
            wb_mode = "stdio"

    stdio_snippet = json.dumps({"mcpServers": {"wrong-question-h5": _stdio_entry()}}, ensure_ascii=False, indent=2)
    http_snippet = json.dumps({"mcpServers": {"wrong-question-h5": _http_entry(http_url)}}, ensure_ascii=False, indent=2)

    return {
        "http_url": http_url,
        "lan_mcp_urls": lan_urls,
        "data_dir": str(config.DATA_DIR),
        "tools": [{"name": t["name"], "description": t["description"]} for t in TOOL_SCHEMAS],
        "workbuddy": {
            "detected": WORKBUDDY_DIR.exists(),
            "config_path": str(WORKBUDDY_MCP_PATH),
            "connected": wb_mode is not None,
            "mode": wb_mode,
            "entry": wb_entry,
        },
        "snippets": {
            "streamableHttp": http_snippet,
            "stdio": stdio_snippet,
        },
    }


@router.get("/api/mcp/info")
def get_mcp_info(request: Request):
    return _build_mcp_info(request)


@router.post("/api/mcp/workbuddy-install")
def install_to_workbuddy(request: Request, body: dict = Body(default={})):
    mode = str(body.get("mode") or "streamableHttp").strip()
    if mode not in ("streamableHttp", "stdio"):
        raise HTTPException(400, "mode 仅支持 'streamableHttp' 或 'stdio'")
    http_url = str(body.get("url") or "").strip() or _http_mcp_url(request)

    WORKBUDDY_DIR.mkdir(parents=True, exist_ok=True)
    data = _read_workbuddy_mcp()
    servers = data.setdefault("mcpServers", {})
    servers["wrong-question-h5"] = _http_entry(http_url) if mode == "streamableHttp" else _stdio_entry()
    WORKBUDDY_MCP_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return _build_mcp_info(request)


@router.get("/mcp", include_in_schema=False)
def mcp_http_get(request: Request):
    accept = (request.headers.get("accept") or "").lower()
    if "text/event-stream" in accept:
        return Response(status_code=405, headers={"Allow": "POST, DELETE"})
    return {
        "ok": True,
        "name": "wrong-question-h5",
        "version": config.VERSION,
        "transport": "streamableHttp",
        "endpoint": _http_mcp_url(request),
        "tools_count": len(TOOL_SCHEMAS),
    }


@router.delete("/mcp", include_in_schema=False)
def mcp_http_delete():
    return {"ok": True}


@router.post("/mcp", include_in_schema=False)
async def mcp_http_post(request: Request):
    try:
        payload = await request.json()
    except Exception as e:  # noqa: BLE001
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}},
            status_code=400,
        )

    if isinstance(payload, list):
        responses = []
        for item in payload:
            if not isinstance(item, dict):
                responses.append({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
                continue
            resp = handle_request(item)
            if resp is not None:
                responses.append(resp)
        if not responses:
            return Response(status_code=202)
        return JSONResponse(responses)

    if not isinstance(payload, dict):
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}},
            status_code=400,
        )

    resp = handle_request(payload)
    if resp is None:
        return Response(status_code=202)
    return JSONResponse(resp)
