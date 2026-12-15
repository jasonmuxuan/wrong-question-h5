"""PDF 探测、渲染、裁剪与图片规范化工具。"""
from __future__ import annotations

import hashlib
import functools
import io
import threading
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from .config import FILES_DIR

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
MAX_SIDE = 2600


_pdf_lock = threading.RLock()


def _one_at_a_time(fn):
    """PyMuPDF 不支持多线程同时使用，所有 PDF 操作排队执行。"""

    @functools.wraps(fn)
    def wrap(*a, **k):
        with _pdf_lock:
            return fn(*a, **k)

    return wrap


def rel(p: Path) -> str:
    return p.resolve().relative_to(FILES_DIR.resolve()).as_posix()


def abs_path(rel_path: str) -> Path:
    return FILES_DIR / rel_path


def file_url(rel_path: str | None) -> str | None:
    return f"/api/files/{rel_path}" if rel_path else None


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_image(src: Path | bytes, dst: Path) -> tuple[int, int]:
    """按 EXIF 摆正、转 RGB、限制最大边长并保存。"""
    im = Image.open(io.BytesIO(src) if isinstance(src, bytes) else src)
    im = ImageOps.exif_transpose(im)
    if im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    if max(im.size) > MAX_SIDE:
        im.thumbnail((MAX_SIDE, MAX_SIDE))
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.suffix.lower() in (".jpg", ".jpeg"):
        im.convert("RGB").save(dst, quality=88)
    else:
        im.save(dst, optimize=True)
    return im.size


@_one_at_a_time
def pdf_page_count(p: Path) -> int:
    with pymupdf.open(p) as doc:
        return doc.page_count


@_one_at_a_time
def render_pdf_page(pdf: Path, index0: int, dst: Path, dpi: int = 160) -> tuple[int, int]:
    with pymupdf.open(pdf) as doc:
        page = doc.load_page(index0)
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        dst.parent.mkdir(parents=True, exist_ok=True)
        pix.save(dst)
        return pix.width, pix.height


@_one_at_a_time
def probe_pdf(p: Path) -> dict:
    with pymupdf.open(p) as doc:
        n = doc.page_count
        sample = list(range(min(n, 12)))
        text_len = sum(len(doc.load_page(i).get_text("text").strip()) for i in sample)
        toc = doc.get_toc(simple=True)
    return {
        "page_count": n,
        "has_text_layer": text_len > 50 * max(1, len(sample)) // 4,
        "outline": toc,
    }


@_one_at_a_time
def page_text(pdf: Path, index0: int) -> str:
    with pymupdf.open(pdf) as doc:
        return doc.load_page(index0).get_text("text")


def rotate_image(p: Path, degrees: int) -> tuple[int, int]:
    """顺时针旋转 degrees 度并覆盖保存。"""
    im = Image.open(p)
    im = im.rotate(-degrees, expand=True)
    im.save(p)
    return im.size


def crop_bbox(src: Path, bbox: list[float], dst: Path, pad: int = 10) -> tuple[int, int]:
    """bbox 为相对整页 0~1000 的 [x0,y0,x1,y1]。"""
    im = Image.open(src)
    w, h = im.size
    x0, y0, x1, y1 = [max(0.0, min(1000.0, float(v))) for v in bbox]
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    box = (
        max(0, int(x0 / 1000 * w) - pad),
        max(0, int(y0 / 1000 * h) - pad),
        min(w, int(x1 / 1000 * w) + pad),
        min(h, int(y1 / 1000 * h) + pad),
    )
    if box[2] - box[0] < 10 or box[3] - box[1] < 10:
        box = (0, 0, w, h)
    out = im.crop(box)
    dst.parent.mkdir(parents=True, exist_ok=True)
    out.save(dst)
    return out.size


def make_test_pdf(pages: list[list[str]], dst: Path) -> Path:
    """测试与演示用：生成包含中文题目文本的 PDF。"""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page(width=595, height=842)
        y = 60
        for line in lines:
            page.insert_text((50, y), line, fontsize=13, fontname="china-s")
            y += 30
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dst)
    return dst
