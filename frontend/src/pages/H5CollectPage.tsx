import { useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Camera, CheckCircle2, Clock, Trash2, Upload, UserCheck } from 'lucide-react';
import { apiGet, toast, uploadWithProgress } from '../api/client';
import { MascotBot, NeonDividerChip } from '../components/CartoonArt';
import type { Cycle, RoleType, Student } from '../api/types';

interface SelectedFile {
  file: File;
  preview: string;
  isPdf: boolean;
  compressed?: boolean;
}

interface H5Payload {
  token: string;
  role_lock: string;
  class: { id: number; name: string; subject: string };
  cycle: Cycle;
  locked_student?: { id: number; name: string } | null;
  show_roster?: boolean;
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

async function compressImageFile(file: File): Promise<{ file: File; compressed: boolean; isPdf: boolean }> {
  const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name);
  if (isPdf || !file.type.startsWith('image/') || file.size <= 700 * 1024) {
    return { file, compressed: false, isPdf };
  }
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      const url = URL.createObjectURL(file);
      el.onload = () => {
        URL.revokeObjectURL(url);
        resolve(el);
      };
      el.onerror = () => {
        URL.revokeObjectURL(url);
        reject(new Error('load failed'));
      };
      el.src = url;
    });
    const maxSide = 2000;
    let w = img.naturalWidth || img.width;
    let h = img.naturalHeight || img.height;
    if (Math.max(w, h) > maxSide) {
      const ratio = maxSide / Math.max(w, h);
      w = Math.round(w * ratio);
      h = Math.round(h * ratio);
    }
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    if (!ctx) return { file, compressed: false, isPdf: false };
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.82));
    if (!blob || blob.size >= file.size) {
      return { file, compressed: false, isPdf: false };
    }
    const nextName = file.name.replace(/\.[^.]+$/, '') + '.jpg';
    return { file: new File([blob], nextName, { type: 'image/jpeg' }), compressed: true, isPdf: false };
  } catch {
    return { file, compressed: false, isPdf: false };
  }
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
    queryFn: () => apiGet<H5Payload>(`/api/h5/${encodeURIComponent(token || '')}`, true),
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
  const lockedStudent = token ? tokenQ.data?.locked_student || null : null;
  const showRoster = token ? Boolean(tokenQ.data?.show_roster) && !lockedStudent && students.length > 0 : students.length > 0;
  const roleLocked = token && tokenQ.data?.role_lock && tokenQ.data.role_lock !== 'any' ? (tokenQ.data.role_lock as RoleType) : null;
  const activeRole = roleLocked || role;

  const pickFiles = async (fl: FileList | null) => {
    if (!fl || fl.length === 0) return;
    const raw = Array.from(fl);
    if (files.length + raw.length > 12) {
      toast('单次最多上传 12 个文件', 'err');
      return;
    }
    const added: SelectedFile[] = [];
    for (const f of raw) {
      const res = await compressImageFile(f);
      if (res.file.size > 15 * 1024 * 1024) {
        toast(`文件「${f.name}」超过 15MB 上限，已跳过`, 'err');
        continue;
      }
      added.push({
        file: res.file,
        isPdf: res.isPdf,
        compressed: res.compressed,
        preview: res.isPdf ? '' : URL.createObjectURL(res.file),
      });
    }
    if (added.length > 0) setFiles((prev) => [...prev, ...added]);
  };

  const removeFile = (idx: number) => {
    setFiles((prev) => {
      if (prev[idx]?.preview) URL.revokeObjectURL(prev[idx].preview);
      return prev.filter((_, i) => i !== idx);
    });
  };

  const submitUpload = async () => {
    if (!activeCycle || files.length === 0) return;
    const finalName = lockedStudent?.name || studentName.trim();
    if (token && !lockedStudent && !studentId && !finalName) {
      toast('请先选择或填写学生姓名', 'err');
      return;
    }
    const fd = new FormData();
    files.forEach((f) => fd.append('files', f.file));
    if (lockedStudent) {
      fd.append('student_id', String(lockedStudent.id));
      fd.append('student_name', lockedStudent.name);
    } else {
      if (studentId) fd.append('student_id', studentId);
      if (studentName.trim()) fd.append('student_name', studentName.trim());
    }
    fd.append('uploader_role', activeRole);
    fd.append('uploader_name', finalName || activeRole);
    fd.append('note', note.trim());
    fd.append('direct_wrong', String(directWrong));

    const url = token ? `/api/h5/${encodeURIComponent(token)}/uploads` : `/api/cycles/${activeCycle.id}/uploads`;
    setProgress(0);
    try {
      const res = await uploadWithProgress<{
        pages?: unknown[];
        pages_count?: number;
        errors?: Array<{ name: string; reason: string }>;
      }>(url, fd, (pct) => setProgress(pct));
      const addedCnt = res.pages_count ?? res.pages?.length ?? files.length;
      setDoneCount((c) => c + addedCnt);
      files.forEach((f) => f.preview && URL.revokeObjectURL(f.preview));
      setFiles([]);
      setNote('');
      const failed = res.errors || [];
      if (failed.length > 0) {
        toast(`已新增 ${addedCnt} 页，但有 ${failed.length} 个文件无法识别：${failed.map((e) => e.name).join('、')}，请重新拍照上传`, 'err');
      } else {
        toast(`上传成功：新增 ${addedCnt} 页`);
      }
      qc.invalidateQueries({ queryKey: ['h5-info', token] });
      qc.invalidateQueries({ queryKey: ['cycles'] });
      qc.invalidateQueries({ queryKey: ['cycle-pages', activeCycle.id] });
    } catch (err) {
      toast(err instanceof Error ? err.message : '上传失败，请稍后重试', 'err');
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

            <div className="pt-1">
              {lockedStudent ? (
                <div className="rounded-xl bg-blue-50 border border-blue-200 px-3 py-2 text-xs font-bold text-brand">
                  专属提交学生：{lockedStudent.name}
                </div>
              ) : showRoster ? (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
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
              ) : (
                <input
                  value={studentName}
                  onChange={(e) => {
                    setStudentName(e.target.value);
                    setStudentId('');
                  }}
                  placeholder="请输入学生姓名（必填，不会展示其他同学信息）"
                  className="input w-full"
                />
              )}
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

            <div className="text-[11px] text-ink-muted">
              大图会自动压缩上传，弱网/微信内也能快速提交。
            </div>

            {doneCount > 0 && (
              <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-3 py-2 text-xs font-semibold text-emerald-800 flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                已收到 {doneCount} 页错题！老师整理后会生成专属举一反三练习。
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

          {/* 隐私说明：不展示其他学生的提交记录 */}
          {token && (
            <div className="text-center text-[11px] text-ink-muted leading-relaxed px-2">
              隐私保护：本页面仅用于提交错题，不会展示其他同学的信息或上传记录。
            </div>
          )}
        </>
      )}
    </div>
  );
}
