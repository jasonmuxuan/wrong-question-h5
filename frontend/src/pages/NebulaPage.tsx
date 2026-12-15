import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Maximize, Minus, Plus } from 'lucide-react';
import { apiGet, toast } from '../api/client';
import { applyFilter, buildScene } from '../components/nebula/layout';
import { NebulaCanvas, type NebulaHandle } from '../components/nebula/NebulaCanvas';
import { WrongItemWindow } from '../components/nebula/WrongItemWindow';
import type { Filter, KnowledgeGraph, Star } from '../components/nebula/types';
import '../components/nebula/nebula.css';

const ALL: Filter = { student: 'all', cycle: 'all', cross: false, off: new Set() };

/** kp 为 null 表示打开“还没有对应知识点”的题。 */
interface Open {
  kp: string | null;
  item: number | null;
}

export function NebulaPage() {
  const navigate = useNavigate();
  const view = useRef<NebulaHandle>(null);
  const back = useRef<HTMLElement | null>(null);
  const [narrow, setNarrow] = useState(false);
  const [filter, setFilter] = useState<Filter>(() => ({ ...ALL, student: new URLSearchParams(window.location.search).get('student') || 'all' }));
  const [open, setOpen] = useState<Open | null>(null);
  const [search, setSearch] = useState('');

  const graphQ = useQuery<KnowledgeGraph>({
    queryKey: ['knowledge-graph'],
    queryFn: () => apiGet('/api/knowledge-graph', true),
    refetchOnMount: 'always',
  });
  const data = graphQ.data;
  const scene = useMemo(() => (data ? buildScene(data, narrow) : null), [data, narrow]);
  const filtered = useMemo(() => (scene && data ? applyFilter(scene, data, filter) : null), [scene, data, filter]);

  const star = open?.kp ? scene?.byId.get(open.kp) || null : null;
  const unmapped = useMemo(() => {
    const ok = new Set(filtered?.itemIds);
    return (data?.unmapped || []).map((u) => u.wrong_item_id).filter((i) => ok.has(i));
  }, [data, filtered]);
  const ids = open ? (open.kp ? star?.visible || [] : unmapped) : [];
  const index = Math.max(0, open?.item ? ids.indexOf(open.item) : 0);
  const shown = Boolean(open && ids.length);

  const show = (o: Open) => {
    if (!open) back.current = document.activeElement as HTMLElement;
    setOpen(o);
  };
  const pick = (s: Star) => show({ kp: s.id, item: null });
  const close = () => {
    const kp = open?.kp;
    setOpen(null);
    // 回到打开窗口的那个按钮；它已不在页面上（如“错得最多”列表重建）时，回到对应的错题标签
    requestAnimationFrame(() => {
      const el = back.current;
      const usable = el?.isConnected && el !== document.body;
      (usable ? el : kp ? document.querySelector<HTMLElement>(`[data-star="${CSS.escape(kp)}"]`) : null)?.focus({ preventScroll: true });
    });
  };
  // 改知识点或换筛选后，原来那颗星可能已经没有题了
  useEffect(() => {
    if (open && scene && !ids.length) setOpen(null);
  }, [open, scene, ids.length]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && close();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  const go = (kpId: string, item: number) => {
    const s = scene?.byId.get(kpId);
    if (!s) return;
    if (!s.on) setFilter((f) => ({ ...f, off: new Set([...f.off].filter((c) => c !== s.course)) }));
    setOpen({ kp: kpId, item });
  };
  const find = () => {
    const v = search.trim();
    if (!v || !filtered) return;
    const s = filtered.wrong.find((x) => x.name === v) || filtered.wrong.find((x) => x.name.includes(v));
    if (s) pick(s);
    else toast(`错题里没有“${v}”`, 'err');
  };

  const students = useMemo(() => {
    const m = new Map((data?.items || []).map((i) => [String(i.student_id ?? 'none'), i.student_name]));
    return [...m].sort((a, b) => a[1].localeCompare(b[1], 'zh'));
  }, [data]);
  const cycles = useMemo(
    () => [...new Map((data?.items || []).map((i) => [i.cycle_id, i.cycle_title || `周期 ${i.cycle_id}`]))].sort((a, b) => b[0] - a[0]),
    [data],
  );
  const hasPending = scene?.links.some((l) => l.pending && l.on);
  const none = filtered && !filtered.wrong.length;
  const empty = data?.stats.wrong_items === 0;

  return (
    <NebulaCanvas
      ref={view}
      scene={scene}
      filtered={filtered}
      selected={shown ? star : null}
      opened={shown}
      onPick={pick}
      onBlank={() => open && close()}
      onNarrow={setNarrow}
    >
      <div className="nb-top">
        <div data-block>
          <h1>知识星云</h1>
          <div className="nb-stat" aria-live="polite">
            {!filtered
              ? graphQ.isError ? '' : '正在点亮星云…'
              : empty
                ? '还没有错题'
                : `${filtered.itemIds.length} 道错题，涉及 ${filtered.wrong.length} 个知识点${filtered.crossCount ? `，其中 ${filtered.crossCount} 道跨学科` : '，暂无跨学科题'}`}
            {unmapped.length > 0 && (
              <button type="button" onClick={() => show({ kp: null, item: null })}>{unmapped.length} 道题还没有对应知识点</button>
            )}
          </div>
        </div>
        <div className="nb-row" data-block>
          <select className="nb-ctl" aria-label="学生" value={filter.student} onChange={(e) => setFilter({ ...filter, student: e.target.value })}>
            <option value="all">全部学生</option>
            {students.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
          <select className="nb-ctl" aria-label="周期" value={filter.cycle} onChange={(e) => setFilter({ ...filter, cycle: e.target.value })}>
            <option value="all">全部周期</option>
            {cycles.map(([id, title]) => <option key={id} value={id}>{title}</option>)}
          </select>
          <form onSubmit={(e) => { e.preventDefault(); find(); }}>
            <input className="nb-ctl nb-search" type="search" placeholder="找知识点" aria-label="找知识点" list="nb-kps" value={search} onChange={(e) => setSearch(e.target.value)} />
            <datalist id="nb-kps">
              {filtered?.wrong.map((s) => <option key={s.id} value={s.name}>{s.subject}</option>)}
            </datalist>
          </form>
          <button type="button" className="nb-ctl" aria-pressed={filter.cross} onClick={() => setFilter({ ...filter, cross: !filter.cross })}>只看跨学科</button>
        </div>
        {scene && scene.groups.length > 1 && (
          <div className="nb-row" data-block role="group" aria-label="学科">
            {scene.groups.map((g) => (
              <button
                key={g.course}
                type="button"
                className="nb-chip"
                aria-pressed={!filter.off.has(g.course)}
                onClick={() => {
                  const off = new Set(filter.off);
                  if (!off.delete(g.course)) off.add(g.course);
                  setFilter({ ...filter, off });
                }}
              >
                <i className="nb-dot" style={{ background: g.color }} />
                {g.label}
              </button>
            ))}
          </div>
        )}
      </div>

      {!shown && filtered && filtered.wrong.length > 0 && (
        <section className="nb-weak" data-block>
          <h2>错得最多</h2>
          {filtered.wrong.slice(0, 6).map((s) => (
            <button key={s.id} type="button" onClick={() => pick(s)}>
              <i className="nb-dot" style={{ background: scene!.colorOf(s.course) }} />
              <span>{s.name}</span>
              <b>{s.visible.length} 题</b>
            </button>
          ))}
        </section>
      )}

      <div className="nb-legend" data-block>
        <span><i className="nb-dot" style={{ background: 'var(--wrong)' }} />有错题的知识点，数字是错题数</span>
        <span className="opt"><i className="nb-dot" style={{ background: '#7f93bd', width: 6, height: 6 }} />相邻知识点</span>
        <span><svg width="26" height="8"><path d="M1 6Q13-2 25 6" fill="none" stroke="#ffd166" strokeWidth="2" /></svg>跨学科</span>
        {hasPending && (
          <span><svg width="26" height="8"><path d="M1 6Q13-2 25 6" fill="none" stroke="#ffd166" strokeWidth="2" strokeDasharray="5 4" /></svg>跨学科，待确认</span>
        )}
      </div>
      <div className="nb-zoom" data-block>
        <button type="button" className="step" aria-label="放大" onClick={() => view.current?.zoom(1.3)}><Plus size={18} /></button>
        <button type="button" className="step" aria-label="缩小" onClick={() => view.current?.zoom(1 / 1.3)}><Minus size={18} /></button>
        <button type="button" aria-label="显示全部" onClick={() => view.current?.fit()}><Maximize size={17} /></button>
      </div>

      {graphQ.isError && !data ? (
        <div className="nb-mid">
          <strong>星云没能加载出来</strong>
          <p>{(graphQ.error as Error).message}</p>
          <button type="button" className="nb-ctl" onClick={() => graphQ.refetch()}>重试</button>
        </div>
      ) : none && !shown ? (
        <div className="nb-mid">
          <strong>{empty ? '星云还没有点亮' : unmapped.length ? '这些错题还没有对应知识点' : '这个范围内没有错题'}</strong>
          <p>
            {empty
              ? '在“周集切题”里勾选错题并完成分析，涉及的知识点会出现在这里。'
              : unmapped.length ? '给它们选上知识点，就会出现在星云里。' : '换个学生、周期或学科再看。'}
          </p>
          <button
            type="button"
            className="nb-ctl"
            onClick={() => (empty ? navigate('/') : unmapped.length ? show({ kp: null, item: null }) : setFilter(ALL))}
          >
            {empty ? '去周集切题' : unmapped.length ? '去补知识点' : '清除筛选'}
          </button>
        </div>
      ) : null}

      {shown && (
        <WrongItemWindow
          star={star}
          ids={ids}
          index={index}
          colorOf={scene!.colorOf}
          onIndex={(i) => setOpen({ kp: open!.kp, item: ids[i] })}
          onGo={go}
          onClose={close}
        />
      )}
    </NebulaCanvas>
  );
}

export default NebulaPage;
