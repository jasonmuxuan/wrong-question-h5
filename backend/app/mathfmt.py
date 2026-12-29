"""离线公式修复与排版：
1. JSON 字符串内未双写反斜杠的 LaTeX 保护状态机（防止 \\frac/\\begin 等被吃成控制字符）；
2. 幂等公式文本修复（恢复历史控制字符残片、修复 cases/aligned 单反斜杠换行、安全包裹裸 LaTeX）；
3. 导出 HTML 使用离线内联 KaTeX + mhchem 渲染（保留无 JS 可读降级兜底）。
"""
from __future__ import annotations

import html
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterator

SYM = {
    "times": "×", "div": "÷", "cdot": "·", "pm": "±", "mp": "∓", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥",
    "leqslant": "≤", "geqslant": "≥", "neq": "≠", "ne": "≠", "approx": "≈", "angle": "∠", "triangle": "△",
    "circ": "°", "degree": "°", "pi": "π", "alpha": "α", "beta": "β", "gamma": "γ", "theta": "θ", "lambda": "λ",
    "mu": "μ", "rho": "ρ", "omega": "ω", "Delta": "Δ", "Rightarrow": "⇒", "rightarrow": "→", "longrightarrow": "→",
    "rightleftharpoons": "⇌", "Leftrightarrow": "⇔", "to": "→", "uparrow": "↑", "downarrow": "↓",
    "because": "∵", "therefore": "∴", "cdots": "⋯", "ldots": "…", "dots": "…", "infty": "∞",
    "parallel": "∥", "perp": "⊥", "cong": "≌", "sim": "∽", "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆",
    "cup": "∪", "cap": "∩", "emptyset": "∅", "varnothing": "∅", "odot": "⊙", "bigcirc": "○",
    "quad": " ", "qquad": "  ", ",": " ", ";": " ", ":": " ", " ": " ", "%": "%", "{": "{", "}": "}",
    "_": "_", "#": "#", "&": "&", "prime": "′", "lt": "<", "gt": ">", "forall": "∀", "exists": "∃",
    "square": "□", "Box": "□", "star": "★", "bot": "⊥", "mid": "|", "vert": "|", "lbrace": "{", "rbrace": "}",
    "sin": "sin", "cos": "cos", "tan": "tan", "cot": "cot", "sec": "sec", "csc": "csc", "log": "log", "ln": "ln",
    "lg": "lg", "lim": "lim", "max": "max", "min": "min", "sum": "∑", "prod": "∏", "int": "∫",
}
SKIP = {"left", "right", "displaystyle", "textstyle", "scriptstyle", "big", "Big", "bigg", "Bigg", "limits", "nolimits", "!"}
TEXTCMD = {"text", "mathrm", "textbf", "mathbf", "mathit", "textrm", "operatorname", "mbox", "boldsymbol", "mathbb", "mathcal", "ce"}

# JSON 解析前用于区分控制字符转义与 LaTeX 命令的高确定性词根
_BF_LATEX_ROOTS = {
    "b": (
        "begin", "beta", "bar", "because", "binom", "boldsymbol", "boxed", "bullet",
        "big", "Big", "bigg", "Bigg", "bigcup", "bigcap", "bot", "bmatrix", "bmod", "bf",
    ),
    "f": ("frac", "forall", "flat", "frown"),
}
_TRN_MATH_ROOTS = {
    "t": ("times", "theta", "text", "textrm", "textbf", "textit", "tan", "triangle", "therefore", "tfrac", "tau", "tilde", "top", "to"),
    "r": ("rightarrow", "Rightarrow", "rightleftharpoons", "right", "rho", "rceil", "rfloor", "rangle", "rbrace", "rm"),
    "n": ("neq", "ne", "nabla", "notin", "nrightarrow", "neg", "nu"),
}

_ROW_ENVS = (
    "cases", "dcases", "rcases", "aligned", "align", "align*", "gathered", "gather",
    "array", "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix", "split",
)
_ENV_BLOCK_RE = re.compile(
    r"\\begin\{(" + "|".join(re.escape(e) for e in _ROW_ENVS) + r")\}([\s\S]*?)\\end\{\1\}"
)

_HEX4_RE = re.compile(r"^[0-9a-fA-F]{4}")


def _matches_root(s: str, pos: int, roots: tuple[str, ...]) -> bool:
    """检查 s[pos:] 是否以 roots 中某个命令开头且后接非字母字符（避免误伤英文单词）。"""
    for root in roots:
        if s.startswith(root, pos):
            end = pos + len(root)
            if end >= len(s) or not s[end].isalpha():
                return True
    return False


def sanitize_json_latex_escapes(raw: str) -> str:
    """JSON 字符串字面量状态机：保护未双写反斜杠的 LaTeX 命令，不破坏合法 JSON 转义与普通换行。"""
    if not raw or "\\" not in raw:
        return raw

    out: list[str] = []
    i = 0
    n = len(raw)
    in_str = False
    in_math = False
    math_delim = ""

    while i < n:
        ch = raw[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
                in_math = False
                math_delim = ""
            i += 1
            continue

        # 位于 JSON 字符串字面量内部
        if ch == '"':
            in_str = False
            in_math = False
            math_delim = ""
            out.append(ch)
            i += 1
            continue

        if ch == "$":
            if i + 1 < n and raw[i + 1] == "$":
                if not in_math:
                    in_math, math_delim = True, "$$"
                elif math_delim == "$$":
                    in_math, math_delim = False, ""
                out.append("$$")
                i += 2
                continue
            if not in_math:
                in_math, math_delim = True, "$"
            elif math_delim == "$":
                in_math, math_delim = False, ""
            out.append("$")
            i += 1
            continue

        if ch != "\\":
            out.append(ch)
            i += 1
            continue

        # 遇到反斜杠
        if i + 1 >= n:
            out.append("\\\\")
            i += 1
            continue

        nxt = raw[i + 1]

        # 成对合法转义：\\"、\\\\、\\/
        if nxt in ('"', "\\", "/"):
            if nxt == "\\" and i + 2 < n:
                # 若已经是 \\( 或 \\[，同步追踪数学上下文
                after = raw[i + 2]
                if after in ("(", "[") and not in_math:
                    in_math, math_delim = True, after
                elif after == ")" and in_math and math_delim == "(":
                    in_math, math_delim = False, ""
                elif after == "]" and in_math and math_delim == "[":
                    in_math, math_delim = False, ""
            out.append("\\")
            out.append(nxt)
            i += 2
            continue

        if nxt == "u":
            if _HEX4_RE.match(raw[i + 2 : i + 6]):
                out.append("\\u")
                i += 2
            else:
                out.append("\\\\u")
                i += 2
            continue

        if nxt in ("b", "f"):
            if _matches_root(raw, i + 1, _BF_LATEX_ROOTS[nxt]):
                if not in_math and raw.startswith("begin{", i + 1):
                    in_math, math_delim = True, "env"
                out.append("\\\\")
                out.append(nxt)
            else:
                out.append("\\")
                out.append(nxt)
            i += 2
            continue

        if nxt in ("t", "r", "n"):
            if in_math and _matches_root(raw, i + 1, _TRN_MATH_ROOTS[nxt]):
                out.append("\\\\")
                out.append(nxt)
            else:
                out.append("\\")
                out.append(nxt)
            i += 2
            continue

        # 其余非合法 JSON 转义字符（如 \alpha, \sqrt, \ce, \left, \pi, \{, \(, \end 等）全部补双反斜杠
        if nxt in ("(", "[") and not in_math:
            in_math, math_delim = True, nxt
        elif nxt == ")" and in_math and math_delim == "(":
            in_math, math_delim = False, ""
        elif nxt == "]" and in_math and math_delim == "[":
            in_math, math_delim = False, ""
        elif nxt == "e" and raw.startswith("end{", i + 1) and math_delim == "env":
            in_math, math_delim = False, ""
        out.append("\\\\")
        out.append(nxt)
        i += 2

    return "".join(out)


def _is_likely_currency(inner: str, before: str, after: str) -> bool:
    """区分英语/中文题中的货币金额（如 $5 and $10、花了 $5 买了...又花 $10）与真正数学公式。"""
    s = inner.strip()
    if not s:
        return True
    if re.match(r"^\d+(?:[.,]\d+)?\s*[\u4e00-\u9fff]", s) and not re.search(r"[=<>^_]", s):
        return True
    if "\\" in s or "^" in s or "_" in s or "=" in s or "<" in s or ">" in s:
        return False
    # 以数字开头且中间含多个英文单词（如 "5 and the price is "）
    if re.match(r"^\d+(?:[.,]\d+)?\s+[A-Za-z]{2,}", s):
        return True
    # 包含 3 个以上完整英文词且无常见数学运算符
    words = re.findall(r"[A-Za-z]{2,}", s)
    if len(words) >= 3 and not re.search(r"[+\-*/=<>≤≥±×÷·∈⊂∪∩]", s):
        return True
    return False


_RAW_MATH_RE = re.compile(r"\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$|\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]")


def iter_math_segments(text: str) -> Iterator[tuple[str, str, bool]]:
    """切分文本为 ('text'|'math', content, is_display)，跳过明显货币 $5...$10。"""
    if not text:
        return
    pos = 0
    n = len(text)
    while pos < n:
        m = _RAW_MATH_RE.search(text, pos)
        if not m:
            if pos < n:
                yield ("text", text[pos:], False)
            break
        is_single_dollar = m.group(2) is not None
        if is_single_dollar and _is_likely_currency(m.group(2), text[: m.start()], text[m.end() :]):
            # 仅跳过起始的 $，继续往后扫描
            yield ("text", text[pos : m.start() + 1], False)
            pos = m.start() + 1
            continue
        if m.start() > pos:
            yield ("text", text[pos : m.start()], False)
        is_display = (m.group(1) is not None) or (m.group(4) is not None)
        body = (m.group(1) if m.group(1) is not None else
                m.group(2) if m.group(2) is not None else
                m.group(3) if m.group(3) is not None else
                m.group(4) or "")
        yield ("math", body, is_display)
        pos = m.end()


def _repair_env_row_breaks(tex: str) -> str:
    """修复 cases/aligned/array 等环境内因 JSON 吃掉反斜杠变成单个 \\ 的行分隔符（不误伤合法 \\ 空格）。"""
    if "\\begin{" not in tex:
        return tex

    def _fix_body(m: re.Match[str]) -> str:
        env, body = m.group(1), m.group(2)
        # 若环境内已存在合法的双反斜杠 \\ 换行符，说明没有被 JSON 吃掉，绝不误改显式空格 "\ "
        if r"\\" in body:
            return m.group(0)
        fixed = re.sub(r"(?<!\\)\\(?!\\)(?=\r?\n)", r"\\\\", body)
        fixed = re.sub(r"(?<!\\)(?<![,;])\\(?!\\)\s+(?=[A-Za-z0-9(\[\-+])", r" \\\\ ", fixed)
        # 兜底：无空格紧贴单字母变量与运算符（如 "x=1\y=2"），避开真正 LaTeX 命令（2+字母）
        fixed = re.sub(r"(?<!\\)\\(?!\\)(?=[A-Za-z]\s*[=<>≤≥+\-])", r"\\\\ ", fixed)
        return f"\\begin{{{env}}}{fixed}\\end{{{env}}}"

    return _ENV_BLOCK_RE.sub(_fix_body, tex)


def _recover_control_chars_global(text: str) -> str:
    """恢复历史上被 json.loads 吃成 \\x0c (\\f) / \\x08 (\\b) 的 LaTeX 命令。"""
    if "\x0c" not in text and "\x08" not in text:
        return text
    s = re.sub(r"\x0c(rac|orall|lat|rown)\b", r"\\f\1", text)
    s = re.sub(r"\x0c(rac)(?=\{|\s|[A-Za-z0-9α-ωΑ-Ω])", r"\\f\1", s)
    s = re.sub(
        r"\x08(egin|eta|ar|ecause|inom|oldsymbol|oxed|igg|igcup|igcap|ig|ot|matrix|mod|ullet|f)(?![A-Za-z])",
        r"\\b\1",
        s,
    )
    return s


def _recover_control_chars_in_math(tex: str) -> str:
    """数学公式内部恢复 \\x09 (\\t) / \\x0d (\\r) / 残留 \\x0c / \\x08。"""
    s = _recover_control_chars_global(tex)
    s = re.sub(r"\x09(imes|heta|extrm|extbf|extit|ext|an|riangle|herefore|frac|au|ilde|op|o)(?![A-Za-z])", r"\\t\1", s)
    s = re.sub(r"\x0d(ightarrow|ightleftharpoons|ight|ho|ceil|floor|angle|brace|m)(?![A-Za-z])", r"\\r\1", s)
    # 清除数学公式内残留的不可见控制字符（避免渲染成 ↑ 或方块）
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)
    return _repair_env_row_breaks(s)


def _read_balanced(s: str, i: int, open_ch: str = "{", close_ch: str = "}") -> int:
    """从 s[i] == open_ch 读取到匹配的 close_ch 之后的索引；若未闭合返回 len(s)。"""
    if i >= len(s) or s[i] != open_ch:
        return i
    depth = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(s)


_BARE_CMD_2ARG = {"frac", "dfrac", "tfrac", "binom"}
_BARE_CMD_1ARG = {"sqrt", "ce", "overrightarrow", "overline", "underline", "vec", "bar", "boxed", "mathrm", "text", "mathbf", "mathbb", "hat", "tilde"}
_BARE_CMD_0ARG = {
    "therefore", "because", "times", "div", "cdot", "pm", "mp", "leq", "le", "geq", "ge", "leqslant", "geqslant",
    "neq", "ne", "approx", "angle", "triangle", "parallel", "perp", "cong", "sim", "infty", "emptyset",
    "alpha", "beta", "gamma", "theta", "lambda", "mu", "rho", "omega", "pi", "Delta",
    "rightarrow", "Rightarrow", "leftrightarrow", "Leftrightarrow", "rightleftharpoons", "longrightarrow",
    "in", "notin", "subset", "subseteq", "cup", "cap", "bigcirc", "odot", "circ", "degree",
}
_BARE_TRIGGER_RE = re.compile(
    r"\\(?:begin\{[A-Za-z*]+\}|(?:d|t)?frac|binom|sqrt|ce|overrightarrow|overline|vec|bar|boxed|mathrm|mathbf|mathbb|"
    + "|".join(sorted(_BARE_CMD_0ARG, key=len, reverse=True))
    + r")(?![A-Za-z])"
)
_MATH_EDGE_LEFT_RE = re.compile(r"[A-Za-z0-9α-ωΑ-Ωπ°′″+\-−=<>≤≥≠±×÷·/()\[\]|^_.,\s]+$")
_MATH_EDGE_RIGHT_RE = re.compile(r"^[A-Za-z0-9α-ωΑ-Ωπ°′″+\-−=<>≤≥≠±×÷·/()\[\]|^_]*")


def _wrap_bare_latex_plain(plain: str) -> str:
    """仅对纯文本段（不含已有 $..$ 与 HTML 标签）中裸露的 LaTeX 结构做花括号平衡包裹。"""
    if not plain or "\\" not in plain:
        return plain
    out: list[str] = []
    pos = 0
    n = len(plain)

    while pos < n:
        m = _BARE_TRIGGER_RE.search(plain, pos)
        if not m:
            out.append(plain[pos:])
            break
        start = m.start()
        cmd_full = m.group(0)

        # 确定裸 LaTeX 结构的精确结束位置
        end = m.end()
        if cmd_full.startswith("\\begin{"):
            env_name = cmd_full[7:-1]
            end_tag = f"\\end{{{env_name}}}"
            idx_end = plain.find(end_tag, end)
            end = (idx_end + len(end_tag)) if idx_end != -1 else n
        else:
            cmd_name = cmd_full[1:]
            if cmd_name == "sqrt":
                while end < n and plain[end] == " ":
                    end += 1
                if end < n and plain[end] == "[":
                    end = _read_balanced(plain, end, "[", "]")
                while end < n and plain[end] == " ":
                    end += 1
                if end < n and plain[end] == "{":
                    end = _read_balanced(plain, end)
            elif cmd_name in _BARE_CMD_2ARG:
                for _ in range(2):
                    while end < n and plain[end] == " ":
                        end += 1
                    if end < n and plain[end] == "{":
                        end = _read_balanced(plain, end)
                    elif end < n:
                        end += 1
            elif cmd_name in _BARE_CMD_1ARG:
                while end < n and plain[end] == " ":
                    end += 1
                if end < n and plain[end] == "{":
                    end = _read_balanced(plain, end)

        # 向右连续吸收紧邻的同一公式表达式（如 \frac{2\pi}{3} + 2k\pi 或 \frac{\alpha}{2}）
        while end < n:
            rest = plain[end:]
            if rest.startswith("\\"):
                m2 = _BARE_TRIGGER_RE.match(plain, end)
                if m2:
                    c2 = m2.group(0)[1:]
                    end = m2.end()
                    if c2 in _BARE_CMD_2ARG:
                        for _ in range(2):
                            while end < n and plain[end] == " ":
                                end += 1
                            end = _read_balanced(plain, end) if (end < n and plain[end] == "{") else min(n, end + 1)
                    elif c2 in _BARE_CMD_1ARG:
                        while end < n and plain[end] == " ":
                            end += 1
                        if end < n and plain[end] == "{":
                            end = _read_balanced(plain, end)
                    continue
                break
            rm = _MATH_EDGE_RIGHT_RE.match(rest)
            if rm and rm.group(0):
                frag = rm.group(0)
                # 避免吞掉末尾的题目括号如 "()" 或 "（）"
                if frag.endswith("()"):
                    frag = frag[:-2]
                if not frag:
                    break
                end += len(frag)
                # 吸收上下标花括号
                if end < n and plain[end] == "{":
                    end = _read_balanced(plain, end)
                    continue
                break
            break

        # 向左适度吸收紧邻的符号/变量（如 "α="、"-", "x^2+"），不跨越中文和句末标点
        prefix_slice = plain[pos:start]
        lm = _MATH_EDGE_LEFT_RE.search(prefix_slice)
        absorb_left = 0
        if lm:
            cand = lm.group(0)
            # 去掉最左侧的前导空白和不属于公式开头的标点/题号括号
            trimmed = re.sub(r"^[\s.,;:()\[\]]+", "", cand)
            # 仅当左侧是紧凑数学前缀（如 "α="、"-"、"x="、"k·"）时吸收
            if trimmed and len(trimmed) <= 24 and not re.search(r"[A-Za-z]{4,}", trimmed):
                absorb_left = len(trimmed)

        real_start = start - absorb_left
        # 尾部不吞入句末标点
        while end > start and plain[end - 1] in ",.;:!?":
            end -= 1

        out.append(plain[pos:real_start])
        expr = _repair_env_row_breaks(plain[real_start:end].strip())
        if "\n" in expr or expr.startswith("\\begin{"):
            out.append(f"$${expr}$$")
        else:
            out.append(f"${expr}$")
        pos = end

    return "".join(out)


_HTML_TAG_RE = re.compile(r"(<[^>]+>)")


def repair_latex_text(text: str | None) -> str:
    """幂等清洗公式文本：恢复历史控制字符、修复 cases 单斜杠换行、安全包裹裸 LaTeX。"""
    if not text:
        return ""
    s = _recover_control_chars_global(text)
    out: list[str] = []
    for kind, content, is_display in iter_math_segments(s):
        if kind == "math":
            fixed = _recover_control_chars_in_math(content)
            if is_display:
                out.append(f"$${fixed}$$")
            else:
                out.append(f"${fixed}$")
        else:
            # 跳过 HTML 标签内部（如 data-latex="..."），只清洗纯文本段
            if "<" in content and ">" in content:
                parts = _HTML_TAG_RE.split(content)
                for p in parts:
                    out.append(p if (p.startswith("<") and p.endswith(">")) else _wrap_bare_latex_plain(p))
            else:
                out.append(_wrap_bare_latex_plain(content))
    return "".join(out)


# ─────────────────────────────────────────────────────────────────────────────
# 轻量无 JS 兜底 HTML 解析器（离线 HTML 首屏/禁脚本环境仍可读，不再出现 begincases）
# ─────────────────────────────────────────────────────────────────────────────

class _P:
    def __init__(self, s: str):
        self.s, self.i = s, 0

    def peek(self):
        return self.s[self.i] if self.i < len(self.s) else ""

    def group(self) -> str:
        while self.peek() == " ":
            self.i += 1
        if self.peek() == "{":
            self.i += 1
            out = self.seq("}")
            self.i += 1
            return out
        return self.atom()

    def raw_group(self) -> str:
        while self.peek() == " ":
            self.i += 1
        if self.peek() != "{":
            ch = self.peek()
            self.i += 1
            return ch
        depth, start = 0, self.i
        while self.i < len(self.s):
            if self.s[self.i] == "{":
                depth += 1
            elif self.s[self.i] == "}":
                depth -= 1
                if depth == 0:
                    self.i += 1
                    return self.s[start + 1 : self.i - 1]
            self.i += 1
        return self.s[start + 1 :]

    def _render_env(self, env: str, body: str) -> str:
        rows = [r.strip() for r in re.split(r"\\\\", body) if r.strip()]
        rendered_rows = []
        for r in rows:
            cells = [c.strip() for c in r.split("&")]
            rendered_rows.append(" ".join(_P(c).seq() for c in cells))
        inner = "".join(f'<span class="env-row">{r}</span>' for r in rendered_rows)
        if "cases" in env:
            return f'<span class="cases"><span class="cases-brace">{{</span><span class="cases-body">{inner}</span></span>'
        return f'<span class="cases"><span class="cases-body">{inner}</span></span>'

    def atom(self) -> str:
        ch = self.peek()
        if not ch:
            return ""
        if ch == "\\":
            m = re.match(r"\\([A-Za-z]+|.)", self.s[self.i :])
            name = m.group(1)
            self.i += len(m.group(0))
            if name == "begin":
                env = self.raw_group().strip()
                end_tok = f"\\end{{{env}}}"
                idx = self.s.find(end_tok, self.i)
                if idx != -1:
                    body = self.s[self.i : idx]
                    self.i = idx + len(end_tok)
                    return self._render_env(env, body)
                return ""
            if name == "end":
                self.raw_group()
                return ""
            if name == "\\":
                return "<br>"
            if name in ("frac", "dfrac", "tfrac"):
                a, b = self.group(), self.group()
                return f'<span class="frac"><span class="num">{a}</span><span class="den">{b}</span></span>'
            if name == "sqrt":
                idx = ""
                if self.peek() == "[":
                    j = self.s.find("]", self.i)
                    if j != -1:
                        idx = f'<sup class="rt">{html.escape(self.s[self.i + 1 : j])}</sup>'
                        self.i = j + 1
                body = self.group()
                return f'<span class="sqrt">{idx}<span class="sqrt-sym">√</span><span class="sqrt-body">{body}</span></span>'
            if name == "ce":
                raw = self.raw_group()
                # 轻量化学式下标降级：H2O -> H₂O（完整排版由 KaTeX mhchem 接管）
                chem = re.sub(r"([A-Za-z)\]])(\d+)", r"\1<sub>\2</sub>", html.escape(raw))
                chem = chem.replace("-&gt;", "→").replace("&lt;=&gt;", "⇌")
                return f'<span class="tx">{chem}</span>'
            if name == "boxed":
                return f'<span style="border:1px solid currentColor;padding:0 3px">{self.group()}</span>'
            if name in TEXTCMD:
                return f'<span class="tx">{html.escape(self.raw_group())}</span>'
            if name in ("overline", "bar"):
                return f'<span style="text-decoration:overline">{self.group()}</span>'
            if name in ("overrightarrow", "vec"):
                return f"{self.group()}<sup>→</sup>"
            if name in SKIP:
                return ""
            return html.escape(SYM.get(name, name))
        self.i += 1
        if ch in "^_":
            g = self.group()
            return f"<sup>{g}</sup>" if ch == "^" else f"<sub>{g}</sub>"
        if ch in "{}":
            return ""
        if ch == "-":
            return "−"
        if ch == "~":
            return " "
        return html.escape(ch)

    def seq(self, stop: str = "") -> str:
        out = []
        while self.i < len(self.s) and (not stop or self.peek() != stop):
            if self.peek() == "{":
                self.i += 1
                out.append(self.seq("}"))
                self.i += 1
            else:
                out.append(self.atom())
        return "".join(out)


def tex(s: str, display: bool = False) -> str:
    clean = _recover_control_chars_in_math(s).strip()
    try:
        fallback = _P(clean).seq()
    except Exception:  # noqa: BLE001
        fallback = html.escape(clean)
    esc_tex = html.escape(clean, quote=True)
    disp = "1" if display else "0"
    cls = "wqh-math wqh-math-display m" if display else "wqh-math m"
    return f'<span class="{cls}" data-latex="{esc_tex}" data-display="{disp}">{fallback}</span>'


def render(text: str | None) -> str:
    if not text:
        return ""
    repaired = repair_latex_text(text)
    out: list[str] = []
    for kind, content, is_display in iter_math_segments(repaired):
        if kind == "math":
            out.append(tex(content, display=is_display))
        else:
            out.append(html.escape(content))
    return "".join(out).replace("\n", "<br>")


def to_gddoc_html(text: str | None) -> str:
    """转为讲义编辑器 gd-question 协议 HTML（inline-math / display-math span）。"""
    if not text:
        return "<p></p>"
    repaired = repair_latex_text(text)
    out: list[str] = []
    for kind, content, is_display in iter_math_segments(repaired):
        if kind == "math":
            raw_tex = _recover_control_chars_in_math(content).strip()
            escaped_tex = html.escape(raw_tex, quote=True)
            dtype = "display-math" if is_display else "inline-math"
            out.append(f'<span data-latex="{escaped_tex}" data-type="{dtype}"></span>')
        else:
            out.append(html.escape(content))
    joined = "".join(out).replace("\n", "<br>")
    return f"<p>{joined}</p>"


# ─────────────────────────────────────────────────────────────────────────────
# 离线内联 KaTeX + mhchem 资产注入（按需注入，仅在 HTML 含公式时附加）
# ─────────────────────────────────────────────────────────────────────────────

_KATEX_DIR = Path(__file__).resolve().parent / "assets" / "katex"

FALLBACK_MATH_CSS = (
    ".cases{display:inline-flex;align-items:center;vertical-align:middle;margin:0 2px}"
    ".cases-brace{font-size:2.1em;line-height:.9;font-weight:300;margin-right:3px}"
    ".cases-body{display:inline-flex;flex-direction:column;text-align:left;line-height:1.35}"
    ".env-row{display:block}"
    ".wqh-math-display{display:block;text-align:center;margin:6px 0}"
)

_KATEX_HYDRATE_JS = r"""
(function(){
  function hydrate(){
    if(typeof katex==='undefined') return;
    var nodes=document.querySelectorAll('.wqh-math[data-latex]');
    for(var i=0;i<nodes.length;i++){
      var el=nodes[i];
      var src=el.getAttribute('data-latex')||'';
      if(!src) continue;
      try{
        katex.render(src, el, {
          displayMode: el.getAttribute('data-display')==='1',
          throwOnError: false,
          strict: false,
          trust: false
        });
      }catch(e){}
    }
  }
  if(document.readyState==='loading'){
    document.addEventListener('DOMContentLoaded', hydrate);
  }else{
    hydrate();
  }
  window.wqhPrint=function(){
    hydrate();
    if(document.fonts&&document.fonts.ready){
      document.fonts.ready.then(function(){window.print();});
    }else{
      window.print();
    }
  };
})();
"""


@lru_cache(maxsize=1)
def _load_katex_bundle() -> tuple[str, str, str]:
    css_p = _KATEX_DIR / "katex-inline.min.css"
    js_p = _KATEX_DIR / "katex.min.js"
    mh_p = _KATEX_DIR / "mhchem.min.js"
    if not (css_p.is_file() and js_p.is_file()):
        return "", "", ""
    css = css_p.read_text("utf-8")
    js = js_p.read_text("utf-8")
    mh = mh_p.read_text("utf-8") if mh_p.is_file() else ""
    return css, js, mh


def katex_html_assets(html_body: str) -> tuple[str, str]:
    """返回 (head_style_tag, tail_script_tags)。若正文不含公式，仅返回极简兜底打印函数。"""
    if 'class="wqh-math' not in (html_body or ""):
        return "", "<script>window.wqhPrint=function(){window.print();};</script>"
    css, js, mh = _load_katex_bundle()
    if not css or not js:
        return f"<style>{FALLBACK_MATH_CSS}</style>", "<script>window.wqhPrint=function(){window.print();};</script>"
    # 防止 JS 内意外出现 </script> 闭合标签
    safe_js = js.replace("</script>", "<\\/script>")
    safe_mh = mh.replace("</script>", "<\\/script>")
    head_css = f"<style>{FALLBACK_MATH_CSS}\n{css}</style>"
    tail_js = f"<script>{safe_js}</script>" + (f"<script>{safe_mh}</script>" if safe_mh else "") + f"<script>{_KATEX_HYDRATE_JS}</script>"
    return head_css, tail_js


# 避免几何题“点A.”、“角B.”等误触发选项拆分
_OPT = re.compile(r"(?:^|\n|\s|(?<=[）)。；;]))(?<![点角边线段圆弧形∠△⊙])([A-D])[\.．、]\s*")


def split_options(stem: str) -> tuple[str, list[str]]:
    ms = [m for m in _OPT.finditer(stem or "")]
    letters = [m.group(1) for m in ms]
    for k in range(len(ms)):
        if letters[k : k + 4] == ["A", "B", "C", "D"]:
            sel = ms[k : k + 4]
            opts = [stem[sel[j].end() : sel[j + 1].start() if j < 3 else len(stem)].strip() for j in range(4)]
            # 额外防误拆：至少 3 个选项非空且不能全部是单字符几何点名
            if sum(1 for o in opts if o) >= 3:
                return stem[: sel[0].start()].rstrip(), [f"{chr(65 + j)}. {opts[j]}" for j in range(4)]
    return stem, []
