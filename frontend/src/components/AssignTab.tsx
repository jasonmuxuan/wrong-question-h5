import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Loader2, ScanText, UserPlus } from 'lucide-react';
import { apiGet, apiPost, toast } from '../api/client';
import type { Assignment, EngineInfo, Student } from '../api/types';

interface AssignData {
  class_id: number;
  pending: number;
  items: Assignment[];
}

export const useAssignments = (cycleId?: number) =>
  useQuery<AssignData>({
    queryKey: ['assignments', cycleId],
    queryFn: () => apiGet(`/api/cycles/${cycleId}/assignments`),
    enabled: Boolean(cycleId),
  });

const stuLabel = (s: Student) => (s.student_no ? `${s.name}（${s.student_no}）` : s.name);

/** 姓名那一小块；没读到位置时显示页面顶部。 */
function NameStrip({ item }: { item: Assignment }) {
  const b = item.name_bbox;
  const x0 = b ? Math.max(0, b[0] - 60) / 1000 : 0;
  const x1 = b ? Math.min(1000, b[2] + 60) / 1000 : 1;
  const y0 = b ? Math.max(0, b[1] - 20) / 1000 : 0;
  const y1 = b ? Math.min(1000, b[3] + 20) / 1000 : 0.16;
  const w = Math.max(0.05, x1 - x0);
  const h = Math.max(0.02, y1 - y0);
  return (
    <a
      href={item.url}
      target="_blank"
      rel="noreferrer"
      title="打开整页"
      className="relative block w-full max-w-[360px] overflow-hidden rounded-xl border-2 border-[#d3e1ff] bg-white"
      style={{ aspectRatio: `${w * (item.width || 1000)} / ${h * (item.height || 1414)}` }}
    >
      <img
        src={item.url}
        alt={`${item.file} 第 ${item.page_no} 页写姓名的位置`}
        loading="lazy"
        className="absolute max-w-none"
        style={{ width: `${100 / w}%`, height: `${100 / h}%`, left: `${(-x0 / w) * 100}%`, top: `${(-y0 / h) * 100}%` }}
      />
    </a>
  );
}

export function AssignTab({
  cycleId,
  cycleTitle,
  reading,
  engine,
  onRead,
  onChanged,
}: {
  cycleId: number;
  cycleTitle: string;
  reading: boolean;
  engine: string;
  onRead: (force: boolean, engine: string) => void;
  onChanged: () => void;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [readEngine, setReadEngine] = useState(engine);
  const q = useAssignments(cycleId);
  const enginesQ = useQuery<EngineInfo[]>({ queryKey: ['engines'], queryFn: () => apiGet('/api/engines') });
  const classId = q.data?.class_id;
  const studentsQ = useQuery<Student[]>({
    queryKey: ['students', classId],
    queryFn: () => apiGet(`/api/students?class_id=${classId}`),
    enabled: Boolean(classId),
  });
  const roster = studentsQ.data || [];
  const [editing, setEditing] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);

  const save = async (pageIds: number[], who: { student_id: number } | { new_student: { name: string; student_no: string } }) => {
    if (busy) return;
    setBusy(true);
    try {
      const res = await apiPost<{ student: Student; rematched: number }>(`/api/cycles/${cycleId}/assignments`, { page_ids: pageIds, ...who });
      toast(`${pageIds.length} 页已归到${res.student.name}` + (res.rematched ? `，另有 ${res.rematched} 页也自动对上了` : ''));
      setEditing(null);
      qc.invalidateQueries({ queryKey: ['assignments', cycleId] });
      qc.invalidateQueries({ queryKey: ['students'] });
      onChanged();
    } catch {
      /* 错误提示由请求层弹出 */
    } finally {
      setBusy(false);
    }
  };

  if (!q.data) return <div className="card p-8 text-center text-sm text-ink-muted">{q.isError ? '没读到作业列表，请刷新重试' : '正在读取…'}</div>;
  const items = q.data.items;
  const unread = items.filter((i) => !i.student_id && i.status !== 'need');
  const need = items.filter((i) => !i.student_id && i.status === 'need');
  const done = items.filter((i) => i.student_id);

  return (
    <div className="space-y-4">
      <div className="card p-4 flex flex-wrap items-center gap-3">
        <div className="flex-1 min-w-[200px]">
          <div className="text-sm font-bold">
            {need.length + unread.length ? `${need.length + unread.length} 页还没定是谁的` : items.length ? '每一页都有归属了' : '还没有作业'}
          </div>
          <div className="text-xs text-ink-muted mt-0.5">
            切题时会顺便读姓名和学号，再和本班名册比对（{roster.length} 人）。对得上才自动归属，拿不准的由你选。
          </div>
        </div>
        {(unread.length > 0 || need.length > 0) && (
          <>
            <select aria-label="读姓名引擎" value={readEngine} onChange={(e) => setReadEngine(e.target.value)} className="input w-auto max-w-[200px] text-xs">
              <option value="">读姓名引擎：默认</option>
              {enginesQ.data?.map((e) => (
                <option key={e.name} value={e.name}>
                  {e.label}
                </option>
              ))}
            </select>
            <button disabled={reading} onClick={() => onRead(unread.length === 0, readEngine)} className="btn btn-soft text-xs">
              {reading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <ScanText className="w-3.5 h-3.5" />}
              {reading ? '正在读姓名…' : unread.length ? `读 ${unread.length} 页的姓名` : '重新读一次'}
            </button>
          </>
        )}
        <button onClick={() => navigate(`/students?class=${classId}`)} className="btn btn-outline text-xs">
          打开名册
        </button>
      </div>

      {studentsQ.data && !roster.length && items.length > 0 && (
        <div className="rounded-2xl border-2 border-amber-300 bg-amber-50 p-3.5 text-sm text-amber-950">
          名册还是空的，所以没法自动匹配。先去「打开名册」把学生加进来，已读过姓名的作业会自动重新比对。
        </div>
      )}

      {[...need, ...unread].map((it) => (
        <PendingCard key={it.id} item={it} roster={roster} busy={busy} onSave={save} />
      ))}

      {done.length > 0 && (
        <div className="card p-4">
          <h3 className="text-sm font-bold">已经归好的 {done.length} 页</h3>
          <ul className="mt-2 divide-y divide-slate-100">
            {done.map((it) => (
              <li key={it.id} className="py-2.5 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
                <button onClick={() => navigate(`/students/${it.student_id}`)} className="font-bold text-brand underline-offset-2 hover:underline">
                  {it.student_name}
                </button>
                <span className="text-xs text-ink-muted min-w-0 break-all flex-1">
                  {it.file} 第 {it.page_no} 页，{it.status === 'auto' ? `自动认出（${it.reason}）` : it.reason || '上传时选的'}
                </span>
                {editing === it.id ? (
                  <StudentSelect roster={roster} value={it.student_id} busy={busy} onPick={(id) => save([it.id], { student_id: id })} />
                ) : (
                  <button onClick={() => setEditing(it.id)} className="text-xs underline text-ink-muted">
                    不对，改一下
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {!items.length && <div className="card p-8 text-center text-sm text-ink-muted">「{cycleTitle}」还没有作业，先在采集池上传。</div>}
    </div>
  );
}

function StudentSelect({ roster, value, busy, onPick }: { roster: Student[]; value?: number | null; busy: boolean; onPick: (id: number) => void }) {
  return (
    <select
      aria-label="选择学生"
      disabled={busy || !roster.length}
      value={value || ''}
      onChange={(e) => e.target.value && onPick(Number(e.target.value))}
      className="input w-auto max-w-[220px] text-sm"
    >
      <option value="">从名册里选…</option>
      {roster.map((s) => (
        <option key={s.id} value={s.id}>
          {stuLabel(s)}
        </option>
      ))}
    </select>
  );
}

function PendingCard({
  item,
  roster,
  busy,
  onSave,
}: {
  item: Assignment;
  roster: Student[];
  busy: boolean;
  onSave: (ids: number[], who: { student_id: number } | { new_student: { name: string; student_no: string } }) => void;
}) {
  const [follow, setFollow] = useState(true);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState(item.name_read.includes('□') ? '' : item.name_read);
  const [no, setNo] = useState(item.no_read);
  const ids = follow ? [item.id, ...item.blank_after] : [item.id];
  const cands = item.candidates.map((id) => roster.find((s) => s.id === id)).filter((s): s is Student => Boolean(s));

  return (
    <article className="card p-4 grid gap-4 md:grid-cols-[minmax(0,360px)_1fr]">
      <div>
        <NameStrip item={item} />
        <div className="text-xs text-ink-muted mt-1.5 break-all">
          {item.file} 第 {item.page_no} 页
        </div>
      </div>
      <div className="space-y-3 min-w-0">
        <div>
          <div className="text-sm font-bold">{item.reason}</div>
          {(item.name_read || item.no_read) && (
            <div className="text-xs text-ink-muted mt-0.5">
              读到：{item.name_read || '没写姓名'}
              {item.no_read && `，学号 ${item.no_read}`}
            </div>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {cands.map((s) => (
            <button key={s.id} disabled={busy} onClick={() => onSave(ids, { student_id: s.id })} className="btn btn-soft text-sm">
              <Check className="w-3.5 h-3.5" /> {stuLabel(s)}
            </button>
          ))}
          <StudentSelect roster={roster} busy={busy} onPick={(id) => onSave(ids, { student_id: id })} />
          <button onClick={() => setAdding((v) => !v)} aria-expanded={adding} className="btn btn-outline text-xs">
            <UserPlus className="w-3.5 h-3.5" /> 新建学生
          </button>
        </div>
        {adding && (
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim()) onSave(ids, { new_student: { name: name.trim(), student_no: no.trim() } });
            }}
          >
            <label className="text-xs">
              姓名
              <input value={name} onChange={(e) => setName(e.target.value)} className="input w-32 text-sm mt-1 block" />
            </label>
            <label className="text-xs">
              学号（可不填）
              <input value={no} onChange={(e) => setNo(e.target.value)} className="input w-36 text-sm mt-1 block" />
            </label>
            <button disabled={busy || !name.trim()} className="btn btn-primary text-xs">
              新建并归属
            </button>
          </form>
        )}
        {item.blank_after.length > 0 && (
          <label className="flex items-center gap-2 text-xs">
            <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
            后面 {item.blank_after.length} 页没写姓名，也归这位学生
          </label>
        )}
      </div>
    </article>
  );
}
