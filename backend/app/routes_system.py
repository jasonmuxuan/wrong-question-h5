"""系统状态、设置、引擎测试、任务查询、静态文件与一键演示数据。"""
from __future__ import annotations

import base64
import json
import re
import socket
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pymupdf
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse

from . import db, jobs, matching, mathfmt, pdfutil, telemetry, workqueue
from .config import DATA_DIR, FILES_DIR, LAN_ENABLED, PORT, VERSION, load_settings, public_settings, save_settings
from .engines import EngineError, ERROR_TAGS, QTYPES, ROLES, SUBJECTS, discover_local_cli_engines, get_engine, list_engines
from .engines.remote import _is_local_url

router = APIRouter(prefix="/api")


def lan_ips() -> list[str]:
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips)


@router.get("/health")
def health():
    return {"ok": True, "version": VERSION}


@router.get("/system/info")
def system_info():
    s = load_settings()
    ci = s.get("cloud_inbox") or {}
    return {
        "version": VERSION,
        "data_dir": str(DATA_DIR),
        "lan_enabled": LAN_ENABLED,
        "port": PORT,
        "lan_urls": [f"http://{ip}:{PORT}" for ip in lan_ips()] if LAN_ENABLED else [],
        "public_base_url": (s.get("public_base_url") or "").strip().rstrip("/"),
        "cloud_inbox_enabled": bool(ci.get("enabled")),
        "cloud_inbox_configured": bool((ci.get("base_url") or "").strip() and (ci.get("sync_secret") or "").strip()),
        "cloud_inbox_url": (ci.get("base_url") or "").strip().rstrip("/"),
    }


@router.get("/settings")
def get_settings():
    return public_settings()


@router.put("/settings")
def put_settings(body: dict = Body(...)):
    allowed = {
        "default_cut_engine",
        "default_parse_engine",
        "match_threshold",
        "concurrency",
        "render_dpi",
        "weekly_schedule",
        "figure_enhance",
        "engines",
        "public_base_url",
        "cloud_inbox",
    }
    try:
        return public_settings(save_settings({k: v for k, v in body.items() if k in allowed}))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/engines")
def engines():
    return list_engines()


@router.get("/engines/local-discovery")
def local_discovery(refresh: bool = False):
    s = load_settings()
    return discover_local_cli_engines(refresh=refresh, conf=s.get("engines") or {})


@router.post("/engines/local-autoconnect")
def local_autoconnect(body: dict = Body(default={})):
    s = load_settings()
    info = discover_local_cli_engines(refresh=bool(body.get("refresh", True)), conf=s.get("engines") or {})
    patch: dict = {"engines": {}}

    c_info = info["codex_cli"]
    if c_info["installed"]:
        patch["engines"]["codex_cli"] = {
            "command": c_info["binary"] or "codex",
            "model": body.get("codex_model") or (s.get("engines", {}).get("codex_cli", {}).get("model") or c_info["detected_model"]),
            "reasoning_effort": body.get("codex_effort") or c_info.get("detected_effort") or "medium",
        }

    a_info = info["antigravity_cli"]
    if a_info["installed"]:
        cur_agy = (s.get("engines") or {}).get("antigravity_cli") or {}
        avail = [m["id"] for m in a_info.get("available_models") or []]
        picked_agy = body.get("antigravity_model") or cur_agy.get("model") or a_info.get("detected_model") or (avail[0] if avail else "gemini-4-neon-medium")
        patch["engines"]["antigravity_cli"] = {
            "command": a_info["binary"] or "agy",
            "model": picked_agy,
            "effort": body.get("antigravity_effort") or cur_agy.get("effort") or "medium",
        }

    t_info = info["tiku_agent"]
    if t_info["installed"] and t_info["available_models"]:
        current = (s.get("engines") or {}).get("tiku_agent") or {}
        model = body.get("tiku_model") or current.get("model") or t_info["detected_model"]
        if not any(m["id"] == model and m["images"] for m in t_info["available_models"]):
            if body.get("set_default") == "tiku_agent" or body.get("tiku_model"):
                raise HTTPException(400, "所选题库模型不可用或不支持图片，请刷新后重新选择")
            t_info["note"] = "已保存的题库模型不可用，请重新选择；原配置已保留"
        else:
            effort = body.get("tiku_effort") or current.get("effort") or "medium"
            if effort not in ("off", "minimal", "low", "medium", "high", "xhigh", "max"):
                raise HTTPException(400, "无效的题库 Agent 思考档位")
            patch["engines"]["tiku_agent"] = {"command": t_info["binary"], "model": model, "effort": effort}
    elif body.get("set_default") == "tiku_agent":
        raise HTTPException(400, t_info["note"] or "题库 Agent 没有可用的图片模型")

    o_info = info.get("ollama") or {}
    if body.get("set_default") == "ollama":
        if not o_info.get("installed"):
            raise HTTPException(400, "未检测到本机 Ollama（11434 端口），请先启动 Ollama")
        picked_ollama = body.get("ollama_model") or o_info.get("recommended") or (o_info.get("models") or [""])[0]
        if not picked_ollama:
            raise HTTPException(400, "本机 Ollama 尚未拉取模型，请先运行如：ollama pull qwen2.5vl:7b")
        patch["engines"]["openai_compat"] = {
            "base_url": o_info["base_url"],
            "model": picked_ollama,
            "api_key": None,
        }
        patch["default_cut_engine"] = "openai_compat"
        patch["default_parse_engine"] = "openai_compat"

    set_default = body.get("set_default")
    if set_default in ("codex_cli", "antigravity_cli", "tiku_agent"):
        patch["default_cut_engine"] = set_default
        patch["default_parse_engine"] = set_default

    saved = public_settings(save_settings(patch))
    return {"settings": saved, "discovery": info, "engines": list_engines()}


ENGINE_PRESETS = [
    {
        "id": "zhipu",
        "name": "智谱清言开放平台",
        "tag": "免费推荐",
        "engine": "openai_compat",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4v-flash",
        "no_key": False,
        "apply_url": "https://bigmodel.cn/usercenter/proj-mgmt/apikeys",
        "note": "glm-4v-flash 免费且不限 Windows/Mac，国内直连注册即可领 Key",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "tag": "送免费额度",
        "engine": "openai_compat",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-VL-72B-Instruct",
        "no_key": False,
        "apply_url": "https://cloud.siliconflow.cn/account/ak",
        "note": "国内直连极快，Qwen2.5-VL 对理科公式与教辅扫描件准确率高",
    },
    {
        "id": "aliyun",
        "name": "阿里云百炼（通义千问 VL）",
        "tag": "高精度",
        "engine": "openai_compat",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-vl-max",
        "no_key": False,
        "apply_url": "https://bailian.console.aliyun.com/",
        "note": "印刷与学生手写混排识别强，新账号通常带体验额度",
    },
    {
        "id": "volcengine",
        "name": "火山方舟（豆包视觉）",
        "tag": "国内直连",
        "engine": "openai_compat",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-1.5-vision-pro-32k",
        "no_key": False,
        "apply_url": "https://console.volcengine.com/ark",
        "note": "适合中文教辅版面解析，需填控制台接入点/模型名",
    },
    {
        "id": "ollama",
        "name": "Ollama 本机模型（免 Key）",
        "tag": "纯离线免费",
        "engine": "openai_compat",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5vl:7b",
        "no_key": True,
        "apply_url": "https://ollama.com/download",
        "note": "Windows/Mac 装好 Ollama 并拉取视觉模型后零费用离线运行",
    },
    {
        "id": "mineru_cloud",
        "name": "MinerU 云端官方 API",
        "tag": "专业拆卷",
        "engine": "mineru_cloud",
        "base_url": "https://mineru.net",
        "model": "vlm",
        "no_key": False,
        "apply_url": "https://mineru.net/apiManage/token",
        "note": "专注 PDF/教辅切题与公式转 LaTeX，每天带免费额度",
    },
]


@router.get("/engines/presets")
def engine_presets():
    return {"presets": ENGINE_PRESETS}


@router.get("/engines/tiku_agent/models")
def tiku_models():
    try:
        return get_engine("tiku_agent").models()
    except EngineError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/engines/{name}/test")
def test_engine(name: str):
    t = time.time()
    try:
        purpose = "parse" if name in ("gemini_api", "openai_compat") else "cut"
        eng = get_engine(name, purpose=purpose)
        with telemetry.track_run("连通测试", eng.name, eng.label, eng.model_display(), total_items=1) as run:
            msg = eng.test()
            run.record_usage(eng.last_usage, images=0)
        return {"ok": True, "message": msg, "latency_ms": int((time.time() - t) * 1000)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)[:500], "latency_ms": int((time.time() - t) * 1000)}


def _fetch_openai_models(base_url: str, api_key: str) -> list[str]:
    if not base_url or (not api_key and not _is_local_url(base_url)):
        return []
    url = f"{base_url.rstrip('/')}/models"
    try:
        r = httpx.get(url, headers={"Authorization": f"Bearer {api_key or 'ollama'}"}, timeout=12)
        if r.status_code != 200:
            return []
        data = r.json().get("data") or []
        return [str(m.get("id")) for m in data if isinstance(m, dict) and m.get("id")]
    except Exception:
        return []


def _pick_best_model(models: list[str], current: str = "") -> str:
    if current and current in models:
        return current
    preferred = (
        "gpt-6.1-sol",
        "gpt-6.2-sol",
        "gpt-6-sol",
        "gpt-5.6-sol",
        "gpt-4o",
        "gpt-4o-mini",
        "claude-sonnet-5-5",
        "qwen-vl-max",
    )
    for p in preferred:
        if p in models:
            return p
    for m in models:
        if not m.startswith("gpt-image") and "embed" not in m and "tts" not in m and "whisper" not in m:
            return m
    return models[0] if models else (current or "gpt-4o-mini")


def _decode_share_token(text: str) -> dict | None:
    m = re.search(r"WQHCFG:([A-Za-z0-9_-]+)", text or "")
    if not m:
        return None
    token = m.group(1)
    pad = "=" * (-len(token) % 4)
    try:
        raw = base64.urlsafe_b64decode(token + pad).decode("utf-8")
        obj = json.loads(raw)
        if isinstance(obj, dict) and obj.get("engine"):
            return {
                "engine": str(obj.get("engine") or "openai_compat"),
                "base_url": str(obj.get("base_url") or ""),
                "key": str(obj.get("api_key") or obj.get("api_token") or ""),
                "model": str(obj.get("model") or ""),
            }
    except Exception:
        return None
    return None


def _parse_api_snippet(raw_text: str, preset_id: str = "") -> dict:
    text = (raw_text or "").strip()
    shared = _decode_share_token(text)
    if shared:
        return shared

    preset = next((p for p in ENGINE_PRESETS if p["id"] == preset_id), None)
    urls = [u.rstrip(".,;\"'`)]}>") for u in re.findall(r"https?://[^\s\"'`<>]+", text)]
    api_urls = [u for u in urls if not re.search(r"(\.sh|\.ps1|\.py|/install/)", u, re.I)]
    picked_url = ""
    for u in api_urls:
        if "/v1" in u or "/v4" in u or "/v3" in u or "api." in u or "generativelanguage" in u or "mineru" in u or _is_local_url(u):
            picked_url = u
            break
    if not picked_url and api_urls:
        picked_url = api_urls[0]

    # Key 识别（支持 Gemini、OpenAI/中转 sk-、智谱 id.secret、MinerU JWT）
    gemini_m = re.search(r"\b(AIza[0-9A-Za-z_-]{20,})\b", text)
    sk_m = re.search(r"\b(sk-[0-9A-Za-z._-]{16,})\b", text)
    zhipu_m = re.search(r"\b([0-9a-f]{24,}\.[0-9A-Za-z_-]{10,})\b", text)
    jwt_m = re.search(r"\b(eyJ[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,})\b", text)
    kv_m = re.search(r"(?:API_KEY|TOKEN|Bearer)\s*[:=\s]+\s*[\"']?([A-Za-z0-9._-]{16,})[\"']?", text, re.I)

    key = ""
    engine = preset["engine"] if preset else "openai_compat"
    if gemini_m:
        engine = "gemini_api"
        key = gemini_m.group(1)
    elif jwt_m and ("mineru" in text.lower() or "mineru.net" in picked_url.lower() or (preset and preset["engine"] == "mineru_cloud")):
        engine = "mineru_cloud"
        key = jwt_m.group(1)
    elif sk_m:
        engine = "openai_compat"
        key = sk_m.group(1)
    elif zhipu_m:
        engine = "openai_compat"
        key = zhipu_m.group(1)
        if not picked_url:
            picked_url = "https://open.bigmodel.cn/api/paas/v4"
    elif kv_m:
        key = kv_m.group(1)
        if "mineru" in text.lower() or "mineru.net" in picked_url.lower():
            engine = "mineru_cloud"
        elif "gemini" in text.lower() or "generativelanguage" in picked_url.lower():
            engine = "gemini_api"
    elif preset and not urls and " " not in text and len(text) >= 16:
        # 选定了预设平台后，用户只粘入纯 Key 字符串
        key = text

    if not picked_url:
        if preset:
            picked_url = preset["base_url"]
        elif engine == "gemini_api":
            picked_url = "https://generativelanguage.googleapis.com"
        elif engine == "mineru_cloud":
            picked_url = "https://mineru.net"
        elif "ollama" in text.lower():
            picked_url = "http://127.0.0.1:11434/v1"
        else:
            picked_url = "https://api.openai.com/v1"
    elif engine == "openai_compat":
        # 若粘贴了域名根路径如 https://api.hao.ai 且无 /v1 或 /v4，自动补全 /v1
        if re.match(r"^https?://[^/]+/?$", picked_url):
            picked_url = picked_url.rstrip("/") + "/v1"

    model_m = re.search(
        r"(?:model\s*[:=]\s*[\"']?([A-Za-z0-9._:/-]+)|\b(gpt-[0-9A-Za-z._-]+|gemini-[0-9A-Za-z._-]+|claude-[0-9A-Za-z._-]+|glm-[0-9A-Za-z._-]+|qwen[0-9A-Za-z._/-]*|doubao-[0-9A-Za-z._-]+|deepseek-[0-9A-Za-z._-]+)\b)",
        text,
        re.I,
    )
    model = (model_m.group(1) or model_m.group(2)) if model_m else (preset["model"] if preset else "")
    return {"engine": engine, "base_url": picked_url, "key": key, "model": model}


@router.post("/engines/openai_compat/models")
def fetch_openai_models(body: dict = Body(default={})):
    s = load_settings()
    conf = (s.get("engines") or {}).get("openai_compat") or {}
    base_url = str(body.get("base_url") or conf.get("base_url") or "").strip()
    api_key = str(body.get("api_key") or conf.get("api_key") or "").strip()
    if not base_url or (not api_key and not _is_local_url(base_url)):
        raise HTTPException(400, "请先填写 Base URL 与 API Key")
    models = _fetch_openai_models(base_url, api_key)
    if not models:
        raise HTTPException(400, "未能从 /models 拉取到模型列表，请检查 Base URL 与 Key 是否有效")
    return {"models": models, "recommended": _pick_best_model(models, str(conf.get("model") or ""))}


@router.post("/engines/share-token")
def export_share_token(body: dict = Body(default={})):
    """生成一段可发给同事/Windows 端用户的快速配置口令（WQHCFG:...）。"""
    s = load_settings()
    eng = str(body.get("engine") or s.get("default_parse_engine") or "openai_compat")
    econf = s.get("engines") or {}
    if eng not in ("openai_compat", "gemini_api", "mineru_cloud"):
        eng = "openai_compat" if (econf.get("openai_compat") or {}).get("api_key") else (
            "gemini_api" if (econf.get("gemini_api") or {}).get("api_key") else "mineru_cloud"
        )
    conf = econf.get(eng) or {}
    key = str(conf.get("api_key") or conf.get("api_token") or "").strip()
    if not key and not (eng == "openai_compat" and _is_local_url(str(conf.get("base_url") or ""))):
        raise HTTPException(400, "当前尚未配置可导出的云端 API Key / Token")
    payload = {
        "v": 1,
        "engine": eng,
        "base_url": str(conf.get("base_url") or ""),
        "model": str(conf.get("model") or conf.get("model_version") or ""),
        "api_key": key,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii").rstrip("=")
    return {"token": f"WQHCFG:{encoded}", "engine": eng, "model": payload["model"]}


@router.post("/engines/quick-parse")
def quick_parse_and_connect(body: dict = Body(...)):
    raw_text = str(body.get("raw_text") or "").strip()
    preset_id = str(body.get("preset") or "").strip()
    if not raw_text and not preset_id:
        raise HTTPException(400, "请先粘贴包含 API Key、分享口令或 Base URL 的内容")

    parsed = _parse_api_snippet(raw_text, preset_id=preset_id)
    eng_name = parsed["engine"]
    is_local_oa = eng_name == "openai_compat" and _is_local_url(parsed["base_url"])
    if not parsed["key"] and not is_local_oa:
        raise HTTPException(400, "未能从粘贴内容中识别出 API Key / Token，请检查是否包含完整密钥")

    fetched_models: list[str] = []
    if eng_name == "openai_compat":
        fetched_models = _fetch_openai_models(parsed["base_url"], parsed["key"])
        if not parsed["model"]:
            parsed["model"] = _pick_best_model(fetched_models, "gpt-4o-mini")
    elif eng_name == "gemini_api" and not parsed["model"]:
        parsed["model"] = "gemini-2.5-flash"

    should_save = bool(body.get("save", True))
    set_default = bool(body.get("set_default", False))
    should_test = bool(body.get("test", True))

    patch: dict = {"engines": {}}
    if eng_name == "mineru_cloud":
        patch["engines"]["mineru_cloud"] = {
            "base_url": parsed["base_url"],
            "api_token": parsed["key"],
        }
    elif eng_name == "gemini_api":
        patch["engines"]["gemini_api"] = {
            "base_url": parsed["base_url"],
            "model": parsed["model"],
            "api_key": parsed["key"],
        }
    else:
        patch["engines"]["openai_compat"] = {
            "base_url": parsed["base_url"],
            "model": parsed["model"],
            "api_key": parsed["key"] if parsed["key"] else None,
        }

    if set_default:
        patch["default_cut_engine"] = eng_name
        patch["default_parse_engine"] = eng_name

    saved = public_settings(save_settings(patch)) if should_save else public_settings()
    test_res = test_engine(eng_name) if (should_test and should_save) else None

    return {
        "detected": {
            "engine": eng_name,
            "base_url": parsed["base_url"],
            "model": parsed["model"],
            "key_masked": "本地免密" if is_local_oa and not parsed["key"] else (
                f"{parsed['key'][:6]}…{parsed['key'][-4:]}" if len(parsed["key"]) > 10 else "••••"
            ),
        },
        "models": fetched_models,
        "test": test_res,
        "settings": saved,
        "engines": list_engines(),
    }


@router.get("/telemetry/summary")
def telemetry_summary():
    cut_eng = get_engine(None, purpose="cut")
    parse_eng = get_engine(None, purpose="parse")
    defaults = {
        "cut": {"engine": cut_eng.name, "label": cut_eng.label, "model": cut_eng.model_display()},
        "parse": {"engine": parse_eng.name, "label": parse_eng.label, "model": parse_eng.model_display()},
    }
    return telemetry.get_summary(defaults=defaults)


@router.delete("/telemetry/history")
def telemetry_clear():
    telemetry.clear_history()
    return {"ok": True}


@router.get("/dictionaries")
def dictionaries():
    s = load_settings()
    custom = [str(x).strip() for x in (s.get("custom_error_tags") or []) if str(x).strip()]
    merged = list(dict.fromkeys([*ERROR_TAGS, *custom]))
    return {
        "fixed_error_tags": ERROR_TAGS,
        "custom_error_tags": custom,
        "error_tags": merged,
        "qtypes": QTYPES,
        "subjects": SUBJECTS,
        "roles": ROLES,
    }


@router.post("/dictionaries/error-tags")
def add_custom_error_tag(body: dict = Body(...)):
    tag = str(body.get("tag") or "").strip()
    if not tag:
        raise HTTPException(400, "请输入自定义错因标签名称")
    s = load_settings()
    custom = [str(x).strip() for x in (s.get("custom_error_tags") or []) if str(x).strip()]
    if tag not in ERROR_TAGS and tag not in custom:
        custom.append(tag)
        save_settings({"custom_error_tags": custom})
    return dictionaries()


@router.delete("/dictionaries/error-tags")
def delete_custom_error_tag(tag: str = ""):
    tag = tag.strip()
    s = load_settings()
    custom = [str(x).strip() for x in (s.get("custom_error_tags") or []) if str(x).strip() and str(x).strip() != tag]
    save_settings({"custom_error_tags": custom})
    return dictionaries()


@router.get("/jobs")
def list_jobs(status: str | None = None, ref_type: str | None = None, ref_id: int | None = None, limit: int = 40):
    where, args = ["1=1"], []
    for k, v in (("status", status), ("ref_type", ref_type), ("ref_id", ref_id)):
        if v is not None:
            where.append(f"{k}=?")
            args.append(v)
    return db.q(f"SELECT * FROM jobs WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", *args, limit)


@router.get("/jobs/{jid}")
def get_job(jid: int):
    j = db.q1("SELECT * FROM jobs WHERE id=?", jid)
    if not j:
        raise HTTPException(404, "任务不存在")
    return j


@router.post("/jobs/{jid}/cancel")
def cancel_job(jid: int):
    j = workqueue.cancel(jid) if workqueue.owns(jid) else jobs.cancel(jid)
    if not j:
        raise HTTPException(404, "任务不存在")
    return j


@router.get("/files/{rel_path:path}")
def get_file(rel_path: str):
    target = (FILES_DIR / rel_path).resolve()
    root = FILES_DIR.resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(target)


@router.post("/demo/seed")
def seed_demo():
    """一键生成演示班级、学生、本周周期、三端错题样图和教辅 PDF，便于零成本走通全流程。"""
    existing = db.q1("SELECT id FROM classes WHERE name='初二(3)班'")
    if existing:
        cls_id = existing["id"]
    else:
        cls_id = db.insert(
            "classes",
            {
                "name": "初二(3)班",
                "grade": "八年级",
                "subject": "数学",
                "schedule_weekday": 4,
                "schedule_time": "20:00",
                "auto_trigger": 1,
                "created_at": db.now(),
            },
        )

    student_ids = {}
    for sname in ("张明轩", "李思琪", "王晨阳"):
        st = db.q1("SELECT id FROM students WHERE class_id=? AND name=?", cls_id, sname)
        student_ids[sname] = st["id"] if st else db.insert(
            "students", {"name": sname, "class_id": cls_id, "note": "", "created_at": db.now()}
        )

    today = datetime.now().date()
    week_no = today.isocalendar().week
    cyc_title = f"{today.year}年第{week_no}周 · 二次根式与勾股周集"
    cyc = db.q1("SELECT * FROM cycles WHERE class_id=? AND title=?", cls_id, cyc_title)
    if not cyc:
        monday = today - timedelta(days=today.weekday())
        friday = monday + timedelta(days=4)
        cyc_id = db.insert(
            "cycles",
            {
                "title": cyc_title,
                "class_id": cls_id,
                "subject": "数学",
                "start_date": monday.isoformat(),
                "end_date": (monday + timedelta(days=6)).isoformat(),
                "trigger_at": f"{friday.isoformat()}T20:00",
                "auto_trigger": 1,
                "status": "collecting",
                "created_at": db.now(),
            },
        )
    else:
        cyc_id = cyc["id"]

    # 确保有一条免登 H5 收集链接
    link = db.q1("SELECT * FROM collect_links WHERE cycle_id=? AND active=1", cyc_id)
    if not link:
        db.insert(
            "collect_links",
            {
                "token": f"demo-c{cyc_id}",
                "class_id": cls_id,
                "cycle_id": cyc_id,
                "role": "any",
                "label": "三端通用收集码",
                "active": 1,
                "expires_at": (datetime.now() + timedelta(days=30)).isoformat(timespec="seconds"),
                "created_at": db.now(),
            },
        )

    # 若周期内尚无图片，生成两张模拟三端上传的作业图片（家长端 1 张 + 学生端 1 张）
    if not db.q("SELECT id FROM pages WHERE cycle_id=?", cyc_id):
        sample_pdf = FILES_DIR / "uploads" / "_demo_hw.pdf"
        pdfutil.make_test_pdf(
            [
                [
                    "初二(3)班 周练错题页（家长拍照上传）",
                    "1. 已知二次根式 √(2x-4) 在实数范围内有意义，求 x 的取值范围。",
                    "   [学生手写]：2x-4 > 0 => x > 2 （红笔圈出：漏了等于0）",
                    "2. 计算：√18 - √8 + √(1/2)",
                    "   [学生手写]：= 3√2 - 2√2 + 1/2 （错）",
                    "3. 在 Rt△ABC 中，∠C=90°，AC=6，BC=8，求斜边 AB 上的高 CD。",
                ],
                [
                    "初二(3)班 课堂练习错题页（学生拍照上传）",
                    "1. 若最简二次根式 √(a+1) 与 √(2a-3) 是同类二次根式，求 a 的值。",
                    "   [学生手写]：卡壳未动笔",
                    "2. 如图直角三角形斜边长 13，一条直角边为 5，求斜边上的高。",
                ],
            ],
            sample_pdf,
        )
        for pno, (stu_name, role, note) in enumerate(
            [("张明轩", "parent", "周五晚家长拍的周末练习第1、2题错了"), ("李思琪", "student", "等面积法那题不会")]
        ):
            uid = db.insert(
                "uploads",
                {
                    "cycle_id": cyc_id,
                    "class_id": cls_id,
                    "student_id": student_ids[stu_name],
                    "uploader_role": role,
                    "uploader_name": f"{stu_name}({role})",
                    "note": note,
                    "original_name": f"demo_{pno + 1}.png",
                    "rel_path": pdfutil.rel(sample_pdf),
                    "sha256": f"demo-{cyc_id}-{pno}",
                    "kind": "image",
                    "page_count": 1,
                    "status": "split",
                    "created_at": db.now(),
                },
            )
            dst = FILES_DIR / "pages" / str(cyc_id) / f"demo_p{pno + 1}.png"
            w, h = pdfutil.render_pdf_page(sample_pdf, pno, dst, dpi=150)
            db.insert(
                "pages",
                {
                    "upload_id": uid,
                    "cycle_id": cyc_id,
                    "student_id": student_ids[stu_name],
                    "uploader_role": role,
                    "source_page": 1,
                    "rel_path": pdfutil.rel(dst),
                    "width": w,
                    "height": h,
                    "rotation": 0,
                    "cut_status": "pending",
                    "created_at": db.now(),
                },
            )

    # 若还没有演示教辅，生成一本自带文字层的 2 页教辅 PDF 并自动拆好题
    book = db.q1("SELECT * FROM books WHERE title='初二数学·举一反三同步教辅（演示版）'")
    if not book:
        book_pdf = FILES_DIR / "books" / "demo_textbook.pdf"
        pdfutil.make_test_pdf(
            [
                [
                    "专题一 二次根式有意义的条件与化简",
                    "例1 若二次根式 √(3x-6) 在实数范围内有意义，则 x 的取值范围是（ ） A. x>2 B. x>=2 C. x<2 D. x<=2",
                    "2. 计算：√27 - √12 + √(1/3)，先化为最简二次根式并进行分母有理化。",
                    "3. 已知 √(x-1) + √(1-x) = y + 2，求 x + y 的值。",
                ],
                [
                    "专题二 勾股定理与等面积法求高",
                    "例2 在 Rt△ABC 中，∠C=90°，AC=5，BC=12，则斜边 AB 上的高 CD 为多少？（提示：用等面积法）",
                    "2. 已知直角三角形两直角边分别为 9 和 12，求斜边及斜边上的高。",
                ],
            ],
            book_pdf,
        )
        info = pdfutil.probe_pdf(book_pdf)
        bid = db.insert(
            "books",
            {
                "title": "初二数学·举一反三同步教辅（演示版）",
                "subject": "数学",
                "grade": "八年级",
                "edition": "演示版",
                "original_name": "demo_textbook.pdf",
                "rel_path": pdfutil.rel(book_pdf),
                "sha256": pdfutil.sha256_file(book_pdf),
                "page_count": info["page_count"],
                "has_text_layer": 1,
                "has_outline": 0,
                "page_offset": 0,
                "status": "ready",
                "created_at": db.now(),
            },
        )
        db.insert("book_toc", {"book_id": bid, "title": "专题一 二次根式与化简", "level": 1, "book_page": 1, "pdf_page": 1, "sort_key": 1})
        db.insert("book_toc", {"book_id": bid, "title": "专题二 勾股定理与等面积法", "level": 1, "book_page": 2, "pdf_page": 2, "sort_key": 2})

        eng = get_engine("mock", purpose="parse")
        for pno in range(1, info["page_count"] + 1):
            pimg = FILES_DIR / "cache_book_demo" / f"p{pno}.png"
            pimg.parent.mkdir(parents=True, exist_ok=True)
            pdfutil.render_pdf_page(book_pdf, pno - 1, pimg, dpi=150)
            txt = pdfutil.page_text(book_pdf, pno - 1)
            qs = eng.parse_book_page(pimg, "数学", txt)
            for idx, q in enumerate(qs, 1):
                crop_path = FILES_DIR / "crops" / str(bid) / f"p{pno}_q{idx}.png"
                if q.get("bbox"):
                    pdfutil.crop_bbox(pimg, q["bbox"], crop_path)
                    crop_rel = pdfutil.rel(crop_path)
                else:
                    crop_rel = None
                qid = db.insert(
                    "book_questions",
                    {
                        "book_id": bid,
                        "pdf_page": pno,
                        "label": q["label"],
                        "stem_text": q["stem_text"],
                        "qtype": q["qtype"],
                        "options": q.get("options") or [],
                        "difficulty": q.get("difficulty") or 3,
                        "knowledge_points": q.get("knowledge_points") or [],
                        "answer_text": q.get("answer_text") or "",
                        "analysis_text": q.get("analysis_text") or "",
                        "bbox": q.get("bbox"),
                        "crop_rel_path": crop_rel,
                        "chapter": q.get("chapter") or "",
                        "verified": 1,
                        "created_at": db.now(),
                    },
                )
                matching.index_question(qid, q["stem_text"], q.get("knowledge_points") or [], q.get("chapter") or "")
            db.insert(
                "book_pages",
                {"book_id": bid, "pdf_page": pno, "status": "done", "question_count": len(qs), "updated_at": db.now()},
            )

    return {"ok": True, "class_id": cls_id, "cycle_id": cyc_id}


@router.post("/system/repair-formulas")
def repair_historical_formulas():
    """幂等修复数据库中历史损坏的公式（\\x0crac、\\x08egin、cases 单斜杠换行、裸 LaTeX 及遗漏拆分的选项）。"""
    fixed_bq = 0
    fixed_wi = 0
    fixed_hi = 0

    with db.tx():
        for r in db.q("SELECT id, stem_text, options, answer_text, analysis_text, qtype, knowledge_points, chapter FROM book_questions"):
            stem = mathfmt.repair_latex_text(r.get("stem_text") or "")
            opts = [mathfmt.repair_latex_text(str(o)) for o in (r.get("options") or [])]
            qtype = r.get("qtype") or ""
            if not opts and stem:
                ns, no = mathfmt.split_options(stem)
                if no:
                    stem, opts = ns, no
                    if qtype in ("", "解答题", "计算题"):
                        qtype = "选择题"
            ans = mathfmt.repair_latex_text(r.get("answer_text") or "")
            ana = mathfmt.repair_latex_text(r.get("analysis_text") or "")
            if (
                stem != (r.get("stem_text") or "")
                or opts != (r.get("options") or [])
                or ans != (r.get("answer_text") or "")
                or ana != (r.get("analysis_text") or "")
                or qtype != (r.get("qtype") or "")
            ):
                db.update(
                    "book_questions",
                    r["id"],
                    {"stem_text": stem, "options": opts, "answer_text": ans, "analysis_text": ana, "qtype": qtype},
                )
                matching.index_question(r["id"], stem, r.get("knowledge_points") or [], r.get("chapter") or "")
                fixed_bq += 1

        for r in db.q("SELECT id, stem_text, options, correct_answer, solution_analysis, error_analysis, teach_tip, handwritten_summary FROM wrong_items"):
            patch: dict = {}
            for k in ("stem_text", "correct_answer", "solution_analysis", "error_analysis", "teach_tip", "handwritten_summary"):
                old = r.get(k) or ""
                new = mathfmt.repair_latex_text(old)
                if new != old:
                    patch[k] = new
            old_opts = r.get("options") or []
            new_opts = [mathfmt.repair_latex_text(str(o)) for o in old_opts]
            if new_opts != old_opts:
                patch["options"] = new_opts
            if patch:
                db.update("wrong_items", r["id"], patch)
                fixed_wi += 1

        for r in db.q("SELECT id, custom_stem, custom_options, custom_answer, custom_analysis FROM handout_items"):
            patch = {}
            for k in ("custom_stem", "custom_answer", "custom_analysis"):
                old = r.get(k) or ""
                if old:
                    new = mathfmt.repair_latex_text(old)
                    if new != old:
                        patch[k] = new
            old_opts = r.get("custom_options") or []
            if old_opts:
                new_opts = [mathfmt.repair_latex_text(str(o)) for o in old_opts]
                if new_opts != old_opts:
                    patch["custom_options"] = new_opts
            if patch:
                db.update("handout_items", r["id"], patch)
                fixed_hi += 1

    return {"ok": True, "fixed_book_questions": fixed_bq, "fixed_wrong_items": fixed_wi, "fixed_handout_items": fixed_hi}
