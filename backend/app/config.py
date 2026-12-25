"""路径、环境变量与运行时设置（settings.json）管理。"""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

VERSION = "0.2.0"
PORT = int(os.environ.get("WQH_PORT", "8770"))
LAN_ENABLED = os.environ.get("WQH_LAN", "1") == "1"

ROOT = Path(__file__).resolve().parents[2]
_PKG_ASSETS = Path(__file__).resolve().parent / "assets"
_DEFAULT_DATA = (ROOT / "data") if ((ROOT / "data").exists() or (ROOT / "backend" / "app").is_dir()) else (Path.home() / "WrongQuestionH5" / "data")
_DEFAULT_DIST = (ROOT / "frontend" / "dist") if (ROOT / "frontend" / "dist" / "index.html").is_file() else (_PKG_ASSETS / "frontend_dist")

DATA_DIR = Path(os.environ.get("WQH_DATA_DIR", _DEFAULT_DATA)).resolve()
FILES_DIR = DATA_DIR / "files"
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DATA_DIR / "app.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
FRONTEND_DIST = Path(os.environ.get("WQH_FRONTEND_DIST", _DEFAULT_DIST)).resolve()

for d in (
    FILES_DIR / "uploads",
    FILES_DIR / "pages",
    FILES_DIR / "cuts",
    FILES_DIR / "books",
    FILES_DIR / "crops",
    CACHE_DIR,
):
    d.mkdir(parents=True, exist_ok=True)

DEFAULT_SETTINGS: dict = {
    "default_cut_engine": "mineru_local",
    "default_parse_engine": "mock",
    "match_threshold": 0.30,
    "concurrency": 2,
    "queue_concurrency": 8,
    "render_dpi": 160,
    "custom_error_tags": [],
    "public_base_url": "",
    "cloud_inbox": {
        "enabled": False,
        "base_url": "",
        "sync_secret": "",
        "auto_pull": True,
        "pull_interval_sec": 120,
        "default_show_roster": False,
    },
    "weekly_schedule": {
        "enabled": True,
        "weekday": 4,  # 0=周一 ... 4=周五
        "time": "20:00",
        "auto_cut": True,
        "last_run_key": "",
    },
    "figure_enhance": {
        "mode": "ai_svg",  # ai_svg | ai_image | local_clean
        "svg_engine": "auto",  # auto | openai_compat | gemini_api | tiku_agent | codex_cli | antigravity_cli
        "image_provider": "openai_edits",  # openai_edits | openai_chat_image | gemini_image
        "reuse_openai_auth": True,
        "image_base_url": "",
        "image_api_key": "",
        "image_model": "",
        "timeout": 180,
    },
    "engines": {
        "docling": {
            "do_ocr": True,
        },
        "tiku_agent": {
            "command": str(Path.home() / ".local/bin/pi"),
            "agent_dir": str(Path.home() / ".tikuagent/agent"),
            "model": "", "effort": "medium", "timeout": 300,
        },
        "codex_cli": {
            "command": "codex",
            "model": "",
            "reasoning_effort": "medium",
            "timeout": 300,
        },
        "antigravity_cli": {
            "command": "agy",
            "model": "gemini-4-neon-medium",
            "effort": "medium",
            "timeout": 300,
        },
        "mineru_cloud": {
            "api_token": "",
            "base_url": "https://mineru.net",
            "model_version": "vlm",
            "timeout": 240,
        },
        "mineru_local": {
            "base_url": "http://127.0.0.1:8000",
            "backend": "basic",
            "timeout": 240,
        },
        "gemini_api": {
            "api_key": "",
            "model": "gemini-2.5-flash",
            "base_url": "https://generativelanguage.googleapis.com",
            "timeout": 180,
        },
        "openai_compat": {
            "api_key": "",
            "model": "gpt-4o-mini",
            "base_url": "https://api.openai.com/v1",
            "timeout": 180,
        },
    },
}

_lock = threading.Lock()
_SECRET_KEYS = ("api_key", "api_token", "sync_secret")


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _apply_env_defaults(s: dict) -> dict:
    """支持通过环境变量预置引擎与 Key（便于 Windows 批处理/团队免配置分发）。"""
    env_cut = (os.environ.get("WQH_DEFAULT_CUT_ENGINE") or "").strip()
    env_parse = (os.environ.get("WQH_DEFAULT_PARSE_ENGINE") or "").strip()
    if env_cut and not SETTINGS_PATH.exists():
        s["default_cut_engine"] = env_cut
    if env_parse and (not SETTINGS_PATH.exists() or s.get("default_parse_engine") in ("", "mock")):
        s["default_parse_engine"] = env_parse

    e = s.setdefault("engines", {})
    oa = e.setdefault("openai_compat", {})
    if not oa.get("api_key") and (os.environ.get("WQH_OPENAI_API_KEY") or "").strip():
        oa["api_key"] = os.environ["WQH_OPENAI_API_KEY"].strip()
    if (os.environ.get("WQH_OPENAI_BASE_URL") or "").strip() and oa.get("base_url") in ("", "https://api.openai.com/v1"):
        oa["base_url"] = os.environ["WQH_OPENAI_BASE_URL"].strip()
    if (os.environ.get("WQH_OPENAI_MODEL") or "").strip() and oa.get("model") in ("", "gpt-4o-mini"):
        oa["model"] = os.environ["WQH_OPENAI_MODEL"].strip()

    ga = e.setdefault("gemini_api", {})
    if not ga.get("api_key") and (os.environ.get("WQH_GEMINI_API_KEY") or "").strip():
        ga["api_key"] = os.environ["WQH_GEMINI_API_KEY"].strip()
    if (os.environ.get("WQH_GEMINI_BASE_URL") or "").strip() and ga.get("base_url") in ("", "https://generativelanguage.googleapis.com"):
        ga["base_url"] = os.environ["WQH_GEMINI_BASE_URL"].strip()
    if (os.environ.get("WQH_GEMINI_MODEL") or "").strip() and ga.get("model") in ("", "gemini-2.5-flash"):
        ga["model"] = os.environ["WQH_GEMINI_MODEL"].strip()

    mc = e.setdefault("mineru_cloud", {})
    if not mc.get("api_token") and (os.environ.get("WQH_MINERU_API_TOKEN") or "").strip():
        mc["api_token"] = os.environ["WQH_MINERU_API_TOKEN"].strip()

    ci = s.setdefault("cloud_inbox", {})
    if not ci.get("base_url") and (os.environ.get("WQH_CLOUD_INBOX_URL") or "").strip():
        ci["base_url"] = os.environ["WQH_CLOUD_INBOX_URL"].strip().rstrip("/")
    if not ci.get("sync_secret") and (os.environ.get("WQH_CLOUD_INBOX_SECRET") or "").strip():
        ci["sync_secret"] = os.environ["WQH_CLOUD_INBOX_SECRET"].strip()
    return s


def load_settings() -> dict:
    with _lock:
        if SETTINGS_PATH.exists():
            try:
                return _apply_env_defaults(_merge(DEFAULT_SETTINGS, json.loads(SETTINGS_PATH.read_text("utf-8"))))
            except Exception:
                pass
        return _apply_env_defaults(copy.deepcopy(DEFAULT_SETTINGS))


def _sanitize_http_url(raw: str) -> str:
    val = (raw or "").strip().rstrip("/")
    if not val:
        return ""
    low = val.lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        raise ValueError(f"URL 必须以 http:// 或 https:// 开头：{val}")
    return val


def save_settings(patch: dict) -> dict:
    cur = load_settings()
    patch_copy = copy.deepcopy(patch)
    for eng, conf in (patch_copy.get("engines") or {}).items():
        if isinstance(conf, dict):
            for sk in _SECRET_KEYS:
                if sk in conf:
                    if conf[sk] == "":
                        conf.pop(sk)
                    elif conf[sk] is None:
                        conf[sk] = ""
    ci = patch_copy.get("cloud_inbox")
    if isinstance(ci, dict):
        if "sync_secret" in ci:
            if ci["sync_secret"] == "":
                ci.pop("sync_secret")
            elif ci["sync_secret"] is None:
                ci["sync_secret"] = ""
        if "base_url" in ci and isinstance(ci["base_url"], str):
            ci["base_url"] = _sanitize_http_url(ci["base_url"])
    if "public_base_url" in patch_copy and isinstance(patch_copy["public_base_url"], str):
        patch_copy["public_base_url"] = _sanitize_http_url(patch_copy["public_base_url"])
    fe = patch_copy.get("figure_enhance")
    if isinstance(fe, dict):
        if "image_api_key" in fe:
            if fe["image_api_key"] == "":
                fe.pop("image_api_key")
            elif fe["image_api_key"] is None:
                fe["image_api_key"] = ""
        if "image_base_url" in fe and isinstance(fe["image_base_url"], str):
            fe["image_base_url"] = _sanitize_http_url(fe["image_base_url"])
    new = _merge(cur, patch_copy)
    with _lock:
        SETTINGS_PATH.write_text(json.dumps(new, ensure_ascii=False, indent=2), "utf-8")
        try:
            os.chmod(SETTINGS_PATH, 0o600)
        except OSError:
            pass
    return new


def mask(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "•" * len(key)
    return f"{key[:4]}…{key[-3:]}"


def public_settings(s: dict | None = None) -> dict:
    s = copy.deepcopy(s or load_settings())
    for conf in s["engines"].values():
        for sk in _SECRET_KEYS:
            if sk in conf:
                val = conf.pop(sk)
                conf[f"{sk}_set"] = bool(val)
                conf[f"{sk}_masked"] = mask(val)
    ci = s.get("cloud_inbox")
    if isinstance(ci, dict) and "sync_secret" in ci:
        val = ci.pop("sync_secret")
        ci["sync_secret_set"] = bool(val)
        ci["sync_secret_masked"] = mask(val)
    fe = s.get("figure_enhance")
    if isinstance(fe, dict) and "image_api_key" in fe:
        val = fe.pop("image_api_key")
        fe["image_api_key_set"] = bool(val)
        fe["image_api_key_masked"] = mask(val)
    return s
