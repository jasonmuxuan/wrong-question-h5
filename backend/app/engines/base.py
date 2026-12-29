"""引擎抽象：只切题、错题结构化+错因分析、教辅拆题与 AI 变式兜底。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image

from .. import layout_grounding, mathfmt

ERROR_TAGS = [
    "概念不清",
    "记忆混淆",
    "公式误用",
    "计算失误",
    "审题错误",
    "步骤缺失",
    "单位遗漏",
    "思路卡壳",
    "粗心马虎",
    "书写不规范",
]
QTYPES = ["选择题", "填空题", "判断题", "计算题", "解答题", "实验题", "作图题", "阅读理解", "其他"]
SUBJECTS = ["数学", "物理", "化学", "生物", "语文", "英语", "科学", "其他"]
# 错题学科归属可选值（比教辅拆题用的 SUBJECTS 更全，与课程知识点树一致）
ITEM_SUBJECTS = ["语文", "数学", "英语", "物理", "化学", "生物", "历史", "地理", "道德与法治", "政治", "科学"]
ROLES = [
    {"id": "parent", "label": "家长端"},
    {"id": "student", "label": "学生端"},
    {"id": "teacher", "label": "老师端"},
]


class EngineError(Exception):
    pass


class QuotaExceeded(EngineError):
    """额度用尽：重试没有意义，要等恢复或换引擎。"""


def extract_json(text: str):
    """从模型输出里稳健提取第一个完整 JSON 对象/数组（保护未双写反斜杠的 LaTeX 命令）。"""
    if text is None:
        raise EngineError("引擎没有返回内容")
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.+?)```", t, re.S)
    if m:
        t = m.group(1).strip()

    def _loads_safe(cand: str):
        sanitized = mathfmt.sanitize_json_latex_escapes(cand)
        try:
            return json.loads(sanitized)
        except Exception:
            return json.loads(cand)

    try:
        return _loads_safe(t)
    except Exception:
        pass
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = t.find(open_ch)
        while start != -1:
            depth, in_str, esc = 0, False, False
            for i in range(start, len(t)):
                ch = t[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    depth -= 1
                    if depth == 0:
                        try:
                            return _loads_safe(t[start : i + 1])
                        except Exception:
                            break
            start = t.find(open_ch, start + 1)
    raise EngineError(f"无法从引擎输出中解析 JSON：{t[:200]}")


def _bbox(v) -> list[float] | None:
    if isinstance(v, (list, tuple)) and len(v) == 4:
        try:
            b = [max(0.0, min(1000.0, float(x))) for x in v]
            if b[2] > b[0] and b[3] > b[1]:
                return [round(x, 1) for x in b]
        except (TypeError, ValueError):
            return None
    return None


def _tags(v, allowed: list[str] | None = None) -> list[str]:
    if isinstance(v, str):
        v = re.split(r"[，,、;；]", v)
    valid = set(allowed or ERROR_TAGS)
    out = []
    for t in v or []:
        t = str(t).strip()
        if not t:
            continue
        if t in valid or allowed is None:
            out.append(t)
    return list(dict.fromkeys(out)) or ["概念不清"]


def _cross_kps(v, subject: str) -> list[dict]:
    """跨学科知识点：只收学科合法、且与本题学科不同的条目，最多 2 个。"""
    out = []
    for c in v if isinstance(v, list) else []:
        if not isinstance(c, dict):
            continue
        s, n = str(c.get("subject") or "").strip(), str(c.get("name") or "").strip()
        if s in ITEM_SUBJECTS and s != subject and n:
            out.append({"subject": s, "name": n})
    return out[:2]


def _strs(v) -> list[str]:
    if isinstance(v, str):
        v = re.split(r"[，,、;；]", v)
    return [str(x).strip() for x in (v or []) if str(x).strip()]


class QuestionPipelineAdapter:
    name = "base"
    label = "base"
    kind = "api"
    last_usage: dict | None = None
    last_student: dict | None = None  # 最近一次切题顺带读到的姓名学号 {name, student_no, bbox}；None 表示该引擎不读

    def model_display(self) -> str:
        return self.name

    def configured(self) -> tuple[bool, str]:
        return True, ""

    def test(self) -> str:
        raise NotImplementedError

    def detect_question_cuts(self, image: Path, subject: str) -> list[dict]:
        """只切题，不做批改。返回 [{seq_no, bbox:[x0,y0,x1,y1], preview_text}]。"""
        raise NotImplementedError

    def read_student(self, image: Path) -> dict:
        """只读作业上手写的姓名和学号，返回 {name, student_no, bbox}。"""
        raise EngineError("这个引擎不能读姓名，请换一个视觉引擎")

    def structure_and_diagnose(self, cut_image: Path, subject: str, note: str = "") -> dict:
        """把单道选中的错题结构化，并分析错因。"""
        raise NotImplementedError

    def read_toc(self, images: list[Path]) -> list[dict]:
        raise NotImplementedError

    def parse_book_page(self, image: Path, subject: str, page_text: str | None = None) -> list[dict]:
        raise NotImplementedError

    def generate_variant(self, wrong_item: dict, subject: str) -> dict:
        """无教辅匹配时的 AI 兜底举一反三变式题。"""
        raise NotImplementedError

    def generate_setter_report(self, handout_title: str, items_payload: list[dict], subject: str) -> list[dict]:
        """融合《命题者说》+ 出卷报告：为整份组卷逐题生成命题视角六模块分析。"""
        raise NotImplementedError

    def generate_qcard_solutions(self, items_payload: list[dict], course_name: str, kp_candidates: list[str]) -> list[dict]:
        """为题卡生成纯净的标准答案、解题思路解析（不含错因），并从候选树精准匹配知识点。"""
        raise NotImplementedError


NAME_RULE = (
    "student 填页面上学生本人手写的姓名和学号（通常在页眉“姓名”“学号”栏）；逐字照抄，不要猜，看不清的字写 □，"
    "没写就填空字符串；不要把班级、学校、老师或印刷的人名当成学生姓名。bbox 是姓名所在位置，没有则 null。"
)


def _student(v) -> dict:
    v = v if isinstance(v, dict) else {}
    return {"name": str(v.get("name") or "").strip()[:20], "student_no": str(v.get("student_no") or "").strip()[:30], "bbox": _bbox(v.get("bbox"))}


COORD_RULE = (
    "坐标一律使用相对整张图片的 0~1000 归一化 [x0,y0,x1,y1]（顺序严格为：左上角横坐标x0、左上角纵坐标y0、右下角横坐标x1、右下角纵坐标y1，切勿写反成 [y,x,y,x]）。"
)
LATEX_JSON_RULE = (
    "公式规范：所有数学公式/符号/分式/根号/方程组必须用 $...$ 包裹（禁止裸写 \\frac 或 \\begin{cases}）；"
    "化学式/方程式用 $\\ce{...}$；在 JSON 字符串里所有 LaTeX 反斜杠必须双写（如 \\\\frac{a}{b}、\\\\begin{cases} x=1 \\\\\\\\ y=2 \\\\end{cases}）。"
)


class VLMBaseEngine(QuestionPipelineAdapter):
    """适用于 Gemini / OpenAI 兼容多模态视觉模型的通用 Prompt 与校验基类。"""

    def _call(self, prompt: str, images: list[Path]) -> str:
        raise NotImplementedError

    def _ask(self, prompt: str, images: list[Path]):
        self.last_usage = None
        last = None
        for _ in range(2):
            try:
                return extract_json(self._call(prompt, images))
            except QuotaExceeded:
                raise
            except EngineError as e:
                last = e
                if any(k in str(e) for k in ("未填写", "未配置", "401", "403", "429", "超时")):
                    break
        raise last  # type: ignore[misc]

    def test(self) -> str:
        data = self._ask('只输出 JSON：{"ok": true, "model": "<你的模型名>"}', [])
        return f"连通正常：{json.dumps(data, ensure_ascii=False)[:120]}"

    def detect_question_cuts(self, image: Path, subject: str) -> list[dict]:
        prompt = f"""你是{subject}教研助手。图片是一页学生拍照上传的作业、试卷或练习册（可能是整页多题，也可能是单道错题）。
【重要切题规则】：
1. 不要批改对错，不要打分！你的唯一任务是把图片上可见的每一道**独立大题**完整框出来。
2. 每个框必须完整包住：题号 + 完整题干 + 该题所有选项/配图 + 该题对应的手写解答区（不要切掉末尾选项、配图或手写过程）。
3. 同一道大题内部的（1）（2）（3）小问必须合并在同一个框里，不要拆碎；页眉、页脚、卷头姓名栏、纯大题标题（如“一、选择题”）不要单独成框。
4. 双栏排版请按「先左栏从上到下，再右栏从上到下」依次编号 seq_no。
{NAME_RULE}
{COORD_RULE}
只输出 JSON：
{{"student":{{"name":"","student_no":"","bbox":null}},"cuts":[{{"seq_no":1,"bbox":[x0,y0,x1,y1],"preview_text":"题干前25字预览"}}]}}"""
        self.last_student = None
        data = self._ask(prompt, [image])
        self.last_student = _student(data.get("student") if isinstance(data, dict) else None)
        raw = data.get("cuts") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out = []
        for idx, it in enumerate(raw or [], 1):
            if not isinstance(it, dict):
                continue
            raw_b = it.get("bbox")
            if not isinstance(raw_b, (list, tuple)) or len(raw_b) != 4:
                continue
            out.append(
                {
                    "seq_no": int(it.get("seq_no") or idx),
                    "bbox": list(raw_b),
                    "preview_text": str(it.get("preview_text") or f"第 {idx} 题区域")[:60],
                }
            )
        return layout_grounding.refine_question_cuts(out, image)

    def read_student(self, image: Path) -> dict:
        data = self._ask(
            f"图片是一页学生作业或试卷。{NAME_RULE}\n{COORD_RULE}\n只输出 JSON："
            '{"student":{"name":"","student_no":"","bbox":null}}',
            [image],
        )
        return _student(data.get("student") if isinstance(data, dict) else None)

    def structure_and_diagnose(self, cut_image: Path, subject: str, note: str = "") -> dict:
        note_hint = f"\n上传人补充备注：{note}" if note else ""
        prompt = f"""你是资深{subject}老师。图片是一道已被老师/家长/学生手动标记为「错题」的切题裁剪图（可能包含手写选项字母、圈画涂改或解题过程）。{note_hint}
请完成以下三项任务：
1. **题目结构化**：完整还原打印体题干（{LATEX_JSON_RULE}），提取题型、选择题四个选项列表 `options`（完整保留 A/B/C/D）、1~3 个核心知识点标签，以及本题正确的标准答案 `correct_answer`。仅当题目确实有几何图/函数图像/坐标系/电路图/实验图/表格等非手写配图时，标出 `figure_bbox`（纯文字或公式必须填 null）。
2. **主观错因评判 + 客观错因标签**：
   - 【重要】：本题已被标记为错题。请先根据学科知识核对本题真正的正确答案，再仔细观察图中学生手写选了哪个选项（或写了哪些步骤）。
   - 如果学生手写选中了某错误选项，请重点**根据该干扰选项的迷惑点，推理学生产生错误的主观认知原因**（例如混淆了哪两位科学家的贡献、记反了哪条性质/公式、漏看了“错误的/不正确的”关键字等）；即使图中选项看似接近或仅留有圈选痕迹，也要结合本题易错点给出明确的主观错因判断，**禁止敷衍回答“无法判断实际错因”**。
   - 客观错因标签请严格从字典 [{' / '.join(ERROR_TAGS)}] 中挑选 1~2 个最精准的标签（优先选「概念不清 / 记忆混淆 / 审题错误 / 公式误用 / 计算失误」等具体标签）。
3. **学科与跨学科知识点**：
   - `subject`：按题目内容判断本题真正所属学科（上传时登记的是“{subject}”，可能填错），从 [{' / '.join(ITEM_SUBJECTS)}] 中选一个；`knowledge_points` 使用该学科教材中的规范考点名。
   - `cross_subject_kps`：**只有解题步骤确实要用到另一学科的知识时才填**（例如物理题需要列一次函数求解），最多 2 个，写明学科和规范考点名。仅仅是题目背景涉及其他学科、或只用到基本四则运算，都不算。没有就返回空数组。
{COORD_RULE}
只输出 JSON：
{{
  "subject": "本题所属学科",
  "stem_text": "完整题干原文（不含选项与手写过程）",
  "qtype": "{' / '.join(QTYPES)} 之一",
  "options": ["A. ...", "B. ...", "C. ...", "D. ..."],
  "correct_answer": "本题正确答案及一句话依据",
  "knowledge_points": ["知识点1", "知识点2"],
  "cross_subject_kps": [{{"subject": "另一学科", "name": "考点名"}}] 或 [],
  "figure_bbox": [x0,y0,x1,y1] 或 null,
  "handwritten_summary": "学生手写痕迹（如：题干末尾手写选 D / 第2步移项未变号 / 空白未动笔）",
  "error_tags": ["客观错因标签1"],
  "error_analysis": "主观错因评判（结合错选选项或错误步骤，剖析学生的思维误区与知识盲点，30~100字）",
  "teach_tip": "课堂讲解提示（对比易混点或防坑技巧）"
}}"""
        d = self._ask(prompt, [cut_image])
        if not isinstance(d, dict):
            d = {}
        qt = str(d.get("qtype") or "解答题")
        real_subject = str(d.get("subject") or "").strip()
        real_subject = real_subject if real_subject in ITEM_SUBJECTS else ""
        stem_clean = mathfmt.repair_latex_text(str(d.get("stem_text") or "（未识别出清晰题干，请人工补录）").strip())
        opts_clean = [mathfmt.repair_latex_text(str(x).strip()) for x in (d.get("options") or []) if str(x).strip()]
        if not opts_clean and stem_clean:
            stem_clean, opts_clean = mathfmt.split_options(stem_clean)
        with Image.open(cut_image) as im:
            cw, ch = im.size
        fig_box = layout_grounding.normalize_single_bbox(d.get("figure_bbox"), cw, ch)
        fig_box = layout_grounding.validate_figure_bbox(fig_box, [0.0, 0.0, 1000.0, 1000.0], stem_clean)
        return {
            "subject": real_subject,
            "cross_subject_kps": _cross_kps(d.get("cross_subject_kps"), real_subject or subject),
            "stem_text": stem_clean,
            "qtype": qt if qt in QTYPES else "解答题",
            "options": opts_clean,
            "correct_answer": mathfmt.repair_latex_text(str(d.get("correct_answer") or "").strip()),
            "knowledge_points": _strs(d.get("knowledge_points"))[:4] or [f"{subject}综合"],
            "figure_bbox": fig_box,
            "handwritten_summary": mathfmt.repair_latex_text(str(d.get("handwritten_summary") or "").strip()),
            "error_tags": _tags(d.get("error_tags"), allowed=ERROR_TAGS),
            "error_analysis": mathfmt.repair_latex_text(str(d.get("error_analysis") or "需结合易混知识点重点排查审题与概念理解").strip()),
            "teach_tip": mathfmt.repair_latex_text(str(d.get("teach_tip") or "").strip()),
        }

    def read_toc(self, images: list[Path]) -> list[dict]:
        prompt = """图片是教辅书的前几页（含目录页）。请提取目录条目与对应书上页码。
只输出 JSON：{"toc":[{"title":"章节名","level":1,"book_page":12}]}。没有目录返回 {"toc":[]}。"""
        data = self._ask(prompt, images)
        raw = data.get("toc") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out = []
        for t in raw or []:
            if not isinstance(t, dict) or not str(t.get("title") or "").strip():
                continue
            try:
                bp = int(t["book_page"]) if t.get("book_page") is not None else None
            except (TypeError, ValueError):
                bp = None
            out.append(
                {
                    "title": str(t["title"]).strip(),
                    "level": max(1, min(3, int(t.get("level") or 1))),
                    "book_page": bp,
                }
            )
        return out

    def parse_book_page(self, image: Path, subject: str, page_text: str | None = None) -> list[dict]:
        hint = f"\nPDF 参考文字层（仅作校字辅助，排版位置请以图片为准）：\n{page_text[:3500]}" if page_text and page_text.strip() else ""
        prompt = f"""图片是一页{subject}教辅书或试卷。请精确拆出这一页上的全部**独立例题/变式题/练习题**。
【严格拆题与切框规则】：
1. **过滤非题目内容**：彻底忽略页眉页脚、知识点梳理、概念讲解、规律方法总结、易错警示、编号小标题（如“1. 任意角的概念”“2. 象限角的集合表示”“③…④…”）。
2. **双栏阅读顺序**：若为左右双栏教辅，按「先左栏从上到下，再右栏从上到下」输出。
3. **选项必须完整提取**：凡是单选题/多选题，必须把全部 A/B/C/D 选项完整放入 `options` 数组（如 `["A. ...", "B. ...", "C. ...", "D. ..."]`），`stem_text` 不重复写选项。
4. **答案与解析分离**：若本页例题下方印有【答案】/【解析】/解：，把它们写入 `answer_text` 和 `analysis_text`，**绝不要混进 `stem_text` 或 `bbox`**！
5. **精准切框**：
   - `bbox` 必须完整框住该题的「题号 + 完整题干 + 全部选项 + 本题配图」（严禁只框出几个字片段，严禁框进旁边的知识点或解析段落）。
   - `figure_bbox` **仅当题目确实包含几何图形、函数图像、坐标系、数轴、阴影区域、电路/实验装置图等真实配图时填写**，且只框图形本身；纯文字、题干文本、单个分数（如 $\\frac{{5\\pi}}{{3}}$）或解析文字严禁作为配图，无真实配图必须填 `null`。
6. {LATEX_JSON_RULE}
{hint}
{COORD_RULE}
只输出 JSON：
{{"questions":[{{
  "label":"题号如 【例5】 / 变式2 / 15",
  "stem_text":"完整题干（公式用 $...$；不含选项、答案与解析）",
  "qtype":"{' / '.join(QTYPES)} 之一",
  "options":["A. ...", "B. ...", "C. ...", "D. ..."],
  "difficulty":3,
  "knowledge_points":["知识点"],
  "answer_text":"参考答案（若本页未附答案可填 null）",
  "analysis_text":"解析（若本页未附可填 null）",
  "bbox":[x0,y0,x1,y1],
  "figure_bbox":[x0,y0,x1,y1] 或 null,
  "chapter":"所属专题或小节名"
}}]}}"""
        data = self._ask(prompt, [image])
        raw = data.get("questions") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out = []
        for idx, q in enumerate(raw or [], 1):
            if not isinstance(q, dict):
                continue
            qt = str(q.get("qtype") or "解答题")
            try:
                diff = max(1, min(5, int(q.get("difficulty") or 3)))
            except (TypeError, ValueError):
                diff = 3
            raw_bbox = q.get("bbox")
            raw_fig = q.get("figure_bbox")
            out.append(
                {
                    "label": str(q.get("label") or str(idx)).strip(),
                    "stem_text": str(q.get("stem_text") or "").strip(),
                    "qtype": qt if qt in QTYPES else "解答题",
                    "options": [str(x).strip() for x in (q.get("options") or []) if str(x).strip()],
                    "difficulty": diff,
                    "knowledge_points": _strs(q.get("knowledge_points"))[:4],
                    "answer_text": str(q.get("answer_text") or "").strip(),
                    "analysis_text": str(q.get("analysis_text") or "").strip(),
                    "bbox": list(raw_bbox) if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4 else None,
                    "figure_bbox": list(raw_fig) if isinstance(raw_fig, (list, tuple)) and len(raw_fig) == 4 else None,
                    "chapter": str(q.get("chapter") or "").strip(),
                }
            )
        return layout_grounding.postprocess_book_questions(out, image, prune_unanchored_figures=False)

    def generate_variant(self, wrong_item: dict, subject: str) -> dict:
        prompt = f"""你是{subject}命题老师。请针对下面这道学生错题及其错因，命制 1 道「举一反三」巩固变式题（数字、条件或情境适度变化，保持核心考点与针对该错因的防坑训练）。
原题：{wrong_item.get('stem_text')}
知识点：{', '.join(wrong_item.get('knowledge_points') or [])}
错因：{', '.join(wrong_item.get('error_tags') or [])} — {wrong_item.get('error_analysis')}
只输出 JSON：
{{
  "stem_text": "变式题题干（公式用 $...$）",
  "qtype": "{wrong_item.get('qtype') or '解答题'}",
  "options": [],
  "answer_text": "标准答案",
  "analysis_text": "分步解析（强调避坑要点）"
}}"""
        d = self._ask(prompt, [])
        if not isinstance(d, dict):
            d = {}
        return {
            "stem_text": mathfmt.repair_latex_text(str(d.get("stem_text") or "").strip()),
            "qtype": str(d.get("qtype") or wrong_item.get("qtype") or "解答题"),
            "options": [mathfmt.repair_latex_text(str(x).strip()) for x in (d.get("options") or []) if str(x).strip()],
            "answer_text": mathfmt.repair_latex_text(str(d.get("answer_text") or "").strip()),
            "analysis_text": mathfmt.repair_latex_text(str(d.get("analysis_text") or "").strip()),
        }

    def generate_setter_report(self, handout_title: str, items_payload: list[dict], subject: str) -> list[dict]:
        compact = json.dumps(items_payload, ensure_ascii=False)[:9000]
        prompt = f"""你是资深{subject}教研员，请参照《命题者说》的六模块分析框架（试题解读、思路分析、可能的出题思路、题目陷阱与可能误区、教学改进建议、知识关联），为组卷《{handout_title}》中的每道题目生成可用于教师课堂讲评的出卷分析报告。
【重要证据约束】：
- 严禁编造官方命题者意图、难度系数或未提供的学生实测分值；涉及出题思路时使用“从题面推测”“可能的设计意图”等严谨表述。
- 每道题必须对应输入里的 `item_id`，不要漏题，也不要编造输入里不存在的条件。
组卷题目与关联原错题数据：
{compact}
只输出 JSON：
{{"items":[{{
  "item_id": 1,
  "interpretation": "试题解读：核心任务、条件与限制语的作用、核心考点",
  "thinking_chain": "思路分析：题目设计 → 学生所需关键操作/转化 → 可观察能力",
  "possible_design": "可能的出题思路：基于题面推测如何针对原错题痛点进行变式设问",
  "traps": "题目陷阱与可能误区：诱因、容易出现的错误操作、自查核验方法",
  "teaching_advice": "教学改进建议：课堂追问话术、对比例或纠偏动作",
  "knowledge_links": "知识关联：前置概念 → 核心考点 → 迁移方向"
}}]}}"""
        data = self._ask(prompt, [])
        raw = data.get("items") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out = []
        for it in raw or []:
            if not isinstance(it, dict) or it.get("item_id") is None:
                continue
            out.append(
                {
                    "item_id": int(it["item_id"]),
                    "interpretation": str(it.get("interpretation") or "").strip(),
                    "thinking_chain": str(it.get("thinking_chain") or "").strip(),
                    "possible_design": str(it.get("possible_design") or "").strip(),
                    "traps": str(it.get("traps") or "").strip(),
                    "teaching_advice": str(it.get("teaching_advice") or "").strip(),
                    "knowledge_links": str(it.get("knowledge_links") or "").strip(),
                }
            )
        return out

    def generate_qcard_solutions(self, items_payload: list[dict], course_name: str, kp_candidates: list[str]) -> list[dict]:
        compact = json.dumps(items_payload, ensure_ascii=False)[:10000]
        kp_hint = "、".join(kp_candidates[:220])
        prompt = f"""你是资深{course_name}学科命题与教研专家。请为下面每道题目生成可直接录入正式题库的【标准答案】、【纯解题答案解析】以及【精确知识点匹配】。
【严格要求】：
1. `answer`：只填本题客观标准答案。
   - 单选题/多选题只填选项字母（如 "B" 或 "AC"），不要带解释文字；
   - 判断题填 "正确" 或 "错误"；
   - 填空题若有多空，按顺序用中文分号 `；` 分隔各空答案；
   - 解答/实验/简答题给出完整规范答案。
2. `explanation`：只写**题目本身的解题思路、推导过程与选项逐项辨析**（数学公式用 $...$，化学式可用 $\\ce{{...}}$）。**严禁写入任何“学生错选”“错因分析”“作答痕迹”“老师讲评提示”等与原题解答无关的内容**！
3. `knowledge_points`：必须优先从下方【{course_name}知识点候选集】中挑选 1~5 个最贴合的**精确原名**（保持一字不差）；若候选集为空再填最规范的学科考点名。
【{course_name}知识点候选集】：
{kp_hint or '（暂无预设候选集，请给出规范考点名称）'}

待处理题目列表：
{compact}

只输出 JSON：
{{"items":[{{
  "item_key": "原样对应输入中的 item_key",
  "answer": "标准答案",
  "explanation": "纯净的题目解题答案解析（不含错因）",
  "knowledge_points": ["精确知识点1", "精确知识点2"]
}}]}}"""
        data = self._ask(prompt, [])
        raw = data.get("items") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out = []
        for it in raw or []:
            if not isinstance(it, dict) or not it.get("item_key"):
                continue
            out.append(
                {
                    "item_key": str(it["item_key"]).strip(),
                    "answer": str(it.get("answer") or "").strip(),
                    "explanation": str(it.get("explanation") or "").strip(),
                    "knowledge_points": _strs(it.get("knowledge_points"))[:5],
                }
            )
        return out
