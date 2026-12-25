"""题目配图 AI 重绘与高清增强引擎（AI 矢量重绘 / 独立生图模型 / 本地去红白底增强）。"""
from __future__ import annotations

import base64
import ipaddress
import io
import math
import mimetypes
import re
import socket
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pymupdf
from PIL import Image, ImageFilter, ImageOps

try:
    import cv2  # type: ignore
    import numpy as np  # type: ignore
except ImportError:  # 客户标准轻量环境仅安装 Pillow/PyMuPDF，无 OpenCV 时自动走纯 Pillow 管线
    cv2 = None
    np = None

from . import pdfutil
from .config import load_settings
from .engines import EngineError, get_engine
from .engines.base import VLMBaseEngine, extract_json

MAX_INPUT_DIM = 2400
MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000

_SVG_ALLOWED_TAGS = {
    "svg",
    "g",
    "defs",
    "marker",
    "path",
    "line",
    "rect",
    "circle",
    "ellipse",
    "polygon",
    "polyline",
    "text",
    "tspan",
}

_SVG_ALLOWED_ATTRS = {
    "id",
    "viewbox",
    "width",
    "height",
    "xmlns",
    "x",
    "y",
    "x1",
    "y1",
    "x2",
    "y2",
    "cx",
    "cy",
    "r",
    "rx",
    "ry",
    "d",
    "points",
    "fill",
    "fill-opacity",
    "fill-rule",
    "stroke",
    "stroke-width",
    "stroke-dasharray",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-opacity",
    "opacity",
    "transform",
    "font-size",
    "font-family",
    "font-style",
    "font-weight",
    "text-anchor",
    "dominant-baseline",
    "dx",
    "dy",
    "markerwidth",
    "markerheight",
    "refx",
    "refy",
    "orient",
    "markerunits",
    "marker-start",
    "marker-mid",
    "marker-end",
}

_LOCAL_REF_RE = re.compile(r"^url\(#[-_A-Za-z0-9]+\)$")
_DANGEROUS_VAL_RE = re.compile(r"(?:javascript:|vbscript:|data:|expression\s*\(|@import|https?://)", re.I)

_SVG_PROMPT = """你是一位专业的中小学教材与中高考真题矢量插图绘制专家。
请仔细对照【题目原文】和【原始配图】，重新绘制一张**印刷级、纯白背景、线条锐利、无任何学生手写痕迹和红笔批改痕迹**的干净题目原图，输出为标准 SVG。

学科：{subject}
题目原文：
{stem_text}
{extra_instruction}

严格绘图规范：
1. **忠实还原原题几何/物理/化学拓扑结构**：所有线段、三角形、圆、角平分线、垂线、平行线、坐标系、数轴、电路元件的位置关系必须同时满足题干条件和原图布局。
2. **彻底清除干扰**：完全去除原图中的学生铅笔/黑笔手写推导、乱画的辅助线、红笔批注、打勾打叉、卷面折痕与灰色阴影。
3. **补全残缺标注**：若原图边缘的顶点字母（如 A、B、C、D、E、O）或角度标记（如 ∠1、30°）被裁切或模糊，请根据题干准确补全，使用规范斜体衬线字母（如 font-family="Times New Roman, serif" font-style="italic"），字号清晰不压线。
4. **纯白底黑线印刷风**：
   - 必须提供合理的 `viewBox="0 0 W H"`（建议 360~520 宽、260~420 高）与 `width`、`height`，四周留足 24px 边距防字母被裁切；
   - 主图形线条使用 `#111111`，线宽 `1.8`~`2.4`，虚线辅助构造用 `stroke-dasharray="5,4"`；
   - 仅使用标准静态矢量标签（`svg, g, defs, marker, path, line, rect, circle, ellipse, polygon, polyline, text, tspan`），严禁 `<script>`、`<style>`、`<image>`、`<foreignObject>`、`<use>` 或外部链接。

请只返回一个 JSON 对象（不要输出多余解释）：
{{
  "svg": "<svg xmlns=\\"http://www.w3.org/2000/svg\\" viewBox=\\"0 0 400 300\\" width=\\"400\\" height=\\"300\\">...</svg>",
  "summary": "简述重绘还原了哪些图形要素和字母标注"
}}"""

_IMAGE_EDIT_PROMPT = """请将这张试卷截取的题目配图重新绘制并高清增强为教材印刷级原题配图：
1. 严格保持原题图形的几何结构、线条关系与字母/数字标注准确无误，对照题干补全边缘模糊或残缺的字母；
2. 彻底去除所有学生手写笔迹、多余铅笔涂画、红笔批改痕迹、阴影倾斜与试卷底纹；
3. 输出纯白色干净背景、锐利清晰的黑色印刷线条、高分辨率标准教材插图风格，不要在图中添加题干文字或解题过程。

学科：{subject}
题目原文：{stem_text}
{extra_instruction}"""


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _parse_num(raw: str | None) -> float | None:
    if not raw:
        return None
    m = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)", str(raw))
    return float(m.group(1)) if m else None


def _extract_svg_markup(raw_text: str) -> tuple[str, str]:
    """从视觉模型返回中提取 SVG 字符串和摘要。"""
    text = (raw_text or "").strip()
    summary = ""
    try:
        obj = extract_json(text)
        if isinstance(obj, dict) and isinstance(obj.get("svg"), str) and "<svg" in obj["svg"].lower():
            return obj["svg"].strip(), str(obj.get("summary") or "").strip()
    except Exception:
        pass

    m = re.search(r"<svg\b[\s\S]*?</svg>", text, re.I)
    if m:
        return m.group(0).strip(), summary
    raise EngineError(f"模型未返回有效的 SVG 矢量图代码：{text[:200]}")


def sanitize_and_normalize_svg(raw_svg: str) -> str:
    """严格白名单清洗 SVG，防止 XSS/XXE/外链并保证 viewBox 与纯白背景。"""
    s = (raw_svg or "").strip()
    if not s or "<svg" not in s.lower():
        raise EngineError("SVG 内容为空或缺少 <svg> 根节点")
    if re.search(r"<!(?:DOCTYPE|ENTITY)", s, re.I):
        raise EngineError("SVG 包含不允许的 DOCTYPE/ENTITY 声明")

    try:
        root = ET.fromstring(s)
    except ET.ParseError as exc:
        raise EngineError(f"AI 返回的 SVG XML 语法无效：{exc}") from exc

    if _local_name(root.tag).lower() != "svg":
        raise EngineError("SVG 根节点必须是 <svg>")

    def _clean_elem(el: ET.Element) -> ET.Element | None:
        name = _local_name(el.tag).lower()
        if name not in _SVG_ALLOWED_TAGS:
            return None
        clean = ET.Element(name)
        for k, v in el.attrib.items():
            ak = _local_name(k)
            akl = ak.lower()
            if akl.startswith("on") or akl not in _SVG_ALLOWED_ATTRS:
                continue
            val = str(v or "").strip()
            if _DANGEROUS_VAL_RE.search(val):
                continue
            if "url(" in val.lower():
                if akl not in ("marker-start", "marker-mid", "marker-end") or not _LOCAL_REF_RE.match(val):
                    continue
            clean.attrib[ak] = val
        if el.text:
            clean.text = el.text
        for child in el:
            cc = _clean_elem(child)
            if cc is not None:
                if child.tail:
                    cc.tail = child.tail
                clean.append(cc)
        return clean

    cleaned = _clean_elem(root)
    if cleaned is None:
        raise EngineError("SVG 清洗后无有效图形节点")

    # 校验并补齐 viewBox / width / height
    vb_raw = cleaned.attrib.get("viewBox") or cleaned.attrib.get("viewbox") or ""
    vb_parts = [p for p in re.split(r"[\s,]+", vb_raw.strip()) if p]
    vx, vy, vw, vh = 0.0, 0.0, 420.0, 320.0
    if len(vb_parts) == 4:
        try:
            vx, vy, vw, vh = [float(x) for x in vb_parts]
        except ValueError:
            vx, vy, vw, vh = 0.0, 0.0, 420.0, 320.0
    else:
        w0 = _parse_num(cleaned.attrib.get("width"))
        h0 = _parse_num(cleaned.attrib.get("height"))
        if w0 and w0 > 0:
            vw = w0
        if h0 and h0 > 0:
            vh = h0

    if (
        not all(math.isfinite(val) for val in (vx, vy, vw, vh))
        or vw <= 10
        or vh <= 10
        or vw > 8000
        or vh > 8000
    ):
        vx, vy, vw, vh = 0.0, 0.0, 420.0, 320.0

    cleaned.attrib["xmlns"] = "http://www.w3.org/2000/svg"
    cleaned.attrib.pop("viewbox", None)
    cleaned.attrib["viewBox"] = f"{vx:g} {vy:g} {vw:g} {vh:g}"
    cleaned.attrib["width"] = f"{int(round(vw))}"
    cleaned.attrib["height"] = f"{int(round(vh))}"

    # 强制插入纯白底矩形，避免透明背景打印异常
    bg = ET.Element(
        "rect",
        {
            "x": f"{vx:g}",
            "y": f"{vy:g}",
            "width": f"{vw:g}",
            "height": f"{vh:g}",
            "fill": "#ffffff",
        },
    )
    cleaned.insert(0, bg)
    return ET.tostring(cleaned, encoding="unicode")


def rasterize_svg_to_png(svg_text: str, dst: Path, target_width: int = 1200) -> tuple[int, int]:
    """使用 PyMuPDF 将清洗后的 SVG 渲染为高清纯白底 PNG，全链路兼容打印与题卡。"""
    with pdfutil._pdf_lock:
        doc = pymupdf.open(stream=svg_text.encode("utf-8"), filetype="svg")
        try:
            if len(doc) == 0:
                raise EngineError("SVG 渲染结果为空页")
            page = doc[0]
            rect = page.rect
            if rect.width <= 0 or rect.height <= 0:
                raise EngineError("SVG 渲染尺寸无效")
            scale = min(4.0, max(1.5, target_width / max(rect.width, 1.0)))
            if rect.width * scale > 2200:
                scale = 2200.0 / rect.width
            if rect.height * scale > 2200:
                scale = min(scale, 2200.0 / rect.height)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            raw_png = pix.tobytes("png")
        finally:
            doc.close()

    return _save_verified_png(raw_png, dst)


def _save_verified_png(img_bytes: bytes, dst: Path) -> tuple[int, int]:
    """校验图像非炸弹并统一重编码为纯 RGB/RGBA 干净 PNG 落盘。"""
    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            im.load()
            w, h = im.size
            if w <= 0 or h <= 0:
                raise EngineError("生成的图片尺寸无效")
            if im.mode in ("RGBA", "LA", "P"):
                bg = Image.new("RGB", (w, h), (255, 255, 255))
                conv = im.convert("RGBA")
                bg.paste(conv, mask=conv.split()[-1])
                out = bg
            else:
                out = im.convert("RGB")
            dst.parent.mkdir(parents=True, exist_ok=True)
            out.save(dst, format="PNG", optimize=True)
            return out.size
    except EngineError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise EngineError(f"图片解码校验失败：{exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = old_max


def _validate_public_url(url: str) -> None:
    """SSRF 防护：外链图片仅允许 http(s) 且解析结果不能命中内网/回环/保留地址。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise EngineError("生图返回的图片 URL 非法")
    host = parsed.hostname
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise EngineError(f"无法解析图片域名 {host}：{exc}") from exc
    if not infos:
        raise EngineError(f"图片域名 {host} 无解析结果")
    for _, _, _, _, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise EngineError(f"安全策略拦截：禁止拉取内网或保留地址图片 ({host})")


def _download_public_image(url: str, timeout: int = 60) -> bytes:
    _validate_public_url(url)
    chunks: list[bytes] = []
    total = 0
    with httpx.stream("GET", url, follow_redirects=False, timeout=timeout) as r:
        if r.status_code != 200:
            raise EngineError(f"拉取生图结果失败 (HTTP {r.status_code})")
        for chunk in r.iter_bytes(65536):
            total += len(chunk)
            if total > MAX_DOWNLOAD_BYTES:
                raise EngineError("生图返回体积超过 15MB 上限")
            chunks.append(chunk)
    return b"".join(chunks)


def _enhance_local_clean_pillow(src: Path, dst: Path) -> tuple[int, int, str]:
    """零额外依赖纯 Pillow 兜底增强：去红笔批注 + 局部背景白底化 + 2x 超分锐化。"""
    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(src) as raw_im:
            raw_im.load()
            im = raw_im.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise EngineError(f"原始配图解码失败：{exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = old_max

    w, h = im.size
    if max(w, h) > MAX_INPUT_DIM:
        ratio = MAX_INPUT_DIM / float(max(w, h))
        im = im.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.Resampling.LANCZOS)
        w, h = im.size

    # 1. 去红笔/洋红批注：将红色通道明显高于绿蓝的像素柔和置为纸面亮色，同时保留深黑印刷线
    r_band, g_band, b_band = im.split()
    r_px = bytearray(r_band.tobytes())
    g_px = bytearray(g_band.tobytes())
    b_px = bytearray(b_band.tobytes())
    gray_px = bytearray(len(r_px))
    for i in range(len(r_px)):
        r, g, b = r_px[i], g_px[i], b_px[i]
        mx = g if g > b else b
        # 红笔判定：R 显著高于 max(G,B) 且有一定亮度/饱和度，排除深黑印刷字
        if r - mx > 24 and r > 70 and (r - mx) * 100 > r * 18:
            gray_px[i] = 248
        else:
            # 用较亮绿色通道权重兼顾蓝/黑笔清晰度
            gray_px[i] = (r * 30 + g * 59 + b * 11) // 100

    gray = Image.frombytes("L", (w, h), bytes(gray_px))

    # 2. 估计局部光照背景并做除法归一化，去除暗灰底纹和阴影
    radius = max(8, min(28, min(w, h) // 12))
    bg = gray.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(radius=radius))
    g_bytes = gray.tobytes()
    bg_bytes = bg.tobytes()
    norm_bytes = bytearray(len(g_bytes))
    for i in range(len(g_bytes)):
        bv = bg_bytes[i] if bg_bytes[i] > 1 else 1
        v = (g_bytes[i] * 255) // bv
        norm_bytes[i] = 255 if v > 232 else (255 if v > 255 else v)
    norm = Image.frombytes("L", (w, h), bytes(norm_bytes))
    norm = ImageOps.autocontrast(norm, cutoff=(1, 6))

    # 3. 2x 高清放大 + 温和锐化
    scale = min(2.0, 2200.0 / max(w, h, 1))
    if scale > 1.05:
        norm = norm.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
    sharp = norm.filter(ImageFilter.UnsharpMask(radius=1.2, percent=135, threshold=3))
    sharp = sharp.point(lambda p: 255 if p > 238 else p)

    buf = io.BytesIO()
    sharp.convert("RGB").save(buf, format="PNG")
    out_w, out_h = _save_verified_png(buf.getvalue(), dst)
    return out_w, out_h, "pillow-clean-2x"


def enhance_local_clean(src: Path, dst: Path) -> dict:
    """本地离线高清增强：去红笔批注 + 去灰底阴影白底化 + 2x 超分锐化（自动兼容有无 OpenCV 环境）。"""
    t0 = time.time()
    if not src.is_file() or src.stat().st_size == 0:
        raise EngineError("原始配图文件不存在或为空")

    if cv2 is None or np is None:
        out_w, out_h, model_tag = _enhance_local_clean_pillow(src, dst)
        dur_ms = max(1, int((time.time() - t0) * 1000))
        return {
            "engine": "local_clean",
            "engine_label": "本地去红白底增强",
            "model": model_tag,
            "width": out_w,
            "height": out_h,
            "duration_ms": dur_ms,
            "summary": "已去除红笔批注、还原纯白底色并 2x 锐化放大",
            "usage": {},
        }

    data = np.fromfile(str(src), dtype=np.uint8)
    if data.size == 0:
        raise EngineError("原始配图文件为空")
    try:
        bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
    except cv2.error as exc:
        raise EngineError(f"原始配图解码失败：{exc}") from exc
    if bgr is None:
        raise EngineError("无法读取原始配图文件")

    h, w = bgr.shape[:2]
    if max(h, w) > MAX_INPUT_DIM:
        ratio = MAX_INPUT_DIM / float(max(h, w))
        bgr = cv2.resize(bgr, (max(1, int(w * ratio)), max(1, int(h * ratio))), interpolation=cv2.INTER_AREA)
        h, w = bgr.shape[:2]

    # 1. 检测红笔/紫红批注并柔和用局部纸面底色填补（同时保护深黑印刷线）
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    red1 = cv2.inRange(hsv, np.array([0, 48, 45]), np.array([15, 255, 255]))
    red2 = cv2.inRange(hsv, np.array([158, 48, 45]), np.array([180, 255, 255]))
    red_mask = cv2.bitwise_or(red1, red2)
    b_ch, g_ch, r_ch = cv2.split(bgr)
    red_dom = ((r_ch.astype(np.int16) - np.maximum(g_ch, b_ch).astype(np.int16)) > 22).astype(np.uint8) * 255
    red_mask = cv2.bitwise_and(red_mask, red_dom)
    if np.count_nonzero(red_mask) > 0:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        red_mask = cv2.dilate(red_mask, kernel, iterations=1)
        bgr = cv2.inpaint(bgr, red_mask, 3, cv2.INPAINT_TELEA)

    # 2. 灰度 + 自适应光照背景归一化（去除灰暗底纹与纸面阴影，还原纯白纸底）
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    ksize = max(15, (min(h, w) // 8) | 1)
    ksize = min(ksize, 71)
    bg_est = cv2.GaussianBlur(cv2.dilate(gray, np.ones((5, 5), np.uint8)), (ksize, ksize), 0)
    norm = np.clip((gray.astype(np.float32) / np.maximum(bg_est.astype(np.float32), 1.0)) * 255.0, 0, 255).astype(np.uint8)

    # 3. 对比度拉伸：压白纸底（>222 -> 255），加深印刷黑线
    p_low = float(np.percentile(norm, 2))
    p_high = float(np.percentile(norm, 92))
    if p_high - p_low > 20:
        stretched = np.clip((norm.astype(np.float32) - p_low) / (p_high - p_low) * 255.0, 0, 255).astype(np.uint8)
    else:
        stretched = norm
    stretched[stretched > 232] = 255

    # 4. 2x 超分放大（上限 2200px）+ 温和锐化
    scale = min(2.0, 2200.0 / max(h, w, 1))
    if scale > 1.05:
        stretched = cv2.resize(
            stretched,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_CUBIC,
        )
    blur = cv2.GaussianBlur(stretched, (0, 0), 1.0)
    sharp = cv2.addWeighted(stretched, 1.35, blur, -0.35, 0)
    sharp = np.clip(sharp, 0, 255).astype(np.uint8)
    sharp[sharp > 240] = 255

    ok, enc = cv2.imencode(".png", sharp)
    if not ok:
        raise EngineError("本地增强 PNG 编码失败")
    out_w, out_h = _save_verified_png(enc.tobytes(), dst)
    dur_ms = max(1, int((time.time() - t0) * 1000))
    return {
        "engine": "local_clean",
        "engine_label": "本地去红白底增强",
        "model": "opencv-clean-2x",
        "width": out_w,
        "height": out_h,
        "duration_ms": dur_ms,
        "summary": "已去除红笔批注、还原纯白底色并 2x 锐化放大",
        "usage": {},
    }


def _resolve_svg_engine(requested: str | None = None) -> tuple[str, object]:
    """选择可用于 AI 矢量重绘的视觉模型引擎。"""
    s = load_settings()
    fe = s.get("figure_enhance") or {}
    choice = (requested or fe.get("svg_engine") or "auto").strip()

    if choice == "mock":
        return "mock", get_engine("mock", purpose="parse")

    if choice != "auto":
        eng = get_engine(choice, purpose="parse")
        if not isinstance(eng, VLMBaseEngine):
            raise EngineError(f"引擎「{eng.label}」不是视觉对话大模型，无法执行 AI 矢量重绘，请选择 OpenAI 兼容 / Gemini / 本地 CLI 等视觉模型")
        ok, err = eng.configured()
        if not ok:
            raise EngineError(f"配图重绘引擎 {eng.label} 未配置：{err}")
        return choice, eng

    # auto 模式：优先用当前默认解析引擎（若本身是视觉大模型），否则按序回退到已配置好的视觉模型
    candidates: list[str] = []
    dp = (s.get("default_parse_engine") or "").strip()
    if dp in ("openai_compat", "gemini_api", "tiku_agent", "codex_cli", "antigravity_cli"):
        candidates.append(dp)
    for k in ("openai_compat", "gemini_api", "tiku_agent", "codex_cli", "antigravity_cli"):
        if k not in candidates:
            candidates.append(k)

    for name in candidates:
        eng = get_engine(name, purpose="parse")
        ok, _ = eng.configured()
        if ok:
            return name, eng

    if dp == "mock":
        return "mock", get_engine("mock", purpose="parse")

    raise EngineError("尚未配置可用的视觉大模型 API（OpenAI 兼容 / Gemini / 本地 CLI），请先前往「引擎定时」页配置，或改用「本地去红白底增强」")


def _mock_demo_svg(stem_text: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 380 280" width="380" height="280">'
        '<polygon points="190,34 55,232 325,232" fill="none" stroke="#111111" stroke-width="2.2"/>'
        '<line x1="190" y1="34" x2="184" y2="232" stroke="#111111" stroke-width="1.8"/>'
        '<line x1="115" y1="144" x2="184" y2="232" stroke="#111111" stroke-width="1.8"/>'
        '<text x="184" y="25" font-size="18" font-style="italic" font-family="Times New Roman, serif" fill="#111111">A</text>'
        '<text x="36" y="244" font-size="18" font-style="italic" font-family="Times New Roman, serif" fill="#111111">B</text>'
        '<text x="332" y="244" font-size="18" font-style="italic" font-family="Times New Roman, serif" fill="#111111">C</text>'
        '<text x="178" y="254" font-size="18" font-style="italic" font-family="Times New Roman, serif" fill="#111111">D</text>'
        '<text x="95" y="142" font-size="18" font-style="italic" font-family="Times New Roman, serif" fill="#111111">E</text>'
        "</svg>"
    )


def enhance_ai_svg(
    src: Path,
    dst: Path,
    stem_text: str,
    subject: str = "数学",
    instruction: str = "",
    svg_engine: str | None = None,
) -> dict:
    """调用视觉大模型重绘印刷级 SVG，经白名单消毒后光栅化为高清白底 PNG。"""
    t0 = time.time()
    eng_name, eng = _resolve_svg_engine(svg_engine)
    if eng_name == "mock":
        raw_svg = _mock_demo_svg(stem_text)
        summary = "Mock 矢量重绘示例几何图"
        usage = {}
        label = "Mock 演示引擎"
        model = "mock-svg"
    else:
        assert isinstance(eng, VLMBaseEngine)
        extra = f"\n老师补充要求：{instruction.strip()}" if (instruction or "").strip() else ""
        prompt = _SVG_PROMPT.format(
            subject=subject or "数学",
            stem_text=(stem_text or "（无题干文本，请严格还原原图图形）")[:2000],
            extra_instruction=extra,
        )
        raw_text = eng._call(prompt, [src])  # noqa: SLF001
        raw_svg, summary = _extract_svg_markup(raw_text)
        usage = getattr(eng, "last_usage", None) or {}
        label = eng.label
        model = str(usage.get("model") or eng.model_display())

    clean_svg = sanitize_and_normalize_svg(raw_svg)
    out_w, out_h = rasterize_svg_to_png(clean_svg, dst)
    dur_ms = max(1, int((time.time() - t0) * 1000))
    return {
        "engine": eng_name,
        "engine_label": label,
        "model": model,
        "width": out_w,
        "height": out_h,
        "duration_ms": dur_ms,
        "summary": summary or "已按题干与原图重绘为高清白底印刷配图",
        "usage": usage,
    }


def _is_local_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return any(h in u for h in ("//127.0.0.1", "//localhost", "//[::1]", "//0.0.0.0"))


def _resolve_image_model_conf(settings: dict) -> tuple[str, str, str, str, int]:
    """显式解析生图模型配置，不静默猜测未开启复用的端点。"""
    fe = settings.get("figure_enhance") or {}
    provider = str(fe.get("image_provider") or "openai_edits").strip()
    model = str(fe.get("image_model") or "").strip()
    timeout = int(fe.get("timeout") or 180)
    reuse_oa = bool(fe.get("reuse_openai_auth", True))

    if provider == "gemini_image":
        if reuse_oa:
            ga = (settings.get("engines") or {}).get("gemini_api") or {}
            base_url = str(ga.get("base_url") or "https://generativelanguage.googleapis.com").strip()
            api_key = str(ga.get("api_key") or "").strip()
        else:
            base_url = str(fe.get("image_base_url") or "").strip()
            api_key = str(fe.get("image_api_key") or "").strip()
        if not model:
            raise EngineError("尚未填写生图模型名称（如 gemini-2.5-flash-image），请前往「引擎定时 → 题目配图 AI 重绘」配置")
        if not base_url:
            raise EngineError("尚未填写独立生图 API 地址（Base URL），请前往「引擎定时 → 题目配图 AI 重绘」配置")
        if not api_key:
            raise EngineError("尚未填写 Gemini 生图 API Key，请前往「引擎定时 → 题目配图 AI 重绘」配置")
        return provider, base_url.rstrip("/"), api_key, model, timeout

    # openai_edits / openai_chat_image
    if reuse_oa:
        oa = (settings.get("engines") or {}).get("openai_compat") or {}
        base_url = str(oa.get("base_url") or "").strip()
        api_key = str(oa.get("api_key") or "").strip()
    else:
        base_url = str(fe.get("image_base_url") or "").strip()
        api_key = str(fe.get("image_api_key") or "").strip()

    if not model:
        raise EngineError("尚未填写生图模型名称（如 gpt-image-1、gemini-2.5-flash-image），请前往「引擎定时 → 题目配图 AI 重绘」配置")
    if not base_url:
        raise EngineError("尚未填写生图 API 地址（Base URL），请前往「引擎定时 → 题目配图 AI 重绘」配置")
    if not api_key and not _is_local_url(base_url):
        raise EngineError("尚未填写生图 API Key，请前往「引擎定时 → 题目配图 AI 重绘」配置")
    return provider, base_url.rstrip("/"), api_key, model, timeout


def _extract_image_bytes_from_chat(rj: dict, timeout: int) -> bytes:
    """兼容主流 OpenAI 中转站 /chat/completions 生图返回格式。"""
    choices = rj.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices else {}

    # 1. OpenRouter / 部分中转站 message.images 列表
    for img_obj in msg.get("images") or []:
        url = ""
        if isinstance(img_obj, dict):
            url = (img_obj.get("image_url") or {}).get("url") or img_obj.get("url") or ""
            if img_obj.get("b64_json"):
                return base64.b64decode(img_obj["b64_json"])
        if url.startswith("data:image/"):
            _, b64 = url.split(",", 1)
            return base64.b64decode(b64)
        if url.startswith(("http://", "https://")):
            return _download_public_image(url, timeout=timeout)

    # 2. content 数组或字符串（data:image base64 或 markdown 图片链接）
    content = msg.get("content")
    texts: list[str] = []
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "image_url":
                u = (part.get("image_url") or {}).get("url") or ""
                if u.startswith("data:image/"):
                    return base64.b64decode(u.split(",", 1)[1])
                if u.startswith(("http://", "https://")):
                    return _download_public_image(u, timeout=timeout)
            elif part.get("type") == "text":
                texts.append(str(part.get("text") or ""))
    elif isinstance(content, str):
        texts.append(content)

    joined = "\n".join(texts)
    m_b64 = re.search(r"data:image/[a-zA-Z0-9.+-]+;base64,([A-Za-z0-9+/=\s]+)", joined)
    if m_b64:
        return base64.b64decode(re.sub(r"\s+", "", m_b64.group(1)))
    m_md = re.search(r"!\[[^\]]*\]\((https?://[^)\s]+)\)", joined)
    if m_md:
        return _download_public_image(m_md.group(1), timeout=timeout)
    m_url = re.search(r"(https?://\S+\.(?:png|jpg|jpeg|webp)(?:\?\S*)?)", joined, re.I)
    if m_url:
        return _download_public_image(m_url.group(1), timeout=timeout)

    raise EngineError(f"生图模型未返回有效图片数据：{joined[:220]}")


def enhance_ai_image(
    src: Path,
    dst: Path,
    stem_text: str,
    subject: str = "数学",
    instruction: str = "",
) -> dict:
    """调用独立配置的生图/图生图 API 重绘高清配图。"""
    t0 = time.time()
    s = load_settings()
    provider, base_url, api_key, model, timeout = _resolve_image_model_conf(s)

    extra = f"老师补充要求：{instruction.strip()}" if (instruction or "").strip() else ""
    prompt = _IMAGE_EDIT_PROMPT.format(
        subject=subject or "数学",
        stem_text=(stem_text or "（按原图还原清晰题图）")[:1500],
        extra_instruction=extra,
    )

    mime = mimetypes.guess_type(src.name)[0] or "image/png"
    raw_src = src.read_bytes()
    usage: dict = {}

    if provider == "openai_edits":
        url = f"{base_url}/images/edits"
        r = httpx.post(
            url,
            headers={"Authorization": f"Bearer {api_key or 'ollama'}"},
            data={"model": model, "prompt": prompt},
            files={"image": (src.name, raw_src, mime)},
            timeout=timeout,
        )
        if r.status_code != 200:
            raise EngineError(f"生图 API ({provider}) 返回 {r.status_code}：{r.text[:300]}")
        rj = r.json()
        data_list = rj.get("data") or []
        if not data_list:
            raise EngineError(f"生图 API 未返回图片列表：{r.text[:240]}")
        first = data_list[0]
        if first.get("b64_json"):
            img_bytes = base64.b64decode(first["b64_json"])
        elif first.get("url"):
            img_bytes = _download_public_image(first["url"], timeout=min(timeout, 90))
        else:
            raise EngineError(f"生图 API 返回项不含 b64_json 或 url：{str(first)[:200]}")
        usage = rj.get("usage") or {}

    elif provider == "openai_chat_image":
        url = f"{base_url}/chat/completions"
        b64_src = base64.b64encode(raw_src).decode()
        body = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64_src}"}},
                    ],
                }
            ],
        }
        r = httpx.post(
            url,
            headers={"Authorization": f"Bearer {api_key or 'ollama'}"},
            json=body,
            timeout=timeout,
        )
        if r.status_code != 200:
            raise EngineError(f"生图 API ({provider}) 返回 {r.status_code}：{r.text[:300]}")
        rj = r.json()
        img_bytes = _extract_image_bytes_from_chat(rj, timeout=min(timeout, 90))
        usage = rj.get("usage") or {}

    elif provider == "gemini_image":
        url = f"{base_url}/v1beta/models/{model}:generateContent"
        b64_src = base64.b64encode(raw_src).decode()
        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": mime, "data": b64_src}},
                    ],
                }
            ],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
        }
        r = httpx.post(url, params={"key": api_key}, json=body, timeout=timeout)
        if r.status_code != 200:
            raise EngineError(f"Gemini 生图 API 返回 {r.status_code}：{r.text[:300]}")
        rj = r.json()
        img_bytes = b""
        for cand in rj.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    img_bytes = base64.b64decode(inline["data"])
                    break
            if img_bytes:
                break
        if not img_bytes:
            raise EngineError(f"Gemini 生图 API 未返回图像数据：{r.text[:240]}")
        um = rj.get("usageMetadata") or {}
        usage = {
            "input_tokens": um.get("promptTokenCount"),
            "output_tokens": um.get("candidatesTokenCount"),
            "total_tokens": um.get("totalTokenCount"),
        }
    else:
        raise EngineError(f"不支持的生图协议：{provider}")

    out_w, out_h = _save_verified_png(img_bytes, dst)
    dur_ms = max(1, int((time.time() - t0) * 1000))
    return {
        "engine": f"figure:{provider}",
        "engine_label": f"AI 生图重绘 ({provider})",
        "model": model,
        "width": out_w,
        "height": out_h,
        "duration_ms": dur_ms,
        "summary": f"已由生图模型 {model} 重绘为高清配图",
        "usage": usage,
    }
