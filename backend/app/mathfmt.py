"""离线公式排版：将题干中的 LaTeX（$..$ / \\(..\\) / \\[..\\]）渲染为离线可打印 HTML。"""
from __future__ import annotations

import html
import re

SYM = {
    "times": "×", "div": "÷", "cdot": "·", "pm": "±", "mp": "∓", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥",
    "leqslant": "≤", "geqslant": "≥", "neq": "≠", "ne": "≠", "approx": "≈", "angle": "∠", "triangle": "△",
    "circ": "°", "degree": "°", "pi": "π", "alpha": "α", "beta": "β", "gamma": "γ", "theta": "θ", "lambda": "λ",
    "mu": "μ", "rho": "ρ", "omega": "ω", "Delta": "Δ", "Rightarrow": "⇒", "rightarrow": "→", "Leftrightarrow": "⇔",
    "to": "→", "because": "∵", "therefore": "∴", "cdots": "⋯", "ldots": "…", "dots": "…", "infty": "∞",
    "parallel": "∥", "perp": "⊥", "cong": "≌", "sim": "∽", "in": "∈", "notin": "∉", "subset": "⊂", "cup": "∪",
    "cap": "∩", "emptyset": "∅", "odot": "⊙", "quad": " ", "qquad": "  ", ",": " ", ";": " ",
    " ": " ", "%": "%", "{": "{", "}": "}", "_": "_", "#": "#", "&": "&", "prime": "′", "lt": "<", "gt": ">",
    "square": "□", "Box": "□", "star": "★", "bot": "⊥", "mid": "|", "vert": "|", "lbrace": "{", "rbrace": "}",
}
SKIP = {"left", "right", "displaystyle", "textstyle", "big", "Big", "bigg", "Bigg", "limits", "nolimits", "!"}
TEXTCMD = {"text", "mathrm", "textbf", "mathbf", "mathit", "textrm", "operatorname", "mbox", "boldsymbol", "mathbb"}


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

    def atom(self) -> str:
        ch = self.peek()
        if not ch:
            return ""
        if ch == "\\":
            m = re.match(r"\\([A-Za-z]+|.)", self.s[self.i :])
            name = m.group(1)
            self.i += len(m.group(0))
            if name in ("frac", "dfrac", "tfrac"):
                a, b = self.group(), self.group()
                return f'<span class="frac"><span class="num">{a}</span><span class="den">{b}</span></span>'
            if name == "sqrt":
                idx = ""
                if self.peek() == "[":
                    j = self.s.index("]", self.i)
                    idx = f'<sup class="rt">{html.escape(self.s[self.i + 1 : j])}</sup>'
                    self.i = j + 1
                body = self.group()
                return f'<span class="sqrt">{idx}<span class="sqrt-sym">√</span><span class="sqrt-body">{body}</span></span>'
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
            return " "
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


def tex(s: str) -> str:
    try:
        return f'<span class="m">{_P(s).seq()}</span>'
    except Exception:  # noqa: BLE001
        return f'<span class="m">{html.escape(s)}</span>'


_MATH = re.compile(r"\$\$(.+?)\$\$|\$(.+?)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]", re.S)


def render(text: str | None) -> str:
    if not text:
        return ""
    out, pos = [], 0
    for m in _MATH.finditer(text):
        out.append(html.escape(text[pos : m.start()]))
        out.append(tex(next(g for g in m.groups() if g is not None)))
        pos = m.end()
    out.append(html.escape(text[pos:]))
    return "".join(out).replace("\n", "<br>")


def to_gddoc_html(text: str | None) -> str:
    """转为讲义编辑器 gd-question 协议 HTML（inline-math span）。"""
    if not text:
        return "<p></p>"
    out, pos = [], 0
    for m in _MATH.finditer(text):
        out.append(html.escape(text[pos : m.start()]))
        raw_tex = next(g for g in m.groups() if g is not None).strip()
        escaped_tex = html.escape(raw_tex, quote=True)
        out.append(f'<span data-latex="{escaped_tex}" data-type="inline-math"></span>')
        pos = m.end()
    out.append(html.escape(text[pos:]))
    joined = "".join(out).replace("\n", "<br>")
    return f"<p>{joined}</p>"


_OPT = re.compile(r"(?:^|\s|(?<=[）)。；;]))([A-D])[\.．、]\s*")


def split_options(stem: str) -> tuple[str, list[str]]:
    ms = [m for m in _OPT.finditer(stem or "")]
    letters = [m.group(1) for m in ms]
    for k in range(len(ms)):
        if letters[k : k + 4] == ["A", "B", "C", "D"]:
            sel = ms[k : k + 4]
            opts = [stem[sel[j].end() : sel[j + 1].start() if j < 3 else len(stem)].strip() for j in range(4)]
            return stem[: sel[0].start()].rstrip(), opts
    return stem, []
