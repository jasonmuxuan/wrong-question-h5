import { placeLabels, placeTitle, type Box } from './labels';
import { seeded } from './layout';
import type { Filtered, Link, Scene, Star } from './types';

const SPACE = '#070b1a';
const CLOUD_W = 2600;
const CLOUD_H = 2400;

interface Cam {
  x: number;
  y: number;
  k: number;
}

interface Callbacks {
  onPick: (s: Star) => void;
  onBlank: () => void;
  onHover: (s: Star | null, x: number, y: number) => void;
}

function rgba(hex: string, a: number) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
}

function blob(c: CanvasRenderingContext2D, x: number, y: number, r: number, color: string, a: number) {
  const g = c.createRadialGradient(x, y, 0, x, y, r);
  g.addColorStop(0, rgba(color, a));
  g.addColorStop(0.45, rgba(color, a * 0.42));
  g.addColorStop(1, rgba(color, 0));
  c.fillStyle = g;
  c.fillRect(x - r, y - r, 2 * r, 2 * r);
}

function curve(l: Link, t: number): [number, number, number, number] {
  const dx = l.b.x - l.a.x;
  const dy = l.b.y - l.a.y;
  const bend = l.type === 'cross' ? 0.16 : 0.08;
  const cx = (l.a.x + l.b.x) / 2 - dy * bend;
  const cy = (l.a.y + l.b.y) / 2 + dx * bend;
  const u = 1 - t;
  return [u * u * l.a.x + 2 * u * t * cx + t * t * l.b.x, u * u * l.a.y + 2 * u * t * cy + t * t * l.b.y, cx, cy];
}

/**
 * 画布、镜头与标签定位。React 负责渲染标签按钮和面板，这里只改它们的位置：
 * - [data-star]：错题标签；[data-title]：学科名；[data-block]：标签不得遮挡的面板。
 */
export class NebulaEngine {
  private ctx: CanvasRenderingContext2D;
  private scene: Scene | null = null;
  private filtered: Filtered | null = null;
  private sel: Star | null = null;
  private near: Set<Star> | null = null;
  private cam: Cam = { x: 0, y: 0, k: 1 };
  private to: Cam | null = null;
  private w = 0;
  private h = 0;
  private cloud: HTMLCanvasElement | null = null;
  private tags = new Map<string, { el: HTMLElement; w: number; h: number }>();
  private dirty = true;
  private last = 0;
  private raf = 0;
  private reduce = matchMedia('(prefers-reduced-motion:reduce)');
  private dust: Array<[number, number, number]>;
  private pointers = new Map<number, [number, number]>();
  private moved = 0;
  private abort = new AbortController();
  private ro: ResizeObserver;
  /** 最近一秒的帧率，供性能自测读取。 */
  fps = 0;
  private frames: number[] = [];

  constructor(
    private canvas: HTMLCanvasElement,
    private root: HTMLElement,
    private cb: Callbacks,
  ) {
    this.ctx = canvas.getContext('2d')!;
    const { next } = seeded(5);
    this.dust = Array.from({ length: 260 }, () => [next(), next(), next()]);
    this.bind();
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(root);
    this.resize();
    this.raf = requestAnimationFrame(this.draw);
  }

  destroy() {
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.abort.abort();
  }

  /** 数据或筛选变化后调用；标签按钮此时必须已在 DOM 中。 */
  update(scene: Scene, filtered: Filtered, refit: boolean) {
    this.scene = scene;
    this.filtered = filtered;
    this.tags.clear();
    this.root.querySelectorAll<HTMLElement>('[data-star]').forEach((el) => {
      el.classList.remove('mini', 'out');
      this.tags.set(el.dataset.star!, { el, w: el.offsetWidth, h: el.offsetHeight });
    });
    if (this.sel) this.sel = scene.byId.get(this.sel.id) || null;
    this.near = this.sel ? this.neighbors(this.sel) : null;
    this.paintCloud();
    if (refit && !this.sel) this.fit(true);
    this.dirty = true;
  }

  select(s: Star | null) {
    const had = this.sel;
    this.sel = s;
    this.near = s ? this.neighbors(s) : null;
    this.dirty = true;
    if (s) this.focus(s);
    else if (had) this.fit();
  }

  zoom(f: number, px = this.w / 2, py = this.h / 2) {
    const k = Math.max(0.2, Math.min(4, this.cam.k * f));
    const wx = (px - this.w / 2) / this.cam.k + this.cam.x;
    const wy = (py - this.h / 2) / this.cam.k + this.cam.y;
    this.cam = { k, x: wx - (px - this.w / 2) / k, y: wy - (py - this.h / 2) / k };
    this.to = null;
    this.dirty = true;
  }

  fit(now = false) {
    if (!this.scene) return;
    const all = this.filtered?.wrong.length ? this.filtered.wrong : this.scene.stars.filter((s) => s.on);
    if (!all.length || !this.w) return;
    const small = this.w < 700;
    const pad = { t: small ? 150 : 118, b: small ? 95 : 60, l: small ? 30 : 60, r: small ? 30 : this.w > 920 ? 290 : 60 };
    const x0 = Math.min(...all.map((s) => s.x)) - 60;
    const x1 = Math.max(...all.map((s) => s.x)) + 90;
    const y0 = Math.min(...all.map((s) => s.y)) - 45;
    const y1 = Math.max(...all.map((s) => s.y)) + 40;
    const k = Math.max(0.2, Math.min((this.w - pad.l - pad.r) / (x1 - x0), (this.h - pad.t - pad.b) / (y1 - y0), 1.7));
    this.go({ k, x: (x0 + x1) / 2 - (pad.l - pad.r) / 2 / k, y: (y0 + y1) / 2 - (pad.t - pad.b) / 2 / k }, now);
  }

  private go(to: Cam, now = false) {
    if (now || this.reduce.matches) {
      this.cam = to;
      this.to = null;
    } else this.to = to;
    this.dirty = true;
  }

  private focus(s: Star) {
    const win = this.root.querySelector<HTMLElement>('[data-window]');
    const small = this.w < 700;
    const around = [...this.neighbors(s)];
    const x0 = Math.min(...around.map((v) => v.x));
    const x1 = Math.max(...around.map((v) => v.x));
    const y0 = Math.min(...around.map((v) => v.y));
    const y1 = Math.max(...around.map((v) => v.y));
    const right = small ? 0 : (win?.offsetWidth || 500) + 20;
    const top = small ? 70 : 170;
    const bottom = small ? this.h * 0.72 : 70;
    const k = Math.max(
      0.45,
      Math.min(1.3, (this.w - right - (small ? 150 : 330)) / (x1 - x0 + 1), (this.h - top - bottom - 60) / (y1 - y0 + 1)),
    );
    this.go({ k, x: (x0 + x1) / 2 + (right / 2 + (small ? 40 : 60)) / k, y: (y0 + y1) / 2 - (top - bottom) / 2 / k });
  }

  private neighbors(s: Star) {
    const out = new Set([s]);
    for (const l of this.scene?.links || []) {
      if (!l.on || l.type === 'tree') continue;
      if (l.a === s) out.add(l.b);
      if (l.b === s) out.add(l.a);
    }
    return out;
  }

  private sx = (x: number) => (x - this.cam.x) * this.cam.k + this.w / 2;
  private sy = (y: number) => (y - this.cam.y) * this.cam.k + this.h / 2;

  private radius(s: Star) {
    return s.visible.length
      ? (7 + Math.min(s.visible.length, 5) * 3) * Math.min(1.25, Math.max(0.7, Math.sqrt(this.cam.k)))
      : Math.max(1.4, 2.2 * Math.sqrt(this.cam.k));
  }

  private hit(x: number, y: number): Star | null {
    let best: Star | null = null;
    let min = Infinity;
    for (const s of this.scene?.stars || []) {
      if (!s.on) continue;
      const d = Math.hypot(this.sx(s.x) - x, this.sy(s.y) - y);
      if (d < (s.visible.length ? this.radius(s) + 8 : 9) && d < min) {
        min = d;
        best = s;
      }
    }
    return best;
  }

  private resize() {
    const r = this.root.getBoundingClientRect();
    if (!r.width || (r.width === this.w && r.height === this.h)) return;
    this.w = r.width;
    this.h = r.height;
    const d = devicePixelRatio || 1;
    this.canvas.width = r.width * d;
    this.canvas.height = r.height * d;
    if (this.sel) this.focus(this.sel);
    else this.fit(true);
    this.dirty = true;
  }

  private bind() {
    const { signal } = this.abort;
    const cv = this.canvas;
    cv.addEventListener('pointerdown', (e) => {
      cv.setPointerCapture(e.pointerId);
      this.pointers.set(e.pointerId, [e.offsetX, e.offsetY]);
      if (this.pointers.size === 1) this.moved = 0;
    }, { signal });
    cv.addEventListener('pointermove', (e) => {
      const p = this.pointers.get(e.pointerId);
      const x = e.offsetX;
      const y = e.offsetY;
      if (!p) {
        const s = this.hit(x, y);
        cv.style.cursor = s?.visible.length ? 'pointer' : '';
        this.cb.onHover(s, x, y);
        return;
      }
      if (this.pointers.size === 2) {
        const o = [...this.pointers.entries()].find(([i]) => i !== e.pointerId)![1];
        const before = Math.hypot(p[0] - o[0], p[1] - o[1]) || 1;
        this.zoom(Math.hypot(x - o[0], y - o[1]) / before, (x + o[0]) / 2, (y + o[1]) / 2);
        this.moved = 99;
      } else {
        this.cam.x -= (x - p[0]) / this.cam.k;
        this.cam.y -= (y - p[1]) / this.cam.k;
        this.to = null;
        this.dirty = true;
      }
      this.moved += Math.hypot(x - p[0], y - p[1]);
      this.pointers.set(e.pointerId, [x, y]);
    }, { signal });
    const up = (e: PointerEvent) => {
      this.pointers.delete(e.pointerId);
      if (e.type !== 'pointerup' || this.moved >= 5 || this.pointers.size) return;
      const s = this.hit(e.offsetX, e.offsetY);
      if (s?.visible.length) this.cb.onPick(s);
      else if (s) this.cb.onHover(s, e.offsetX, e.offsetY);
      else this.cb.onBlank();
    };
    cv.addEventListener('pointerup', up, { signal });
    cv.addEventListener('pointercancel', up, { signal });
    cv.addEventListener('pointerleave', () => this.cb.onHover(null, 0, 0), { signal });
    this.root.addEventListener('wheel', (e) => {
      if ((e.target as Element).closest('[data-window],[data-block]')) return;
      e.preventDefault();
      const r = cv.getBoundingClientRect();
      this.zoom(Math.exp(-e.deltaY * 0.0016), e.clientX - r.left, e.clientY - r.top);
    }, { passive: false, signal });
  }

  /** 星云底图只在数据或筛选变化时画一次，每帧直接贴图。 */
  private paintCloud() {
    const sc = this.scene!;
    const { next, spread } = seeded(11);
    const cv = this.cloud || document.createElement('canvas');
    cv.width = CLOUD_W;
    cv.height = CLOUD_H;
    const c = cv.getContext('2d')!;
    c.translate(CLOUD_W / 2, CLOUD_H / 2);
    c.globalCompositeOperation = 'lighter';
    const count = new Map<string, number>();
    for (const s of sc.stars) count.set(s.course, (count.get(s.course) || 0) + 1);
    const on = sc.stars.filter((s) => s.on);
    for (const s of on) {
      const col = sc.colorOf(s.course);
      const dens = Math.min(1, 26 / count.get(s.course)!);
      blob(c, s.x + spread() * 50, s.y + spread() * 40, 110 + next() * 110, col, sc.groups.length > 1 ? 0.03 + 0.05 * dens : 0.05);
      if (next() < 0.65) blob(c, s.x + spread() * 80, s.y + spread() * 65, 28 + next() * 52, col, 0.05 + 0.08 * dens);
    }
    for (const l of sc.links) {
      if (l.type !== 'cross' || !l.a.on || !l.b.on) continue;
      for (let i = 0; i <= 16; i++) {
        const t = i / 16;
        const p = curve(l, t);
        blob(c, p[0] + spread() * 34, p[1] + spread() * 30, 40 + next() * 64, sc.colorOf(t < 0.5 ? l.a.course : l.b.course), 0.06);
      }
    }
    c.globalCompositeOperation = 'destination-out';
    for (let i = 0; i < 150 && on.length; i++) {
      const s = on[Math.floor(next() * on.length)];
      blob(c, s.x + spread() * 190, s.y + spread() * 150, 20 + next() * 52, '#000000', 0.26);
    }
    c.globalCompositeOperation = 'lighter';
    for (const s of on) {
      for (let i = 0; i < 26; i++) {
        const r = next();
        c.fillStyle = r < 0.2 ? 'rgba(255,255,255,.75)' : rgba(sc.colorOf(s.course), 0.25 + next() * 0.5);
        c.beginPath();
        c.arc(s.x + spread() * 125, s.y + spread() * 95, r < 0.08 ? 1.5 : 0.55 + next() * 0.5, 0, 7);
        c.fill();
      }
    }
    this.cloud = cv;
  }

  private layoutLabels() {
    const { scene, filtered, sel, near } = this;
    if (!scene || !filtered) return;
    const root = this.root.getBoundingClientRect();
    const rel = (el: Element): Box => {
      const r = el.getBoundingClientRect();
      return [r.left - root.left, r.top - root.top, r.right - root.left, r.bottom - root.top];
    };
    const blocked = [...this.root.querySelectorAll('[data-block]')].map(rel).filter((b) => b[2] > b[0]);
    const winEl = sel ? this.root.querySelector<HTMLElement>('[data-window]') : null;
    const small = this.w < 700;
    // 用布局尺寸而不是动画中的实时位置，避免窗口弹出动画期间算错
    const bounds: Box = [
      6,
      4,
      winEl && !small ? this.w - winEl.offsetWidth - 26 : this.w - 6,
      winEl && small ? this.h - winEl.offsetHeight - 6 : this.h - 6,
    ];
    const order = near && sel
      ? [sel, ...filtered.wrong.filter((s) => s !== sel && near.has(s)), ...filtered.wrong.filter((s) => !near.has(s))]
      : filtered.wrong;
    const inputs = order.flatMap((s) => {
      const t = this.tags.get(s.id);
      return t ? [{ key: s.id, x: this.sx(s.x), y: this.sy(s.y), r: this.radius(s), w: t.w, h: t.h }] : [];
    });
    const placed = placeLabels(inputs, blocked, bounds);
    const used: Box[] = [...blocked];
    for (const l of inputs) {
      const s = scene.byId.get(l.key)!;
      const { el } = this.tags.get(l.key)!;
      const at = placed.get(l.key);
      const out = !at && (l.x < -20 || l.y < -20 || l.x > this.w + 20 || l.y > this.h + 20);
      el.classList.toggle('out', out);
      el.classList.toggle('mini', !at && !out);
      el.classList.toggle('sel', s === sel);
      el.classList.toggle('dim', Boolean(near) && !near!.has(s));
      const [x, y] = at || [l.x - 9, l.y - 9];
      el.style.transform = `translate(${x}px,${y}px)`;
      if (at) used.push([x, y, x + l.w, y + l.h]);
      used.push([l.x - 11, l.y - 10, l.x + 11, l.y + 10]);
    }
    this.root.querySelectorAll<HTMLElement>('[data-title]').forEach((el) => {
      const pts = filtered.wrong.filter((s) => s.course === el.dataset.title).map((s): [number, number] => [this.sx(s.x), this.sy(s.y)]);
      const b = pts.length ? placeTitle(el.offsetWidth, 26, pts, used, bounds) : null;
      el.style.visibility = b ? '' : 'hidden';
      if (!b) return;
      used.push(b);
      el.style.transform = `translate(${b[0]}px,${b[1]}px)`;
      el.style.opacity = sel && sel.course !== el.dataset.title ? '.35' : '1';
    });
  }

  private draw = (tm: number) => {
    this.raf = requestAnimationFrame(this.draw);
    if (document.hidden || !this.w) return;
    if (this.to) {
      const { cam, to } = this;
      cam.x += (to.x - cam.x) * 0.16;
      cam.y += (to.y - cam.y) * 0.16;
      cam.k += (to.k - cam.k) * 0.16;
      if (Math.abs(to.k - cam.k) < 0.002 && Math.hypot(to.x - cam.x, to.y - cam.y) < 0.5) {
        this.cam = { ...to };
        this.to = null;
      }
      this.dirty = true;
    }
    const still = this.reduce.matches;
    if (this.dirty) this.layoutLabels();
    else if (still || tm - this.last < 33) return;
    this.last = tm;
    this.dirty = false;
    this.frames = [...this.frames.filter((t) => tm - t < 1000), tm];
    this.fps = this.frames.length;

    const { ctx: c, w, h, cam, near, sel, scene: sc } = this;
    const d = devicePixelRatio || 1;
    c.setTransform(d, 0, 0, d, 0, 0);
    c.globalAlpha = 1;
    c.globalCompositeOperation = 'source-over';
    c.fillStyle = SPACE;
    c.fillRect(0, 0, w, h);
    for (const [a, b, z] of this.dust) {
      c.fillStyle = `rgba(200,215,255,${0.12 + z * 0.35})`;
      const s = z > 0.9 ? 1.8 : 1;
      c.fillRect((((a * w - cam.x * 0.06) % w) + w) % w, (((b * h - cam.y * 0.06) % h) + h) % h, s, s);
    }
    if (!sc) return;
    if (this.cloud) {
      c.globalCompositeOperation = 'lighter';
      c.globalAlpha = sel ? 0.5 : 1;
      c.drawImage(this.cloud, this.sx(-CLOUD_W / 2), this.sy(-CLOUD_H / 2), CLOUD_W * cam.k, CLOUD_H * cam.k);
      c.globalAlpha = 1;
      c.globalCompositeOperation = 'source-over';
    }
    for (const l of sc.links) {
      if (!l.on) continue;
      const hot = near && (l.a === sel || l.b === sel);
      const col = sc.colorOf(l.a.course);
      const mid = curve(l, 0);
      c.beginPath();
      c.moveTo(this.sx(l.a.x), this.sy(l.a.y));
      if (l.type === 'tree') c.lineTo(this.sx(l.b.x), this.sy(l.b.y));
      else c.quadraticCurveTo(this.sx(mid[2]), this.sy(mid[3]), this.sx(l.b.x), this.sy(l.b.y));
      c.globalAlpha = near && !hot ? 0.15 : 1;
      c.strokeStyle = l.type === 'tree' ? rgba(col, 0.2) : l.type === 'co' ? rgba(col, 0.6) : 'rgba(255,209,102,.8)';
      c.lineWidth = l.type === 'tree' ? 0.8 : (l.type === 'co' ? 1.2 : 1.7) + (hot ? 1 : 0);
      c.setLineDash(l.pending ? [6, 6] : []);
      c.stroke();
      if (l.type === 'cross' && !l.pending && !still && (!near || hot)) {
        const q = curve(l, (tm / 5200 + l.a.phase) % 1);
        c.fillStyle = '#fff3cf';
        c.beginPath();
        c.arc(this.sx(q[0]), this.sy(q[1]), 2.2, 0, 7);
        c.fill();
      }
    }
    c.setLineDash([]);
    for (const s of sc.stars) {
      if (!s.on) continue;
      const x = this.sx(s.x);
      const y = this.sy(s.y);
      if (x < -60 || y < -60 || x > w + 60 || y > h + 60) continue;
      const r = this.radius(s);
      c.globalAlpha = (near && !near.has(s) ? 0.25 : 1) * (s.pending ? 0.6 : 1);
      if (s.visible.length) {
        const R = r * 2.7 * (still ? 1 : 1 + Math.sin(tm / 900 + s.phase) * 0.08);
        const g = c.createRadialGradient(x, y, 0, x, y, R);
        g.addColorStop(0, 'rgba(255,255,255,1)');
        g.addColorStop(0.17, 'rgba(255,214,222,1)');
        g.addColorStop(0.36, 'rgba(255,77,109,.95)');
        g.addColorStop(0.5, 'rgba(255,77,109,.35)');
        g.addColorStop(1, 'rgba(255,77,109,0)');
        c.fillStyle = g;
        c.beginPath();
        c.arc(x, y, R, 0, 7);
        c.fill();
      } else {
        c.fillStyle = rgba(sc.colorOf(s.course), 0.9);
        c.beginPath();
        c.arc(x, y, r, 0, 7);
        c.fill();
        if (cam.k > 1.75 && !sel) {
          c.fillStyle = 'rgba(190,204,235,.8)';
          c.font = '11px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif';
          c.fillText(s.name.length > 10 ? `${s.name.slice(0, 9)}…` : s.name, x + 6, y + 4);
        }
      }
    }
    c.globalAlpha = 1;
  };
}
