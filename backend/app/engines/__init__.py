"""引擎工厂与全局字典暴露。"""
from __future__ import annotations

from ..config import load_settings
from .base import ERROR_TAGS, QTYPES, ROLES, SUBJECTS, EngineError, QuestionPipelineAdapter, VLMBaseEngine
from .docling_engine import DoclingEngine
from .mock import MockEngine
from .remote import (
    AntigravityCLIEngine,
    CodexCLIEngine,
    GeminiAPIEngine,
    MinerUCloudEngine,
    MinerULocalEngine,
    OpenAICompatEngine,
    discover_local_cli_engines as _discover_local_cli_engines,
)

from .tiku import TikuAgentEngine

__all__ = [
    "ERROR_TAGS",
    "QTYPES",
    "ROLES",
    "SUBJECTS",
    "EngineError",
    "QuestionPipelineAdapter",
    "get_engine",
    "get_configured_vlm",
    "list_engines",
    "discover_local_cli_engines",
]


def get_engine(name: str | None = None, purpose: str = "cut") -> QuestionPipelineAdapter:
    s = load_settings()
    key = "default_cut_engine" if purpose == "cut" else "default_parse_engine"
    name = name or s.get(key) or "mock"
    econf = s.get("engines") or {}
    if name == "mock":
        return MockEngine()
    if name == "docling":
        return DoclingEngine(econf.get("docling") or {})
    if name == "tiku_agent":
        return TikuAgentEngine(econf.get("tiku_agent") or {})
    if name == "codex_cli":
        return CodexCLIEngine(econf.get("codex_cli") or {})
    if name == "antigravity_cli":
        return AntigravityCLIEngine(econf.get("antigravity_cli") or {})
    if name == "mineru_cloud":
        return MinerUCloudEngine(econf.get("mineru_cloud") or {})
    if name == "mineru_local":
        return MinerULocalEngine(econf.get("mineru_local") or {})
    if name == "gemini_api":
        return GeminiAPIEngine(econf.get("gemini_api") or {})
    if name == "openai_compat":
        return OpenAICompatEngine(econf.get("openai_compat") or {})
    raise EngineError(f"未知引擎：{name}")


def get_configured_vlm() -> VLMBaseEngine | None:
    s = load_settings()
    econf = s.get("engines") or {}
    if s.get("default_parse_engine") == "tiku_agent":
        eng = TikuAgentEngine(econf.get("tiku_agent") or {})
        ok, note = eng.configured()
        if not ok:
            raise EngineError(note)
        return eng
    for cls, key in (
        (GeminiAPIEngine, "gemini_api"),
        (OpenAICompatEngine, "openai_compat"),
        (CodexCLIEngine, "codex_cli"),
        (AntigravityCLIEngine, "antigravity_cli"),
    ):
        eng = cls(econf.get(key) or {})
        ok, _ = eng.configured()
        if ok:
            return eng
    return None


def list_engines() -> list[dict]:
    s = load_settings()
    econf = s.get("engines") or {}
    specs = [
        ("mock", MockEngine()),
        ("docling", DoclingEngine(econf.get("docling") or {})),
        ("tiku_agent", TikuAgentEngine(econf.get("tiku_agent") or {})),
        ("codex_cli", CodexCLIEngine(econf.get("codex_cli") or {})),
        ("antigravity_cli", AntigravityCLIEngine(econf.get("antigravity_cli") or {})),
        ("mineru_cloud", MinerUCloudEngine(econf.get("mineru_cloud") or {})),
        ("mineru_local", MinerULocalEngine(econf.get("mineru_local") or {})),
        ("gemini_api", GeminiAPIEngine(econf.get("gemini_api") or {})),
        ("openai_compat", OpenAICompatEngine(econf.get("openai_compat") or {})),
    ]
    out = []
    for name, eng in specs:
        ok, note = eng.configured()
        out.append({
            "name": name,
            "label": eng.label,
            "kind": eng.kind,
            "model": eng.model_display(),
            "configured": ok,
            "note": note,
        })
    return out


def discover_local_cli_engines(refresh: bool = False, conf: dict | None = None) -> dict:
    info = _discover_local_cli_engines(refresh=refresh, conf=conf)
    info["tiku_agent"] = TikuAgentEngine((conf or {}).get("tiku_agent") or {}).discovery()
    return info
