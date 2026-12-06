import { useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Camera, CheckCircle2, Clock, Sparkles, Trash2, Upload, UserCheck } from 'lucide-react';
import { apiGet, toast, uploadWithProgress } from '../api/client';
import { MascotBot, NeonDividerChip } from '../components/CartoonArt';
import type { Cycle, RoleType, Student } from '../api/types';

interface SelectedFile {
  file: File;
  preview: string;
  isPdf: boolean;
}

interface H5Payload {
  token: string;
  role_lock: string;
  class: { id: number; name: string; subject: string };
  cycle: Cycle;
  students: Student[];
  recent_uploads: Array<{
    id: number;
    uploader_role: string;
    uploader_name: string;
    note: string;
    original_name: string;
    created_at: string;
    student_name?: string;
  }>;
}

const ROLE_OPTS: Array<{ id: RoleType; label: string; desc: string; badge: string }> = [
  { id: 'parent', label: '家长端', desc: '拍家庭作业/周末错题', badge: '🏠' },
  { id: 'student', label: '学生端', desc: '自拍日常不会做的题', badge: '🎒' },
  { id: 'teacher', label: '老师端', desc: '补拍随堂测/试卷原图', badge: '👩‍🏫' },
];

export function H5CollectPage() {
  const { token } = useParams();
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);

  const [manualCycleId, setManualCycleId] = useState<number | null>(null);
  const [role, setRole] = useState<RoleType>('parent');
  const [studentId, setStudentId] = useState<string>('');
  const [studentName, setStudentName] = useState('');
  const [note, setNote] = useState('');
  const [directWrong, setDirectWrong] = useState(false);
  const [files, setFiles] = useState<SelectedFile[]>([]);
  const [progress, setProgress] = useState<number | null>(null);
  const [doneCount, setDoneCount] = useState(0);

  // 若通过扫码 /h5/:token 访问
  const tokenQ = useQuery<H5Payload>({
    queryKey: ['h5-info', token],
    queryFn: () => apiGet<H5Payload>(`/api/h5/${token}`, true),
    enabled: Boolean(token),
    retry: false,
  });

  // 若在站内 /collect 预览使用
  const cyclesQ = useQuery<Cycle[]>({
    queryKey: ['cycles'],
    queryFn: () => apiGet<Cycle[]>('/api/cycles'),
    enabled: !token,
  });

  const activeCycle = token
    ? tokenQ.data?.cycle
    : cyclesQ.data?.find((c) => c.id === manualCycleId) || cyclesQ.data?.[0];

  const studentsQ = useQuery<Student[]>({
    queryKey: ['students', activeCycle?.class_id],
    queryFn: () => apiGet<Student[]>(`/api/students?class_id=${activeCycle?.class_id}`),
    enabled: !token && Boolean(activeCycle?.class_id),
  });

  const students = token ? tokenQ.data?.students || [] : studentsQ.data || [];
  const roleLocked = token && tokenQ.data?.role_lock && tokenQ.data.role_lock !== 'any' ? (tokenQ.data.role_lock as RoleType) : null;
  const activeRole = roleLocked || role;

  const pickFiles = (fl: FileList | null) => {
    if (!fl) return;
    const added: SelectedFile[] = Array.from(fl).map((f) => ({
      file: f,
      isPdf: f.name.toLowerCase().endsWith('.pdf'),
      preview: f.name.toLowerCase().endsWith('.pdf') ? '' : URL.createObjectURL(f),
    }));
    setFiles((prev) => [...prev, ...added]);
  };

  const removeFile = (idx: number) => {
    setFiles((prev) => {
      if (prev[idx]?.preview) URL.revokeObjectURL(prev[idx].preview);
      return prev.filter((_, i) => i !== idx);
    });
  };

  const submitUpload = async () => {
    if (!activeCycle || files.length === 0) return;
    const fd = new FormData();
    files.forEach((f) => fd.append('files', f.file));
    if (studentId) fd.append('student_id', studentId);
    if (studentName.trim()) fd.append('student_name', studentName.trim());
    fd.append('uploader_role', activeRole);
    fd.append('uploader_name', studentName.trim() || activeRole);
    fd.append('note', note.trim());
    fd.append('direct_wrong', String(directWrong));

    const url = token ? `/api/h5/${token}/uploads` : `/api/cycles/${activeCycle.id}/uploads`;
    setProgress(0);
    try {
      const res = await uploadWithProgress<{ pages: unknown[] }>(url, fd, (pct) => setProgress(pct));
      setDoneCount((c) => c + (res.pages?.length || files.length));
      files.forEach((f) => f.preview && URL.revokeObjectURL(f.preview));
      setFiles([]);
      setNote('');
      toast(`上传成功：新增 ${res.pages?.length || 1} 页`);
      qc.invalidateQueries({ queryKey: ['h5-info', token] });
      qc.invalidateQueries({ queryKey: ['cycles'] });
      qc.invalidateQueries({ queryKey: ['cycle-pages', activeCycle.id] });
    } finally {
      setProgress(null);
    }
  };

  if (token && tokenQ.isLoading) {
    return <div className="min-h-screen flex items-center justify-center text-sm text-ink-muted">正在加载采集入口…</div>;
  }

  if (token && (tokenQ.isError || !tokenQ.data)) {
    return (
      <div className="min-h-screen flex items-center justify-center p-5 bg-canvas">
        <div className="card p-6 max-w-sm w-full text-center space-y-2">
          <div className="text-base font-bold text-rose-600">采集链接无效或已过期</div>
          <div className="text-xs text-ink-muted">请联系老师在工作台重新生成三端收集二维码。</div>
        </div>
      </div>
    );
  }

  return (
    <div className="max-w-md mx-auto space-y-3.5 pb-6">
      {/* 顶部霓虹卡通学习能量卡 */}
      <div className="card-neon p-4 relative overflow-hidden">
        <div className="pointer-events-none absolute -right-8 -top-8 w-32 h-32 rounded-full bg-cyan-400/20 blur-2xl" />
        <div className="flex items-start justify-between gap-3 relative">
          <div className="space-y-1 min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <NeonDividerChip text="三端错题周集 · H5" />
              <span className="inline-flex items-center gap-1 bg-white/15 border border-white/20 px-2.5 py-0.5 rounded-full text-[11px] font-bold text-amber-200">
                <Clock className="w-3 h-3" /> 定时汇总
              </span>
            </div>
            {!token && cyclesQ.data && cyclesQ.data.length > 0 ? (
              <select
                value={activeCycle?.id || ''}
                onChange={(e) => setManualCycleId(Number(e.target.value))}
                className="mt-2 w-full rounded-2xl bg-white/15 border-2 border-cyan-400/40 text-white px-3 py-2 text-sm font-bold outline-none"
              >
                {cyclesQ.data.map((c) => (
                  <option key={c.id} value={c.id} className="text-slate-900">
                    {c.class_name} · {c.title}
                  </option>
                ))}
              </select>
            ) : (
              <h1 className="text-lg font-extrabold mt-1 text-white">
                {activeCycle ? `${activeCycle.class_name || tokenQ.data?.class.name} · ${activeCycle.title}` : '请先创建班级与收集周期'}
              </h1>
            )}
          </div>
          <MascotBot mood="happy" size={58} className="shrink-0 drop-shadow-[0_4px_12px_rgba(34,211,238,0.45)]" />
        </div>
        {activeCycle && (
          <div className="mt-2.5 text-[11px] text-cyan-100/90 flex flex-wrap gap-2">
            <span className="bg-white/10 px-2 py-0.5 rounded-full">学科：{activeCycle.subject}</span>
            <span className="bg-white/10 px-2 py-0.5 rounded-full">周期：{activeCycle.start_date} ~ {activeCycle.end_date}</span>
            {activeCycle.trigger_at && (
              <span className="bg-amber-400/20 text-amber-200 px-2 py-0.5 rounded-full font-semibold">
                汇总节点：{activeCycle.trigger_at.replace('T', ' ')}
              </span>
            )}
          </div>
        )}
      </div>

      {!activeCycle ? (
        <div className="card p-5 text-center text-sm text-ink-muted">
          当前还没有收集周期。请先在「周集切题」页面创建班级和周期（或一键加载演示数据）。
        </div>
      ) : (
        <>
          {/* 1. 身份选择：家长 / 学生 / 老师 */}
          <div className="card p-4 space-y-2.5">
            <div className="text-xs font-bold text-ink-secondary flex items-center gap-1.5">
              <UserCheck className="w-3.5 h-3.5 text-brand" /> 1. 选择上传身份
            </div>
            <div className="grid grid-cols-3 gap-2">
              {ROLE_OPTS.map((r) => {
                const active = activeRole === r.id;
                return (
                  <button
                    key={r.id}
                    type="button"
                    disabled={Boolean(roleLocked && roleLocked !== r.id)}
                    onClick={() => setRole(r.id)}
                    className={`rounded-2xl border-2 p-2.5 text-left transition-all ${
                      active
                        ? 'border-cyan-500 bg-gradient-to-br from-cyan-50 to-indigo-50 text-indigo-800 shadow-[0_3px_0_0_#bae6fd]'
                        : 'border-[#dce7ff] bg-subtle text-ink-secondary hover:border-blue-300'
                    }`}
                  >
                    <div className="text-xs font-extrabold flex items-center gap-1">
                      <span>{r.badge}</span> {r.label}
                    </div>
                    <div className="text-[10px] opacity-80 mt-0.5 leading-tight">{r.desc}</div>
                  </button>
                );
              })}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1">
              <select
                value={studentId}
                onChange={(e) => {
                  setStudentId(e.target.value);
                  if (e.target.value) setStudentName('');
                }}
                className="input"
              >
                <option value="">选择班级学生（或右侧手填）</option>
                {students.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
              <input
                value={studentName}
                onChange={(e) => {
                  setStudentName(e.target.value);
                  if (e.target.value) setStudentId('');
                }}
                placeholder="或输入学生姓名（自动建档）"
                className="input"
              />
            </div>
          </div>

          {/* 2. 拍照/相册上传 + 采集模式 */}
          <div className="card p-4 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-ink-secondary">2. 拍照 / 相册上传错题</span>
              <label className="inline-flex items-center gap-1.5 text-xs text-brand font-semibold cursor-pointer">
                <input
                  type="checkbox"
                  checked={directWrong}
                  onChange={(e) => setDirectWrong(e.target.checked)}
                  className="rounded border-slate-300"
                />
                单图即 1 道错题（免切题）
              </label>
            </div>

            <button
              type="button"
              onClick={() => inputRef.current?.click()}
              className="w-full py-5 rounded-3xl bg-gradient-to-r from-cyan-500 via-blue-600 to-violet-600 text-white font-extrabold text-base shadow-[0_4px_0_0_#1e3a8a,0_10px_24px_rgba(59,130,246,0.35)] flex items-center justify-center gap-2.5 active:translate-y-0.5 transition"
            >
              <Camera className="w-6 h-6" /> 拍照 / 选错题照片或 PDF
            </button>
            <input
              ref={inputRef}
              type="file"
              accept="image/*,.pdf"
              capture="environment"
              multiple
              className="hidden"
              onChange={(e) => {
                pickFiles(e.target.files);
                e.target.value = '';
              }}
            />

            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="备注（选填：例如第 3 题符号算错、完全没思路）"
              className="input"
            />

            {doneCount > 0 && (
              <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-3 py-2 text-xs font-semibold text-emerald-800 flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                本次已成功提交 {doneCount} 页，到点后系统会自动汇总切题。
              </div>
            )}

            {files.length > 0 && (
              <div className="space-y-2.5 pt-1">
                <div className="grid grid-cols-3 gap-2">
                  {files.map((f, idx) => (
                    <div key={idx} className="relative aspect-[3/4] rounded-xl overflow-hidden border border-border-light bg-slate-50 flex items-center justify-center">
                      {f.isPdf ? (
                        <span className="text-[11px] font-bold text-ink-secondary px-2 text-center break-all">{f.file.name}</span>
                      ) : (
                        <img src={f.preview} alt="待上传" className="w-full h-full object-cover" />
                      )}
                      <button
                        type="button"
                        onClick={() => removeFile(idx)}
                        className="absolute top-1 right-1 p-1 rounded-full bg-slate-900/70 text-white"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  ))}
                </div>

                {progress !== null && (
                  <div className="h-2 rounded-full bg-blue-100 overflow-hidden">
                    <div className="h-full bg-brand transition-all" style={{ width: `${progress}%` }} />
                  </div>
                )}

                <button
                  type="button"
                  onClick={submitUpload}
                  disabled={progress !== null}
                  className="btn btn-primary w-full py-3 text-base"
                >
                  <Upload className="w-4 h-4" /> 提交本周错题（{files.length} 个文件）
                </button>
              </div>
            )}
          </div>

          {/* 3. 最近三端上传记录 */}
          {tokenQ.data?.recent_uploads && tokenQ.data.recent_uploads.length > 0 && (
            <div className="card p-4 space-y-2">
              <div className="text-xs font-bold text-ink-secondary flex items-center gap-1.5">
                <Sparkles className="w-3.5 h-3.5 text-brand" /> 本周期最近收集（{tokenQ.data.recent_uploads.length}）
              </div>
              <div className="space-y-1.5">
                {tokenQ.data.recent_uploads.map((u) => (
                  <div key={u.id} className="flex items-center justify-between text-xs bg-subtle rounded-lg px-2.5 py-2">
                    <div className="min-w-0">
                      <span className="font-bold text-ink-primary">{u.student_name || u.uploader_name}</span>
                      <span className="ml-1.5 px-1.5 py-0.5 rounded bg-blue-50 text-brand text-[10px] font-semibold">
                        {u.uploader_role === 'parent' ? '家长' : u.uploader_role === 'teacher' ? '老师' : '学生'}
                      </span>
                      {u.note && <div className="text-[11px] text-ink-muted truncate mt-0.5">{u.note}</div>}
                    </div>
                    <span className="text-[10px] text-ink-muted shrink-0 ml-2">{u.created_at.slice(5, 16).replace('T', ' ')}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
