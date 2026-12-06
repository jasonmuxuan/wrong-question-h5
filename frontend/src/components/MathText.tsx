import { useMemo } from 'react';

const SYM: Record<string, string> = {
  times: '×',
  div: '÷',
  cdot: '·',
  pm: '±',
  mp: '∓',
  le: '≤',
  leq: '≤',
  ge: '≥',
  geq: '≥',
  leqslant: '≤',
  geqslant: '≥',
  neq: '≠',
  ne: '≠',
  approx: '≈',
  angle: '∠',
  triangle: '△',
  circ: '°',
  degree: '°',
  pi: 'π',
  alpha: 'α',
  beta: 'β',
  gamma: 'γ',
  theta: 'θ',
  lambda: 'λ',
  mu: 'μ',
  rho: 'ρ',
  omega: 'ω',
  Delta: 'Δ',
  Rightarrow: '⇒',
  rightarrow: '→',
  longrightarrow: '→',
  rightleftharpoons: '⇌',
  Leftrightarrow: '⇔',
  to: '→',
  uparrow: '↑',
  downarrow: '↓',
  because: '∵',
  therefore: '∴',
  cdots: '⋯',
  ldots: '…',
  dots: '…',
  infty: '∞',
  parallel: '∥',
  perp: '⊥',
  cong: '≌',
  sim: '∽',
  in: '∈',
  notin: '∉',
  subset: '⊂',
  cup: '∪',
  cap: '∩',
  emptyset: '∅',
  quad: ' ',
  qquad: '  ',
  ',': ' ',
  ';': ' ',
  ' ': ' ',
  '%': '%',
  '{': '{',
  '}': '}',
  _: '_',
  '#': '#',
  '&': '&',
  prime: '′',
};

const SKIP = new Set(['left', 'right', 'displaystyle', 'textstyle', 'big', 'Big', 'bigg', 'Bigg', 'limits', 'nolimits', '!']);
const TEXTCMD = new Set(['text', 'mathrm', 'textbf', 'mathbf', 'mathit', 'textrm', 'operatorname', 'mbox', 'boldsymbol', 'mathbb', 'ce']);

function esc(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

class TexParser {
  s: string;
  i = 0;

  constructor(s: string) {
    this.s = s;
  }

  peek(): string {
    return this.i < this.s.length ? this.s[this.i] : '';
  }

  group(): string {
    while (this.peek() === ' ') this.i++;
    if (this.peek() === '{') {
      this.i++;
      const out = this.seq('}');
      this.i++;
      return out;
    }
    return this.atom();
  }

  rawGroup(): string {
    while (this.peek() === ' ') this.i++;
    if (this.peek() !== '{') {
      const ch = this.peek();
      this.i++;
      return ch;
    }
    let depth = 0;
    const start = this.i;
    while (this.i < this.s.length) {
      if (this.s[this.i] === '{') depth++;
      else if (this.s[this.i] === '}') {
        depth--;
        if (depth === 0) {
          this.i++;
          return this.s.slice(start + 1, this.i - 1);
        }
      }
      this.i++;
    }
    return this.s.slice(start + 1);
  }

  atom(): string {
    const ch = this.peek();
    if (!ch) return '';
    if (ch === '\\') {
      const m = this.s.slice(this.i).match(/^\\([A-Za-z]+|.)/);
      if (!m) {
        this.i++;
        return '';
      }
      const name = m[1];
      this.i += m[0].length;
      if (name === 'frac' || name === 'dfrac' || name === 'tfrac') {
        const a = this.group();
        const b = this.group();
        return `<span class="math-frac"><span class="num">${a}</span><span class="den">${b}</span></span>`;
      }
      if (name === 'sqrt') {
        let idx = '';
        if (this.peek() === '[') {
          const j = this.s.indexOf(']', this.i);
          if (j !== -1) {
            idx = `<sup class="math-rt">${esc(this.s.slice(this.i + 1, j))}</sup>`;
            this.i = j + 1;
          }
        }
        const body = this.group();
        return `<span class="math-sqrt">${idx}<span class="math-sqrt-sym">√</span><span class="math-sqrt-body">${body}</span></span>`;
      }
      if (TEXTCMD.has(name)) {
        // \mathrm{Na_2CO_3} 内仍可能含上下标或数字，继续走子解析更自然
        const inner = this.rawGroup();
        return `<span class="math-tx">${new TexParser(inner).seq()}</span>`;
      }
      if (name === 'overline' || name === 'bar') {
        return `<span style="text-decoration:overline">${this.group()}</span>`;
      }
      if (name === 'overrightarrow' || name === 'vec') {
        return `${this.group()}<sup>→</sup>`;
      }
      if (SKIP.has(name)) return '';
      return esc(SYM[name] ?? name);
    }
    this.i++;
    if (ch === '^' || ch === '_') {
      const g = this.group();
      return ch === '^' ? `<sup>${g}</sup>` : `<sub>${g}</sub>`;
    }
    if (ch === '{' || ch === '}') return '';
    if (ch === '-') return '−';
    if (ch === '~') return ' ';
    return esc(ch);
  }

  seq(stop = ''): string {
    const out: string[] = [];
    while (this.i < this.s.length && (!stop || this.peek() !== stop)) {
      if (this.peek() === '{') {
        this.i++;
        out.push(this.seq('}'));
        this.i++;
      } else {
        out.push(this.atom());
      }
    }
    return out.join('');
  }
}

export function renderLatexToHtml(text: string): string {
  if (!text) return '';
  const re = /\$\$([\s\S]+?)\$\$|\$([^$]+?)\$|\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]/g;
  const out: string[] = [];
  let pos = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    out.push(esc(text.slice(pos, m.index)));
    const tex = (m[1] ?? m[2] ?? m[3] ?? m[4] ?? '').trim();
    try {
      out.push(`<span class="math-inline">${new TexParser(tex).seq()}</span>`);
    } catch {
      out.push(`<span class="math-inline">${esc(tex)}</span>`);
    }
    pos = m.index + m[0].length;
  }
  out.push(esc(text.slice(pos)));
  return out.join('').replace(/\n/g, '<br/>');
}

export function MathText({ text, className = '' }: { text: string; className?: string }) {
  const html = useMemo(() => renderLatexToHtml(text || ''), [text]);
  return <span className={className} dangerouslySetInnerHTML={{ __html: html }} />;
}
