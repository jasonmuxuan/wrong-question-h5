import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronLeft, Orbit, Printer, Trash2 } from 'lucide-react';
import { apiDelete, apiGet, apiPost, apiPut, toast } from '../api/client';
import { MathText } from '../components/MathText';
import type { PracticeRecord, PracticeStatus, Student, WrongItem } from '../api/types';

type Item = WrongItem & { practice: { total: number; ok: number; weak: number } };
const STATUS: [PracticeStatus, string, string][] = [
  ['todo', '没做', 'bg-slate-600'],
  ['weak', '还不会', 'bg-rose-700'],
  ['ok', '会了', 'bg-emerald-700'],
];

export function StudentDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const stuQ = useQuery<Student>({ queryKey: ['students', 'one', id], queryFn: () => apiGet(`/api/students/${id}`) });
  const itemsQ = useQuery<Item[]>({ queryKey: ['students', 'wrong', id], queryFn: () => apiGet(`/api/students/${id}/wrong-items`) });
  const [picked, setPicked] = useState<number[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const s = stuQ.data;
  const items = itemsQ.data || [];
  const chosen = picked.filter((x) => items.some((i) => i.id === x));

  if (stuQ.isError)
    return (
      <div className="card p-8 text-center text-sm">
        没有找到这位学生。
        <Link to="/students" className="underline text-brand">
          回名册
        </Link>
      </div>
    );
  if (!s) return <div className="card p-8 text-center text-sm text-ink-muted">正在读取…</div>;

  const compose = async () => {
    setBusy(true);
    try {
      const ids = chosen.length ? chosen : items.map((i) => i.id);
      const h = await apiPost<{ id: number }>('/api/handouts/compose', { wrong_item_ids: ids, record_practice: true, title: `${s.name} 专属练习` });
      navigate(`/handouts/${h.id}`);
    } catch {
      setBusy(false);
    }
  };

  const handleDeleteWrong = async (w: Item) => {
    if (deletingId !== null) return;
    const preview = (w.stem_text || '').replace(/\s+/g, ' ').trim();
    const ok = window.confirm(
      `确定删除这道错题吗？${preview ? `\n\n「${preview.slice(0, 42)}${preview.length > 42 ? '…' : ''}」` : ''}\n\n删除后将从学生错题档案和知识星云中移除，并取消对应切题框的错题勾选。`,
    );
    if (!ok) return;
    setDeletingId(w.id);
    try {
      await apiDelete(`/api/wrong-items/${w.id}`);
      setPicked((prev) => prev.filter((x) => x !== w.id));
      if (open === w.id) setOpen(null);
      for (const k of ['students', 'wrong-items', 'cycles', 'cycle-pages', 'knowledge-graph', 'nebula-items']) {
        qc.invalidateQueries({ queryKey: [k] });
      }
      toast('已删除该错题');
    } finally {
      setDeletingId(null);
    }
  };

  const total = items.reduce((n, i) => n + i.practice.total, 0);
  const ok = items.reduce((n, i) => n + i.practice.ok, 0);

  return (
    <div className="space-y-4">
      <Link to={`/students?class=${s.class_id}`} className="inline-flex items-center text-sm text-brand font-semibold">
        <ChevronLeft className="w-4 h-4" /> 学生名册
      </Link>
      <div className="card p-4 flex flex-wrap items-center gap-x-8 gap-y-3">
        <div className="min-w-[10rem]">
          <h1 className="text-xl font-extrabold">{s.name}</h1>
          <div className="text-xs text-ink-muted mt-1">
            {s.class_name} {s.student_no && `学号 ${s.student_no}`} {s.phone_masked && `电话 ${s.phone_masked}`}
          </div>
        </div>
        <div>
          <div className="text-xl font-extrabold tabular-nums">{items.length}</div>
          <div className="text-xs text-ink-muted">错题</div>
        </div>
        <div>
          <div className="text-xl font-extrabold tabular-nums">
            {ok}/{total}
          </div>
          <div className="text-xs text-ink-muted">举一反三会了</div>
        </div>
        <div className="flex flex-wrap gap-2 ml-auto">
          <button onClick={() => navigate(`/nebula?student=${s.id}`)} className="btn btn-outline text-xs">
            <Orbit className="w-3.5 h-3.5" /> 看知识星云
          </button>
          <button disabled={busy || !items.length} onClick={compose} className="btn btn-primary text-xs">
            <Printer className="w-3.5 h-3.5" /> {busy ? '正在排…' : chosen.length ? `用选中的 ${chosen.length} 题排专属练习` : '排专属练习'}
          </button>
        </div>
      </div>

      {items.map((w) => (
        <article key={w.id} className="card p-4">
          <div className="flex items-start gap-3">
            <input
              type="checkbox"
              aria-label={`选择错题 ${w.id}`}
              checked={picked.includes(w.id)}
              onChange={() => setPicked((p) => (p.includes(w.id) ? p.filter((x) => x !== w.id) : [...p, w.id]))}
              className="mt-1 w-4 h-4"
            />
            <div className="min-w-0 flex-1 space-y-2">
              <div className="text-sm break-words">
                <MathText text={w.stem_text} />
              </div>
              {w.options.length > 0 && (
                <div className="text-sm space-y-0.5">
                  {w.options.map((o, i) => (
                    <div key={i}>
                      <MathText text={o} />
                    </div>
                  ))}
                </div>
              )}
              {w.figure_url && <img src={w.figure_url} alt="题目配图" className="max-h-40 max-w-full rounded-lg" />}
              <div className="text-xs text-ink-muted">
                {[w.cycle_title, w.knowledge_points.join('、'), w.error_tags.length ? `错因：${w.error_tags.join('、')}` : ''].filter(Boolean).join('，')}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button onClick={() => setOpen(open === w.id ? null : w.id)} aria-expanded={open === w.id} className="btn btn-soft text-xs">
                  举一反三{w.practice.total > 0 ? `（会了 ${w.practice.ok}/${w.practice.total}）` : ''}
                </button>
                <button
                  type="button"
                  disabled={deletingId === w.id}
                  onClick={() => handleDeleteWrong(w)}
                  className="btn btn-outline text-xs text-rose-600 hover:bg-rose-50 hover:border-rose-300 disabled:opacity-50"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  {deletingId === w.id ? '删除中…' : '删除错题'}
                </button>
              </div>
              {open === w.id && <PracticeList wid={w.id} />}
            </div>
          </div>
        </article>
      ))}
      {!items.length && (
        <div className="card p-8 text-center text-sm text-ink-muted">
          {itemsQ.isLoading ? '正在读取…' : itemsQ.isError ? '没读到错题，请刷新重试' : '还没有错题。作业归到这位学生并分析错因后，会出现在这里。'}
        </div>
      )}
    </div>
  );
}

function PracticeList({ wid }: { wid: number }) {
  const qc = useQueryClient();
  const key = ['practice-records', wid];
  const q = useQuery<PracticeRecord[]>({ queryKey: key, queryFn: () => apiGet(`/api/wrong-items/${wid}/practice-records`) });
  const [saving, setSaving] = useState('');
  const [shown, setShown] = useState<string[]>([]);
  const mark = async (r: PracticeRecord, status: PracticeStatus) => {
    setSaving(r.source_key);
    try {
      await apiPut(`/api/wrong-items/${wid}/practice-records`, { source_key: r.source_key, status });
      qc.setQueryData<PracticeRecord[]>(key, (old) => old?.map((x) => (x.source_key === r.source_key ? { ...x, status, recorded: true } : x)));
      qc.invalidateQueries({ queryKey: ['students'] });
      toast('已记录');
    } catch {
      /* 错误提示由请求层弹出 */
    } finally {
      setSaving('');
    }
  };
  if (!q.data) return <div className="text-sm text-ink-muted py-3">{q.isError ? '没读到，请收起再打开' : '正在找同类题…'}</div>;
  if (!q.data.length) return <div className="text-sm text-ink-muted py-3">教辅里还没有同考点的题。拆更多教辅后会自动出现。</div>;
  return (
    <ol className="divide-y divide-slate-100 border-t border-slate-100">
      {q.data.map((r) => (
        <li key={r.source_key} className="py-3 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-ink-muted flex-1 min-w-[9rem]">{r.title}</span>
            <div role="group" aria-label="掌握情况" className="inline-flex rounded-xl border-2 border-[#d3e1ff] overflow-hidden text-xs font-bold">
              {STATUS.map(([k, label, color]) => {
                const on = r.status === k && (k !== 'todo' || r.recorded);
                return (
                  <button
                    key={k}
                    disabled={saving === r.source_key}
                    aria-pressed={on}
                    onClick={() => mark(r, k)}
                    className={`px-3 py-1.5 ${on ? `${color} text-white` : 'bg-white'}`}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          </div>
          <div className="text-sm break-words">
            <MathText text={r.stem_text} />
          </div>
          {r.options?.map((o, i) => (
            <div key={i} className="text-sm">
              <MathText text={o} />
            </div>
          ))}
          {r.crop_url && <img src={r.crop_url} alt="教辅原题" loading="lazy" className="max-h-56 max-w-full rounded-lg border border-slate-200" />}
          {(r.answer_text || r.analysis_text) &&
            (shown.includes(r.source_key) ? (
              <div className="text-sm bg-slate-50 rounded-xl p-3 break-words">
                <MathText text={[r.answer_text && `答案：${r.answer_text}`, r.analysis_text].filter(Boolean).join('\n')} />
              </div>
            ) : (
              <button onClick={() => setShown((x) => [...x, r.source_key])} className="text-xs underline">
                看答案
              </button>
            ))}
        </li>
      ))}
    </ol>
  );
}
