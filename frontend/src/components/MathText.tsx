import { useMemo } from 'react';
import katex from 'katex';
import 'katex/contrib/mhchem';
import 'katex/dist/katex.min.css';

function escHtml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function unescAttr(s: string): string {
  return s
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
}

const ROW_ENV_RE =
  /\\begin\{(cases|dcases|rcases|aligned|align\*?|gathered|gather|array|matrix|pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|split)\}([\s\S]*?)\\end\{\1\}/g;

function repairEnvRowBreaks(tex: string): string {
  if (!tex.includes('\\begin{')) return tex;
  return tex.replace(ROW_ENV_RE, (all, env: string, body: string) => {
    if (body.includes('\\\\')) return all;
    let fixed = body.replace(/(?<!\\)\\(?!\\)(?=\r?\n)/g, '\\\\');
    fixed = fixed.replace(/(?<!\\)(?<![,;])\\(?!\\)\s+(?=[A-Za-z0-9(\[\-+])/g, ' \\\\ ');
    fixed = fixed.replace(/(?<!\\)\\(?!\\)(?=[A-Za-z]\s*[=<>≤≥+\-])/g, '\\\\ ');
    return `\\begin{${env}}${fixed}\\end{${env}}`;
  });
}

function recoverControlChars(s: string, inMath: boolean): string {
  let out = s;
  if (out.includes('\x0c') || out.includes('\x08')) {
    out = out
      .replace(/\x0c(rac|orall|lat|rown)\b/g, '\\f$1')
      .replace(/\x0c(rac)(?=\{|\s|[A-Za-z0-9\u0370-\u03ff])/g, '\\f$1')
      .replace(/\x08(egin|eta|ar|ecause|inom|oldsymbol|oxed|igg|igcup|igcap|ig|ot|matrix|mod|ullet|f)(?![A-Za-z])/g, '\\b$1');
  }
  if (inMath) {
    out = out
      .replace(/\x09(imes|heta|extrm|extbf|extit|ext|an|riangle|herefore|frac|au|ilde|op|o)(?![A-Za-z])/g, '\\t$1')
      .replace(/\x0d(ightarrow|ightleftharpoons|ight|ho|ceil|floor|angle|brace|m)(?![A-Za-z])/g, '\\r$1')
      .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g, '');
    out = repairEnvRowBreaks(out);
  }
  return out;
}

function isLikelyCurrency(inner: string): boolean {
  const s = inner.trim();
  if (!s) return true;
  if (/^\d+(?:[.,]\d+)?\s*[\u4e00-\u9fff]/.test(s) && !/[=<>^_]/.test(s)) return true;
  if (/[\\^_=<>]/.test(s)) return false;
  if (/^\d+(?:[.,]\d+)?\s+[A-Za-z]{2,}/.test(s)) return true;
  const words = s.match(/[A-Za-z]{2,}/g) || [];
  if (words.length >= 3 && !/[+\-*/=<>≤≥±×÷·∈⊂∪∩]/.test(s)) return true;
  return false;
}

function readBalanced(s: string, start: number, openCh = '{', closeCh = '}'): number {
  if (start >= s.length || s[start] !== openCh) return start;
  let depth = 0;
  let i = start;
  while (i < s.length) {
    const ch = s[i];
    if (ch === '\\') {
      i += 2;
      continue;
    }
    if (ch === openCh) depth += 1;
    else if (ch === closeCh) {
      depth -= 1;
      if (depth === 0) return i + 1;
    }
    i += 1;
  }
  return s.length;
}

const BARE_CMD_2ARG = new Set(['frac', 'dfrac', 'tfrac', 'binom']);
const BARE_CMD_1ARG = new Set(['sqrt', 'ce', 'overrightarrow', 'overline', 'underline', 'vec', 'bar', 'boxed', 'mathrm', 'text', 'mathbf', 'mathbb']);
const BARE_TRIGGER_RE =
  /\\(?:begin\{[A-Za-z*]+\}|(?:d|t)?frac|binom|sqrt|ce|overrightarrow|overline|vec|bar|boxed|mathrm|mathbf|mathbb|therefore|because|times|div|cdot|pm|mp|leq|le|geq|ge|leqslant|geqslant|neq|ne|approx|angle|triangle|parallel|perp|infty|emptyset|alpha|beta|gamma|theta|lambda|mu|rho|omega|pi|Delta|rightarrow|Rightarrow|Leftrightarrow|rightleftharpoons|in|notin|subset|cup|cap|bigcirc)(?![A-Za-z])/g;

function wrapBareLatexPlain(plain: string): string {
  if (!plain || !plain.includes('\\')) return plain;
  const out: string[] = [];
  let pos = 0;
  const n = plain.length;

  while (pos < n) {
    BARE_TRIGGER_RE.lastIndex = pos;
    const m = BARE_TRIGGER_RE.exec(plain);
    if (!m) {
      out.push(plain.slice(pos));
      break;
    }
    const start = m.index;
    const cmdFull = m[0];
    let end = start + cmdFull.length;

    if (cmdFull.startsWith('\\begin{')) {
      const env = cmdFull.slice(7, -1);
      const endTag = `\\end{${env}}`;
      const idxEnd = plain.indexOf(endTag, end);
      end = idxEnd !== -1 ? idxEnd + endTag.length : n;
    } else {
      const name = cmdFull.slice(1);
      if (name === 'sqrt') {
        while (end < n && plain[end] === ' ') end += 1;
        if (end < n && plain[end] === '[') end = readBalanced(plain, end, '[', ']');
        while (end < n && plain[end] === ' ') end += 1;
        if (end < n && plain[end] === '{') end = readBalanced(plain, end);
      } else if (BARE_CMD_2ARG.has(name)) {
        for (let k = 0; k < 2; k += 1) {
          while (end < n && plain[end] === ' ') end += 1;
          end = end < n && plain[end] === '{' ? readBalanced(plain, end) : Math.min(n, end + 1);
        }
      } else if (BARE_CMD_1ARG.has(name)) {
        while (end < n && plain[end] === ' ') end += 1;
        if (end < n && plain[end] === '{') end = readBalanced(plain, end);
      }
    }

    // 向右连续吸收紧邻的同一公式表达式（如 \frac{2\pi}{3} + 2k\pi）
    if (!cmdFull.startsWith('\\begin{')) {
      while (end < n) {
        const rest = plain.slice(end);
        if (rest.startsWith('\\')) {
          BARE_TRIGGER_RE.lastIndex = end;
          const m2 = BARE_TRIGGER_RE.exec(plain);
          if (m2 && m2.index === end) {
            const c2 = m2[0].slice(1);
            end = m2.index + m2[0].length;
            if (BARE_CMD_2ARG.has(c2)) {
              for (let k = 0; k < 2; k += 1) {
                while (end < n && plain[end] === ' ') end += 1;
                end = end < n && plain[end] === '{' ? readBalanced(plain, end) : Math.min(n, end + 1);
              }
            } else if (BARE_CMD_1ARG.has(c2)) {
              while (end < n && plain[end] === ' ') end += 1;
              if (end < n && plain[end] === '{') end = readBalanced(plain, end);
            }
            continue;
          }
          break;
        }
        const rm = /^[A-Za-z0-9\u0370-\u03ff°′″+\-−=<>≤≥≠±×÷·/()\[\]|^_ ]+/.exec(rest);
        if (rm && rm[0].trim()) {
          let frag = rm[0];
          if (frag.endsWith('()')) frag = frag.slice(0, -2);
          // 若遇到 4 字母以上的普通英文词则停止
          const engStop = frag.search(/[A-Za-z]{4,}/);
          if (engStop >= 0) frag = frag.slice(0, engStop);
          if (!frag.trim()) break;
          end += frag.length;
          if (end < n && plain[end] === '{') {
            end = readBalanced(plain, end);
            continue;
          }
          continue;
        }
        break;
      }
    }

    // 向左吸收紧凑前缀（如 "α=", "-"），避免跨越中文
    const prefix = plain.slice(pos, start);
    const lm = /[A-Za-z0-9\u0370-\u03ff°+\-−=<>≤≥≠±×÷·/()\[\]|^_.,\s]+$/.exec(prefix);
    let absorbLeft = 0;
    if (lm) {
      const trimmed = lm[0].replace(/^[\s.,;:()\[\]]+/, '');
      if (trimmed && trimmed.length <= 20 && !/[A-Za-z]{4,}/.test(trimmed)) {
        absorbLeft = trimmed.length;
      }
    }
    const realStart = start - absorbLeft;
    while (end > start && ',.;:!? '.includes(plain[end - 1])) end -= 1;

    out.push(plain.slice(pos, realStart));
    const expr = repairEnvRowBreaks(plain.slice(realStart, end).trim());
    if (expr.includes('\n') || expr.startsWith('\\begin{')) {
      out.push(`$$${expr}$$`);
    } else {
      out.push(`$${expr}$`);
    }
    pos = end;
  }
  return out.join('');
}

function renderKatexSafe(tex: string, displayMode: boolean): string {
  const clean = recoverControlChars(tex, true).trim();
  if (!clean) return '';
  try {
    return katex.renderToString(clean, {
      displayMode,
      throwOnError: false,
      strict: false,
      trust: false,
    });
  } catch {
    return `<span class="math-inline">${escHtml(clean)}</span>`;
  }
}

/**
 * 纯文本 + LaTeX 渲染（默认严格转义所有非公式字符，彻底防 XSS 与 `<3` 不等号吞字）。
 */
export function renderLatexToHtml(text: string): string {
  if (!text) return '';
  const pre = recoverControlChars(text, false);
  const segRe = /\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$|\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]/g;
  const out: string[] = [];
  let pos = 0;

  const emitPlain = (chunk: string) => {
    if (!chunk) return;
    const wrapped = wrapBareLatexPlain(chunk);
    if (wrapped === chunk) {
      out.push(escHtml(chunk));
      return;
    }
    // 对刚补包 $$...$$ / $...$ 的片段再渲染一次
    const re2 = /\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$/g;
    let p2 = 0;
    let m2: RegExpExecArray | null;
    while ((m2 = re2.exec(wrapped)) !== null) {
      if (m2.index > p2) out.push(escHtml(wrapped.slice(p2, m2.index)));
      const isDisp = m2[1] !== undefined;
      out.push(renderKatexSafe(m2[1] ?? m2[2] ?? '', isDisp));
      p2 = m2.index + m2[0].length;
    }
    if (p2 < wrapped.length) out.push(escHtml(wrapped.slice(p2)));
  };

  while (pos < pre.length) {
    segRe.lastIndex = pos;
    const m = segRe.exec(pre);
    if (!m) {
      emitPlain(pre.slice(pos));
      break;
    }
    if (m[2] !== undefined && isLikelyCurrency(m[2])) {
      emitPlain(pre.slice(pos, m.index + 1));
      pos = m.index + 1;
      continue;
    }
    if (m.index > pos) emitPlain(pre.slice(pos, m.index));
    const isDisplay = m[1] !== undefined || m[4] !== undefined;
    const rawTex = m[1] ?? m[2] ?? m[3] ?? m[4] ?? '';
    out.push(renderKatexSafe(rawTex, isDisplay));
    pos = m.index + m[0].length;
  }

  return out.join('').replace(/\n/g, '<br/>');
}

export function MathText({ text, className = '' }: { text: string; className?: string }) {
  const html = useMemo(() => renderLatexToHtml(text || ''), [text]);
  return <span className={className} dangerouslySetInnerHTML={{ __html: html }} />;
}

/**
 * 题卡富文本专用渲染器（对齐 question-card-extractor-chat / 题库 Agent 规范）：
 * 仅白名单放行 <p>/<br>/inline-math/display-math/span.fill/strong/em/u/s/table/tr/td/th，其余全部转义。
 */
export function renderQCardRichHtml(richHtml: string): string {
  if (!richHtml) return '';
  // 匹配白名单标签与普通文本；严格防止 XSS
  const tokenRe =
    /(<span\b[^>]*data-latex="([^"]*)"[^>]*>[\s\S]*?<\/span>|<span\b[^>]*class="([^"]*fill[^"]*)"[^>]*>([\s\S]*?)<\/span>|<img\b[^>]*src="([^"]*)"[^>]*\/?>|<\/?(?:p|br|strong|em|u|s|sup|sub|table|thead|tbody|tr|td|th)(?:\s+(?:colspan|rowspan)="\d+"|\s+class="no-border")*\s*\/?>)/gi;
  const out: string[] = [];
  let pos = 0;
  let m: RegExpExecArray | null;

  while ((m = tokenRe.exec(richHtml)) !== null) {
    if (m.index > pos) {
      out.push(renderLatexToHtml(unescAttr(richHtml.slice(pos, m.index))));
    }
    const full = m[0];
    if (m[2] !== undefined) {
      const latex = unescAttr(m[2]);
      const isDisplay = /data-type="display-math"/i.test(full);
      out.push(renderKatexSafe(latex, isDisplay));
    } else if (m[3] !== undefined) {
      const cls = m[3].includes('fill-brackets') ? 'qcard-fill qcard-fill-brackets' : 'qcard-fill qcard-fill-underline';
      const inner = (m[4] || '').replace(/&#12288;/g, '\u3000');
      out.push(`<span class="${cls}">${escHtml(inner)}</span>`);
    } else if (m[5] !== undefined) {
      const src = unescAttr(m[5]).trim();
      if (/^(\/api\/|https?:\/\/|data:image\/)/i.test(src)) {
        out.push(`<img src="${escHtml(src)}" alt="题图" class="max-h-40 rounded border bg-white my-1" />`);
      } else {
        out.push(`<span class="inline-block px-2 py-0.5 rounded bg-slate-100 text-slate-600 text-xs font-semibold">[题图：${escHtml(src)}]</span>`);
      }
    } else {
      out.push(full);
    }
    pos = m.index + full.length;
  }
  if (pos < richHtml.length) {
    out.push(renderLatexToHtml(unescAttr(richHtml.slice(pos))));
  }
  return out.join('');
}

export function QCardRichText({ html, className = '' }: { html: string; className?: string }) {
  const rendered = useMemo(() => renderQCardRichHtml(html || ''), [html]);
  return <div className={`qcard-rich ${className}`} dangerouslySetInnerHTML={{ __html: rendered }} />;
}

/** 兼容历史未拆分选项的选择题题干（与后端 mathfmt.split_options 逻辑一致）。 */
export function splitFallbackOptions(stem: string): { stem: string; options: string[] } {
  if (!stem) return { stem: '', options: [] };
  const re = /(?:^|\n|\s|(?<=[）)。；;]))(?<![点角边线段圆弧形∠△⊙])([A-D])[\.．、]\s*/g;
  const ms: Array<{ letter: string; start: number; end: number }> = [];
  let m: RegExpExecArray | null;
  while ((m = re.exec(stem)) !== null) {
    ms.push({ letter: m[1], start: m.index, end: m.index + m[0].length });
  }
  for (let k = 0; k + 3 < ms.length; k += 1) {
    if (ms[k].letter === 'A' && ms[k + 1].letter === 'B' && ms[k + 2].letter === 'C' && ms[k + 3].letter === 'D') {
      const sel = ms.slice(k, k + 4);
      const opts = sel.map((item, j) => {
        const nextStart = j < 3 ? sel[j + 1].start : stem.length;
        return `${item.letter}. ${stem.slice(item.end, nextStart).trim()}`;
      });
      if (opts.filter((o) => o.length > 3).length >= 3) {
        return { stem: stem.slice(0, sel[0].start).trimEnd(), options: opts };
      }
    }
  }
  return { stem, options: [] };
}
