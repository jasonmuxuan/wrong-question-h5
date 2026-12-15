"""真实引擎实现：MinerU Cloud v4 / MinerU 本地 API / Gemini API / OpenAI 兼容 API。"""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path

import httpx
from PIL import Image

from .base import ERROR_TAGS, QTYPES, EngineError, QuestionPipelineAdapter, QuotaExceeded, VLMBaseEngine, _bbox, _strs, _tags

_Q_START_RE = re.compile(r"^\s*(?:第\s*\d+\s*题(?!\s*[图表])|例\s*\d+|变式\s*\d+|\d{1,2}\s*(?:[\.、．](?!\d)|[\)）]))")


def _b64(p: Path) -> tuple[str, str]:
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return mime, base64.b64encode(p.read_bytes()).decode()


def _norm_mineru_bbox(bbox: list | tuple, page_w: float, page_h: float) -> list[float] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x0, y0, x1, y1 = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return None
    # MinerU 4.3 MiddleJson 输出 0~1 归一化坐标；兼容 0~1000 或像素坐标
    if max(x0, y0, x1, y1) <= 1.05 and min(x0, y0, x1, y1) >= -0.05:
        return _bbox([x0 * 1000, y0 * 1000, x1 * 1000, y1 * 1000])
    if max(x1, y1) <= 1000 and page_w > 1000:
        return _bbox([x0, y0, x1, y1])
    if page_w > 0 and page_h > 0:
        return _bbox([x0 / page_w * 1000, y0 / page_h * 1000, x1 / page_w * 1000, y1 / page_h * 1000])
    return _bbox([x0, y0, x1, y1])


def _group_mineru_blocks(blocks: list[dict], img_w: int, img_h: int) -> list[dict]:
    """把 MinerU content_list / layout 块按题号聚合，并保留每组独立配图框。"""
    groups: list[dict] = []
    cur: dict | None = None
    for blk in blocks:
        if not isinstance(blk, dict):
            continue
        btype = str(blk.get("type") or "text").lower()
        if btype in ("header", "footer", "page_header", "page_footer", "page_number", "page_footnote"):
            continue
        text = str(blk.get("text") or blk.get("content") or "").strip()
        raw_box = blk.get("bbox")
        nb = _norm_mineru_bbox(raw_box, float(img_w), float(img_h)) if raw_box else None
        is_img = btype == "image"
        starts_new = (not is_img) and bool(_Q_START_RE.match(text))
        if cur is None or starts_new:
            if cur is not None:
                groups.append(cur)
            cur = {
                "texts": [text] if text else [],
                "boxes": [nb] if nb else [],
                "fig_boxes": [nb] if (is_img and nb) else [],
            }
        else:
            if text:
                cur["texts"].append(text)
            if nb:
                cur["boxes"].append(nb)
                if is_img:
                    cur["fig_boxes"].append(nb)
    if cur is not None:
        groups.append(cur)
    return groups


def _merge_boxes(boxes: list[list[float]]) -> list[float] | None:
    if not boxes:
        return None
    return [
        round(min(b[0] for b in boxes), 1),
        round(min(b[1] for b in boxes), 1),
        round(max(b[2] for b in boxes), 1),
        round(max(b[3] for b in boxes), 1),
    ]


def _blocks_to_cuts(blocks: list[dict], img_w: int, img_h: int, subject: str) -> list[dict]:
    """把 MinerU content_list / layout 块按题号规则聚合为切题框。"""
    groups = _group_mineru_blocks(blocks, img_w, img_h)
    cuts = []
    for idx, g in enumerate(groups, 1):
        box = _merge_boxes(g["boxes"])
        if box is None:
            n = max(1, len(groups))
            y0 = round(40 + (idx - 1) * (900 / n), 1)
            box = [40.0, y0, 960.0, round(min(970.0, y0 + 860 / n), 1)]
        joined = " ".join(g["texts"]).strip()
        cuts.append(
            {
                "seq_no": idx,
                "bbox": box,
                "preview_text": (joined[:50] if joined else f"[{subject}] 第 {idx} 题区域"),
            }
        )
    return cuts  # 什么都没识别到就返回空，由调用方报失败，不拿整页冒充一道题


def _blocks_to_questions(blocks: list[dict], md_text: str, img_w: int, img_h: int, subject: str) -> list[dict]:
    groups = _group_mineru_blocks(blocks, img_w, img_h)
    if len(groups) <= 1 and md_text.strip():
        parts = [p.strip() for p in re.split(r"\n(?=(?:例\s*\d+|变式\s*\d+|\d{1,2}\s*[\.、\)）]))", md_text) if p.strip()]
        if len(parts) > 1:
            out = []
            for idx, part in enumerate(parts[:10], 1):
                y0 = round(40 + (idx - 1) * (900 / len(parts)), 1)
                y1 = round(min(970.0, y0 + 860 / len(parts)), 1)
                out.append(
                    {
                        "label": f"题 {idx}",
                        "stem_text": part,
                        "qtype": "选择题" if ("A." in part or "A．" in part) else "解答题",
                        "options": [],
                        "difficulty": 3,
                        "knowledge_points": [f"{subject}教辅题"],
                        "answer_text": "",
                        "analysis_text": "",
                        "bbox": [40.0, y0, 960.0, y1],
                        "figure_bbox": None,
                        "chapter": "",
                    }
                )
            return out

    out = []
    n = max(1, len(groups))
    for idx, g in enumerate(groups, 1):
        box = _merge_boxes(g["boxes"])
        if box is None:
            y0 = round(40 + (idx - 1) * (900 / n), 1)
            box = [40.0, y0, 960.0, round(min(970.0, y0 + 860 / n), 1)]
        stem = "\n".join(g["texts"]).strip() or md_text[:500]
        fig_box = _merge_boxes(g["fig_boxes"])
        out.append(
            {
                "label": f"题 {idx}",
                "stem_text": stem,
                "qtype": "选择题" if ("A." in stem or "A．" in stem) else "解答题",
                "options": [],
                "difficulty": 3,
                "knowledge_points": [f"{subject}教辅题"],
                "answer_text": "",
                "analysis_text": "",
                "bbox": box,
                "figure_bbox": fig_box,
                "chapter": "",
            }
        )
    return out


class GeminiAPIEngine(VLMBaseEngine):
    name = "gemini_api"
    label = "Gemini API（视觉直连）"
    kind = "api"

    def __init__(self, conf: dict):
        self.conf = conf

    def model_display(self) -> str:
        return str(self.conf.get("model") or "gemini-2.5-flash")

    def configured(self):
        ok = bool(self.conf.get("api_key"))
        return ok, "" if ok else "未填写 Gemini API Key"

    def _call(self, prompt: str, images: list[Path]) -> str:
        if not self.conf.get("api_key"):
            raise EngineError("Gemini API 未填写 API Key")
        parts: list[dict] = [{"text": prompt}]
        for p in images:
            mime, data = _b64(p)
            parts.append({"inline_data": {"mime_type": mime, "data": data}})
        url = f"{self.conf['base_url'].rstrip('/')}/v1beta/models/{self.conf['model']}:generateContent"
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
        }
        r = httpx.post(url, params={"key": self.conf["api_key"]}, json=body, timeout=self.conf.get("timeout", 180))
        if r.status_code != 200:
            raise EngineError(f"Gemini API {r.status_code}: {r.text[:300]}")
        try:
            rj = r.json()
            um = rj.get("usageMetadata") or {}
            self.last_usage = {
                "model": self.model_display(),
                "input_tokens": um.get("promptTokenCount"),
                "output_tokens": um.get("candidatesTokenCount"),
                "total_tokens": um.get("totalTokenCount"),
            }
            cand = rj["candidates"][0]
            return "".join(p.get("text", "") for p in cand["content"]["parts"])
        except Exception as e:  # noqa: BLE001
            raise EngineError(f"Gemini API 返回格式异常：{r.text[:300]}") from e


def _is_local_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return any(h in u for h in ("//127.0.0.1", "//localhost", "//[::1]", "//0.0.0.0"))


class OpenAICompatEngine(VLMBaseEngine):
    name = "openai_compat"
    label = "第三方 OpenAI 兼容视觉 API（Qwen-VL / 智谱 / Ollama 等）"
    kind = "api"

    def __init__(self, conf: dict):
        self.conf = conf

    def model_display(self) -> str:
        return str(self.conf.get("model") or "gpt-4o-mini")

    def configured(self):
        base = str(self.conf.get("base_url") or "")
        if _is_local_url(base):
            return True, f"本地免密地址（{self.model_display()}）"
        ok = bool(self.conf.get("api_key"))
        return ok, "" if ok else "未填写 API Key"

    def _call(self, prompt: str, images: list[Path]) -> str:
        base = str(self.conf.get("base_url") or "")
        api_key = str(self.conf.get("api_key") or "").strip()
        if not api_key and not _is_local_url(base):
            raise EngineError("OpenAI 兼容 API 未填写 API Key")
        content: list[dict] = [{"type": "text", "text": prompt}]
        for p in images:
            mime, data = _b64(p)
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
        r = httpx.post(
            f"{base.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {api_key or 'ollama'}"},
            json={
                "model": self.conf["model"],
                "temperature": 0.1,
                "messages": [{"role": "user", "content": content}],
            },
            timeout=self.conf.get("timeout", 180),
        )
        if r.status_code != 200:
            raise EngineError(f"OpenAI 兼容 API {r.status_code}: {r.text[:300]}")
        try:
            rj = r.json()
            u = rj.get("usage") or {}
            self.last_usage = {
                "model": rj.get("model") or self.model_display(),
                "input_tokens": u.get("prompt_tokens"),
                "output_tokens": u.get("completion_tokens"),
                "total_tokens": u.get("total_tokens"),
            }
            return rj["choices"][0]["message"]["content"]
        except Exception as e:  # noqa: BLE001
            raise EngineError(f"返回格式异常：{r.text[:300]}") from e


class _MinerUHelperMixin(QuestionPipelineAdapter):
    """MinerU 返回内容到切题/结构化的共享解析逻辑。"""

    def _fallback_vlm(self) -> VLMBaseEngine | None:
        from . import get_configured_vlm

        return get_configured_vlm()

    def _parse_mineru_result(self, image: Path) -> tuple[list[dict], str]:
        raise NotImplementedError

    def detect_question_cuts(self, image: Path, subject: str) -> list[dict]:
        with Image.open(image) as im:
            w, h = im.size
        blocks, md_text = self._parse_mineru_result(image)
        if not blocks and md_text:
            blocks = [{"type": "text", "text": ln} for ln in md_text.splitlines() if ln.strip()]
        return _blocks_to_cuts(blocks, w, h, subject)

    def structure_and_diagnose(self, cut_image: Path, subject: str, note: str = "") -> dict:
        blocks, md_text = self._parse_mineru_result(cut_image)
        extracted = "\n".join(
            str(b.get("text") or b.get("content") or "").strip() for b in blocks if isinstance(b, dict)
        ).strip() or md_text.strip()

        # 若同时配置了视觉 API/CLI，则用 MinerU 精准题干+公式 + VLM 深度诊断错因；未登录或离线时平滑退回纯本地结果
        vlm = self._fallback_vlm()
        if vlm is not None:
            # 视觉模型出错就如实报失败，不用固定套话冒充错因分析
            res = vlm.structure_and_diagnose(cut_image, subject, note=f"{note}\nMinerU 提取文本参考：{extracted[:800]}")
            if extracted and len(extracted) > len(res.get("stem_text") or ""):
                res["stem_text"] = extracted
            return res

        return {
            "stem_text": extracted or "（MinerU 已切出区域，请核对题干）",
            "qtype": "选择题" if ("A." in extracted or "A．" in extracted) else "解答题",
            "options": [],
            "correct_answer": "",
            "knowledge_points": [f"{subject}错题"],
            "figure_bbox": None,
            "handwritten_summary": f"已通过 MinerU 提取文本；备注：{note}" if note else "已通过 MinerU 提取公式与文本，建议配合视觉模型或人工标注错因",
            "error_tags": [],
            "error_analysis": "MinerU 主导版面与公式识别；可配置 Gemini/OpenAI 视觉 API 自动诊断手写错因，或由老师直接点选修改。",
            "teach_tip": "课堂先回顾本题关键已知条件与公式约束。",
        }

    def read_toc(self, images: list[Path]) -> list[dict]:
        vlm = self._fallback_vlm()
        if vlm is not None:
            return vlm.read_toc(images)
        return []

    def parse_book_page(self, image: Path, subject: str, page_text: str | None = None) -> list[dict]:
        with Image.open(image) as im:
            w, h = im.size
        blocks, md_text = self._parse_mineru_result(image)
        return _blocks_to_questions(blocks, md_text, w, h, subject)

    def generate_variant(self, wrong_item: dict, subject: str) -> dict:
        vlm = self._fallback_vlm()
        if vlm is not None:
            return vlm.generate_variant(wrong_item, subject)
        raise EngineError("MinerU 专注文档与版面解析；生成 AI 变式题请先在设置中配置 Codex / Antigravity / Gemini / OpenAI 兼容 API")

    def generate_setter_report(self, handout_title: str, items_payload: list[dict], subject: str) -> list[dict]:
        vlm = self._fallback_vlm()
        if vlm is not None:
            return vlm.generate_setter_report(handout_title, items_payload, subject)
        raise EngineError("MinerU 专注文档与版面解析；生成命题者剖析请先配置视觉/文本大模型引擎")


class MinerUCloudEngine(_MinerUHelperMixin):
    """MinerU 云端 API v4（https://mineru.net）。"""

    name = "mineru_cloud"
    label = "MinerU 云端 API (v4)"
    kind = "api"

    def __init__(self, conf: dict):
        self.conf = conf

    def model_display(self) -> str:
        return f"mineru-{self.conf.get('model_version') or 'vlm'}"

    def configured(self):
        ok = bool(self.conf.get("api_token"))
        return ok, "" if ok else "未填写 MinerU API Token"

    def test(self) -> str:
        token = self.conf.get("api_token")
        if not token:
            raise EngineError("未填写 MinerU API Token")
        base = (self.conf.get("base_url") or "https://mineru.net").rstrip("/")
        # 请求一次轻量 batch 预签名检测鉴权（不上传文件，仅校验 token 有效性）
        r = httpx.post(
            f"{base}/api/v4/file-urls/batch",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"model_version": self.conf.get("model_version") or "vlm", "files": [{"name": "ping.pdf", "is_ocr": True}]},
            timeout=20,
        )
        if r.status_code == 401 or r.status_code == 403:
            raise EngineError(f"MinerU Token 鉴权失败 ({r.status_code})")
        if r.status_code != 200:
            raise EngineError(f"MinerU API {r.status_code}: {r.text[:200]}")
        j = r.json()
        if j.get("code") != 0:
            raise EngineError(f"MinerU 返回错误：{j.get('msg') or r.text[:200]}")
        return f"MinerU 云端 v4 连通正常（model={self.conf.get('model_version') or 'vlm'}）"

    def _parse_mineru_result(self, image: Path) -> tuple[list[dict], str]:
        token = self.conf.get("api_token")
        if not token:
            raise EngineError("未填写 MinerU API Token")
        base = (self.conf.get("base_url") or "https://mineru.net").rstrip("/")
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        payload = {
            "model_version": self.conf.get("model_version") or "vlm",
            "files": [{"name": image.name, "data_id": image.stem, "is_ocr": True}],
        }
        r = httpx.post(f"{base}/api/v4/file-urls/batch", headers=headers, json=payload, timeout=30)
        if r.status_code != 200:
            raise EngineError(f"MinerU 申请上传链接失败 {r.status_code}: {r.text[:200]}")
        j = r.json()
        if j.get("code") != 0:
            raise EngineError(f"MinerU 错误：{j.get('msg') or j}")
        batch_id = j["data"]["batch_id"]
        upload_url = j["data"]["file_urls"][0]

        # PUT 二进制文件到预签名 OSS（切勿附带 Content-Type）
        put_res = httpx.put(upload_url, content=image.read_bytes(), timeout=60)
        if put_res.status_code not in (200, 201):
            raise EngineError(f"MinerU 上传文件失败 {put_res.status_code}: {put_res.text[:200]}")

        deadline = time.time() + float(self.conf.get("timeout", 240))
        zip_url = ""
        while time.time() < deadline:
            time.sleep(3)
            poll = httpx.get(f"{base}/api/v4/extract-results/batch/{batch_id}", headers=headers, timeout=30)
            pj = poll.json()
            if pj.get("code") != 0:
                continue
            data = pj.get("data") or {}
            extract_list = data.get("extract_result") or []
            item = extract_list[0] if extract_list else data
            state = item.get("state") or data.get("state")
            if state == "done":
                zip_url = item.get("full_zip_url") or data.get("full_zip_url") or ""
                break
            if state == "failed":
                raise EngineError(f"MinerU 解析失败：{item.get('err_msg') or data.get('err_msg')}")
        if not zip_url:
            raise EngineError("MinerU 解析超时或未返回结果包")

        zres = httpx.get(zip_url, timeout=60)
        if zres.status_code != 200:
            raise EngineError(f"下载 MinerU 结果 ZIP 失败：{zres.status_code}")

        blocks: list[dict] = []
        md_text = ""
        with zipfile.ZipFile(io.BytesIO(zres.content)) as zf:
            for name in zf.namelist():
                if name.endswith("content_list.json") and not blocks:
                    try:
                        blocks = json.loads(zf.read(name).decode("utf-8"))
                    except Exception:
                        pass
                elif name.endswith(".md") and not md_text:
                    try:
                        md_text = zf.read(name).decode("utf-8", errors="ignore")
                    except Exception:
                        pass
        return blocks, md_text


_MINERU_LOCK_PATCHED = False


def _ensure_mineru_offline_env() -> tuple[Path | None, bool]:
    """配置 MinerU 离线内置模型环境，并将只读模型目录的锁文件重定向至可写的 MINERU_HOME。"""
    global _MINERU_LOCK_PATCHED

    mineru_home_env = (os.environ.get("MINERU_HOME") or "").strip()
    if mineru_home_env:
        Path(mineru_home_env).expanduser().mkdir(parents=True, exist_ok=True)

    base_dir_env = (os.environ.get("MINERU_MODEL_BASE_DIR") or "").strip()
    base_dir = Path(base_dir_env).expanduser() if base_dir_env else None
    if base_dir is not None and base_dir.is_dir():
        torch_dir = base_dir / "MinerU-4_models_torch"
        onnx_dir = base_dir / "MinerU-4_models_onnx"
        # 仅内置 Torch 小模型组时强制 small_backend=torch，避免无 MPS 时 auto 误切到缺失的 onnx 仓库
        if torch_dir.is_dir() and not onnx_dir.is_dir():
            os.environ.setdefault("MINERU_MODEL_SMALL_BACKEND", "torch")
        if not (os.environ.get("MINERU_MODEL_SOURCE") or "").strip():
            os.environ["MINERU_MODEL_SOURCE"] = "local"

    is_local_source = (os.environ.get("MINERU_MODEL_SOURCE") or "").strip().lower() == "local"

    # 当模型目录位于 .app/Contents/Resources/mineru_models（可能只读）时，将 FileLock 写入 MINERU_HOME/.locks
    if not _MINERU_LOCK_PATCHED and (base_dir is not None or mineru_home_env):
        try:
            from mineru.model.download import ModelRepo

            orig_lock_path = ModelRepo.lock_path

            def _writable_lock_path(self) -> Path:
                home = (os.environ.get("MINERU_HOME") or "").strip()
                if home:
                    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.local_name).strip("._") or "model"
                    lock_dir = Path(home).expanduser() / ".locks"
                    lock_dir.mkdir(parents=True, exist_ok=True)
                    return lock_dir / f"{safe_name}.lock"
                return orig_lock_path(self)

            ModelRepo.lock_path = _writable_lock_path  # type: ignore[method-assign]
            _MINERU_LOCK_PATCHED = True
        except Exception:
            pass

    return base_dir, is_local_source


class MinerULocalEngine(_MinerUHelperMixin):
    """本地 MinerU 4.3 引擎：优先直连内置 SDK（0 Token），兼容自托管 `mineru-api /file_parse`。"""

    name = "mineru_local"
    label = "本地 MinerU 4.3 解析（公式 LaTeX + 0 Token）"
    kind = "local"

    def __init__(self, conf: dict):
        self.conf = conf

    def _resolve_tier(self) -> str:
        raw = str(self.conf.get("backend") or "basic").strip().lower()
        if raw in ("standard", "vlm", "hybrid", "vlm-auto-engine"):
            tier = "standard"
        elif raw == "advanced":
            tier = "advanced"
        elif raw == "flash":
            tier = "flash"
        else:
            tier = "basic"

        # 离线内置包仅携带 MinerU-4_models_torch 时，若旧配置仍为 standard 则自动回落至 basic，避免离线报错或联网下载
        base_dir_env = (os.environ.get("MINERU_MODEL_BASE_DIR") or "").strip()
        is_local = (os.environ.get("MINERU_MODEL_SOURCE") or "").strip().lower() == "local"
        if tier == "standard" and is_local and base_dir_env:
            base_dir = Path(base_dir_env).expanduser()
            has_vlm = any(
                (base_dir / name).is_dir()
                for name in ("MinerU2.5-Pro-2605-1.2B-GGUF", "MinerU2.5-Pro-2605-1.2B")
            )
            if not has_vlm and (base_dir / "MinerU-4_models_torch").is_dir():
                return "basic"
        return tier

    def _has_inprocess_sdk(self) -> bool:
        return importlib.util.find_spec("mineru") is not None

    def _http_server_alive(self, base: str) -> bool:
        """该地址上跑的确实是 MinerU（有 /file_parse 接口）；同端口的其他服务不算。"""
        if not base or not base.startswith(("http://", "https://")):
            return False
        try:
            r = httpx.get(f"{base}/openapi.json", timeout=1.2)
            return r.status_code < 400 and "/file_parse" in (r.json().get("paths") or {})
        except Exception:
            return False

    def _use_inprocess(self) -> bool:
        base = (self.conf.get("base_url") or "").strip().rstrip("/")
        if base in ("", "local", "inprocess"):
            return self._has_inprocess_sdk()
        if base in ("http://127.0.0.1:8000", "http://localhost:8000") and self._has_inprocess_sdk():
            return not self._http_server_alive(base)
        return False

    def model_display(self) -> str:
        if self._use_inprocess():
            return f"mineru-4.3-{self._resolve_tier()}"
        return f"mineru-local-{self.conf.get('backend') or 'basic'}"

    def configured(self):
        if self._has_inprocess_sdk():
            base_dir, is_local = _ensure_mineru_offline_env()
            tier = self._resolve_tier()
            try:
                from mineru.model.download import verify_model_repo
                from mineru.model.registry import model_repos_for_tier

                repos = model_repos_for_tier(tier)
                results = [verify_model_repo(rp) for rp in repos]
                if all(r.ready for r in results):
                    if base_dir is not None and is_local:
                        return True, f"内置离线 MinerU 4.3 已就绪（{tier}，免下载，0 Token）"
                    return True, f"本地 MinerU 4.3 已就绪（{tier}，含公式识别，0 Token）"
                missing = ", ".join(f"{rp.name}({r.root})" for rp, r in zip(repos, results) if not r.ready)
                return False, f"本地 MinerU 模型未就绪（{tier}）：{missing}"
            except Exception as e:
                return False, f"本地 MinerU 检查异常：{e}"
        ok = bool(self.conf.get("base_url"))
        return ok, "" if ok else "未配置 MinerU 本地服务地址"

    def test(self) -> str:
        if self._use_inprocess():
            base_dir, is_local = _ensure_mineru_offline_env()
            ok, note = self.configured()
            if not ok:
                raise EngineError(note)
            mode = "内置离线模式" if (base_dir is not None and is_local) else "本地直连模式"
            return f"本地 MinerU 4.3 {mode}就绪（tier={self._resolve_tier()}，公式识别+MPS 加速，0 Token）"
        base = (self.conf.get("base_url") or "http://127.0.0.1:8000").rstrip("/")
        try:
            r = httpx.get(f"{base}/openapi.json", timeout=8)
        except Exception as e:
            raise EngineError(f"无法连接本地 MinerU 服务 ({base})：{e}") from e
        if r.status_code >= 400:
            raise EngineError(f"本地 MinerU 返回 {r.status_code}")
        if not self._http_server_alive(base):
            raise EngineError(f"{base} 上运行的不是 MinerU 服务（没有 /file_parse 接口），请检查端口")
        return f"本地 MinerU 服务连通正常（{base}）"

    def _parse_inprocess(self, image: Path) -> tuple[list[dict], str]:
        _ensure_mineru_offline_env()
        from docvortex.render.markdown import render_single_block
        from mineru.config import get_config
        from mineru.parser import parse as mineru_parse

        tier = self._resolve_tier()
        res = mineru_parse(image, tier=tier, ocr_mode="auto")
        delimiters = get_config().render.latex_delimiters
        blocks: list[dict] = []
        md_parts: list[str] = []
        for pg in res.pages:
            for blk in pg.blocks:
                btype = str(getattr(blk, "type", "text") or "text")
                bbox = list(getattr(blk, "bbox", []) or [])
                if btype == "image":
                    blocks.append({"type": "image", "text": "", "bbox": bbox})
                    continue
                try:
                    txt = render_single_block(
                        blk,
                        delimiters=delimiters,
                        asset_base_url="",
                        image_renderer=lambda *a, **kw: "",
                    ).strip()
                except Exception:
                    txt = ""
                if txt:
                    blocks.append({"type": btype, "text": txt, "bbox": bbox})
                    md_parts.append(txt)
        self.last_usage = {"model": self.model_display(), "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        return blocks, "\n\n".join(md_parts)

    def _parse_mineru_result(self, image: Path) -> tuple[list[dict], str]:
        if self._use_inprocess():
            return self._parse_inprocess(image)
        base = (self.conf.get("base_url") or "http://127.0.0.1:8000").rstrip("/")
        mime, _ = _b64(image)
        try:
            with open(image, "rb") as f:
                r = httpx.post(
                    f"{base}/file_parse",
                    files={"files": (image.name, f, mime)},
                    data={
                        "backend": self.conf.get("backend") or "pipeline",
                        "parse_method": "auto",
                        "formula_enable": "true",
                        "table_enable": "true",
                        "return_md": "true",
                        "return_content_list": "true",
                        "return_model_output": "true",
                    },
                    timeout=float(self.conf.get("timeout", 240)),
                )
        except Exception as e:
            raise EngineError(f"请求本地 MinerU 失败：{e}") from e
        if r.status_code != 200:
            raise EngineError(f"本地 MinerU {r.status_code}: {r.text[:300]}")
        data = r.json()
        # 兼容不同版本 mineru-api 返回包裹结构
        results = data.get("results") if isinstance(data, dict) else None
        if isinstance(results, dict) and results:
            first = next(iter(results.values()))
        elif isinstance(results, list) and results:
            first = results[0]
        else:
            first = data
        blocks = first.get("content_list") or first.get("model_output") or []
        if isinstance(blocks, str):
            try:
                blocks = json.loads(blocks)
            except Exception:
                blocks = []
        md_text = str(first.get("md_content") or first.get("markdown") or "")
        return blocks if isinstance(blocks, list) else [], md_text


# ───────────── 本地 CLI 算力：Codex CLI & Antigravity CLI ─────────────

_AGY_MODELS_CACHE: tuple[float, list[dict]] | None = None


def _read_codex_local_meta() -> dict:
    cfg_path = Path.home() / ".codex" / "config.toml"
    auth_path = Path.home() / ".codex" / "auth.json"
    meta: dict = {
        "detected_model": "",
        "detected_effort": "medium",
        "review_model": "",
        "logged_in": auth_path.exists() and auth_path.stat().st_size > 20,
    }
    if cfg_path.exists():
        try:
            data = tomllib.loads(cfg_path.read_text("utf-8"))
            meta["detected_model"] = str(data.get("model") or "")
            meta["detected_effort"] = str(data.get("model_reasoning_effort") or "medium")
            meta["review_model"] = str(data.get("review_model") or "")
        except Exception:
            pass
    return meta


_CODEX_FALLBACKS = (
    "/opt/homebrew/bin/codex",
    "/usr/local/bin/codex",
    str(Path.home() / ".local" / "bin" / "codex"),
    str(Path.home() / ".codex" / "bin" / "codex"),
    str(Path.home() / "AppData" / "Roaming" / "npm" / "codex.cmd"),
)
_AGY_FALLBACKS = (
    str(Path.home() / ".local" / "bin" / "agy"),
    str(Path.home() / ".gemini" / "antigravity-cli" / "bin" / "agy"),
    "/opt/homebrew/bin/agy",
    "/usr/local/bin/agy",
    str(Path.home() / "AppData" / "Local" / "Programs" / "antigravity-cli" / "agy.exe"),
)


def _resolve_bin(cmd: str, fallbacks: tuple[str, ...] = ()) -> str | None:
    found = shutil.which(cmd)
    if found:
        return found
    for p in fallbacks:
        if Path(p).is_file():
            return p
    return None


_AGY_FALLBACK_MODELS = [
    {"id": "gemini-4-neon-medium", "label": "Gemini 4 Neon (Medium)"},
    {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)"},
    {"id": "gemini-4-hydrogen-high", "label": "Gemini 4 Hydrogen (High)"},
    {"id": "gemini-pro-orchestrator-neon", "label": "Orchestrator (Neon)"},
    {"id": "claude-sonnet-5-5-medium", "label": "Claude Sonnet 5.5 (Medium)"},
]


def _parse_agy_models(cmd: str, refresh: bool = False) -> list[dict]:
    global _AGY_MODELS_CACHE
    now = time.time()
    if not refresh and _AGY_MODELS_CACHE and now - _AGY_MODELS_CACHE[0] < 300:
        return _AGY_MODELS_CACHE[1]
    resolved = _resolve_bin(cmd, _AGY_FALLBACKS)
    if not resolved:
        return []
    try:
        cp = subprocess.run(
            [resolved, "models"],
            capture_output=True,
            text=True,
            timeout=25,
            stdin=subprocess.DEVNULL,
        )
        out = (cp.stdout or "") + "\n" + (cp.stderr or "")
        models = []
        for ln in out.splitlines():
            # 清理终端 spinner ANSI 控制字符（非 TTY 时为 \t 分隔，TTY 时为多空格）
            clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]|\r", "", ln).strip()
            m = re.match(r"^([a-zA-Z0-9][a-zA-Z0-9._-]+)(?:\t+|\s{2,})(.+)$", clean)
            if m and not m.group(1).startswith("Fetching"):
                models.append({"id": m.group(1), "label": m.group(2).strip()})
        if models:
            _AGY_MODELS_CACHE = (now, models)
            return models
        return _AGY_MODELS_CACHE[1] if _AGY_MODELS_CACHE else _AGY_FALLBACK_MODELS
    except Exception:
        return _AGY_MODELS_CACHE[1] if _AGY_MODELS_CACHE else _AGY_FALLBACK_MODELS


def _read_agy_local_meta(cmd: str, refresh: bool = False) -> dict:
    settings_path = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    detected_model = ""
    if settings_path.exists():
        try:
            s = json.loads(settings_path.read_text("utf-8"))
            detected_model = str(s.get("model") or "")
        except Exception:
            pass
    models = _parse_agy_models(cmd, refresh=refresh)
    cli_dir = Path.home() / ".gemini" / "antigravity-cli"
    return {
        "detected_model": detected_model or (models[0]["id"] if models else ""),
        "available_models": models,
        "logged_in": cli_dir.exists(),
    }


def _discover_ollama() -> dict:
    """探测本机 Ollama（11434 端口，Windows/macOS 通用免 Key）。"""
    try:
        r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=0.6)
        if r.status_code != 200:
            return {"installed": False, "base_url": "http://127.0.0.1:11434/v1", "models": [], "vision_models": []}
        data = r.json()
        models = [str(m.get("name") or "") for m in (data.get("models") or []) if m.get("name")]
        vision = [
            m
            for m in models
            if any(k in m.lower() for k in ("vl", "vision", "minicpm", "llava", "gemma3", "llama3.2", "internvl", "ocr"))
        ]
        return {
            "installed": True,
            "base_url": "http://127.0.0.1:11434/v1",
            "models": models,
            "vision_models": vision,
            "recommended": (vision[0] if vision else (models[0] if models else "")),
        }
    except Exception:
        return {"installed": False, "base_url": "http://127.0.0.1:11434/v1", "models": [], "vision_models": [], "recommended": ""}


def discover_local_cli_engines(refresh: bool = False, conf: dict | None = None) -> dict:
    """自动扫描本机 Codex CLI、Antigravity CLI 与 Ollama 的安装、登录态与可用模型。"""
    conf = conf or {}
    codex_cmd = str((conf.get("codex_cli") or {}).get("command") or "codex")
    agy_cmd = str((conf.get("antigravity_cli") or {}).get("command") or "agy")

    codex_bin = _resolve_bin(codex_cmd, _CODEX_FALLBACKS)
    codex_ver = ""
    if codex_bin:
        try:
            cp = subprocess.run([codex_bin, "--version"], capture_output=True, text=True, timeout=4, stdin=subprocess.DEVNULL)
            codex_ver = (cp.stdout or cp.stderr or "").strip().splitlines()[0] if (cp.stdout or cp.stderr) else ""
        except Exception:
            pass
    codex_meta = _read_codex_local_meta()
    suggested_codex = list(
        dict.fromkeys(
            x
            for x in [
                codex_meta.get("detected_model"),
                codex_meta.get("review_model"),
                "gpt-6.1-sol",
                "gpt-6.1-terra",
                "gpt-5.3-codex",
                "o4-mini",
            ]
            if x
        )
    )

    agy_bin = _resolve_bin(agy_cmd, _AGY_FALLBACKS)
    agy_meta = _read_agy_local_meta(agy_bin or agy_cmd, refresh=refresh) if agy_bin else {
        "detected_model": "",
        "available_models": [],
        "logged_in": False,
    }

    return {
        "codex_cli": {
            "installed": bool(codex_bin),
            "binary": codex_bin or "",
            "version": codex_ver,
            "logged_in": codex_meta["logged_in"],
            "detected_model": codex_meta["detected_model"],
            "detected_effort": codex_meta["detected_effort"],
            "suggested_models": suggested_codex,
        },
        "antigravity_cli": {
            "installed": bool(agy_bin),
            "binary": agy_bin or "",
            "logged_in": agy_meta["logged_in"],
            "detected_model": agy_meta["detected_model"],
            "available_models": agy_meta["available_models"],
        },
        "ollama": _discover_ollama(),
    }


class CodexCLIEngine(VLMBaseEngine):
    """本机 Codex CLI 算力（免填 API Key，自动复用本机登录与模型配置）。"""

    name = "codex_cli"
    label = "本地 Codex CLI（本机已登录即可用）"
    kind = "cli"

    def __init__(self, conf: dict):
        self.conf = conf

    def model_display(self) -> str:
        meta = _read_codex_local_meta()
        return str(self.conf.get("model") or meta.get("detected_model") or "codex")

    def configured(self):
        cmd = self.conf.get("command") or "codex"
        if not _resolve_bin(cmd, _CODEX_FALLBACKS):
            return False, f"未在本机找到命令 {cmd}"
        meta = _read_codex_local_meta()
        if not meta["logged_in"]:
            return False, "本机 Codex 尚未登录（未检测到 ~/.codex/auth.json）"
        return True, f"模型：{self.conf.get('model') or meta['detected_model'] or '默认'}"

    def test(self) -> str:
        old = self.conf.get("timeout", 300)
        self.conf["timeout"] = min(int(old), 60)
        try:
            return super().test()
        finally:
            self.conf["timeout"] = old

    def _call(self, prompt: str, images: list[Path]) -> str:
        cmd = _resolve_bin(self.conf.get("command") or "codex", _CODEX_FALLBACKS) or (self.conf.get("command") or "codex")
        meta = _read_codex_local_meta()
        model = str(self.conf.get("model") or meta.get("detected_model") or "").strip()
        effort = str(self.conf.get("reasoning_effort") or meta.get("detected_effort") or "").strip()

        with tempfile.TemporaryDirectory(prefix="wqh-codex-") as td:
            td_path = Path(td)
            last = td_path / "last.txt"
            args = [cmd, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-o", str(last)]
            if model:
                args += ["-m", model]
            if effort:
                args += ["-c", f'model_reasoning_effort="{effort}"']
            for p in images:
                args += ["-i", str(p)]
            args += ["--", prompt + "\n不要执行任何命令，不要修改任何文件，直接回答。"]
            try:
                cp = subprocess.run(
                    args,
                    cwd=td_path,
                    capture_output=True,
                    text=True,
                    timeout=float(self.conf.get("timeout", 300)),
                    stdin=subprocess.DEVNULL,
                )
            except FileNotFoundError as e:
                raise EngineError(f"找不到命令：{cmd}") from e
            except subprocess.TimeoutExpired as e:
                raise EngineError(f"Codex CLI 超时（{self.conf.get('timeout', 300)} 秒）") from e

            combined = (cp.stderr or "") + "\n" + (cp.stdout or "")
            tok_m = re.search(r"tokens\s+used\s*[:：]?\s*\n?\s*([\d,]+)", combined, re.I)
            total_tok = int(tok_m.group(1).replace(",", "")) if tok_m else None
            self.last_usage = {
                "model": model or "codex",
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": total_tok,
            }
            if last.exists() and last.read_text("utf-8").strip():
                return last.read_text("utf-8")
            if "usage limit" in combined.lower():
                raise QuotaExceeded("Codex 额度已用尽，请稍后重试或切换其他引擎")
            if re.search(r"login|auth|unauthorized", combined, re.I):
                raise EngineError("Codex 尚未登录：请先在终端运行 `codex login`")
            if cp.returncode != 0:
                raise EngineError(f"codex CLI 失败：{combined[-400:]}")
            return cp.stdout


class AntigravityCLIEngine(VLMBaseEngine):
    """本机 Antigravity CLI (`agy`) 算力，复用本地登录态与模型额度。"""

    name = "antigravity_cli"
    label = "本地 Antigravity CLI（agy）"
    kind = "cli"

    def __init__(self, conf: dict):
        self.conf = conf

    def model_display(self) -> str:
        return str(self.conf.get("model") or "gemini-4-neon-medium")

    def configured(self):
        cmd = self.conf.get("command") or "agy"
        if not _resolve_bin(cmd, _AGY_FALLBACKS):
            return False, f"未在本机找到命令 {cmd}"
        cli_dir = Path.home() / ".gemini" / "antigravity-cli"
        if not ((cli_dir / "jetbox_summaries_proto.pb").exists() or (Path.home() / ".gemini" / "oauth_creds.json").exists()):
            return False, "未检测到本机 agy 登录态（请先运行 agy 登录）"
        return True, f"模型：{self.conf.get('model') or '默认'}"

    def test(self) -> str:
        old = self.conf.get("timeout", 300)
        self.conf["timeout"] = min(int(old), 60)
        try:
            return super().test()
        finally:
            self.conf["timeout"] = old

    def _call(self, prompt: str, images: list[Path]) -> str:
        cmd = _resolve_bin(self.conf.get("command") or "agy", _AGY_FALLBACKS) or (self.conf.get("command") or "agy")
        timeout = float(self.conf.get("timeout", 300))
        with tempfile.TemporaryDirectory(prefix="wqh-agy-") as td:
            td_path = Path(td)
            refs = []
            for idx, p in enumerate(images):
                dst = td_path / f"page{idx}{p.suffix or '.png'}"
                shutil.copy(p, dst)
                refs.append(str(dst))
            img_hint = (
                "\n\n请先调用 read_file 读取以下本地图片文件并分析（切勿修改文件或运行终端命令）：" + " ".join(refs)
                if refs
                else "\n不要调用任何文件修改或命令工具，直接回答。"
            )
            full_prompt = prompt + img_hint
            args = [
                cmd,
                "-p",
                full_prompt,
                "--output-format",
                "json",
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--add-dir",
                str(td_path),
                "--print-timeout",
                f"{int(timeout)}s",
            ]
            if self.conf.get("model"):
                args += ["--model", str(self.conf["model"])]
            if self.conf.get("effort"):
                args += ["--effort", str(self.conf["effort"])]
            try:
                cp = subprocess.run(
                    args,
                    cwd=td_path,
                    capture_output=True,
                    text=True,
                    timeout=timeout + 10,
                    stdin=subprocess.DEVNULL,
                )
            except FileNotFoundError as e:
                raise EngineError(f"找不到命令：{cmd}") from e
            except subprocess.TimeoutExpired as e:
                raise EngineError(f"Antigravity CLI 超时（{int(timeout)} 秒）") from e

            out = (cp.stdout or "").strip()
            err = (cp.stderr or "").strip()
            if re.search(r"authentication required|not authenticated|log ?in", out + err, re.I):
                raise EngineError("Antigravity CLI 尚未登录：请先在终端运行 `agy` 完成登录")
            if cp.returncode != 0 and not out:
                raise EngineError(f"agy CLI 失败：{err[-400:]}")
            try:
                envelope = json.loads(out)
                if isinstance(envelope, dict):
                    u = envelope.get("usage") or {}
                    self.last_usage = {
                        "model": self.model_display(),
                        "input_tokens": u.get("input_tokens"),
                        "output_tokens": (u.get("output_tokens") or 0) + (u.get("thinking_tokens") or 0) if u else None,
                        "total_tokens": u.get("total_tokens"),
                    }
                    if envelope.get("error"):
                        raise EngineError(f"agy 返回错误：{envelope['error']}")
                    return str(envelope.get("response") or out)
            except EngineError:
                raise
            except Exception:
                pass
            return out
