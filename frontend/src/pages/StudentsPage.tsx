import { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ClipboardPaste, Plus, Search } from 'lucide-react';
import { apiDelete, apiGet, apiPatch, apiPost, toast } from '../api/client';
import type { ClassRoom, Student } from '../api/types';

type Row = { name: string; student_no: string; phone: string };
const EMPTY: Row = { name: '', student_no: '', phone: '' };

/** 解析从表格粘贴的名单：有表头按表头，没有就按内容猜。 */
export function parseRoster(text: string): Row[] {
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  if (!lines.length) return [];
  const split = (l: string) => (/[\t,，;；]/.test(l) ? l.split(/[\t,，;；]/) : l.split(/\s+/)).map((x) => x.trim());
  const head = split(lines[0]);
  const at = {
    name: head.findIndex((h) => /姓名|名字/.test(h)),
    no: head.findIndex((h) => /学号|编号/.test(h)),
    phone: head.findIndex((h) => /电话|手机/.test(h)),
  };
  if (at.name >= 0)
    return lines
      .slice(1)
      .map(split)
      .map((c) => ({ name: c[at.name] || '', student_no: c[at.no] || '', phone: c[at.phone] || '' }))
      .filter((r) => r.name);
  return lines
    .map((l) => {
      const r = { ...EMPTY };
      for (const c of split(l).filter(Boolean)) {
        const bare = c.replace(/[\s-]/g, '');
        if (/^(\+?86)?1[3-9]\d{9}$/.test(bare) && !r.phone) r.phone = bare;
        else if (/\d/.test(c) && !r.student_no) r.student_no = c;
        else if (!/\d/.test(c)) r.name = r.name ? `${r.name} ${c}` : c;
      }
      return r;
    })
    .filter((r) => r.name);
}

export function StudentsPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const classesQ = useQuery<ClassRoom[]>({ queryKey: ['classes'], queryFn: () => apiGet('/api/classes') });
  const cls = classesQ.data?.find((c) => c.id === Number(params.get('class'))) || classesQ.data?.[0];
  const studentsQ = useQuery<Student[]>({
    queryKey: ['students', cls?.id],
    queryFn: () => apiGet(`/api/students?class_id=${cls!.id}`),
    enabled: Boolean(cls),
  });
  const [q, setQ] = useState('');
  const [form, setForm] = useState<(Row & { id?: number; hidden?: string }) | null>(null);
  const [paste, setPaste] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Student | null>(null);
  const [moveTo, setMoveTo] = useState('');
  const [newClass, setNewClass] = useState('');
  const [busy, setBusy] = useState(false);
  const all = studentsQ.data || [];
  const shown = all.filter((s) => !q.trim() || `${s.name} ${s.student_no}`.toLowerCase().includes(q.trim().toLowerCase()));
  const rows = useMemo(() => parseRoster(paste || ''), [paste]);

  const run = async (fn: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
      for (const k of ['students', 'classes', 'assignments', 'cycle-pages', 'wrong-items']) qc.invalidateQueries({ queryKey: [k] });
    } catch {
      /* 错误提示由请求层弹出 */
    } finally {
      setBusy(false);
    }
  };

  const edit = (s: Student) =>
    run(async () => {
      const full = await apiGet<Student>(`/api/students/${s.id}`);
      setForm({ id: s.id, name: full.name, student_no: full.student_no || '', phone: full.phone || '', hidden: full.phone === undefined ? full.phone_masked : undefined });
    });

  if (classesQ.data && !cls)
    return (
      <div className="card p-8 max-w-md mx-auto space-y-3">
        <h1 className="text-lg font-extrabold">先建一个班级</h1>
        <p className="text-sm text-ink-muted">学生名册按班级管理。</p>
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (newClass.trim()) run(async () => void (await apiPost('/api/classes', { name: newClass.trim() })));
          }}
        >
          <input aria-label="班级名称" value={newClass} onChange={(e) => setNewClass(e.target.value)} placeholder="例如 八年级 3 班" className="input flex-1" />
          <button disabled={busy || !newClass.trim()} className="btn btn-primary text-sm">
            新建
          </button>
        </form>
      </div>
    );

  return (
    <div className="space-y-4">
      <div className="card p-4 flex flex-wrap items-center gap-3">
        <div className="flex-1 min-w-[200px]">
          <h1 className="text-lg font-extrabold">学生名册</h1>
          <p className="text-xs text-ink-muted mt-0.5">用来认作业是谁的。电话只存在这台电脑上，不会发给 AI。</p>
        </div>
        <select
          aria-label="班级"
          value={cls?.id || ''}
          onChange={(e) => {
            setParams({ class: e.target.value });
            setForm(null);
            setPaste(null);
            setRemoving(null);
          }}
          className="input w-auto"
        >
          {classesQ.data?.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <button onClick={() => { setForm({ ...EMPTY }); setPaste(null); }} className="btn btn-primary text-xs">
          <Plus className="w-3.5 h-3.5" /> 添加学生
        </button>
        <button onClick={() => { setPaste(''); setForm(null); }} className="btn btn-outline text-xs">
          <ClipboardPaste className="w-3.5 h-3.5" /> 批量粘贴
        </button>
      </div>

      {form && (
        <form
          className="card p-4 flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            run(async () => {
              // 局域网设备拿不到完整电话，没重新填就不提交，免得清空
              const keep = form.hidden !== undefined && !form.phone;
              const body = { name: form.name, student_no: form.student_no, ...(keep ? {} : { phone: form.phone }) };
              if (form.id) await apiPatch(`/api/students/${form.id}`, body);
              else await apiPost('/api/students', { ...body, class_id: cls!.id });
              toast(form.id ? '已保存' : `已添加${form.name}`);
              setForm(form.id ? null : { ...EMPTY });
            });
          }}
        >
          {(
            [
              ['name', '姓名', 'w-36'],
              ['student_no', '学号', 'w-40'],
              ['phone', '电话', 'w-44'],
            ] as const
          ).map(([k, label, w]) => (
            <label key={k} className="text-xs font-semibold">
              {label}
              <input
                value={form[k]}
                autoFocus={k === 'name'}
                placeholder={k === 'phone' && form.hidden ? `${form.hidden}（不改就留空）` : undefined}
                inputMode={k === 'phone' ? 'tel' : undefined}
                onChange={(e) => setForm({ ...form, [k]: e.target.value })}
                className={`input block mt-1 ${w}`}
              />
            </label>
          ))}
          <button disabled={busy || !form.name.trim()} className="btn btn-primary text-sm">
            {form.id ? '保存' : '添加'}
          </button>
          <button type="button" onClick={() => setForm(null)} className="btn btn-outline text-sm">
            关闭
          </button>
        </form>
      )}

      {paste !== null && (
        <div className="card p-4 space-y-3">
          <label className="text-sm font-bold block">
            从表格复制姓名、学号、电话，粘贴到这里，一行一位学生
            <textarea
              autoFocus
              value={paste}
              onChange={(e) => setPaste(e.target.value)}
              rows={6}
              placeholder={'姓名\t学号\t电话'}
              className="input w-full mt-2 font-normal"
            />
          </label>
          {rows.length > 0 && (
            <div className="max-h-56 overflow-auto rounded-xl border border-slate-200">
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-ink-muted">
                  <tr>
                    <th className="px-3 py-1.5">姓名</th>
                    <th className="px-3 py-1.5">学号</th>
                    <th className="px-3 py-1.5">电话</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={i} className="border-t border-slate-100">
                      <td className="px-3 py-1.5">{r.name}</td>
                      <td className="px-3 py-1.5 tabular-nums">{r.student_no}</td>
                      <td className="px-3 py-1.5 tabular-nums">{r.phone}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <button
              disabled={busy || !rows.length}
              onClick={() =>
                run(async () => {
                  const r = await apiPost<{ created: number; updated: number; skipped: string[]; rematched: number }>('/api/students/bulk', { class_id: cls!.id, rows });
                  toast(
                    `新增 ${r.created} 人，更新 ${r.updated} 人` +
                      (r.skipped.length ? `，跳过已有的 ${r.skipped.join('、')}` : '') +
                      (r.rematched ? `，${r.rematched} 页作业自动对上了` : ''),
                  );
                  setPaste(null);
                })
              }
              className="btn btn-primary text-sm"
            >
              导入 {rows.length} 人
            </button>
            <button onClick={() => setPaste(null)} className="btn btn-outline text-sm">
              关闭
            </button>
          </div>
        </div>
      )}

      {removing && (
        <div role="alert" className="rounded-2xl border-2 border-rose-300 bg-rose-50 p-4 space-y-3">
          <div className="text-sm font-bold text-rose-950">
            删除{removing.name}？
            {removing.page_count + removing.wrong_count > 0 && `名下有 ${removing.page_count} 页作业、${removing.wrong_count} 道错题，转给谁？`}
          </div>
          <div className="flex flex-wrap gap-2">
            {removing.page_count + removing.wrong_count > 0 && (
              <select aria-label="转给哪位学生" value={moveTo} onChange={(e) => setMoveTo(e.target.value)} className="input w-auto text-sm">
                <option value="">不转，改回未归属</option>
                {all
                  .filter((s) => s.id !== removing.id)
                  .map((s) => (
                    <option key={s.id} value={s.id}>
                      转给 {s.name} {s.student_no}
                    </option>
                  ))}
              </select>
            )}
            <button
              disabled={busy}
              onClick={() =>
                run(async () => {
                  await apiDelete(`/api/students/${removing.id}?${moveTo ? `move_to=${moveTo}` : 'unassign=true'}`);
                  toast(`已删除${removing.name}`);
                  setRemoving(null);
                })
              }
              className="btn text-sm bg-rose-700 text-white"
            >
              确定删除
            </button>
            <button onClick={() => setRemoving(null)} className="btn btn-outline text-sm">
              不删
            </button>
          </div>
        </div>
      )}

      <div className="card p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold">
            {cls?.name} 共 {all.length} 人
          </h2>
          <label className="relative">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-ink-muted" />
            <input aria-label="搜索学生" value={q} onChange={(e) => setQ(e.target.value)} placeholder="姓名或学号" className="input w-52 !pl-9" />
          </label>
        </div>
        {shown.length > 0 ? (
          <ul className="mt-3 divide-y divide-slate-100">
            {shown.map((s) => (
              <li key={s.id} className="py-3 flex flex-wrap items-center gap-x-5 gap-y-1.5">
                <Link to={`/students/${s.id}`} className="font-bold text-brand hover:underline underline-offset-2 min-w-[5rem]">
                  {s.name}
                </Link>
                <span className="text-sm tabular-nums min-w-[6rem]">{s.student_no || <span className="text-ink-muted">没填学号</span>}</span>
                <span className="text-sm tabular-nums min-w-[7rem]">{s.phone_masked || <span className="text-ink-muted">没填电话</span>}</span>
                <span className="text-xs text-ink-muted flex-1 min-w-[12rem]">
                  错题 {s.wrong_count} 道，举一反三会了 {s.practice_ok}/{s.practice_count}
                </span>
                <span className="flex gap-3 text-xs">
                  <button onClick={() => edit(s)} className="underline" aria-label={`编辑${s.name}`}>
                    编辑
                  </button>
                  <button
                    onClick={() => {
                      setRemoving(s);
                      setMoveTo('');
                      window.scrollTo({ top: 0, behavior: 'smooth' });
                    }}
                    className="underline text-rose-700"
                    aria-label={`删除${s.name}`}
                  >
                    删除
                  </button>
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <div className="py-10 text-center text-sm text-ink-muted">
            {studentsQ.isLoading ? '正在读取…' : studentsQ.isError ? '没读到名册，请刷新重试' : all.length ? '没有找到这位学生' : '还没有学生。可以从表格里整列复制，用「批量粘贴」一次加完。'}
          </div>
        )}
      </div>
    </div>
  );
}
