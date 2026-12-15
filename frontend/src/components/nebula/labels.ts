export type Box = [number, number, number, number];

export interface LabelInput {
  key: string;
  x: number;
  y: number;
  r: number;
  w: number;
  h: number;
}

const overlap = (a: Box, b: Box, gap = 0) =>
  a[0] < b[2] + gap && a[2] + gap > b[0] && a[1] < b[3] + gap && a[3] + gap > b[1];

/**
 * 标签避让：按传入顺序依次尝试 12 个位置，不压住已放好的标签、别的错题星和界面面板。
 * 放不下的返回 null，由调用方缩成数字圆点。
 */
export function placeLabels(labels: LabelInput[], blocked: Box[], bounds: Box): Map<string, [number, number] | null> {
  const boxes = [...blocked];
  const cores = labels.map((l) => ({ key: l.key, box: [l.x - 11, l.y - 10, l.x + 11, l.y + 10] as Box }));
  const out = new Map<string, [number, number] | null>();
  for (const l of labels) {
    const r = l.r + 5;
    const { w, h } = l;
    const spots: Array<[number, number]> = [
      [r, -h / 2],
      [-r - w, -h / 2],
      [-w / 2, r],
      [-w / 2, -r - h],
      [r * 0.7, r * 0.6],
      [r * 0.7, -r * 0.6 - h],
      [-r * 0.7 - w, r * 0.6],
      [-r * 0.7 - w, -r * 0.6 - h],
      [r, h * 0.7],
      [r, -h * 1.7],
      [-r - w, h * 0.7],
      [-r - w, -h * 1.7],
    ];
    let hit: Box | null = null;
    for (const [dx, dy] of spots) {
      const b: Box = [l.x + dx, l.y + dy, l.x + dx + w, l.y + dy + h];
      const inside = b[0] >= bounds[0] && b[1] >= bounds[1] && b[2] <= bounds[2] && b[3] <= bounds[3];
      if (inside && !boxes.some((o) => overlap(b, o, 3)) && !cores.some((c) => c.key !== l.key && overlap(b, c.box))) {
        hit = b;
        break;
      }
    }
    if (hit) boxes.push(hit);
    out.set(l.key, hit ? [hit[0], hit[1]] : null);
  }
  return out;
}

/** 学科名：在该学科错题星的上下左右找一个不挡东西的位置，找不到就不显示。 */
export function placeTitle(w: number, h: number, pts: Array<[number, number]>, blocked: Box[], bounds: Box): Box | null {
  const cx = pts.reduce((t, p) => t + p[0], 0) / pts.length;
  const y0 = Math.min(...pts.map((p) => p[1]));
  const y1 = Math.max(...pts.map((p) => p[1]));
  for (const [dx, y] of [
    [0, y0 - 52], [0, y1 + 26], [-90, y0 - 48], [90, y0 - 48], [-110, y1 + 26], [110, y1 + 26],
    [0, y0 - 84], [0, y1 + 56], [-170, (y0 + y1) / 2], [170, (y0 + y1) / 2],
  ]) {
    const b: Box = [cx - w / 2 + dx, y, cx + w / 2 + dx, y + h];
    const inside = b[0] >= bounds[0] && b[1] >= bounds[1] && b[2] <= bounds[2] && b[3] <= bounds[3];
    if (inside && !blocked.some((o) => overlap(b, o, 3))) return b;
  }
  return null;
}
