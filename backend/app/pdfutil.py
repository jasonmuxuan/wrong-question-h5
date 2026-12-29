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


@_one_at_a_time
def extract_page_layout(pdf: Path, index0: int, max_chars: int = 3500) -> dict:
    """提取单页精确物理版面（0~1000 坐标）：自动甄别双层扫描 OCR 伪文字层并熔断。"""
    from .layout_grounding import sort_blocks_reading_order

    with pymupdf.open(pdf) as doc:
        page = doc.load_page(index0)
        pw = float(page.rect.width or 1.0)
        ph = float(page.rect.height or 1.0)
        page_area = max(1.0, pw * ph)

        # 1) 检查页内位图，判定是否为“整页扫描大图 + OCR 隐藏文字层”
        is_scanned_ocr = False
        figure_regions: list[list[float]] = []
        seen_rects: set[tuple[int, int, int, int]] = set()
        for img_info in page.get_images(full=True):
            xref = img_info[0]
            try:
                rects = page.get_image_rects(xref)
            except Exception:
                rects = []
            for r in rects:
                if r.is_empty or r.width < 12 or r.height < 12:
                    continue
                area_ratio = (r.width * r.height) / page_area
                if area_ratio > 0.65:
                    is_scanned_ocr = True
                    continue
                if r.width < 20 or r.height < 20:
                    continue
                nb = [
                    round(max(0.0, min(1000.0, r.x0 / pw * 1000.0)), 1),
                    round(max(0.0, min(1000.0, r.y0 / ph * 1000.0)), 1),
                    round(max(0.0, min(1000.0, r.x1 / pw * 1000.0)), 1),
                    round(max(0.0, min(1000.0, r.y1 / ph * 1000.0)), 1),
                ]
                key = (int(nb[0]), int(nb[1]), int(nb[2]), int(nb[3]))
                if nb[2] > nb[0] and nb[3] > nb[1] and key not in seen_rects:
                    seen_rects.add(key)
                    figure_regions.append(nb)

        if is_scanned_ocr:
            return {
                "is_scanned_ocr": True,
                "blocks": [],
                "figure_regions": [],
                "body_font_size": 0.0,
                "reading_text": "",
                "two_col": False,
            }

        # 2) 提取行级文本块与字号（过滤页眉页脚区域 y<35 或 y>965 的纯页码）
        raw_dict = page.get_text("dict")
        blocks: list[dict] = []
        font_sizes: list[float] = []
        for blk in raw_dict.get("blocks", []):
            if blk.get("type") != 0:
                continue
            for line in blk.get("lines", []):
                spans = line.get("spans") or []
                txt = "".join(str(sp.get("text") or "") for sp in spans).strip()
                if not txt:
                    continue
                bx0, by0, bx1, by1 = line.get("bbox") or (0, 0, 0, 0)
                nb = [
                    round(max(0.0, min(1000.0, bx0 / pw * 1000.0)), 1),
                    round(max(0.0, min(1000.0, by0 / ph * 1000.0)), 1),
                    round(max(0.0, min(1000.0, bx1 / pw * 1000.0)), 1),
                    round(max(0.0, min(1000.0, by1 / ph * 1000.0)), 1),
                ]
                if nb[2] <= nb[0] or nb[3] <= nb[1]:
                    continue
                # 跳过页眉/页脚页码
                if (nb[3] < 40 or nb[1] > 955) and len(txt) <= 18:
                    continue
                fs = max((float(sp.get("size") or 0.0) for sp in spans), default=0.0)
                if fs > 0:
                    font_sizes.append(fs)
                blocks.append({"text": txt, "bbox": nb, "font_size": round(fs, 2), "type": "text"})

        if not blocks:
            return {
                "is_scanned_ocr": True,
                "blocks": [],
                "figure_regions": figure_regions,
                "body_font_size": 0.0,
                "reading_text": "",
                "two_col": False,
            }

        font_sizes.sort()
        body_fs = font_sizes[len(font_sizes) // 2] if font_sizes else 0.0

        # 3) 提取非退化矢量图形聚集区（排除细分割线 <3pt 与整页大框）
        try:
            draw_rects: list[list[float]] = []
            for d in page.get_drawings():
                r = d.get("rect")
                if not r or r.is_empty:
                    continue
                if r.width < 3 or r.height < 3:
                    continue
                if (r.width * r.height) / page_area > 0.55:
                    continue
                nb = [
                    round(max(0.0, min(1000.0, r.x0 / pw * 1000.0)), 1),
                    round(max(0.0, min(1000.0, r.y0 / ph * 1000.0)), 1),
                    round(max(0.0, min(1000.0, r.x1 / pw * 1000.0)), 1),
                    round(max(0.0, min(1000.0, r.y1 / ph * 1000.0)), 1),
                ]
                draw_rects.append(nb)
            # 将紧邻矢量图元聚类为几何/坐标系图形块，仅保留包含 >=4 条矢量路径且足够大的集群（过滤单矩形底纹框）
            clusters: list[tuple[list[float], int]] = []
            for dr in draw_rects:
                merged = False
                for idx_c, (cb, cnt) in enumerate(clusters):
                    if dr[0] <= cb[2] + 18 and dr[2] >= cb[0] - 18 and dr[1] <= cb[3] + 18 and dr[3] >= cb[1] - 18:
                        clusters[idx_c] = (
                            [min(cb[0], dr[0]), min(cb[1], dr[1]), max(cb[2], dr[2]), max(cb[3], dr[3])],
                            cnt + 1,
                        )
                        merged = True
                        break
                if not merged:
                    clusters.append((list(dr), 1))
            for cb, cnt in clusters:
                cw, ch = cb[2] - cb[0], cb[3] - cb[1]
                if cnt >= 4 and cw >= 45 and ch >= 40 and (cw * ch) / 1_000_000.0 <= 0.45:
                    figure_regions.append([round(v, 1) for v in cb])
        except Exception:
            pass

        ordered, two_col = sort_blocks_reading_order(blocks)
        reading_text = "\n".join(b["text"] for b in ordered)[:max_chars]
        return {
            "is_scanned_ocr": False,
            "blocks": ordered,
            "figure_regions": figure_regions,
            "body_font_size": body_fs,
            "reading_text": reading_text,
            "two_col": two_col,
        }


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
