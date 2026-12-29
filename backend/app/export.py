"""组合讲义导出：1) A4 自包含上课讲义 HTML；2) 讲义编辑器 .gddoc.md 协议文件。"""
from __future__ import annotations

import base64
import html
import json
import mimetypes
import re
from collections import defaultdict

from . import pdfutil
from .mathfmt import katex_html_assets, render, split_options, to_gddoc_html

CSS = """
:root{--ink:#0f172a;--muted:#64748b;--border:#e2e8f0;--brand:#2563eb;--brand-soft:#eff6ff;--amber:#b45309;--amber-soft:#fffbeb;--green:#15803d;--green-soft:#f0fdf4}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;background:#f1f5f9;color:var(--ink);line-height:1.7;font-size:14.5px}
.m{font-family:"Times New Roman","STIXGeneral",Georgia,serif;font-size:1.05em}
.frac{display:inline-flex;flex-direction:column;align-items:center;vertical-align:middle;margin:0 2px;font-size:.9em;line-height:1.15}
.frac .num{border-bottom:1px solid currentColor;padding:0 3px 1px}.frac .den{padding:1px 3px 0}
.sqrt{display:inline-flex;align-items:baseline;white-space:nowrap}.sqrt-sym{font-size:1.12em;margin-right:-1px}
.sqrt-body{border-top:1px solid currentColor;padding:0 2px;display:inline-block;line-height:1.2}
.toolbar{position:sticky;top:0;z-index:10;display:flex;justify-content:space-between;align-items:center;gap:8px;max-width:210mm;margin:0 auto;padding:10px 14px;background:rgba(241,245,249,.92);backdrop-filter:blur(8px)}
.toolbar .btns{display:flex;gap:8px;flex-wrap:wrap}
.toolbar button{border:1px solid #cbd5e1;background:#fff;color:#334155;padding:6px 12px;border-radius:8px;font-size:12.5px;cursor:pointer;font-weight:600}
.toolbar button.pri{background:var(--brand);border-color:var(--brand);color:#fff}
.paper{max-width:210mm;margin:0 auto 40px;background:#fff;padding:15mm 14mm;border-radius:12px;box-shadow:0 2px 14px rgba(15,23,42,.06)}
.header{text-align:center;border-bottom:2px solid #0f172a;padding-bottom:12px;margin-bottom:14px}
.header h1{margin:0 0 4px;font-size:21px}.sub{color:var(--muted);font-size:12.5px}
.stu-bar{margin-top:10px;display:flex;justify-content:center;gap:24px;font-size:13px;color:#334155;flex-wrap:wrap}
.sec-title{font-size:15.5px;font-weight:700;color:#1e3a8a;background:var(--brand-soft);padding:6px 12px;border-radius:8px;margin:20px 0 12px}
.unit{border:1px solid var(--border);border-radius:10px;padding:12px 15px;margin-bottom:14px;break-inside:avoid}
.unit-head{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:8px}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11.5px;font-weight:600}
.b-orig{background:#fef2f2;color:#b91c1c}.b-kp{background:var(--brand-soft);color:var(--brand)}
.b-err{background:var(--amber-soft);color:var(--amber)}.b-src{background:#f1f5f9;color:#475569}
.b-ai{background:#f5f3ff;color:#6d28d9}
.orig-box{background:#f8fafc;border-left:3px solid #94a3b8;padding:8px 12px;border-radius:6px;margin-bottom:8px}
.diag-box{background:var(--amber-soft);border:1px solid #fde68a;border-radius:8px;padding:8px 12px;margin-bottom:10px;font-size:13.2px}
.var-box{padding-top:6px}
.fig{margin-top:8px;text-align:center}.fig img{max-width:100%;max-height:240px;border:1px solid #e2e8f0;border-radius:6px}
.opts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px 14px;margin-top:6px;padding-left:8px}
.ans-box{display:none;margin-top:8px;padding:9px 12px;background:var(--green-soft);border:1px solid #bbf7d0;border-radius:8px;font-size:13.2px}
body.teacher-mode .ans-box{display:block}
body.hide-diag .diag-box{display:none}
body.hide-orig .orig-box{display:none}
.work-space{height:82px;border-bottom:1px dashed #e2e8f0;margin-top:6px}
body.teacher-mode .work-space{display:none}
@media print{
  @page{size:A4;margin:13mm 12mm}
  body{background:#fff;font-size:12.8px}.toolbar{display:none!important}
  .paper{box-shadow:none;margin:0;padding:0;max-width:none;border-radius:0}
  .sec-title,.badge,.diag-box,.ans-box{-webkit-print-color-adjust:exact;print-color-adjust:exact}
}
"""

JS = """
function toggleMode(btn){
  const t=document.body.classList.toggle('teacher-mode');
  btn.textContent=t?'当前：教师讲解版（点切学生版）':'当前：学生上课版（点切教师版）';
}
function toggleDiag(btn){
  const h=document.body.classList.toggle('hide-diag');
  btn.textContent=h?'显示错因点拨':'隐藏错因点拨';
}
function toggleOrig(btn){
  const h=document.body.classList.toggle('hide-orig');
  btn.textContent=h?'显示原错题':'隐藏原错题';
}
"""


def _img_b64(rel_path: str | None) -> str | None:
    if not rel_path:
        return None
    p = pdfutil.abs_path(rel_path)
    if not p.exists():
        return None
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def _group_items(items: list[dict], mode: str) -> list[tuple[str, list[dict]]]:
    buckets: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        if not it.get("included", True):
            continue
        w = it.get("wrong_item") or {}
        if mode == "by_student":
            key = w.get("student_name") or "未指定学生"
        elif mode == "by_knowledge":
            kps = w.get("knowledge_points") or []
            key = kps[0] if kps else "综合巩固"
        else:
            key = "本周错题与举一反三训练"
        buckets[key].append(it)
    return list(buckets.items())


def render_handout_html(handout: dict, items: list[dict], teacher_default: bool = False) -> str:
    groups = _group_items(items, handout.get("group_mode") or "by_knowledge")
    body_cls = "teacher-mode" if teacher_default else ""
    parts: list[str] = []
    q_idx = 0
    for sec_title, group in groups:
        parts.append(f'<div class="sec-title">{html.escape(sec_title)}（{len(group)} 组）</div>')
        for it in group:
            q_idx += 1
            w = it.get("wrong_item") or {}
            bq = it.get("book_question") or {}
            badges = []
            if w.get("student_name"):
                badges.append(f'<span class="badge b-src">{html.escape(w["student_name"])}</span>')
            for kp in (w.get("knowledge_points") or [])[:2]:
                badges.append(f'<span class="badge b-kp">{html.escape(kp)}</span>')
            for tg in (w.get("error_tags") or [])[:2]:
                badges.append(f'<span class="badge b-err">{html.escape(tg)}</span>')

            orig_html = ""
            if handout.get("include_original", 1):
                orig_img = _img_b64(w.get("crop_rel_path"))
                orig_stem = render(w.get("stem_text") or "")
                img_block = f'<div class="fig"><img src="{orig_img}" alt="原错题截图" /></div>' if orig_img else ""
                orig_html = f'<div class="orig-box"><span class="badge b-orig">原错题回放</span> {orig_stem}{img_block}</div>'

            diag_html = ""
            if handout.get("include_error_analysis", 1) and (w.get("error_analysis") or w.get("teach_tip")):
                tip = f'<br><b>讲解点拨：</b>{render(w.get("teach_tip"))}' if w.get("teach_tip") else ""
                diag_html = (
                    f'<div class="diag-box"><b>错因诊断：</b>{render(w.get("error_analysis") or "")}{tip}</div>'
                )

            origin = it.get("origin")
            if origin == "original_only":
                var_badge = '<span class="badge b-orig">原题重练</span>'
                var_stem = w.get("stem_text") or ""
                var_opts = w.get("options") or []
                var_fig = None
                var_ans = w.get("teach_tip") or ""
                var_ana = w.get("error_analysis") or ""
            else:
                if origin == "ai_variant":
                    var_badge = '<span class="badge b-ai">AI 举一反三变式（需复核）</span>'
                else:
                    src_txt = f"{bq.get('book_title') or '教辅'} P{bq.get('book_page') or bq.get('pdf_page') or '?'}"
                    var_badge = f'<span class="badge b-src">匹配教辅：{html.escape(src_txt)}</span>'
                var_stem = it.get("custom_stem") or bq.get("stem_text") or ""
                var_opts = it.get("custom_options") or bq.get("options") or []
                if not var_opts:
                    var_stem, var_opts = split_options(var_stem)
                var_fig = _img_b64(bq.get("figure_rel_path") or bq.get("crop_rel_path"))
                var_ans = it.get("custom_answer") or bq.get("answer_text") or ""
                var_ana = it.get("custom_analysis") or bq.get("analysis_text") or ""

            opts_html = ""
            if var_opts:
                opts_html = '<div class="opts">' + "".join(f"<div>{render(o)}</div>" for o in var_opts) + "</div>"
            fig_html = f'<div class="fig"><img src="{var_fig}" alt="变式题配图" /></div>' if var_fig else ""
            ans_html = ""
            if var_ans or var_ana:
                ans_html = (
                    '<div class="ans-box">'
                    + (f"<div><b>参考答案：</b>{render(var_ans)}</div>" if var_ans else "")
                    + (f"<div><b>思路解析：</b>{render(var_ana)}</div>" if var_ana else "")
                    + "</div>"
                )

            parts.append(
                f"""<div class="unit">
  <div class="unit-head"><strong>第 {q_idx} 组</strong> {' '.join(badges)} {var_badge}</div>
  {orig_html}
  {diag_html}
  <div class="var-box"><strong>举一反三：</strong>{render(var_stem)}{opts_html}{fig_html}</div>
  <div class="work-space"></div>
  {ans_html}
</div>"""
            )

    title = html.escape(handout.get("title") or "本周错题精讲与举一反三")
    subtitle = html.escape(handout.get("subtitle") or "由三端错题周集工作台自动组合排版")
    body_html = "".join(parts)
    katex_css, katex_js = katex_html_assets(body_html)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{title}</title>
<style>{CSS}</style>
{katex_css}
</head>
<body class="{body_cls}">
<div class="toolbar">
  <div style="font-size:12.5px;color:#475569">共 {q_idx} 组错题与变式</div>
  <div class="btns">
    <button onclick="toggleMode(this)">{'当前：教师讲解版（点切学生版）' if teacher_default else '当前：学生上课版（点切教师版）'}</button>
    <button onclick="toggleDiag(this)">隐藏错因点拨</button>
    <button onclick="toggleOrig(this)">隐藏原错题</button>
    <button class="pri" onclick="wqhPrint()">打印 / 导出 PDF</button>
  </div>
</div>
<div class="paper">
  <div class="header">
    <h1>{title}</h1>
    <div class="sub">{subtitle}</div>
    <div class="stu-bar"><span>姓名：______________</span><span>班级：______________</span><span>日期：______________</span></div>
  </div>
  {body_html}
</div>
<script>{JS}</script>
{katex_js}
</body>
</html>"""


def _qcat(qtype: str) -> str:
    if "选择" in (qtype or ""):
        return "choice"
    if "填空" in (qtype or ""):
        return "fill"
    if "判断" in (qtype or ""):
        return "judge"
    return "shortAnswer"


def _parse_opts_for_gddoc(opts: list[str]) -> list[dict]:
    parsed = []
    for idx, o in enumerate(opts):
        m = re.match(r"^\s*([A-H])[\.．、\s]+(.*)$", o)
        label = m.group(1) if m else chr(65 + idx)
        txt = m.group(2) if m else o
        parsed.append({"label": label, "text": to_gddoc_html(txt).removeprefix("<p>").removesuffix("</p>")})
    return parsed


WRONG_PRINT_CSS = CSS + """
.stu-filter{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.stu-chip{border:1px solid #cbd5e1;background:#fff;color:#334155;padding:4px 10px;border-radius:999px;font-size:12px;cursor:pointer;font-weight:600}
.stu-chip.active{background:var(--brand);border-color:var(--brand);color:#fff}
.stu-header{border-bottom:2px solid #1e3a8a;padding-bottom:8px;margin-bottom:14px;display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:8px}
.stu-header h2{margin:0;font-size:18px;color:#1e3a8a}
.stu-header .meta{font-size:12.5px;color:#475569}
.q-stem{font-size:14.5px;line-height:1.75;color:var(--ink)}
body.hide-img .orig-fig{display:none}
.orig-fig{margin-top:8px;text-align:left}.orig-fig img{max-width:100%;max-height:240px;border:1px solid #e2e8f0;border-radius:6px;background:#fff}
@media print{
  body.split-student .stu-section + .stu-section{page-break-before:always;break-before:page}
  .stu-header{-webkit-print-color-adjust:exact;print-color-adjust:exact}
}
"""

WRONG_PRINT_JS = """
function toggleMode(btn){
  const t=document.body.classList.toggle('teacher-mode');
  btn.textContent=t?'当前：教师解析版（点切学生版）':'当前：学生重练版（点切教师版）';
}
function toggleDiag(btn){
  const h=document.body.classList.toggle('hide-diag');
  btn.textContent=h?'显示错因诊断':'隐藏错因诊断';
}
function toggleImg(btn){
  const h=document.body.classList.toggle('hide-img');
  btn.textContent=h?'显示原题截图':'隐藏原题截图';
}
function toggleSplit(btn){
  const s=document.body.classList.toggle('split-student');
  btn.textContent=s?'按人分页打印：开':'按人分页打印：关';
}
function filterStu(btn, stu){
  document.querySelectorAll('.stu-chip').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.unit[data-student]').forEach(el=>{
    el.style.display=(stu==='__ALL__'||el.dataset.student===stu)?'':'none';
  });
  document.querySelectorAll('.stu-section[data-section-student]').forEach(sec=>{
    if(stu==='__ALL__'){sec.style.display='';return;}
    const anyVisible=[...sec.querySelectorAll('.unit[data-student]')].some(u=>u.style.display!=='none');
    sec.style.display=anyVisible?'':'none';
  });
}
"""


def render_wrong_items_html(
    cycle: dict,
    wrongs: list[dict],
    group_mode: str = "by_student",
    teacher_default: bool = False,
    student_title: str = "",
) -> str:
    """将当前周期已结构化的错题重新排版为 A4 自包含 HTML（可直接浏览器打印/导出 PDF）。"""
    if group_mode not in ("by_student", "by_knowledge", "flat"):
        group_mode = "by_student"

    buckets: dict[str, list[dict]] = defaultdict(list)
    stu_names: list[str] = []
    for w in wrongs:
        stu = (w.get("student_name") or "").strip() or "未指定学生"
        if stu not in stu_names:
            stu_names.append(stu)
        if group_mode == "by_student":
            key = stu
        elif group_mode == "by_knowledge":
            kps = w.get("knowledge_points") or []
            key = kps[0] if kps else "综合巩固"
        else:
            key = "错题重练汇总"
        buckets[key].append(w)

    body_classes = ["split-student"] if group_mode == "by_student" else []
    if teacher_default:
        body_classes.append("teacher-mode")
    else:
        body_classes.append("hide-diag")

    sections_html: list[str] = []
    global_idx = 0
    for sec_key, group in buckets.items():
        cards: list[str] = []
        local_idx = 0
        for w in group:
            global_idx += 1
            local_idx += 1
            num = local_idx if group_mode == "by_student" else global_idx
            stu = (w.get("student_name") or "").strip() or "未指定学生"
            badges = [f'<span class="badge b-src">{html.escape(stu)}</span>']
            if w.get("qtype"):
                badges.append(f'<span class="badge b-orig">{html.escape(w["qtype"])}</span>')
            for kp in (w.get("knowledge_points") or [])[:3]:
                badges.append(f'<span class="badge b-kp">{html.escape(kp)}</span>')
            for tg in (w.get("error_tags") or [])[:3]:
                badges.append(f'<span class="badge b-err">{html.escape(tg)}</span>')

            stem = w.get("stem_text") or ""
            opts = w.get("options") or []
            if not opts:
                stem, opts = split_options(stem)
            opts_html = ""
            if opts:
                opts_html = '<div class="opts">' + "".join(f"<div>{render(o)}</div>" for o in opts) + "</div>"

            fig_b64 = _img_b64(w.get("figure_rel_path"))
            crop_b64 = _img_b64(w.get("crop_rel_path"))
            fig_html = f'<div class="fig"><img src="{fig_b64}" alt="题目配图" /></div>' if fig_b64 else ""
            crop_html = f'<div class="orig-fig"><div style="font-size:11.5px;color:#64748b;margin-bottom:3px">原题截图对照：</div><img src="{crop_b64}" alt="原错题截图" /></div>' if crop_b64 else ""

            diag_parts = []
            if w.get("handwritten_summary"):
                diag_parts.append(f"<div><b>手写痕迹：</b>{render(w['handwritten_summary'])}</div>")
            if w.get("error_analysis"):
                diag_parts.append(f"<div><b>错因诊断：</b>{render(w['error_analysis'])}</div>")
            if w.get("teach_tip"):
                diag_parts.append(f"<div><b>讲解点拨：</b>{render(w['teach_tip'])}</div>")
            diag_html = f'<div class="diag-box">{"".join(diag_parts)}</div>' if diag_parts else ""

            ans_parts = []
            if w.get("correct_answer"):
                ans_parts.append(f"<div><b>参考答案：</b>{render(w['correct_answer'])}</div>")
            if w.get("solution_analysis"):
                ans_parts.append(f"<div><b>解题解析：</b>{render(w['solution_analysis'])}</div>")
            ans_html = f'<div class="ans-box">{"".join(ans_parts)}</div>' if ans_parts else ""

            cards.append(
                f"""<div class="unit" data-student="{html.escape(stu)}">
  <div class="unit-head"><strong>第 {num} 题</strong> {' '.join(badges)}</div>
  <div class="q-stem">{render(stem)}{opts_html}{fig_html}</div>
  {crop_html}
  {diag_html}
  <div class="work-space"></div>
  {ans_html}
</div>"""
            )

        if group_mode == "by_student":
            sec_head = (
                f'<div class="stu-header">'
                f'<h2>{html.escape(sec_key)} · 错题重练卷</h2>'
                f'<div class="meta">共 {len(group)} 题 ｜ 日期：__________ ｜ 订正签字：__________</div>'
                f"</div>"
            )
        else:
            sec_head = f'<div class="sec-title">{html.escape(sec_key)}（{len(group)} 题）</div>'
        sections_html.append(
            f'<div class="stu-section" data-section-student="{html.escape(sec_key)}">{sec_head}{"".join(cards)}</div>'
        )

    cls_name = html.escape(cycle.get("class_name") or "")
    cyc_title = html.escape(cycle.get("title") or "本周错题")
    subject = html.escape(cycle.get("subject") or "")
    page_title = f"{html.escape(student_title)} · " if student_title else ""
    page_title += f"{cls_name + ' · ' if cls_name else ''}{cyc_title}（错题重排）"
    stu_chips = ""
    if len(stu_names) > 1:
        chips = [f'<button class="stu-chip active" onclick="filterStu(this, \'__ALL__\')">全部（{len(wrongs)}题）</button>']
        for sn in stu_names:
            cnt = sum(1 for w in wrongs if ((w.get("student_name") or "").strip() or "未指定学生") == sn)
            chips.append(
                f'<button class="stu-chip" onclick="filterStu(this, \'{html.escape(sn, quote=True)}\')">{html.escape(sn)}（{cnt}题）</button>'
            )
        stu_chips = f'<div class="stu-filter">{"".join(chips)}</div>'

    split_btn = (
        '<button onclick="toggleSplit(this)">按人分页打印：开</button>'
        if group_mode == "by_student" and len(stu_names) > 1
        else ""
    )

    body_html = "".join(sections_html) if sections_html else '<div style="text-align:center;color:#64748b;padding:40px">暂无已结构化错题</div>'
    katex_css, katex_js = katex_html_assets(body_html)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{page_title}</title>
<style>{WRONG_PRINT_CSS}</style>
{katex_css}
</head>
<body class="{' '.join(body_classes)}">
<div class="toolbar" style="flex-wrap:wrap">
  <div style="font-size:12.5px;color:#334155;font-weight:600">共 {len(wrongs)} 道错题 · {len(stu_names)} 位学生</div>
  <div class="btns">
    <button onclick="toggleMode(this)">{'当前：教师解析版（点切学生版）' if teacher_default else '当前：学生重练版（点切教师版）'}</button>
    <button onclick="toggleDiag(this)">{'隐藏错因诊断' if teacher_default else '显示错因诊断'}</button>
    <button onclick="toggleImg(this)">隐藏原题截图</button>
    {split_btn}
    <button class="pri" onclick="wqhPrint()">打印 / 导出 PDF</button>
  </div>
  {stu_chips}
</div>
<div class="paper">
  <div class="header">
    <h1>{page_title}</h1>
    <div class="sub">学科：{subject or '综合'} ｜ 重排错题共 {len(wrongs)} 题 ｜ 点击右上角「打印 / 导出 PDF」可另存为 A4 PDF</div>
    <div class="stu-bar"><span>姓名：{html.escape(student_title) if student_title else '______________'}</span><span>班级：{cls_name or '______________'}</span><span>日期：______________</span></div>
  </div>
  {body_html}
</div>
<script>{WRONG_PRINT_JS}</script>
{katex_js}
</body>
</html>"""


def render_gddoc_md(handout: dict, items: list[dict]) -> str:
    """严格按 gddoc-md-writer 协议导出，可直接导入讲义编辑器。"""
    title = (handout.get("title") or "本周错题精讲与举一反三").replace("\n", " ")
    subtitle = (handout.get("subtitle") or "周错题举一反三上课版").replace("\n", " ")
    lines = [
        "---",
        "format: book-structuring/gddoc-md",
        "version: 1",
        f"title: {title}",
        "---",
        "",
        f'<gd-heading preset="lecture-bar" lecture="本周错题讲评" title="{html.escape(title, quote=True)}" />',
        "",
        f"> {subtitle}",
        "",
    ]

    groups = _group_items(items, handout.get("group_mode") or "by_knowledge")
    serial = 0
    for sec_title, group in groups:
        lines.append(f'<gd-heading preset="type-tag" heading="2" label="专题" title="{html.escape(sec_title, quote=True)}" />')
        lines.append("")
        for it in group:
            serial += 1
            w = it.get("wrong_item") or {}
            bq = it.get("book_question") or {}
            tags = "、".join(w.get("error_tags") or ["思路卡壳"])
            diag = w.get("error_analysis") or ""
            tip = w.get("teach_tip") or ""

            if handout.get("include_error_analysis", 1):
                lines.extend(
                    [
                        f'<gd-box preset="semantic-amber" title="第 {serial} 组 · 错因点拨（{tags}）">',
                        "",
                        f"- **原错题**：{w.get('stem_text') or ''}",
                        f"- **错因诊断**：{diag}",
                        *( [f"- **讲解要点**：{tip}"] if tip else [] ),
                        "",
                        "</gd-box>",
                        "",
                    ]
                )

            origin = it.get("origin")
            if origin == "original_only":
                stem = w.get("stem_text") or ""
                qtype = w.get("qtype") or "解答题"
                opts = w.get("options") or []
                ans = w.get("teach_tip") or ""
                ana = diag
            else:
                stem = it.get("custom_stem") or bq.get("stem_text") or ""
                qtype = bq.get("qtype") or w.get("qtype") or "解答题"
                opts = it.get("custom_options") or bq.get("options") or []
                if not opts:
                    stem, opts = split_options(stem)
                ans = it.get("custom_answer") or bq.get("answer_text") or ""
                ana = it.get("custom_analysis") or bq.get("analysis_text") or ""

            cat = _qcat(qtype)
            card = {
                "questionCategory": cat,
                "questionType": qtype,
                "stem": to_gddoc_html(stem),
                "difficultyLevel": "中等",
                "options": _parse_opts_for_gddoc(opts) if cat == "choice" else [],
                "answer": ([o["label"] for o in _parse_opts_for_gddoc(opts)[:1]] if cat == "choice" else to_gddoc_html(ans)),
                "explanation": to_gddoc_html(ana),
                "knowledgePoints": w.get("knowledge_points") or [],
                "subQuestions": [],
            }
            lines.extend(
                [
                    f'<gd-question serial="{serial}" variant="full">',
                    "",
                    "```json",
                    json.dumps(card, ensure_ascii=False, indent=2),
                    "```",
                    "",
                    "</gd-question>",
                    "",
                ]
            )
    return "\n".join(lines)
