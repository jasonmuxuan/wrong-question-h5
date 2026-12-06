import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Activity, Cpu, History, Trash2, X, Zap } from 'lucide-react';
import { apiDelete, apiGet } from '../api/client';
import { MascotBot } from './CartoonArt';
import type { TelemetrySummary } from '../api/types';

function fmtSec(ms: number) {
  return `${(ms / 1000).toFixed(1)}s`;
}

function fmtTok(n: number | null | undefined) {
  if (n === null || n === undefined) return '未上报';
  return `${n.toLocaleString()} tok`;
}

export function TelemetryBar() {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);

  const q = useQuery<TelemetrySummary>({
    queryKey: ['telemetry-summary'],
    queryFn: () => apiGet<TelemetrySummary>('/api/telemetry/summary', true),
    refetchInterval: (query) => (query.state.data?.active?.length ? 800 : 4000),
  });

  const data = q.data;
  if (!data) return null;

  const active = data.active?.[0];
  const latest = data.latest;

  return (
    <>
      <div
        className={`mb-4 rounded-3xl border-2 px-4 py-2.5 text-xs flex flex-wrap items-center justify-between gap-2 transition-all ${
          active
            ? 'bg-gradient-to-r from-[#0f172a] via-indigo-900 to-violet-900 text-white border-cyan-400 shadow-neon-blue'
            : 'bg-gradient-to-r from-[#0f172a] to-[#172554] text-slate-100 border-cyan-500/35 shadow-cartoon'
        }`}
      >
        {active ? (
          <div className="flex flex-wrap items-center gap-2.5 font-bold">
            <MascotBot mood="scanning" size={30} className="shrink-0" />
            <span className="inline-flex items-center gap-1.5 bg-cyan-400/20 text-cyan-200 border border-cyan-400/40 px-2.5 py-0.5 rounded-full">
              <Zap className="w-3.5 h-3.5 animate-pulse text-amber-300" /> 正在加速：{active.task_label}
            </span>
            <span className="text-slate-200">
              算力：<b className="text-white">{active.engine_label}</b>
            </span>
            <span className="px-2 py-0.5 rounded-lg bg-white/10 font-mono text-cyan-300">{active.model}</span>
            {active.total_items > 1 && (
              <span className="text-amber-300">
                进度 {active.current_item}/{active.total_items}
              </span>
            )}
            <span className="text-emerald-300">已耗时 {fmtSec(active.elapsed_ms)}</span>
            {active.total_tokens !== null && <span className="text-pink-300">{fmtTok(active.total_tokens)}</span>}
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <span className="inline-flex items-center gap-1.5 font-extrabold text-cyan-300">
              <Cpu className="w-4 h-4 text-cyan-400" />
              算力引擎：
              <span className="px-2 py-0.5 rounded-lg bg-cyan-400/15 border border-cyan-400/30 font-mono text-white">
                {data.defaults.parse?.model || data.defaults.parse?.engine || 'mock'}
              </span>
              {data.defaults.cut?.model && data.defaults.cut?.model !== data.defaults.parse?.model && (
                <span className="text-slate-300 font-normal">（切题 {data.defaults.cut.model}）</span>
              )}
            </span>
            {latest ? (
              <span className="inline-flex items-center gap-1.5 text-slate-200">
                <Activity className="w-3.5 h-3.5 text-emerald-400" />
                上次 <b>{latest.task_label}</b> · <span className="font-mono text-cyan-200">{latest.model}</span> ·{' '}
                <span className="text-emerald-300">{fmtSec(latest.duration_ms)}</span> ·{' '}
                <b className="text-amber-300">{fmtTok(latest.total_tokens)}</b>
              </span>
            ) : (
              <span className="text-slate-400">准备就绪，随时启动 AI 解析</span>
            )}
            <span className="text-slate-300">
              累计 {data.totals.runs} 次 / {data.totals.total_images} 图 /{' '}
              <b className="text-cyan-300">{data.totals.total_tokens.toLocaleString()} tokens</b>
            </span>
          </div>
        )}

        <button
          type="button"
          onClick={() => setOpen(true)}
          className="inline-flex items-center gap-1.5 px-3 py-1 rounded-xl font-bold bg-white/10 hover:bg-cyan-400/20 text-cyan-200 border border-cyan-400/35 transition"
        >
          <History className="w-3.5 h-3.5" /> 算力明细
        </button>
      </div>

      {open && (
        <div className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="card p-5 max-w-3xl w-full max-h-[82vh] flex flex-col gap-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <MascotBot mood="happy" size={40} />
                <div>
                  <div className="text-sm font-extrabold text-ink-primary">AI 算力反应堆 · 运行与 Token 明细</div>
                  <div className="text-[11px] text-ink-muted">
                    累计调用 {data.totals.runs} 次 · 处理图片 {data.totals.total_images} 张 · 累计耗时{' '}
                    {fmtSec(data.totals.total_duration_ms)} · 累计 {data.totals.total_tokens.toLocaleString()} tokens
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={async () => {
                    await apiDelete('/api/telemetry/history');
                    qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
                  }}
                  className="btn btn-outline text-xs py-1 text-rose-600"
                >
                  <Trash2 className="w-3.5 h-3.5" /> 清空记录
                </button>
                <button onClick={() => setOpen(false)} className="btn btn-outline text-xs p-1.5">
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            <div className="overflow-y-auto space-y-2 pr-1 text-xs">
              {data.recent.map((r) => (
                <div
                  key={r.id}
                  className="rounded-2xl border-2 border-[#e2ebff] bg-subtle px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        r.status === 'done' ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'
                      }`}
                    >
                      {r.status === 'done' ? '完成' : '失败'}
                    </span>
                    <span className="font-bold text-ink-primary">{r.task_label}</span>
                    <span className="px-2 py-0.5 rounded-lg bg-white border border-blue-200 font-mono text-[11px] text-indigo-700">
                      {r.model || r.engine}
                    </span>
                    <span className="text-ink-muted">{r.engine_label}</span>
                  </div>
                  <div className="flex items-center gap-3 text-ink-secondary font-medium">
                    <span>{r.image_count} 图</span>
                    <span>{fmtSec(r.duration_ms)}</span>
                    <span className="font-bold text-indigo-700">
                      {r.total_tokens !== null
                        ? r.input_tokens !== null
                          ? `入 ${r.input_tokens.toLocaleString()} / 出 ${(r.output_tokens || 0).toLocaleString()}（共 ${r.total_tokens.toLocaleString()}）`
                          : `${r.total_tokens.toLocaleString()} tokens`
                        : '未上报 token'}
                    </span>
                    <span className="text-[10px] text-ink-muted">{r.created_at.slice(11, 19)}</span>
                  </div>
                </div>
              ))}
              {data.recent.length === 0 && <div className="p-6 text-center text-ink-muted">暂无算力运行记录</div>}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
