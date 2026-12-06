"""离线 SVG 统计图表生成器（参考 exam-paper-report 技能，零第三方依赖、色盲友好）。"""
from __future__ import annotations

import html
import math

COLORS = ("#276dcc", "#62a3eb", "#f59e0b", "#10b981", "#7c3aed", "#ec4899", "#64748b")


def _clean_rows(rows: list[tuple[str, float]]) -> list[tuple[str, float]]:
    out = []
    for label, val in rows:
        try:
            v = float(val)
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and v > 0:
            out.append((str(label), v))
    return out


def donut_svg(rows: list[tuple[str, float]], title: str = "分布", unit: str = "题") -> str:
    rows = _clean_rows(rows)
    if not rows:
        return ""
    total = sum(v for _, v in rows)
    circumference = 2 * math.pi * 62
    offset = 0.0
    arcs = []
    legend = []
    height = max(175, 36 + 26 * len(rows))
    for i, (label, value) in enumerate(rows):
        color = COLORS[i % len(COLORS)]
        length = circumference * value / total
        arcs.append(
            f'<circle cx="88" cy="88" r="62" fill="none" stroke="{color}" stroke-width="22" '
            f'stroke-dasharray="{length:.3f} {circumference - length:.3f}" stroke-dashoffset="{-offset:.3f}"/>'
        )
        offset += length
        legend.append(
            f'<rect x="188" y="{24 + i * 26}" width="10" height="10" rx="3" fill="{color}"/>'
            f'<text x="206" y="{33 + i * 26}" font-size="12.5" fill="#29435e">'
            f"{html.escape(label)}：{value:g}{html.escape(unit)}（{value / total:.0%}）</text>"
        )
    desc = "；".join(f"{l}: {v:g}{unit}" for l, v in rows)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 470 {height}" role="img" '
        f'aria-label="{html.escape(title + "：" + desc, quote=True)}">'
        f"<title>{html.escape(title)}</title>"
        f'<g transform="rotate(-90 88 88)">{"".join(arcs)}</g>'
        f'<text x="88" y="85" text-anchor="middle" font-size="22" font-weight="700" fill="#173b68">{total:g}</text>'
        f'<text x="88" y="106" text-anchor="middle" font-size="11.5" fill="#617994">总计（{html.escape(unit)}）</text>'
        f'{"".join(legend)}</svg>'
    )


def bars_svg(rows: list[tuple[str, float]], title: str = "分布", unit: str = "题") -> str:
    rows = _clean_rows(rows)
    if not rows:
        return ""
    maximum = max(v for _, v in rows)
    height = 24 + 32 * len(rows)
    parts = []
    for i, (label, value) in enumerate(rows):
        y = 10 + 32 * i
        width = 210 * value / maximum
        short = label if len(label) <= 10 else label[:9] + "…"
        parts.append(
            f'<text x="0" y="{y + 13}" font-size="12.5" fill="#29435e">{html.escape(short)}</text>'
            f'<rect x="135" y="{y + 1}" width="210" height="14" rx="7" fill="#eaf1fa"/>'
            f'<rect x="135" y="{y + 1}" width="{width:.2f}" height="14" rx="7" fill="{COLORS[i % len(COLORS)]}"/>'
            f'<text x="355" y="{y + 13}" font-size="12.5" font-weight="600" fill="#234e83">{value:g}{html.escape(unit)}</text>'
        )
    desc = "；".join(f"{l}: {v:g}{unit}" for l, v in rows)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 430 {height}" role="img" '
        f'aria-label="{html.escape(title + "：" + desc, quote=True)}">'
        f"<title>{html.escape(title)}</title>{''.join(parts)}</svg>"
    )
