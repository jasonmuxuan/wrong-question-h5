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
    "render_dpi": 160,
    "custom_error_tags": [],
    "weekly_schedule": {
        "enabled": True,
        "weekday": 4,  # 0=周一 ... 4=周五
        "time": "20:00",
        "auto_cut": True,
        "last_run_key": "",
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
_SECRET_KEYS = ("api_key", "api_token")


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> dict:
    with _lock:
        if SETTINGS_PATH.exists():
            try:
                return _merge(DEFAULT_SETTINGS, json.loads(SETTINGS_PATH.read_text("utf-8")))
            except Exception:
                pass
        return copy.deepcopy(DEFAULT_SETTINGS)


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
    return s
