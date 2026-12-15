import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { NebulaEngine } from './engine';
import type { Filtered, Scene, Star } from './types';

export interface NebulaHandle {
  zoom: (f: number) => void;
  fit: () => void;
}

interface Props {
  scene: Scene | null;
  filtered: Filtered | null;
  selected: Star | null;
  opened: boolean;
  onPick: (s: Star) => void;
  onBlank: () => void;
  onNarrow: (narrow: boolean) => void;
  children: ReactNode;
}

const FONT = [13, 16, 19];

export const NebulaCanvas = forwardRef<NebulaHandle, Props>(function NebulaCanvas(
  { scene, filtered, selected, opened, onPick, onBlank, onNarrow, children },
  ref,
) {
  const rootRef = useRef<HTMLDivElement>(null);
  const cvRef = useRef<HTMLCanvasElement>(null);
  const engine = useRef<NebulaEngine | null>(null);
  const cbs = useRef({ onPick, onBlank, onNarrow });
  cbs.current = { onPick, onBlank, onNarrow };
  const [tip, setTip] = useState<{ star: Star; x: number; y: number } | null>(null);

  useLayoutEffect(() => {
    const root = rootRef.current!;
    const eng = new NebulaEngine(cvRef.current!, root, {
      onPick: (s) => cbs.current.onPick(s),
      onBlank: () => cbs.current.onBlank(),
      onHover: (star, x, y) => setTip(star ? { star, x: Math.min(x + 14, root.clientWidth - 210), y: y + 14 } : null),
    });
    engine.current = eng;
    Object.assign(root, { __nebula: eng });
    const ro = new ResizeObserver(() => cbs.current.onNarrow(root.clientWidth < 700));
    ro.observe(root);
    return () => {
      ro.disconnect();
      eng.destroy();
    };
  }, []);

  useLayoutEffect(() => {
    if (scene && filtered) engine.current?.update(scene, filtered, true);
  }, [scene, filtered]);
  useEffect(() => {
    engine.current?.select(selected);
    setTip(null);
  }, [selected]);
  useImperativeHandle(ref, () => ({ zoom: (f) => engine.current?.zoom(f), fit: () => engine.current?.fit() }), []);

  return (
    <div className="nb-shell">
      <div ref={rootRef} className={`nb ${opened ? 'nb-opened' : ''}`}>
        <canvas ref={cvRef} aria-hidden="true" />
        <div className="nb-tags">
          {scene?.groups.map((g) => (
            <div key={g.course} className="nb-title" data-title={g.course} style={{ color: g.color }}>
              {g.label}
            </div>
          ))}
          {filtered?.wrong.map((s) => {
            const n = s.visible.length;
            const fs = FONT[Math.min(n, 3) - 1];
            return (
              <button
                key={s.id}
                type="button"
                className="nb-tag"
                data-star={s.id}
                data-pending={s.pending}
                title={s.name}
                style={{ fontSize: fs, padding: `${Math.floor(fs * 0.3)}px ${Math.floor(fs * 0.62)}px` }}
                aria-label={`${s.subject} ${s.name}，${n} 道错题${s.pending ? '，跨学科关联待确认' : ''}`}
                onClick={() => onPick(s)}
              >
                <span>{s.name.length > 11 ? `${s.name.slice(0, 10)}…` : s.name}</span>
                <em>{n}</em>
              </button>
            );
          })}
        </div>
        {tip && (
          <div className="nb-tip" style={{ transform: `translate(${tip.x}px,${tip.y}px)` }}>
            {tip.star.name}
            <small>
              {tip.star.visible.length ? `${tip.star.visible.length} 道错题` : '没有错题'}，{tip.star.subject}
            </small>
          </div>
        )}
        {children}
      </div>
    </div>
  );
});
