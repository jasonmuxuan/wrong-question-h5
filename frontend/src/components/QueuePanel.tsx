import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Pause, Play, RotateCw, X } from 'lucide-react';
import { apiGet, apiPatch, apiPost, toast } from '../api/client';
import type { EngineInfo, QueueJob, QueueSnapshot } from '../api/types';

export const BOOK_KINDS = ['book_parse', 'books_batch_parse'];
const isOpen = (j: QueueJob) => ['queued', 'running', 'paused'].includes(j.status);

export function useQueue() {
  return useQuery<QueueSnapshot>({
    queryKey: ['queue'],
    queryFn: () => apiGet('/api/queue', true),
    refetchInterval: (q) => {
      const d = q.state.data;
      return d && (d.running > 0 || d.jobs.some((j) => j.status === 'running')) ? 1500 : 10000;
    },
  });
}

/** 队列操作：接口都返回最新队列，直接写回缓存。 */
export function useQueueAction() {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const act = async (fn: () => Promise<QueueSnapshot>) => {
    setBusy(true);
    try {
      qc.setQueryData(['queue'], await fn());
      await qc.invalidateQueries({ queryKey: ['cycle-jobs'] });
    } catch {
      /* 错误提示由请求层弹出 */
    } finally {
      setBusy(false);
    }
  };
  return { act, busy };
}

const minutes = (s: number) => {
  const m = Math.max(1, Math.ceil(s / 60));
  return m < 60 ? `约 ${m} 分钟` : `约 ${Math.floor(m / 60)} 小时 ${m % 60} 分`;
};

/** 暂停原因说明 + 继续/换引擎/取消。 */
export function PausedNotice({ jobs, unit }: { jobs: QueueJob[]; unit: string }) {
  const { act, busy } = useQueueAction();
  const enginesQ = useQuery<EngineInfo[]>({ queryKey: ['engines'], queryFn: () => apiGet('/api/engines') });
  const [engine, setEngine] = useState('');
  const paused = jobs.filter((j) => j.status === 'paused');
  if (!paused.length) return null;
  const why = paused.find((j) => j.pause_reason === 'quota') || paused.find((j) => j.pause_reason === 'restart') || paused[0];
  const left = paused.reduce((n, j) => n + j.total - j.progress, 0);
  const label = enginesQ.data?.find((e) => e.name === why.engine)?.label || why.engine;
  const resumeAll = () =>
    act(async () => {
      let last: QueueSnapshot | null = null;
      for (const j of paused) last = await apiPost<QueueSnapshot>(`/api/queue/${j.id}/resume`, engine ? { engine } : {});
      return last!;
    });
  return (
    <div role="alert" className="rounded-2xl border-2 border-amber-300 bg-amber-50 p-3.5 flex flex-wrap items-center gap-3">
      <div className="flex-1 min-w-[220px]">
        <div className="text-sm font-bold text-amber-950">
          {why.pause_reason === 'quota' ? `${label} 额度用完，已自动暂停` : why.pause_reason === 'restart' ? '服务重启过，任务已暂停' : '已暂停'}
        </div>
        <div className="text-xs text-amber-900 mt-0.5">
          做完的都已保存，还剩 {left} {unit}。
          {why.pause_reason === 'quota' ? '额度恢复后点继续，或换一个引擎接着做。' : '点继续会从断点接着做。'}
        </div>
      </div>
      <select aria-label="换引擎" value={engine} onChange={(e) => setEngine(e.target.value)} className="input w-auto max-w-[220px] text-xs">
        <option value="">仍用 {label}</option>
        {enginesQ.data
          ?.filter((e) => e.name !== why.engine && e.name !== 'mock' && e.configured)
          .map((e) => (
            <option key={e.name} value={e.name}>
              换成 {e.label}
            </option>
          ))}
      </select>
      <button disabled={busy} onClick={resumeAll} className="btn btn-primary text-xs">
        <Play className="w-3.5 h-3.5" /> 继续
      </button>
      <button
        disabled={busy}
        onClick={() =>
          window.confirm(`取消后剩下的 ${left} ${unit}不再处理，已做完的保留。确定取消？`) &&
          act(async () => {
            let last: QueueSnapshot | null = null;
            for (const j of paused) last = await apiPost<QueueSnapshot>(`/api/queue/${j.id}/cancel`);
            return last!;
          })
        }
        className="btn btn-outline text-xs"
      >
        取消任务
      </button>
    </div>
  );
}

const TILE: Record<string, string> = {
  done: 'bg-emerald-200 text-emerald-900 hover:bg-emerald-300',
  running: 'bg-indigo-600 text-white motion-safe:animate-pulse',
  queued: 'bg-slate-100 text-slate-600',
  failed: 'bg-rose-200 text-rose-900 font-bold hover:bg-rose-300',
};

export function QueuePanel({ onOpenPage }: { onOpenPage: (bookId: number, page: number) => void }) {
  const qc = useQueryClient();
  const queueQ = useQueue();
  const { act, busy } = useQueueAction();
  const [hidden, setHidden] = useState<number[]>([]);
  const data = queueQ.data;
  const jobs = (data?.jobs || []).filter((j) => BOOK_KINDS.includes(j.kind) && !hidden.includes(j.id));
  const open = jobs.filter(isOpen);

  // 有页拆完就刷新题目列表；任务结束时提示一次
  const sig = jobs.map((j) => `${j.id}:${j.progress}:${j.status}`).join('|');
  const seen = useRef<Map<number, string>>(new Map());
  useEffect(() => {
    if (!data) return;
    let changed = false;
    for (const j of jobs) {
      const before = seen.current.get(j.id);
      const now = `${j.progress}:${j.status}`;
      if (before !== undefined && before !== now) {
        changed = true;
        if (!isOpen(j) && !before.endsWith(j.status)) toast(j.message, j.status === 'failed' ? 'err' : 'ok');
      }
      seen.current.set(j.id, now);
    }
    if (changed) for (const k of ['books', 'book-questions', 'book-parse-batches', 'telemetry-summary']) qc.invalidateQueries({ queryKey: [k] });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig]);

  if (!data || !jobs.length) return null;
  const units = jobs.flatMap((j) => j.groups.flatMap((g) => g.units));
  const n = (s: string) => units.filter((u) => u.status === s).length;
  const running = open.filter((j) => j.status === 'running');
  const left = n('queued') + n('running');

  return (
    <section aria-label="拆题进度" className="space-y-3">
      <div className="card p-4 space-y-3">
        <div className="flex flex-wrap items-center gap-x-8 gap-y-3">
          <Stat value={`${n('done')}/${units.length}`} label="已拆页" />
          <Stat value={String(n('running'))} label="正在处理" />
          {left > 0 && <Stat value={data.avg_seconds ? minutes((left * data.avg_seconds) / Math.min(data.limit, left)) : '计算中'} label="预计剩余" />}
          {n('failed') > 0 && <Stat value={String(n('failed'))} label="失败" bad />}
          <div className="flex flex-wrap gap-2 ml-auto">
            {n('failed') > 0 && (
              <button
                disabled={busy}
                onClick={() =>
                  act(async () => {
                    let last = data;
                    for (const j of jobs.filter((x) => x.groups.some((g) => g.units.some((u) => u.status === 'failed'))))
                      last = await apiPost<QueueSnapshot>(`/api/queue/${j.id}/retry`, {});
                    return last;
                  })
                }
                className="btn btn-outline text-xs"
              >
                <RotateCw className="w-3.5 h-3.5" /> 重试失败的页
              </button>
            )}
            {running.length > 0 && (
              <button
                disabled={busy}
                onClick={() =>
                  act(async () => {
                    let last = data;
                    for (const j of running) last = await apiPost<QueueSnapshot>(`/api/queue/${j.id}/pause`);
                    return last;
                  })
                }
                className="btn btn-outline text-xs"
              >
                <Pause className="w-3.5 h-3.5" /> 全部暂停
              </button>
            )}
            {!open.length && (
              <button onClick={() => setHidden((h) => [...h, ...jobs.map((j) => j.id)])} className="btn btn-outline text-xs">
                <X className="w-3.5 h-3.5" /> 收起
              </button>
            )}
          </div>
        </div>
        {data.limit < data.concurrency && left > 0 && (
          <div className="text-xs text-amber-800">引擎提示请求太快，暂时降到同时 {data.limit} 页，稍后自动恢复。</div>
        )}
        <PausedNotice jobs={open} unit="页" />
      </div>

      {jobs.flatMap((j) =>
        j.groups.map((g) => {
          const done = g.units.filter((u) => u.status === 'done').length;
          const run = g.units.filter((u) => u.status === 'running').length;
          const bookId = Number(g.key.split(':')[1]);
          return (
            <div key={`${j.id}-${g.key}`} className="card p-4">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <h3 className="font-bold break-words min-w-0">{g.title}</h3>
                <span className="text-xs text-ink-muted ml-auto">
                  {done}/{g.units.length} 页，入库 {g.questions} 题
                  {run > 0 && `，处理中 ${run} 页`}
                </span>
                {isOpen(j) && j.groups.length === 1 && (
                  <button
                    disabled={busy}
                    onClick={() =>
                      window.confirm('取消后剩下的页不再拆，已拆好的保留。确定取消？') && act(() => apiPost<QueueSnapshot>(`/api/queue/${j.id}/cancel`))
                    }
                    className="text-xs text-ink-muted underline"
                  >
                    取消
                  </button>
                )}
              </div>
              <div className="h-2 rounded-full bg-slate-100 overflow-hidden mt-3">
                <div className="h-full bg-emerald-500 transition-all duration-500" style={{ width: `${(done / g.units.length) * 100}%` }} />
              </div>
              <div className="flex flex-wrap gap-1 mt-3">
                {g.units.map((u) => {
                  const text = u.retrying ? '稍后重试' : { done: '已拆完，点击看题', running: '处理中', queued: '等待', failed: '失败，点击重试' }[u.status];
                  return (
                    <button
                      key={u.id}
                      type="button"
                      title={`第 ${u.page} 页：${text}${u.error ? `（${u.error}）` : ''}`}
                      aria-label={`第 ${u.page} 页，${text}`}
                      disabled={busy || u.status === 'queued' || u.status === 'running'}
                      onClick={() =>
                        u.status === 'failed'
                          ? act(() => apiPost<QueueSnapshot>(`/api/queue/${j.id}/retry`, { unit_id: u.id }))
                          : onOpenPage(bookId, u.page)
                      }
                      className={`min-w-[28px] h-7 px-1 rounded-lg text-[11px] tabular-nums ${TILE[u.status]}`}
                    >
                      {u.page}
                    </button>
                  );
                })}
              </div>
              {g.units.some((u) => u.status === 'failed') && (
                <div className="text-xs text-rose-800 mt-2 break-all">失败原因：{g.units.find((u) => u.status === 'failed')!.error}</div>
              )}
            </div>
          );
        }),
      )}
    </section>
  );
}

function Stat({ value, label, bad }: { value: string; label: string; bad?: boolean }) {
  return (
    <div>
      <div className={`text-xl font-extrabold tabular-nums ${bad ? 'text-rose-700' : ''}`}>{value}</div>
      <div className="text-xs text-ink-muted">{label}</div>
    </div>
  );
}

export function ConcurrencyPicker() {
  const queueQ = useQueue();
  const { act, busy } = useQueueAction();
  const cur = queueQ.data?.concurrency;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <span className="font-bold">同时处理</span>
      <div role="group" aria-label="同时处理页数" className="inline-flex rounded-xl border-2 border-[#d3e1ff] overflow-hidden">
        {[...new Set([4, 8, 12, ...(cur ? [cur] : [])])]
          .sort((a, b) => a - b)
          .map((x) => (
            <button
              key={x}
              type="button"
              disabled={busy}
              aria-pressed={x === cur}
              onClick={() => act(() => apiPatch<QueueSnapshot>('/api/queue', { concurrency: x }))}
              className={`px-3 py-1.5 font-bold ${x === cur ? 'bg-indigo-600 text-white' : 'bg-white'}`}
            >
              {x} 页
            </button>
          ))}
      </div>
      <span className="text-ink-muted">越多越快，额度也用得越快</span>
    </div>
  );
}
