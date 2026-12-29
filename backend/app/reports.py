"""错题分析报告（homework-grading-and-practice）与出卷/命题者视角报告（exam-paper-report + exam-setter-analysis）。"""
from __future__ import annotations

import base64
import html
import json
import mimetypes
from collections import Counter, defaultdict

from . import charts, pdfutil
from .mathfmt import katex_html_assets, render, split_options


def _img_b64(rel_path: str | None) -> str | None:
    if not rel_path:
        return None
    p = pdfutil.abs_path(rel_path)
    if not p.exists():
        return None
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def _diff_label(d: int | None) -> str:
    d = d or 3
    if d <= 2:
        return "基础"
    if d == 3:
        return "中等"
    return "提高"


def _origin_label(origin: str) -> str:
    return {
        "book_match": "教辅自动匹配",
        "manual_search": "教师搜题选定",
        "ai_variant": "AI 举一反三变式",
        "original_only": "原错题重练",
    }.get(origin, "教辅变式")


def _active_items(items: list[dict]) -> list[dict]:
    return [it for it in items if it.get("included", True)]


# ─────────────────────────────────────────────────────────────────────────────
# 1. 错题分析报告 HTML（基于 homework-grading-and-practice + 离线 SVG 图表）
# ─────────────────────────────────────────────────────────────────────────────

MISTAKE_CSS = """
:root{--ink:#1f2933;--muted:#5b6775;--line:#d9dee5;--bg:#f5f7fa;--card:#fff;--blue:#2563eb;--green:#0f9d58;--red:#d93025;--amber:#b45309;--soft:#eef4ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.68;font-size:15px}
.m{font-family:"Times New Roman","STIXGeneral",Georgia,serif;font-size:1.05em}
.frac{display:inline-flex;flex-direction:column;align-items:center;vertical-align:middle;margin:0 2px;font-size:.9em;line-height:1.15}
.frac .num{border-bottom:1px solid currentColor;padding:0 3px 1px}.frac .den{padding:1px 3px 0}
.sqrt{display:inline-flex;align-items:baseline;white-space:nowrap}.sqrt-sym{font-size:1.1em;margin-right:-1px}
.sqrt-body{border-top:1px solid currentColor;padding:0 2px;display:inline-block;line-height:1.2}
.wrap{max-width:1080px;margin:0 auto;padding:24px 20px 60px}
.hero{background:linear-gradient(135deg,#1e3a8a,#2563eb);color:#fff;border-radius:16px;padding:26px 28px;margin-bottom:18px}
.hero h1{margin:0 0 8px;font-size:24px}.hero p{margin:4px 0;color:#dbeafe;font-size:13.5px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.chip{background:rgba(255,255,255,.16);border-radius:999px;padding:3px 12px;font-size:12.5px}
.toolbar{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin:12px 0 16px}
.tabs{display:flex;flex-wrap:wrap;gap:8px}
.tab{border:1px solid var(--line);background:#fff;border-radius:8px;padding:6px 13px;cursor:pointer;font-size:13px;font-weight:600;color:#334155}
.tab.active{background:var(--blue);color:#fff;border-color:var(--blue)}
.btn{background:var(--blue);color:#fff;border:0;border-radius:8px;padding:8px 16px;font-size:13px;font-weight:600;cursor:pointer}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:16px 0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:15px 17px}
.kpi .n{font-size:26px;font-weight:800;color:#1e3a8a;line-height:1.2}.kpi .l{font-size:12.5px;color:var(--muted);margin-top:4px}
.chart-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px;margin:16px 0}
.chart-card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:16px 18px;break-inside:avoid}
.chart-card h3{margin:0 0 8px;font-size:15.5px;color:#1e3a8a}.chart-card svg{width:100%;height:auto}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin:16px 0}
.card h2{font-size:18px;margin:0 0 14px;padding-bottom:8px;border-bottom:2px solid #dbeafe;color:#1e3a8a}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th,td{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
th{background:#f1f5f9;font-weight:700}
tr:nth-child(even) td{background:#fbfcfe}
.tag{display:inline-block;background:#eef2ff;color:#3730a3;border-radius:999px;padding:2px 9px;font-size:12px;font-weight:600;margin:2px 4px 2px 0}
.err-tag{display:inline-block;background:#fffbeb;color:#b45309;border:1px solid #fde68a;border-radius:999px;padding:2px 9px;font-size:12px;font-weight:600;margin:2px 4px 2px 0}
.qcard{border:1px solid var(--line);border-left:4px solid var(--blue);background:#fff;border-radius:10px;padding:14px 16px;margin:12px 0;break-inside:avoid}
.qflex{display:grid;grid-template-columns:minmax(180px,280px) 1fr;gap:14px;align-items:start}
.qflex img{width:100%;max-height:220px;object-fit:contain;border:1px solid #e2e8f0;border-radius:8px;background:#f8fafc}
.diag{background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:9px 12px;margin-top:8px;font-size:13.5px}
.tip{background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:9px 12px;margin-top:6px;font-size:13.5px}
.rem-item{background:#f8fafc;border-left:3px solid #2563eb;border-radius:8px;padding:10px 14px;margin-bottom:10px}
footer{text-align:center;color:var(--muted);font-size:12px;margin-top:28px}
@media(max-width:720px){.qflex{grid-template-columns:1fr}}
@media print{
  @page{size:A4;margin:13mm}
  body{background:#fff;font-size:12.5px}.wrap{max-width:none;padding:0}
  .toolbar{display:none!important}.hero,.tag,.err-tag,.diag,.tip{-webkit-print-color-adjust:exact;print-color-adjust:exact}
}
"""


MISTAKE_JS = """
function filterStu(btn, stu){
  document.querySelectorAll('.tab').forEach(function(b){b.classList.remove('active');});
  btn.classList.add('active');
  document.querySelectorAll('[data-student]').forEach(function(el){
    el.style.display=(stu==='__ALL__'||el.dataset.student===stu)?'':'none';
  });
}
"""


def render_mistake_analysis_report(handout: dict, items: list[dict], cycle: dict | None = None) -> str:
    active = _active_items(items)
    wrongs = [it["wrong_item"] for it in active if it.get("wrong_item")]

    tag_counter: Counter[str] = Counter()
    kp_counter: Counter[str] = Counter()
    stu_names: list[str] = []
    for w in wrongs:
        stu = w.get("student_name") or "未指定学生"
        if stu not in stu_names:
            stu_names.append(stu)
        for t in w.get("error_tags") or ["概念不清"]:
            tag_counter[t] += 1
        for kp in w.get("knowledge_points") or ["综合"]:
            kp_counter[kp] += 1

    tag_svg = charts.donut_svg(tag_counter.most_common(7), title="客观错因分布", unit="题次")
    kp_svg = charts.bars_svg(kp_counter.most_common(8), title="薄弱知识点分布", unit="题")

    # 表格行
    trows = []
    qcards = []
    for idx, it in enumerate(active, 1):
        w = it.get("wrong_item") or {}
        stu = w.get("student_name") or "未指定学生"
        kps_html = "".join(f'<span class="tag">{html.escape(k)}</span>' for k in (w.get("knowledge_points") or []))
        errs_html = "".join(f'<span class="err-tag">{html.escape(t)}</span>' for t in (w.get("error_tags") or []))
        trows.append(
            f'<tr data-student="{html.escape(stu)}">'
            f"<td>第 {idx} 题</td>"
            f"<td>{html.escape(stu)}</td>"
            f"<td>{html.escape(w.get('qtype') or '-')}</td>"
            f"<td>{kps_html or '-'}</td>"
            f"<td>{render(w.get('handwritten_summary') or '未标注')}</td>"
            f"<td>{errs_html or '-'}</td>"
            f"<td>{render(w.get('error_analysis') or '')}</td>"
            f"</tr>"
        )

        img_b64 = _img_b64(w.get("crop_rel_path"))
        img_col = f'<div><img src="{img_b64}" alt="错题原图" /></div>' if img_b64 else ""
        opts = w.get("options") or []
        opts_html = "".join(f"<div>{render(o)}</div>" for o in opts)
        qcards.append(
            f'<div class="qcard" data-student="{html.escape(stu)}">'
            f'<div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;margin-bottom:8px">'
            f"<strong>第 {idx} 题 · {html.escape(stu)}（{html.escape(w.get('qtype') or '解答题')}）</strong>"
            f"<div>{kps_html}{errs_html}</div></div>"
            f'<div class="{"qflex" if img_b64 else ""}">{img_col}<div>'
            f"<div>{render(w.get('stem_text') or '')}</div>"
            + (f'<div style="margin-top:6px;color:#475569;font-size:13.5px">{opts_html}</div>' if opts_html else "")
            + (
                f'<div style="margin-top:6px;font-size:12.5px;color:#64748b"><b>手写痕迹：</b>{render(w.get("handwritten_summary"))}</div>'
                if w.get("handwritten_summary")
                else ""
            )
            + (
                f'<div class="diag"><b>主观错因（AI 评判）：</b>{render(w.get("error_analysis"))}</div>'
                if w.get("error_analysis")
                else ""
            )
            + (
                f'<div class="tip"><b>课堂讲解建议：</b>{render(w.get("teach_tip"))}</div>'
                if w.get("teach_tip")
                else ""
            )
            + "</div></div></div>"
        )

    # 课堂讲评行动聚类
    rems = []
    for tag, cnt in tag_counter.most_common(4):
        related = [w for w in wrongs if tag in (w.get("error_tags") or [])]
        kps = list(dict.fromkeys(kp for w in related for kp in (w.get("knowledge_points") or [])))[:4]
        tips = [w.get("teach_tip") for w in related if w.get("teach_tip")]
        rems.append(
            f'<div class="rem-item">'
            f'<div><span class="err-tag">{html.escape(tag)}（出现 {cnt} 次）</span> '
            f'<span style="font-size:13px;color:#475569">关联考点：{"、".join(html.escape(k) for k in kps) or "综合"}</span></div>'
            f'<div style="margin-top:4px;font-size:13.5px">{render(tips[0] if tips else "建议课堂先做概念/审题条件辨析，再配合右侧举一反三变式当堂巩固。")}</div>'
            f"</div>"
        )

    stu_tabs = "".join(
        f'<button class="tab" onclick="filterStu(this, \'{html.escape(s, quote=True)}\')">{html.escape(s)}</button>'
        for s in stu_names
    )

    title = html.escape(handout.get("title") or "本周错题分析报告")
    cls_name = html.escape(handout.get("class_name") or (cycle or {}).get("class_name") or "未指定班级")
    cyc_title = html.escape(handout.get("cycle_title") or (cycle or {}).get("title") or "本周周集")
    trows_html = "".join(trows)
    qcards_html = "".join(qcards)
    rems_html = "".join(rems) or "<p>暂无错因聚类。</p>"
    katex_css, katex_js = katex_html_assets(trows_html + qcards_html + rems_html)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{title} · 错题分析报告</title>
<style>{MISTAKE_CSS}</style>
{katex_css}
</head>
<body>
<div class="wrap">
  <div class="hero">
    <h1>{title} · 错题分析与学情诊断报告</h1>
    <p>班级：{cls_name} ｜ 周期：{cyc_title} ｜ 口径：基于已采集并手动确认的错题统计（不含未批改/未选入题目）</p>
    <div class="chips">
      <span class="chip">纳入错题：{len(wrongs)} 题</span>
      <span class="chip">涉及学生：{len(stu_names)} 人</span>
      <span class="chip">错因类型：{len(tag_counter)} 类</span>
      <span class="chip">关联知识点：{len(kp_counter)} 个</span>
    </div>
  </div>

  <div class="toolbar">
    <div class="tabs">
      <button class="tab active" onclick="filterStu(this, '__ALL__')">全部学生（{len(wrongs)}题）</button>
      {stu_tabs}
    </div>
    <button class="btn" onclick="wqhPrint()">打印 / 导出 PDF</button>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="n">{len(wrongs)}</div><div class="l">本周纳入分析错题</div></div>
    <div class="kpi"><div class="n">{len(stu_names)}</div><div class="l">覆盖学生 / 分组</div></div>
    <div class="kpi"><div class="n">{tag_counter.most_common(1)[0][0] if tag_counter else '-'}</div><div class="l">最高频客观错因</div></div>
    <div class="kpi"><div class="n">{kp_counter.most_common(1)[0][0] if kp_counter else '-'}</div><div class="l">最高频薄弱考点</div></div>
  </div>

  <div class="chart-grid">
    {f'<div class="chart-card"><h3>客观错因分布</h3>{tag_svg}</div>' if tag_svg else ''}
    {f'<div class="chart-card"><h3>薄弱知识点频次（按题多标签累计）</h3>{kp_svg}</div>' if kp_svg else ''}
  </div>

  <div class="card">
    <h2>一、错题诊断总览表</h2>
    <table>
      <thead><tr><th style="width:8%">序号</th><th style="width:11%">学生</th><th style="width:9%">题型</th><th style="width:16%">知识点</th><th style="width:16%">手写痕迹</th><th style="width:14%">客观错因</th><th>主观错因诊断</th></tr></thead>
      <tbody>{trows_html}</tbody>
    </table>
  </div>

  <div class="card">
    <h2>二、错题原图与主观/客观双层诊断明细</h2>
    {qcards_html}
  </div>

  <div class="card">
    <h2>三、课堂讲评与靶向纠偏建议</h2>
    {rems_html}
  </div>

  <footer>由 错题周集 H5 工作台（融合 homework-grading-and-practice 报告规范）生成</footer>
</div>
<script>{MISTAKE_JS}</script>
{katex_js}
</body>
</html>"""


# ─────────────────────────────────────────────────────────────────────────────
# 2. 排版的出题报告 HTML（融合 exam-paper-report + exam-setter-analysis《命题者说》）
# ─────────────────────────────────────────────────────────────────────────────

EXAM_CSS = """
:root{--ink:#203149;--muted:#617188;--blue:#345b9e;--line:#dfe7f1;--accent:#b76c30}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:#f3f5f8;color:var(--ink);font:15.5px/1.82 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
.m{font-family:"Times New Roman","STIXGeneral",Georgia,serif;font-size:1.05em}
.frac{display:inline-flex;flex-direction:column;vertical-align:middle;text-align:center;line-height:1.15;margin:0 2px;font-size:.9em}
.frac .num{border-bottom:1px solid currentColor;padding:0 3px}.frac .den{padding:0 3px}
.sqrt{white-space:nowrap}.sqrt-body{border-top:1px solid currentColor;padding:0 2px;margin-left:1px}
.wrap{max-width:1000px;margin:auto;padding:28px 20px 72px}
.hero{background:#1d3457;color:#fff;padding:34px 36px;border-radius:18px}
.eyebrow{color:#b8cdea;letter-spacing:.12em;font-size:12.5px;font-weight:700}
h1{font-size:clamp(24px,3.6vw,34px);line-height:1.32;margin:8px 0 10px}
.hero p{color:#dce8f7;margin:0;font-size:14px}
.tag{display:inline-block;margin:12px 8px 0 0;padding:3px 12px;background:#2f4d7c;color:#cfe0f7;border-radius:999px;font-size:12.5px}
.toc{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0 0}
.toc a{color:#355889;background:#e9f0fa;padding:4px 11px;border-radius:7px;text-decoration:none;font-size:13px;font-weight:600}
.panel{background:#fff;border:1px solid var(--line);border-radius:16px;padding:26px 30px;margin-top:18px;box-shadow:0 5px 22px rgba(38,60,90,.04)}
h2{font-size:21px;line-height:1.4;margin:0 0 16px;display:flex;align-items:center;gap:10px;color:#1d3457}
h2 .n{display:inline-grid;place-items:center;flex:none;width:30px;height:30px;border-radius:8px;background:#e9f0fb;color:#305a9f;font-size:14px;font-weight:700}
.report-meta{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:14px 0}
.report-meta div{background:#eef4fc;border-radius:8px;padding:10px 13px;font-size:13.5px}
.chart-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin:18px 0 12px}
.chart-card{border:1px solid #dbe8f7;border-radius:14px;background:#fbfdff;padding:16px 18px;break-inside:avoid}
.chart-card h3{margin:0;color:#163e70;font-size:15.5px}
.chart-caption{margin:3px 0 10px;color:#768ca6;font-size:12px}
.chart-card svg{width:100%;height:auto}
.chart-details{margin:16px 0;border:1px solid #dfe9f4;border-radius:10px;padding:10px 14px}
.chart-details summary{cursor:pointer;color:#2f65a6;font-weight:700;font-size:14px}
.table{width:100%;border-collapse:collapse;margin:12px 0;font-size:13.5px}
.table th,.table td{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
.table th{background:#f0f4fa}
.qhead{border-bottom:2px solid #345b9e;padding-bottom:8px;margin-bottom:10px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;align-items:center}
.ans-pill{display:inline-block;padding:2px 10px;background:#f3cb8f;color:#3c2c19;font-weight:700;border-radius:6px;font-size:12.5px}
.original{background:#f4f8fe;border-left:4px solid #5489cf;padding:13px 16px;border-radius:7px;margin:12px 0}
.original .opts{display:grid;grid-template-columns:1fr 1fr;gap:4px 18px;margin-top:8px}
.original img{max-width:100%;max-height:230px;border:1px solid #dbe8f7;border-radius:8px;margin-top:8px;background:#fff}
.module{border-top:1px solid #dfe7f1;padding-top:10px;margin-top:12px;break-inside:avoid}
.module h3{font-size:15.5px;margin:0 0 4px;color:#2b4266}
.module p{margin:0;font-size:14.5px}
.knowledge-map{background:#edf5ff;color:#23588c;border-radius:8px;padding:10px 14px;margin-top:12px;font-size:14px}
.note{border-left:4px solid #799dce;background:#eef5fd;padding:11px 15px;margin:14px 0;border-radius:4px;font-size:13.5px}
.toolbar{position:fixed;right:18px;top:14px;z-index:20;background:#245ea9;color:#fff;border:0;border-radius:8px;padding:9px 15px;cursor:pointer;font-weight:600;box-shadow:0 4px 12px rgba(0,0,0,.15)}
.foot{color:#748198;font-size:12.5px;text-align:center;margin-top:24px}
@media(max-width:740px){.chart-grid,.report-meta,.original .opts{grid-template-columns:1fr}.panel{padding:18px}}
@media print{
  @page{size:A4;margin:13mm}
  body{background:#fff;font-size:12.5px}.wrap{max-width:none;padding:0}
  .toolbar,.toc{display:none!important}.hero{background:#e8eff8;color:#1d3457}.hero p,.eyebrow{color:#345b9e}
  .panel{box-shadow:none;break-inside:auto}.chart-card,.module{break-inside:avoid}
  .hero,.tag,.ans-pill,.original,.knowledge-map,.note{-webkit-print-color-adjust:exact;print-color-adjust:exact}
}
"""


def _default_setter_entry(it: dict) -> dict:
    w = it.get("wrong_item") or {}
    bq = it.get("book_question") or {}
    kps = w.get("knowledge_points") or bq.get("knowledge_points") or ["核心考点"]
    kps_s = "、".join(kps)
    tags_s = "、".join(w.get("error_tags") or ["概念不清"])
    qtype = (bq.get("qtype") if it.get("origin") != "original_only" else w.get("qtype")) or "解答题"
    return {
        "interpretation": f"本题以「{kps_s}」为核心考查对象，题型为{qtype}，要求从题干条件与限定语中准确提取等量/因果/概念边界关系。",
        "thinking_chain": f"审读条件与目标 → 定位考点「{kps_s}」 → 调用对应性质/公式完成关键转化 → 检验边界与书写规范。",
        "possible_design": (
            f"从题面与原错题关联推测，选题重点呼应此前错题暴露的「{tags_s}」问题，通过调整条件或情境形成举一反三迁移检验（基于题面推测，非官方命题说明）。"
        ),
        "traps": (
            f"常见误区：{w.get('error_analysis') or '易在审题关键词、概念边界或中间变形步骤出现疏漏'}；核验方式：做完后将结果或选项逐一反代题干条件。"
        ),
        "teaching_advice": (
            w.get("teach_tip")
            or f"讲评时建议追问学生“为什么这里不能选干扰项/为什么必须满足该条件”，并对比原错题与本题的条件变化。"
        ),
        "knowledge_links": f"前置概念 → {kps_s} → 同类变式迁移与防坑自查",
    }


def render_exam_paper_report(handout: dict, items: list[dict]) -> str:
    active = _active_items(items)
    setter_map: dict[int, dict] = {}
    ai_enriched = False
    raw_json = handout.get("setter_report_json") or ""
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            for row in parsed.get("items") or []:
                setter_map[int(row["item_id"])] = row
            ai_enriched = bool(setter_map)
        except Exception:
            pass

    origin_cnt: Counter[str] = Counter()
    qtype_cnt: Counter[str] = Counter()
    diff_cnt: Counter[str] = Counter()
    kp_cnt: Counter[str] = Counter()

    table_rows = []
    toc_links = ['<a href="#overview">整卷概览与图表</a>', '<a href="#detail-table">组卷明细</a>']
    q_panels = []

    for idx, it in enumerate(active, 1):
        w = it.get("wrong_item") or {}
        bq = it.get("book_question") or {}
        origin = it.get("origin") or "book_match"
        origin_cnt[_origin_label(origin)] += 1

        if origin == "original_only":
            stem = w.get("stem_text") or ""
            opts = w.get("options") or []
            qtype = w.get("qtype") or "解答题"
            ans = w.get("correct_answer") or w.get("teach_tip") or ""
            ana = w.get("error_analysis") or ""
            diff = "中等（原题）"
            fig = _img_b64(w.get("crop_rel_path"))
            src_label = "原错题重练"
        elif origin == "ai_variant":
            stem = it.get("custom_stem") or ""
            opts = it.get("custom_options") or []
            qtype = w.get("qtype") or "解答题"
            ans = it.get("custom_answer") or ""
            ana = it.get("custom_analysis") or ""
            diff = "中等（AI 预估）"
            fig = None
            src_label = "AI 举一反三变式"
        else:
            stem = it.get("custom_stem") or bq.get("stem_text") or ""
            opts = it.get("custom_options") or bq.get("options") or []
            if not opts:
                stem, opts = split_options(stem)
            qtype = bq.get("qtype") or w.get("qtype") or "解答题"
            ans = it.get("custom_answer") or bq.get("answer_text") or ""
            ana = it.get("custom_analysis") or bq.get("analysis_text") or ""
            diff = _diff_label(bq.get("difficulty"))
            fig = _img_b64(bq.get("figure_rel_path") or bq.get("crop_rel_path"))
            src_label = f"{bq.get('book_title') or '教辅'} P{bq.get('book_page') or bq.get('pdf_page') or '?'}"

        qtype_cnt[qtype] += 1
        diff_cnt[diff] += 1
        kps = w.get("knowledge_points") or bq.get("knowledge_points") or ["综合"]
        for kp in kps:
            kp_cnt[kp] += 1

        table_rows.append(
            f"<tr><td>第 {idx} 题</td><td>{html.escape(qtype)}</td><td>{html.escape(_origin_label(origin))}</td>"
            f"<td>{html.escape(src_label)}</td><td>{html.escape('、'.join(kps))}</td><td>{html.escape(diff)}</td></tr>"
        )
        toc_links.append(f'<a href="#q-{idx}">第 {idx} 题</a>')

        setter = setter_map.get(it["id"]) or _default_setter_entry(it)
        opts_html = '<div class="opts">' + "".join(f"<div>{render(o)}</div>" for o in opts) + "</div>" if opts else ""
        fig_html = f'<div><img src="{fig}" alt="第{idx}题配图" /></div>' if fig else ""

        q_panels.append(
            f"""<section class="panel" id="q-{idx}">
  <div class="qhead">
    <h2 style="margin:0"><span class="n">{idx}</span> 第 {idx} 题 · {html.escape(qtype)}（{html.escape(src_label)}）</h2>
    {f'<span class="ans-pill">参考答案：{render(ans)}</span>' if ans else ''}
  </div>
  <div class="original">
    <div class="q"><strong>题干：</strong>{render(stem)}{opts_html}{fig_html}</div>
    {f'<div style="margin-top:8px;font-size:13.5px;color:#334155"><strong>参考解析：</strong>{render(ana)}</div>' if ana else ''}
  </div>
  <div class="module"><h3>1. 试题解读</h3><p>{render(setter.get("interpretation"))}</p></div>
  <div class="module"><h3>2. 思路分析</h3><p>{render(setter.get("thinking_chain"))}</p></div>
  <div class="module"><h3>3. 可能的出题思路</h3><p>{render(setter.get("possible_design"))}</p></div>
  <div class="module"><h3>4. 题目陷阱与可能误区</h3><p>{render(setter.get("traps"))}</p></div>
  <div class="module"><h3>5. 教学改进建议</h3><p>{render(setter.get("teaching_advice"))}</p></div>
  <div class="knowledge-map"><strong>6. 知识关联：</strong>{render(setter.get("knowledge_links"))}</div>
</section>"""
        )

    origin_svg = charts.donut_svg(list(origin_cnt.items()), title="组卷来源分布", unit="题")
    qtype_svg = charts.donut_svg(list(qtype_cnt.items()), title="题型分布", unit="题")
    kp_svg = charts.bars_svg(kp_cnt.most_common(8), title="知识点覆盖", unit="题")
    diff_svg = charts.bars_svg(list(diff_cnt.items()), title="难度预估分布", unit="题")

    title = html.escape(handout.get("title") or "巩固组卷出卷报告")
    mode_note = "已由 AI 大模型按《命题者说》六模块深度生成" if ai_enriched else "当前展示基于题面与错因元数据的结构化初稿（可在工作台点击「AI 深度生成命题者剖析」进一步润色）"
    panels_html = "".join(q_panels)
    katex_css, katex_js = katex_html_assets(panels_html)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{title} · 出卷与命题剖析报告</title>
<style>{EXAM_CSS}</style>
{katex_css}
</head>
<body>
<button class="toolbar" onclick="wqhPrint()">打印 / 导出 PDF</button>
<div class="wrap">
  <header class="hero">
    <div class="eyebrow">EXAM PAPER &amp; SETTER ANALYSIS REPORT</div>
    <h1>{title} · 出卷报告</h1>
    <p>{html.escape(handout.get('subtitle') or '融合《出卷报告》图表规范与《命题者说》六模块逐题讲评')}</p>
    <div>
      <span class="tag">总题量：{len(active)} 题</span>
      <span class="tag">覆盖知识点：{len(kp_cnt)} 个</span>
      <span class="tag">{'AI 深度命题剖析' if ai_enriched else '结构化命题初稿'}</span>
    </div>
    <nav class="toc">{''.join(toc_links)}</nav>
  </header>

  <section class="panel" id="overview">
    <h2><span class="n">一</span> 整卷结构统计与口径说明</h2>
    <div class="note">
      <strong>统计口径声明：</strong>本报告题量、题型、来源与知识点直接取自当前组卷及教辅拆题元数据；难度标签为教辅标注或预估等级，不代表真实考试实测难度系数或全班实测得分率。{mode_note}。
    </div>
    <div class="report-meta">
      <div><strong>组卷题数：</strong>{len(active)} 题</div>
      <div><strong>题型种类：</strong>{len(qtype_cnt)} 类</div>
      <div><strong>涵盖知识点：</strong>{len(kp_cnt)} 个</div>
    </div>
    <div class="chart-grid">
      {f'<div class="chart-card"><h3>题目来源构成</h3><div class="chart-caption">教辅匹配 vs AI 变式 vs 原题重练</div>{origin_svg}</div>' if origin_svg else ''}
      {f'<div class="chart-card"><h3>题型结构分布</h3><div class="chart-caption">按组卷题型计数</div>{qtype_svg}</div>' if qtype_svg else ''}
      {f'<div class="chart-card"><h3>知识点覆盖分布</h3><div class="chart-caption">多知识点题目按出现次数累计</div>{kp_svg}</div>' if kp_svg else ''}
      {f'<div class="chart-card"><h3>难度预估分布</h3><div class="chart-caption">来自教辅元数据，非实测区分度</div>{diff_svg}</div>' if diff_svg else ''}
    </div>

    <details class="chart-details" id="detail-table" open>
      <summary>组卷题目与关联错题明细表（共 {len(active)} 题）</summary>
      <table class="table">
        <thead><tr><th>题号</th><th>题型</th><th>来源类型</th><th>教辅/出处</th><th>核心知识点</th><th>难度</th></tr></thead>
        <tbody>{''.join(table_rows)}</tbody>
      </table>
    </details>
  </section>

  {panels_html}

  <div class="foot">由 错题周集 H5 工作台（融合 exam-paper-report 与 exam-setter-analysis 规范）生成</div>
</div>
{katex_js}
</body>
</html>"""
