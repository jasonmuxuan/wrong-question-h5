import type { Filter, Filtered, Group, KnowledgeGraph, Link, Scene, Star } from './types';

/** 红色（错题）与金色（跨学科）是专用色，学科配色不得使用。 */
const SUBJECT_COLOR: Record<string, string> = {
  数学: '#6b8cff',
  物理: '#2fd4f0',
  化学: '#35d39a',
  生物: '#a6e04a',
  地理: '#8fb8d9',
  历史: '#c9a58a',
  语文: '#b794ff',
  英语: '#e08bf0',
  道德与法治: '#9aa5c4',
  政治: '#9aa5c4',
  科学: '#5fd0c0',
};

/** 固定种子的随机数：同样的数据每次布局相同。 */
export function seeded(seed: number) {
  let s = seed;
  const next = () => {
    s = (s * 16807) % 2147483647;
    return s / 2147483647;
  };
  return { next, spread: () => (next() + next() + next() - 1.5) / 1.5 };
}

/** 学科中心：有跨学科题的学科互相靠近，再按屏幕方向拉成横向或竖向。 */
function anchors(groups: Group[], stars: Star[], links: Link[], tall: boolean): Map<string, [number, number]> {
  const n = groups.length;
  if (n <= 1) return new Map(groups.map((g) => [g.course, [0, 0]]));
  const size = new Map(groups.map((g) => [g.course, stars.filter((s) => s.course === g.course && s.wrong_count).length]));
  const pts = groups.map((g, i) => {
    const t = (i / n) * Math.PI * 2 - Math.PI * 0.8;
    return { c: g.course, x: Math.cos(t) * 420, y: Math.sin(t) * 420, r: 150 + Math.sqrt(size.get(g.course) || 1) * 62 };
  });
  const pull = new Map<string, number>();
  for (const l of links) {
    if (l.type !== 'cross') continue;
    const k = [l.a.course, l.b.course].sort().join('~');
    pull.set(k, (pull.get(k) || 0) + l.ids.length);
  }
  for (let it = 0; it < 260; it++) {
    const al = 1 - it / 260;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const a = pts[i];
        const b = pts[j];
        const dx = b.x - a.x || 1;
        const dy = b.y - a.y || 1;
        const d = Math.hypot(dx, dy);
        const want = a.r + b.r;
        const w = pull.get([a.c, b.c].sort().join('~')) || 0;
        let f = 0;
        if (d < want) f = (d - want) * 0.5;
        else if (w) f = (d - want) * Math.min(0.2, 0.05 * w) * al;
        else f = (d - want) * 0.008 * al;
        a.x += (dx / d) * f * 0.5;
        a.y += (dy / d) * f * 0.5;
        b.x -= (dx / d) * f * 0.5;
        b.y -= (dy / d) * f * 0.5;
      }
    }
  }
  const sx = tall ? 0.72 : 1.12;
  const sy = tall ? 1.25 : 0.82;
  return new Map(pts.map((p) => [p.c, [p.x * sx, p.y * sy]]));
}

export function buildScene(data: KnowledgeGraph, tall: boolean): Scene {
  const { next, spread } = seeded(7);
  const stars: Star[] = data.nodes.map((n) => ({
    ...n,
    x: 0,
    y: 0,
    phase: next() * 6.3,
    on: true,
    visible: n.wrong_item_ids,
    pending: false,
  }));
  const byId = new Map(stars.map((s) => [s.id, s]));
  const links: Link[] = data.edges.flatMap((e) => {
    const a = byId.get(e.a);
    const b = byId.get(e.b);
    return a && b ? [{ a, b, type: e.type, pending: e.status === 'pending', ids: e.wrong_item_ids, on: true }] : [];
  });

  const courses = [...new Set(stars.map((s) => s.course))];
  const subjectOf = new Map(stars.map((s) => [s.course, s.subject]));
  const subjects = courses.map((c) => subjectOf.get(c)!);
  const groups: Group[] = courses.map((course) => {
    const subject = subjectOf.get(course)!;
    // 同一学科跨学段时用完整课程名区分
    const dup = subjects.filter((s) => s === subject).length > 1;
    return { course, label: dup ? course : subject, color: SUBJECT_COLOR[subject] || '#9aa5c4' };
  });
  const colors = new Map(groups.map((g) => [g.course, g.color]));

  const at = anchors(groups, stars, links, tall);
  const solo = groups.length === 1;
  const v = stars.map(() => [0, 0]);
  const idx = new Map(stars.map((s, i) => [s, i]));
  for (const s of stars) {
    const [x, y] = at.get(s.course)!;
    s.x = x + spread() * 120;
    s.y = y + spread() * 90;
  }
  const steps = 320;
  for (let it = 0; it < steps; it++) {
    const al = 1 - it / steps;
    for (let i = 0; i < stars.length; i++) {
      const a = stars[i];
      for (let j = i + 1; j < stars.length; j++) {
        const b = stars[j];
        let dx = a.x - b.x;
        let dy = (a.y - b.y) * 1.25;
        const d2 = dx * dx + dy * dy + 20;
        if (d2 > 60000) continue;
        const f = ((a.wrong_count && b.wrong_count ? 4000 : a.course !== b.course ? 900 : 420) / d2) * al;
        const k = (f / Math.sqrt(d2)) * 3;
        dx *= k;
        dy *= k;
        v[i][0] += dx;
        v[i][1] += dy;
        v[j][0] -= dx;
        v[j][1] -= dy;
      }
      const [ax, ay] = at.get(a.course)!;
      const g = (0.012 * al) / (solo ? 1.9 : 1);
      v[i][0] += (ax - a.x) * g;
      v[i][1] += (ay - a.y) * g * 1.5;
    }
    for (const l of links) {
      const len = l.type === 'tree' ? 42 : l.type === 'co' ? (solo ? 247 : 135) : 260;
      const k = (l.type === 'tree' ? 0.07 : l.type === 'co' ? 0.02 : 0.006) * al;
      const dx = l.b.x - l.a.x;
      const dy = l.b.y - l.a.y;
      const d = Math.hypot(dx, dy) || 1;
      const f = ((d - len) / d) * k;
      const va = v[idx.get(l.a)!];
      const vb = v[idx.get(l.b)!];
      va[0] += dx * f;
      va[1] += dy * f;
      vb[0] -= dx * f;
      vb[1] -= dy * f;
    }
    stars.forEach((s, i) => {
      v[i][0] *= 0.72;
      v[i][1] *= 0.72;
      s.x += v[i][0];
      s.y += v[i][1];
    });
  }
  return { stars, links, groups, byId, colorOf: (c) => colors.get(c) || '#9aa5c4' };
}

/** 筛选只改显隐，不重新布局，避免用户找不到原来的位置。 */
export function applyFilter(scene: Scene, data: KnowledgeGraph, f: Filter): Filtered {
  const courses = new Map<number, Set<string>>();
  for (const s of scene.stars) {
    for (const id of s.wrong_item_ids) {
      if (!courses.has(id)) courses.set(id, new Set());
      courses.get(id)!.add(s.course);
    }
  }
  const noOff = f.off.size === 0;
  const items = data.items.filter((i) => {
    const cs = courses.get(i.id);
    if (f.student !== 'all' && String(i.student_id ?? 'none') !== f.student) return false;
    if (f.cycle !== 'all' && String(i.cycle_id) !== f.cycle) return false;
    if (f.cross && (cs?.size || 0) < 2) return false;
    // 还没有知识点的题不在图上，但仍计入错题总数
    return cs ? [...cs].some((c) => !f.off.has(c)) : noOff;
  });
  const ids = new Set(items.map((i) => i.id));
  for (const s of scene.stars) {
    s.on = !f.off.has(s.course);
    s.visible = s.on ? s.wrong_item_ids.filter((i) => ids.has(i)) : [];
    const pend = new Set(s.pending_item_ids);
    s.pending = s.visible.length > 0 && s.visible.every((i) => pend.has(i));
  }
  for (const l of scene.links) l.on = l.a.on && l.b.on && (l.type === 'tree' || l.ids.some((i) => ids.has(i)));
  return {
    itemIds: items.map((i) => i.id),
    crossCount: items.filter((i) => (courses.get(i.id)?.size || 0) > 1).length,
    wrong: scene.stars
      .filter((s) => s.visible.length)
      .sort((a, b) => b.visible.length - a.visible.length || a.id.localeCompare(b.id)),
  };
}
