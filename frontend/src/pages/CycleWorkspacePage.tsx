import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { QRCodeSVG } from 'qrcode.react';
import {
  BarChart3,
  Check,
  CheckSquare,
  ChevronDown,
  Cloud,
  Copy,
  Crop,
  Download,
  Edit3,
  FileCode2,
  FileText,
  Image as ImageIcon,
  Layers,
  Loader2,
  Plus,
  QrCode,
  RefreshCw,
  RotateCcw,
  RotateCw,
  Scissors,
  Search,
  Sparkles,
  Square,
  Trash2,
  Upload,
  Wand2,
  X,
} from 'lucide-react';
import { apiDelete, apiGet, apiPatch, apiPost, isEngineConfigError, toast, uploadWithProgress } from '../api/client';
import { AssignTab, useAssignments } from '../components/AssignTab';
import { AutoTextarea } from '../components/AutoTextarea';
import { MascotBot } from '../components/CartoonArt';
import { EngineQuickSetupModal } from '../components/EngineQuickSetupModal';
import { MathText } from '../components/MathText';
import { PausedNotice, useQueue } from '../components/QueuePanel';
import { QCardExportModal, type QCardExportTarget } from '../components/QCardExportModal';
import type {
  ClassRoom,
  CollectedPage,
  CollectLink,
  Cycle,
  EngineInfo,
  JobInfo,
  QuestionCut,
  WrongItem,
} from '../api/types';

type TabKey = 'pool' | 'cut' | 'who' | 'wrong';
type JobKind = 'cut' | 'parse' | 'names';
const JOB_KINDS: Record<string, JobKind> = { cut_pages: 'cut', structure_wrong: 'parse', read_names: 'names' };

// 还没提示过结果的任务号，存 sessionStorage：刷新或离开再回来也能补上完成/失败提示
const WATCH_KEY = 'wqh-watched-jobs';
const loadWatched = (): Set<number> => {
  try {
    return new Set<number>(JSON.parse(sessionStorage.getItem(WATCH_KEY) || '[]'));
  } catch {
    return new Set();
  }
};
const saveWatched = (ids: Set<number>) => {
  try {
    sessionStorage.setItem(WATCH_KEY, JSON.stringify([...ids].slice(-50)));
  } catch {
    /* 存不了就只在本次页面内有效 */
  }
};

const isJobActive = (j: JobInfo) => j.status === 'queued' || j.status === 'running';
// 暂停的任务还没结束，不能再开同类任务
const isJobOpen = (j: JobInfo) => isJobActive(j) || j.status === 'paused';

const jobStep = (j: JobInfo | undefined) => (j?.total ? `${j.progress}/${j.total}` : '');

export function CycleWorkspacePage() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const uploadRef = useRef<HTMLInputElement>(null);

  const [selectedCycleId, setSelectedCycleId] = useState<number | null>(null);
  const [tab, setTab] = useState<TabKey>('cut');
  const [activePageId, setActivePageId] = useState<number | null>(null);
  const [cutEngine, setCutEngine] = useState<string>('');
  const [parseEngine, setParseEngine] = useState<string>('');
  const [qrOpen, setQrOpen] = useState(false);
  const [linkRole, setLinkRole] = useState<'any' | 'parent'>('parent');
  const [linkStudentId, setLinkStudentId] = useState<string>('');
  const [linkShowRoster, setLinkShowRoster] = useState(false);
  const [linkDays, setLinkDays] = useState<number>(30);
  const [creatingLink, setCreatingLink] = useState(false);
  const [pullingCloud, setPullingCloud] = useState(false);
  const [copiedLinkId, setCopiedLinkId] = useState<number | null>(null);
  const [quickInviteName, setQuickInviteName] = useState('');
  const [quickInviteCode, setQuickInviteCode] = useState('');
  const [quickRedeeming, setQuickRedeeming] = useState(false);
  const [newClassOpen, setNewClassOpen] = useState(false);
  const [className, setClassName] = useState('');
  const [subject, setSubject] = useState('数学');
  const [busyMsg, setBusyMsg] = useState('');
  const [qcardTarget, setQcardTarget] = useState<QCardExportTarget | null>(null);
  const [wrongExportOpen, setWrongExportOpen] = useState(false);
  const [wrongExportStudent, setWrongExportStudent] = useState<string>('__ALL__');
  const [wrongExportGroupMode, setWrongExportGroupMode] = useState<'by_student' | 'by_knowledge' | 'flat'>('by_student');
  const [cycleMgrOpen, setCycleMgrOpen] = useState(false);
  const [cycleMgrSearch, setCycleMgrSearch] = useState('');
  const [cycleMgrOnlyEmpty, setCycleMgrOnlyEmpty] = useState(false);
  const [checkedCycleIds, setCheckedCycleIds] = useState<number[]>([]);
  const [deletingCycles, setDeletingCycles] = useState(false);
  const [cycleDropdownOpen, setCycleDropdownOpen] = useState(false);
  const cycleDropdownRef = useRef<HTMLDivElement>(null);
  const [checkedWrongIds, setCheckedWrongIds] = useState<number[]>([]);
  const [deletingWrongs, setDeletingWrongs] = useState(false);
  const [setupPrompt, setSetupPrompt] = useState<{ reason: string; purpose: 'cut' | 'parse'; retry?: () => void } | null>(null);

  // 手动框选画布状态（0~1000 归一化）
  const imgWrapRef = useRef<HTMLDivElement>(null);
  const [drawStart, setDrawStart] = useState<{ x: number; y: number } | null>(null);
  const [drawCur, setDrawCur] = useState<{ x: number; y: number } | null>(null);

  const classesQ = useQuery<ClassRoom[]>({ queryKey: ['classes'], queryFn: () => apiGet('/api/classes') });
  const cyclesQ = useQuery<Cycle[]>({ queryKey: ['cycles'], queryFn: () => apiGet('/api/cycles') });
  const enginesQ = useQuery<EngineInfo[]>({ queryKey: ['engines'], queryFn: () => apiGet('/api/engines') });
  const dictQ = useQuery<{
    fixed_error_tags: string[];
    custom_error_tags: string[];
    error_tags: string[];
    qtypes: string[];
  }>({
    queryKey: ['dictionaries'],
    queryFn: () => apiGet('/api/dictionaries'),
  });
  const sysQ = useQuery<{
    lan_urls: string[];
    port: number;
    public_base_url?: string;
    cloud_inbox_enabled?: boolean;
    cloud_inbox_configured?: boolean;
    cloud_inbox_url?: string;
  }>({
    queryKey: ['system-info'],
    queryFn: () => apiGet('/api/system/info'),
  });

  const activeCycle = cyclesQ.data?.find((c) => c.id === selectedCycleId) || cyclesQ.data?.[0];

  const classStudentsQ = useQuery<Array<{ id: number; name: string; student_no?: string }>>({
    queryKey: ['students', activeCycle?.class_id],
    queryFn: () => apiGet(`/api/students?class_id=${activeCycle!.class_id}`),
    enabled: Boolean(activeCycle?.class_id) && qrOpen,
  });

  const pagesQ = useQuery<CollectedPage[]>({
    queryKey: ['cycle-pages', activeCycle?.id],
    queryFn: () => apiGet(`/api/cycles/${activeCycle!.id}/pages`),
    enabled: Boolean(activeCycle?.id),
  });

  const wrongQ = useQuery<WrongItem[]>({
    queryKey: ['wrong-items', activeCycle?.id],
    queryFn: () => apiGet(`/api/wrong-items?cycle_id=${activeCycle!.id}`),
    enabled: Boolean(activeCycle?.id),
  });

  // 切题与错因分析都是后台任务：进度从服务端读，刷新或切走页面也不会丢
  const jobsQ = useQuery<JobInfo[]>({
    queryKey: ['cycle-jobs', activeCycle?.id],
    queryFn: () => apiGet(`/api/jobs?ref_type=cycle&ref_id=${activeCycle!.id}&limit=6`, true),
    enabled: Boolean(activeCycle?.id),
    refetchInterval: (q) => (q.state.data?.some(isJobActive) ? 1500 : false),
  });
  const cutJob = jobsQ.data?.find((j) => j.kind === 'cut_pages' && isJobOpen(j));
  const parseJob = jobsQ.data?.find((j) => j.kind === 'structure_wrong' && isJobOpen(j));
  const namesJob = jobsQ.data?.find((j) => j.kind === 'read_names' && isJobOpen(j));
  const queueQ = useQueue();
  const pausedJobs = (queueQ.data?.jobs || []).filter((j) => j.status === 'paused' && j.ref_id === activeCycle?.id && JOB_KINDS[j.kind]);
  const assignQ = useAssignments(activeCycle?.id);
  const [submitting, setSubmitting] = useState<JobKind | null>(null);
  const submittingRef = useRef(false);
  const cutBusy = Boolean(cutJob) || submitting === 'cut';
  const parseBusy = Boolean(parseJob) || submitting === 'parse';
  const [rawNote, setJobNote] = useState<{ cycleId: number; kind: JobKind; ok: boolean; text: string } | null>(null);
  const jobNote = rawNote && rawNote.cycleId === activeCycle?.id ? rawNote : null;
  const watchedJobs = useRef<Set<number>>(loadWatched());

  const linksQ = useQuery<CollectLink[]>({
    queryKey: ['collect-links', activeCycle?.id],
    queryFn: () => apiGet(`/api/collect-links?cycle_id=${activeCycle!.id}`),
    enabled: Boolean(activeCycle?.id) && qrOpen,
  });

  const jobsSig = (jobsQ.data || []).map((j) => `${j.id}:${j.status}:${j.progress}`).join('|');
  useEffect(() => {
    let changed = false;
    for (const j of jobsQ.data || []) {
      if (!JOB_KINDS[j.kind]) continue;
      if (isJobOpen(j)) {
        watchedJobs.current.add(j.id);
        changed = true;
        continue;
      }
      if (!watchedJobs.current.delete(j.id)) continue;
      changed = true;
      const kind = JOB_KINDS[j.kind];
      const isCut = kind === 'cut';
      const res = (j.result || {}) as {
        done_pages?: number;
        total_cuts?: number;
        kept_cuts?: number;
        failed_pages?: number;
        count?: number;
        failed?: number;
        error?: string;
      };
      let ok = j.status === 'done';
      let text = '';
      if (!ok) {
        text = j.status === 'canceled' ? '任务已取消' : j.error || j.message || (isCut ? '切题失败' : '错题分析失败');
      } else if (isCut) {
        ok = !res.failed_pages;
        text = `切题完成：${res.done_pages ?? 0} 页，新切出 ${res.total_cuts ?? 0} 题`;
        if (res.kept_cuts) text += `，保留了已勾选和手动画的 ${res.kept_cuts} 个框`;
        if (res.failed_pages) text += `；另有 ${res.failed_pages} 页失败：${res.error}`;
      } else if (kind === 'names') {
        ok = !res.failed;
        text = j.message;
        if (res.failed) text += `；另有 ${res.failed} 页没读成：${j.error || res.error || ''}`;
      } else {
        ok = !res.failed;
        text = `已分析完 ${res.count ?? 0} 道错题`;
        if (res.failed) text += `；另有 ${res.failed} 题失败，可再点一次重试。${res.error}`;
      }
      toast(text, ok ? 'ok' : 'err');
      setJobNote({ cycleId: activeCycle!.id, kind, ok, text });
      if (!ok && isEngineConfigError(text)) setSetupPrompt({ reason: text, purpose: isCut ? 'cut' : 'parse' });
    }
    if (changed) {
      saveWatched(watchedJobs.current);
      refreshAll();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobsSig]);

  const pages = pagesQ.data || [];
  const activePage = pages.find((p) => p.id === activePageId) || pages[0];
  const allCuts = pages.flatMap((p) => p.cuts.map((c) => ({ ...c, page_student: p.student_name, page_role: p.uploader_role })));
  const selectedWrongCuts = allCuts.filter((c) => c.is_selected_wrong);
  const toParseCuts = selectedWrongCuts.filter((c) => c.structured_status !== 'done');

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ['classes'] });
    qc.invalidateQueries({ queryKey: ['cycles'] });
    qc.invalidateQueries({ queryKey: ['cycle-pages', activeCycle?.id] });
    qc.invalidateQueries({ queryKey: ['wrong-items', activeCycle?.id] });
    qc.invalidateQueries({ queryKey: ['assignments', activeCycle?.id] });
    qc.invalidateQueries({ queryKey: ['queue'] });
    qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
  };

  const handleSeedDemo = async () => {
    setBusyMsg('正在生成演示班级、三端错题样图和示例教辅…');
    try {
      const res = await apiPost<{ cycle_id: number }>('/api/demo/seed');
      setSelectedCycleId(res.cycle_id);
      setTab('cut');
      toast('已加载演示数据！可点击「立即汇总切题」体验只切题与选错');
      refreshAll();
      qc.invalidateQueries({ queryKey: ['books'] });
    } finally {
      setBusyMsg('');
    }
  };

  const handleCreateClassAndCycle = async () => {
    if (!className.trim()) return;
    const cls = await apiPost<ClassRoom>('/api/classes', { name: className.trim(), subject });
    const cyc = await apiPost<Cycle>('/api/cycles', { class_id: cls.id, subject });
    setSelectedCycleId(cyc.id);
    setClassName('');
    setNewClassOpen(false);
    toast('已创建班级与本周收集周期');
    refreshAll();
  };

  const handleNewCycle = async () => {
    if (!activeCycle && (!classesQ.data || classesQ.data.length === 0)) {
      setNewClassOpen(true);
      return;
    }
    const cid = activeCycle?.class_id || classesQ.data![0].id;
    const cyc = await apiPost<Cycle>('/api/cycles', { class_id: cid });
    setSelectedCycleId(cyc.id);
    setCheckedWrongIds([]);
    toast('已新建周期');
    refreshAll();
  };

  useEffect(() => {
    if (!cycleDropdownOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (cycleDropdownRef.current && !cycleDropdownRef.current.contains(e.target as Node)) {
        setCycleDropdownOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setCycleDropdownOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [cycleDropdownOpen]);

  const isEmptyCycle = (c: Cycle) =>
    (c.counts?.pages_count || 0) === 0 && (c.counts?.wrong_items_count || 0) === 0;

  const openCycleMgr = () => {
    setCycleDropdownOpen(false);
    setCheckedCycleIds([]);
    setCycleMgrSearch('');
    setCycleMgrOnlyEmpty(false);
    setCycleMgrOpen(true);
  };

  const selectCycle = (cid: number) => {
    setSelectedCycleId(cid);
    setActivePageId(null);
    setLinkStudentId('');
    setCheckedWrongIds([]);
    setCycleDropdownOpen(false);
  };

  const syncAfterCycleDelete = async (deletedIds: number[]) => {
    const allCycles = cyclesQ.data || [];
    const remaining = allCycles.filter((c) => !deletedIds.includes(c.id));
    setCheckedCycleIds((prev) => prev.filter((id) => !deletedIds.includes(id)));
    if (activeCycle && deletedIds.includes(activeCycle.id)) {
      setSelectedCycleId(remaining[0]?.id ?? null);
      setActivePageId(null);
      setLinkStudentId('');
      setCheckedWrongIds([]);
    }
    await qc.invalidateQueries({ queryKey: ['cycles'] });
    qc.invalidateQueries({ queryKey: ['collect-links'] });
    qc.invalidateQueries({ queryKey: ['handouts'] });
    qc.invalidateQueries({ queryKey: ['wrong-items'] });
    qc.invalidateQueries({ queryKey: ['knowledge-graph'] });
    qc.invalidateQueries({ queryKey: ['nebula-items'] });
    qc.invalidateQueries({ queryKey: ['queue'] });
    qc.invalidateQueries({ queryKey: ['students'] });
    if (remaining.length === 0) {
      setCycleMgrOpen(false);
      setCycleDropdownOpen(false);
    }
  };

  const handleDeleteCycleOne = async (c: Cycle) => {
    if (deletingCycles) return;
    const ok = window.confirm(
      `确定删除「#${c.id} ${c.class_name || ''} · ${c.title}」吗？\n\n` +
        `包含 ${c.counts?.pages_count || 0} 页照片、${c.counts?.selected_wrong_cuts || 0} 道已选错题、${c.counts?.wrong_items_count || 0} 道已结构化错题，删除后不可恢复，关联的云端收集链接也会自动停用。`,
    );
    if (!ok) return;
    setDeletingCycles(true);
    try {
      const res = await apiDelete<{ ok: boolean; warnings?: string[] }>(`/api/cycles/${c.id}`);
      await syncAfterCycleDelete([c.id]);
      if (res?.warnings?.length) {
        toast(`已删除 #${c.id}（部分云端链接吊销提示：${res.warnings[0]}）`, 'err');
      } else {
        toast(`已删除周集 #${c.id}`);
      }
    } finally {
      setDeletingCycles(false);
    }
  };

  const handleDeleteCyclesByIds = async (ids: number[], label: string) => {
    if (deletingCycles || ids.length === 0) return;
    const allCycles = cyclesQ.data || [];
    const targets = allCycles.filter((c) => ids.includes(c.id));
    const totalPages = targets.reduce((s, c) => s + (c.counts?.pages_count || 0), 0);
    const totalWrongs = targets.reduce((s, c) => s + (c.counts?.wrong_items_count || 0), 0);
    const ok = window.confirm(
      `确定${label}这 ${targets.length} 条错题收集周集吗？\n\n` +
        `合计包含 ${totalPages} 页照片、${totalWrongs} 道已结构化错题，删除后不可恢复，关联的云端链接也会一并停用。`,
    );
    if (!ok) return;
    setDeletingCycles(true);
    try {
      const res = await apiPost<{
        ok: boolean;
        deleted: number[];
        deleted_count: number;
        failed: Array<{ id: number; error: string }>;
        warnings: string[];
      }>('/api/cycles/batch-delete', { ids });
      await syncAfterCycleDelete(res.deleted || []);
      if (res.failed?.length) {
        toast(`已删除 ${res.deleted_count} 条，${res.failed.length} 条失败`, 'err');
      } else if (res.warnings?.length) {
        toast(`已删除 ${res.deleted_count} 条（云端吊销提示：${res.warnings[0]}）`, 'err');
      } else {
        toast(`已删除 ${res.deleted_count} 条错题收集周集`);
      }
    } finally {
      setDeletingCycles(false);
    }
  };

  const handleUploadWorkspace = async (fl: FileList | null) => {
    if (!fl || !activeCycle) return;
    const fd = new FormData();
    Array.from(fl).forEach((f) => fd.append('files', f));
    fd.append('uploader_role', 'teacher');
    setBusyMsg('正在上传并拆页…');
    try {
      await uploadWithProgress(`/api/cycles/${activeCycle.id}/uploads`, fd);
      toast('上传成功');
      refreshAll();
    } finally {
      setBusyMsg('');
    }
  };

  const startJob = async (kind: JobKind, path: string, body: Record<string, unknown>, retry: () => void) => {
    if (!activeCycle || submittingRef.current) return;
    const cycleId = activeCycle.id;
    submittingRef.current = true;
    setSubmitting(kind);
    setJobNote(null);
    try {
      const res = await apiPost<{ job_id?: number; message?: string }>(`/api/cycles/${activeCycle.id}/${path}`, {
        ...body,
        async: true,
      });
      if (res.job_id) {
        watchedJobs.current.add(res.job_id);
        saveWatched(watchedJobs.current);
        const queued = { id: res.job_id, kind: Object.keys(JOB_KINDS).find((k) => JOB_KINDS[k] === kind)!, status: 'queued', progress: 0, total: 0, message: '' } as JobInfo;
        // 先放进列表，这样即使下面这次刷新失败，轮询也会继续
        qc.setQueryData<JobInfo[]>(['cycle-jobs', cycleId], (old) => [queued, ...(old || []).filter((j) => j.id !== queued.id)]);
      } else if (res.message) toast(res.message);
      await jobsQ.refetch();
      qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
    } catch (err) {
      const reason = err instanceof Error ? err.message : '启动失败';
      if (isEngineConfigError(err)) setSetupPrompt({ reason, purpose: kind === 'cut' ? 'cut' : 'parse', retry });
      else setJobNote({ cycleId, kind, ok: false, text: reason });
      jobsQ.refetch();
    } finally {
      submittingRef.current = false;
      setSubmitting(null);
    }
  };

  const handleSummarizeCut = (force = false): Promise<void> => {
    setTab('cut');
    return startJob('cut', 'summarize', { engine: cutEngine || undefined, force }, () => handleSummarizeCut(force));
  };

  const toggleCutWrong = async (c: QuestionCut) => {
    await apiPatch(`/api/cuts/${c.id}`, { is_selected_wrong: !c.is_selected_wrong });
    qc.invalidateQueries({ queryKey: ['cycle-pages', activeCycle?.id] });
    qc.invalidateQueries({ queryKey: ['cycles'] });
  };

  const handleStructureSelected = (): Promise<void> =>
    startJob('parse', 'structure-wrong', { engine: parseEngine || undefined }, () => handleStructureSelected());

  const handleReadNames = (force: boolean, engine: string): Promise<void> =>
    startJob('names', 'read-names', { force, engine: engine || undefined }, () => handleReadNames(force, ''));

  const handleComposeHandout = async () => {
    if (!activeCycle) return;
    setBusyMsg('正在匹配教辅变式题并生成排版草稿…');
    try {
      const h = await apiPost<{ id: number }>('/api/handouts/compose', { cycle_id: activeCycle.id });
      toast('已生成错题讲义组合！');
      navigate(`/handouts/${h.id}`);
    } finally {
      setBusyMsg('');
    }
  };

  const cloudReady = Boolean(sysQ.data?.cloud_inbox_enabled && sysQ.data?.cloud_inbox_configured);

  const handleCreateQrLink = async (pushToCloud: boolean) => {
    if (!activeCycle || creatingLink) return;
    setCreatingLink(true);
    setQrOpen(true);
    try {
      const created = await apiPost<CollectLink>('/api/collect-links', {
        cycle_id: activeCycle.id,
        role: linkRole,
        student_id: linkStudentId ? Number(linkStudentId) : null,
        show_roster: linkStudentId ? false : linkShowRoster,
        days: linkDays,
        push_to_cloud: pushToCloud,
      });
      await qc.invalidateQueries({ queryKey: ['collect-links', activeCycle.id] });
      toast(
        created.is_cloud
          ? `已生成云端 HTTPS 链接${created.student_name ? `（${created.student_name} 专属）` : ''}`
          : `已生成采集链接${created.student_name ? `（${created.student_name} 专属）` : ''}`,
      );
    } finally {
      setCreatingLink(false);
    }
  };

  const handleCopyUrl = async (id: number, url: string) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopiedLinkId(id);
      toast('链接已复制，可直接发微信');
      setTimeout(() => setCopiedLinkId((cur) => (cur === id ? null : cur)), 1800);
    } catch {
      toast('复制失败，请手动选中链接复制', 'err');
    }
  };

  const handlePullCloud = async () => {
    if (pullingCloud) return;
    setPullingCloud(true);
    try {
      const res = await apiPost<{ ok: boolean; pulled: number; pages: number; message: string }>('/api/cloud-inbox/pull', {});
      toast(res.message || '拉取完成', res.ok ? 'ok' : 'err');
      refreshAll();
    } finally {
      setPullingCloud(false);
    }
  };

  // 原图手动画框
  const normPoint = (clientX: number, clientY: number) => {
    const rect = imgWrapRef.current?.getBoundingClientRect();
    if (!rect) return null;
    return {
      x: Math.max(0, Math.min(1000, ((clientX - rect.left) / rect.width) * 1000)),
      y: Math.max(0, Math.min(1000, ((clientY - rect.top) / rect.height) * 1000)),
    };
  };

  const finishDraw = async () => {
    if (!drawStart || !drawCur || !activePage) {
      setDrawStart(null);
      setDrawCur(null);
      return;
    }
    const x0 = Math.min(drawStart.x, drawCur.x);
    const y0 = Math.min(drawStart.y, drawCur.y);
    const x1 = Math.max(drawStart.x, drawCur.x);
    const y1 = Math.max(drawStart.y, drawCur.y);
    setDrawStart(null);
    setDrawCur(null);
    if (x1 - x0 < 35 || y1 - y0 < 25) return;
    await apiPost(`/api/pages/${activePage.id}/cuts`, {
      bbox: [Math.round(x0), Math.round(y0), Math.round(x1), Math.round(y1)],
      is_selected_wrong: true,
    });
    toast('已手动画框切出并勾选为错题');
    refreshAll();
  };

  const baseHost =
    sysQ.data?.public_base_url ||
    sysQ.data?.lan_urls?.[0] ||
    `${window.location.protocol}//${window.location.host}`;

  return (
    <div className="space-y-4">
      {/* 顶部霓虹科技卡通控制条 */}
      <div className="card p-4 space-y-3 relative z-20">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-cyan-400 via-blue-500 to-violet-600 flex items-center justify-center shadow-neon-blue shrink-0">
              <Layers className="w-6 h-6 text-white" />
            </div>
            <div>
              <h1 className="text-lg font-extrabold text-ink-primary flex items-center gap-2">
                错题周集 · 切题选错工作台
                <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-gradient-to-r from-cyan-500 to-indigo-600 text-white">
                  NEON AI
                </span>
              </h1>
              <p className="text-xs text-ink-muted mt-0.5">
                三端收集一周错题 → 到点只切题（不批改） → 手动选错题 → 结构化与错因 → 匹配教辅排版
              </p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <button onClick={handleSeedDemo} className="btn btn-soft text-xs">
              <Sparkles className="w-3.5 h-3.5" /> 加载演示样例
            </button>
            <button onClick={() => setNewClassOpen(true)} className="btn btn-outline text-xs">
              <Plus className="w-3.5 h-3.5" /> 新建班级
            </button>
            <button onClick={handleNewCycle} className="btn btn-outline text-xs">
              新建周集
            </button>
          </div>
        </div>

        {cyclesQ.data && cyclesQ.data.length > 0 && (() => {
          const allCycles = cyclesQ.data;
          const emptyCycles = allCycles.filter(isEmptyCycle);
          return (
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <div ref={cycleDropdownRef} className="relative flex-1 min-w-[230px] max-w-md">
              <button
                type="button"
                aria-haspopup="listbox"
                aria-expanded={cycleDropdownOpen}
                onClick={() => setCycleDropdownOpen((v) => !v)}
                className="input w-full font-semibold flex items-center justify-between gap-2 text-left cursor-pointer"
              >
                <span className="truncate">
                  {activeCycle
                    ? `#${activeCycle.id} ${activeCycle.class_name} · ${activeCycle.title}（${activeCycle.counts.pages_count}页 / 已选错${activeCycle.counts.selected_wrong_cuts}题）`
                    : '请选择错题周集'}
                </span>
                <ChevronDown
                  className={`w-4 h-4 text-ink-muted shrink-0 transition-transform ${cycleDropdownOpen ? 'rotate-180' : ''}`}
                />
              </button>

              {cycleDropdownOpen && (
                <div
                  role="listbox"
                  className="absolute left-0 right-0 top-full mt-1.5 z-50 rounded-2xl border border-border-light bg-white shadow-xl overflow-hidden min-w-[320px]"
                >
                  <div className="max-h-72 overflow-y-auto divide-y divide-slate-100">
                    {allCycles.map((c) => {
                      const isCur = activeCycle?.id === c.id;
                      const isEmpty = isEmptyCycle(c);
                      return (
                        <div
                          key={c.id}
                          role="option"
                          aria-selected={isCur}
                          onClick={() => selectCycle(c.id)}
                          className={`px-3 py-2 flex items-center justify-between gap-2 cursor-pointer transition ${
                            isCur ? 'bg-blue-50/80 text-brand' : 'hover:bg-slate-50 text-ink-primary'
                          }`}
                        >
                          <div className="min-w-0 flex-1 flex items-start gap-2">
                            <span className="w-4 h-4 mt-0.5 shrink-0 flex items-center justify-center">
                              {isCur && <Check className="w-4 h-4 text-brand" />}
                            </span>
                            <div className="min-w-0">
                              <div className="text-xs font-bold truncate flex items-center gap-1.5">
                                <span className="truncate">
                                  #{c.id} {c.class_name} · {c.title}
                                </span>
                                {isEmpty && (
                                  <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-500 text-[10px] font-semibold shrink-0">
                                    空
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] text-ink-muted">
                                {c.counts.pages_count}页 / 已选错{c.counts.selected_wrong_cuts}题 / 已结构化
                                {c.counts.wrong_items_count}题
                              </div>
                            </div>
                          </div>
                          <button
                            type="button"
                            disabled={deletingCycles}
                            title={`删除 #${c.id} ${c.class_name} · ${c.title}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              handleDeleteCycleOne(c);
                            }}
                            className="shrink-0 inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] font-semibold text-rose-600 hover:bg-rose-50 border border-transparent hover:border-rose-200 transition disabled:opacity-45"
                          >
                            <Trash2 className="w-3.5 h-3.5" /> 删除
                          </button>
                        </div>
                      );
                    })}
                  </div>
                  <div className="px-3 py-2 bg-slate-50 border-t border-slate-100 flex items-center justify-between gap-2 text-[11px]">
                    {emptyCycles.length > 0 ? (
                      <button
                        type="button"
                        disabled={deletingCycles}
                        onClick={() => handleDeleteCyclesByIds(emptyCycles.map((c) => c.id), '一键清理空周集')}
                        className="text-rose-600 hover:underline font-semibold disabled:opacity-45"
                      >
                        一键清理空周集 ({emptyCycles.length})
                      </button>
                    ) : (
                      <span className="text-ink-muted">共 {allCycles.length} 个收集周集</span>
                    )}
                    <button
                      type="button"
                      onClick={openCycleMgr}
                      className="text-brand hover:underline font-semibold"
                    >
                      批量管理 / 搜索…
                    </button>
                  </div>
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={openCycleMgr}
              title="管理或批量删除历史错题收集"
              className="btn btn-outline text-xs px-2.5 text-ink-secondary hover:text-rose-600 hover:border-rose-300"
            >
              <Trash2 className="w-3.5 h-3.5" /> 管理/删除
            </button>

            <button onClick={() => setQrOpen(true)} className="btn btn-outline text-xs">
              <QrCode className="w-3.5 h-3.5 text-brand" /> 家长链接 / 二维码
            </button>
            {cloudReady && (
              <button disabled={pullingCloud} onClick={handlePullCloud} className="btn btn-soft text-xs">
                <Cloud className={`w-3.5 h-3.5 ${pullingCloud ? 'animate-pulse' : ''}`} />
                {pullingCloud ? '拉取中…' : '从云端拉取'}
              </button>
            )}

            <select
              value={cutEngine}
              onChange={(e) => setCutEngine(e.target.value)}
              className="input w-auto max-w-[220px] text-xs"
              title="切题引擎"
            >
              <option value="">切题引擎：默认配置</option>
              {enginesQ.data?.map((e) => (
                <option key={e.name} value={e.name}>
                  {e.label} {!e.configured ? '(未配置)' : ''}
                </option>
              ))}
            </select>

            <button disabled={cutBusy} onClick={() => handleSummarizeCut(false)} className="btn btn-primary text-xs">
              {cutBusy && cutJob?.status !== 'paused' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Scissors className="w-3.5 h-3.5" />}
              {cutBusy ? cutJob ? (cutJob.status === 'paused' ? '切题已暂停' : `正在切题，已完成 ${jobStep(cutJob)} 页`) : '正在提交…' : '立即汇总切题'}
            </button>
          </div>
          );
        })()}

        {cutBusy && cutJob?.status !== 'paused' && (
          <div role="status" className="rounded-xl bg-blue-50 border border-blue-200 px-3 py-2 text-xs font-semibold text-brand">
            几页同时切，每页一到两分钟，顺便读姓名。可以先做别的，已勾选和手动画的框会保留。
          </div>
        )}
        {!cutBusy && jobNote?.kind === 'cut' && <JobNote note={jobNote} onClose={() => setJobNote(null)} />}

        <PausedNotice jobs={pausedJobs} unit={pausedJobs.every((j) => j.kind === 'structure_wrong') ? '题' : '页'} />
        {jobNote?.kind === 'names' && <JobNote note={jobNote} onClose={() => setJobNote(null)} />}

        {busyMsg && (
          <div className="rounded-xl bg-blue-50 border border-blue-200 px-3 py-2 text-xs font-semibold text-brand">
            {busyMsg}
          </div>
        )}
      </div>

      {/* 新建班级弹窗 */}
      {newClassOpen && (
        <div className="card p-4 border-brand/30 bg-blue-soft/30 space-y-3">
          <div className="text-sm font-bold">新建班级并开启本周收集周期</div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <input
              value={className}
              onChange={(e) => setClassName(e.target.value)}
              placeholder="班级名称（如 初二3班）"
              className="input"
            />
            <input value={subject} onChange={(e) => setSubject(e.target.value)} placeholder="学科" className="input" />
            <div className="flex gap-2">
              <button onClick={handleCreateClassAndCycle} className="btn btn-primary flex-1">
                创建
              </button>
              <button onClick={() => setNewClassOpen(false)} className="btn btn-outline">
                取消
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 三端 H5 扫码链接弹窗（支持云端 24h HTTPS、单学生专属与隐私保护） */}
      {qrOpen && activeCycle && (
        <div className="card p-4 border-brand/40 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-bold flex flex-wrap items-center gap-2">
                家长端错题收集链接 / 二维码
                <span
                  className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                    cloudReady ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'
                  }`}
                >
                  {cloudReady ? '云端 24h 已连接' : '仅局域网（可到引擎定时配云端收集箱）'}
                </span>
              </div>
              <div className="text-[11px] text-ink-muted mt-0.5">
                默认不向家长展示全班名单与他人上传记录；推荐给单个家长发「专属学生链接」。
              </div>
            </div>
            <button onClick={() => setQrOpen(false)} className="btn btn-outline text-xs">
              关闭
            </button>
          </div>

          {!cloudReady && (
            <div className="rounded-xl bg-cyan-50/80 border border-cyan-200 p-3 flex flex-wrap items-center gap-2 text-xs">
              <span className="font-bold text-cyan-900 shrink-0">开通外网家长链接：</span>
              <input
                value={quickInviteName}
                onChange={(e) => setQuickInviteName(e.target.value)}
                placeholder="你的姓名（如 张老师）"
                className="input py-1 text-xs bg-white w-36"
              />
              <input
                value={quickInviteCode}
                onChange={(e) => setQuickInviteCode(e.target.value.toUpperCase())}
                placeholder="邀请码（WQH-XXXX-XXXX）"
                className="input py-1 text-xs bg-white flex-1 min-w-[160px] font-mono uppercase"
              />
              <button
                type="button"
                disabled={quickRedeeming || !quickInviteName.trim() || !quickInviteCode.trim()}
                onClick={async () => {
                  setQuickRedeeming(true);
                  try {
                    const res = await apiPost<{ ok: boolean; message: string }>('/api/cloud-inbox/register-invite', {
                      name: quickInviteName.trim(),
                      invite_code: quickInviteCode.trim(),
                    });
                    setQuickInviteName('');
                    setQuickInviteCode('');
                    toast(res.message);
                    qc.invalidateQueries({ queryKey: ['system-info'] });
                    qc.invalidateQueries({ queryKey: ['settings'] });
                  } finally {
                    setQuickRedeeming(false);
                  }
                }}
                className="btn btn-primary text-xs py-1 px-3 shrink-0"
              >
                {quickRedeeming ? '开通中…' : '立即开通'}
              </button>
            </div>
          )}

          <div className="rounded-xl bg-subtle/80 border border-border-light p-3 flex flex-wrap items-center gap-2 text-xs">
            <select
              value={linkRole}
              onChange={(e) => setLinkRole(e.target.value as 'any' | 'parent')}
              className="input w-auto py-1 text-xs bg-white"
            >
              <option value="parent">仅限家长端提交</option>
              <option value="any">家长 / 学生 / 老师通用</option>
            </select>
            <select
              value={linkStudentId}
              onChange={(e) => setLinkStudentId(e.target.value)}
              className="input w-auto py-1 text-xs bg-white max-w-[180px]"
            >
              <option value="">不限定学生（家长手填）</option>
              {(classStudentsQ.data || []).map((st) => (
                <option key={st.id} value={String(st.id)}>
                  专属：{st.name}
                </option>
              ))}
            </select>
            <select
              value={String(linkDays)}
              onChange={(e) => setLinkDays(Number(e.target.value))}
              className="input w-auto py-1 text-xs bg-white"
            >
              <option value="7">有效 7 天</option>
              <option value="30">有效 30 天</option>
              <option value="90">有效 90 天</option>
            </select>
            {!linkStudentId && (
              <label className="flex items-center gap-1.5 text-[11px] text-ink-secondary cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={linkShowRoster}
                  onChange={(e) => setLinkShowRoster(e.target.checked)}
                  className="rounded border-slate-300"
                />
                允许下拉选全班名单
              </label>
            )}
            <div className="flex flex-wrap gap-1.5 ml-auto">
              {cloudReady && (
                <button
                  disabled={creatingLink}
                  onClick={() => handleCreateQrLink(true)}
                  className="btn btn-primary text-xs py-1.5 px-3"
                >
                  <Cloud className="w-3.5 h-3.5" /> {creatingLink ? '生成中…' : '生成云端 HTTPS 链接'}
                </button>
              )}
              <button
                disabled={creatingLink}
                onClick={() => handleCreateQrLink(false)}
                className="btn btn-soft text-xs py-1.5 px-3"
              >
                {cloudReady ? '仅生成本地链接' : '生成本地链接'}
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 max-h-[380px] overflow-y-auto pr-1">
            {(linksQ.data || []).map((lk) => {
              const url = lk.cloud_url || `${baseHost}/h5/${lk.token}`;
              const disabled = lk.active === false || lk.expired;
              return (
                <div
                  key={lk.id}
                  className={`flex items-start gap-3 p-3 rounded-xl border border-border-light bg-subtle ${
                    disabled ? 'opacity-55' : ''
                  }`}
                >
                  <div className="bg-white p-2 rounded-lg border shrink-0">
                    <QRCodeSVG value={url} size={88} />
                  </div>
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-xs font-bold text-ink-primary truncate">{lk.label}</span>
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                          lk.is_cloud ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-200 text-slate-700'
                        }`}
                      >
                        {lk.is_cloud ? '云端 24h' : '本地局域网'}
                      </span>
                      {lk.student_name && (
                        <span className="px-1.5 py-0.5 rounded bg-blue-100 text-brand text-[10px] font-bold">
                          专属: {lk.student_name}
                        </span>
                      )}
                      {disabled && (
                        <span className="px-1.5 py-0.5 rounded bg-rose-100 text-rose-700 text-[10px] font-bold">
                          {lk.expired ? '已过期' : '已停用'}
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-ink-muted break-all select-all">{url}</div>
                    <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                      <button
                        type="button"
                        onClick={() => handleCopyUrl(lk.id, url)}
                        className="btn btn-primary text-[11px] py-1 px-2.5"
                      >
                        {copiedLinkId === lk.id ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
                        {copiedLinkId === lk.id ? '已复制' : '复制链接'}
                      </button>
                      <a href={url} target="_blank" rel="noreferrer" className="btn btn-soft text-[11px] py-1 px-2">
                        打开
                      </a>
                      {cloudReady && !lk.is_cloud && lk.active !== false && !lk.expired && (
                        <button
                          type="button"
                          onClick={async () => {
                            await apiPost(`/api/cloud-inbox/links/${lk.id}/push`, {});
                            qc.invalidateQueries({ queryKey: ['collect-links', activeCycle.id] });
                            toast('已推送到云端收集箱');
                          }}
                          className="btn btn-outline text-[11px] py-1 px-2"
                        >
                          <Cloud className="w-3 h-3" /> 推云端
                        </button>
                      )}
                      {lk.active !== false && (
                        <button
                          type="button"
                          onClick={async () => {
                            const res = await apiPatch<{ warning?: string }>(`/api/collect-links/${lk.id}`, { active: false });
                            qc.invalidateQueries({ queryKey: ['collect-links', activeCycle.id] });
                            toast(res?.warning || '已停用该链接', res?.warning ? 'err' : 'ok');
                          }}
                          className="btn btn-outline text-[11px] py-1 px-2 text-rose-600 hover:border-rose-300"
                        >
                          停用
                        </button>
                      )}
                      <button
                        type="button"
                        title="删除链接"
                        onClick={async () => {
                          const res = await apiDelete<{ ok: boolean; warning?: string }>(`/api/collect-links/${lk.id}`);
                          qc.invalidateQueries({ queryKey: ['collect-links', activeCycle.id] });
                          toast(res?.warning || '已删除链接', res?.warning ? 'err' : 'ok');
                        }}
                        className="p-1 rounded-lg text-ink-muted hover:text-rose-600 hover:bg-rose-50"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
            {(!linksQ.data || linksQ.data.length === 0) && (
              <div className="text-xs text-ink-muted py-2">
                {cloudReady
                  ? '点击上方「生成云端 HTTPS 链接」即可发给家长 24 小时提交错题。'
                  : '点击上方「生成本地链接」创建采集码；如需发微信给外网家长，请先到「引擎定时 → 云端家长收集箱」填入云端地址与密钥。'}
              </div>
            )}
          </div>
        </div>
      )}

      {!activeCycle ? (
        <div className="card p-10 text-center flex flex-col items-center gap-3">
          <MascotBot mood="wizard" size={84} />
          <div className="text-base font-extrabold text-ink-primary">还没有任何错题收集周期</div>
          <div className="text-xs text-ink-muted max-w-md">
            点击上方「加载演示样例」一键体验完整流程，或点击「新建班级」开启本周错题收集之旅。
          </div>
        </div>
      ) : (
        <>
          {/* 步骤 Tabs */}
          <div className="flex gap-2 overflow-x-auto pb-1">
            {[
              { id: 'pool', label: `① 三端采集池 (${pages.length}页)` },
              { id: 'cut', label: `② 只切题 · 选错题 (${selectedWrongCuts.length}/${allCuts.length})` },
              { id: 'who', label: `③ 认学生${assignQ.data?.pending ? ` (${assignQ.data.pending}页待确认)` : ''}` },
              { id: 'wrong', label: `④ 结构化 & 错因 (${wrongQ.data?.length || 0}题)` },
            ].map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id as TabKey)}
                className={`btn text-xs whitespace-nowrap ${tab === t.id ? 'btn-primary' : 'btn-outline'}`}
              >
                {t.label}
              </button>
            ))}
          </div>

          {/* TAB 1: 三端采集池 */}
          {tab === 'pool' && (
            <div className="card p-4 space-y-4">
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div className="text-sm font-bold">已收集图片与 PDF 拆页</div>
                <div className="flex gap-2">
                  <button onClick={() => uploadRef.current?.click()} className="btn btn-soft text-xs">
                    <Upload className="w-3.5 h-3.5" /> 老师本地补传图片/PDF
                  </button>
                  <button disabled={cutBusy} onClick={() => handleSummarizeCut(true)} className="btn btn-outline text-xs">
                    <Scissors className="w-3.5 h-3.5" /> {cutBusy ? '正在切题…' : '全部重切一次'}
                  </button>
                  <input
                    ref={uploadRef}
                    type="file"
                    accept="image/*,.pdf"
                    multiple
                    className="hidden"
                    onChange={(e) => {
                      handleUploadWorkspace(e.target.files);
                      e.target.value = '';
                    }}
                  />
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {pages.map((p) => (
                  <div key={p.id} className="border border-border-light rounded-xl p-2.5 bg-subtle space-y-2">
                    <div className="aspect-[3/4] rounded-lg overflow-hidden bg-white border border-border-light">
                      <img src={p.url} alt={p.original_name} className="w-full h-full object-contain" />
                    </div>
                    <div className="flex items-center justify-between text-xs">
                      <div>
                        <span className="font-bold">{p.student_name || '未归属'}</span>
                        <span className="ml-1.5 px-1.5 py-0.5 rounded bg-blue-50 text-brand text-[10px] font-semibold">
                          {p.uploader_role === 'parent' ? '家长传' : p.uploader_role === 'teacher' ? '老师传' : '学生传'}
                        </span>
                      </div>
                      <span
                        title={p.cut_error || undefined}
                        className={`text-[11px] font-semibold ${
                          p.cut_status === 'done' ? 'text-emerald-600' : p.cut_status === 'failed' ? 'text-rose-600' : 'text-amber-600'
                        }`}
                      >
                        {p.cut_status === 'done' ? `已切 ${p.cuts.length} 题` : p.cut_status === 'failed' ? '切题失败' : '待切题'}
                      </span>
                    </div>
                    {p.note && <div className="text-[11px] text-ink-muted truncate">{p.note}</div>}
                    <div className="flex gap-1.5">
                      <button
                        onClick={async () => {
                          await apiPatch(`/api/pages/${p.id}`, { rotation: 90 });
                          refreshAll();
                        }}
                        className="btn btn-outline text-xs py-1 px-2 flex-1"
                      >
                        <RotateCw className="w-3 h-3" /> 旋转90°
                      </button>
                      <button
                        onClick={() => {
                          setActivePageId(p.id);
                          setTab('cut');
                        }}
                        className="btn btn-soft text-xs py-1 px-2 flex-1"
                      >
                        <Crop className="w-3 h-3" /> 去切题选错
                      </button>
                      <button
                        onClick={async () => {
                          await apiDelete(`/api/pages/${p.id}`);
                          refreshAll();
                        }}
                        className="btn btn-outline text-rose-600 text-xs py-1 px-2"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* TAB 2: 只切题 · 交互式手动选错 */}
          {tab === 'cut' && (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
              {/* 左侧：页面切换 + 原图切题画布 */}
              <div className="lg:col-span-7 card p-3.5 space-y-3">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div className="flex gap-1.5 overflow-x-auto">
                    {pages.map((p, idx) => (
                      <button
                        key={p.id}
                        onClick={() => setActivePageId(p.id)}
                        className={`px-2.5 py-1 rounded-lg text-xs font-semibold border whitespace-nowrap ${
                          activePage?.id === p.id
                            ? 'bg-brand text-white border-brand'
                            : 'bg-white text-ink-secondary border-border-light'
                        }`}
                      >
                        第{idx + 1}页 · {p.student_name || '未归属'}
                      </button>
                    ))}
                  </div>
                  <span className="text-[11px] text-ink-muted">在原图上拖拽可手动画框补切</span>
                </div>

                {activePage ? (
                  <div
                    ref={imgWrapRef}
                    className="relative select-none border border-border-light rounded-xl overflow-hidden bg-slate-100 cursor-crosshair touch-none"
                    onPointerDown={(e) => {
                      const pt = normPoint(e.clientX, e.clientY);
                      if (pt) {
                        setDrawStart(pt);
                        setDrawCur(pt);
                      }
                    }}
                    onPointerMove={(e) => {
                      if (!drawStart) return;
                      const pt = normPoint(e.clientX, e.clientY);
                      if (pt) setDrawCur(pt);
                    }}
                    onPointerUp={finishDraw}
                  >
                    <img src={activePage.url} alt="原卷" className="w-full block pointer-events-none" />
                    {/* 已有切题框叠层 */}
                    {activePage.cuts.map((c) => {
                      const [x0, y0, x1, y1] = c.bbox;
                      return (
                        <button
                          key={c.id}
                          type="button"
                          onPointerDown={(e) => e.stopPropagation()}
                          onClick={() => toggleCutWrong(c)}
                          style={{
                            left: `${x0 / 10}%`,
                            top: `${y0 / 10}%`,
                            width: `${(x1 - x0) / 10}%`,
                            height: `${(y1 - y0) / 10}%`,
                          }}
                          className={`absolute border-2 rounded-md transition text-left ${
                            c.is_selected_wrong
                              ? 'border-rose-500 bg-rose-500/15'
                              : 'border-emerald-500/80 bg-emerald-500/5 hover:bg-emerald-500/15'
                          }`}
                        >
                          <span
                            className={`inline-block text-[10px] font-bold px-1.5 py-0.5 rounded-br text-white ${
                              c.is_selected_wrong ? 'bg-rose-600' : 'bg-emerald-600'
                            }`}
                          >
                            {c.is_selected_wrong ? `✓ 错题 #${c.seq_no}` : `题 #${c.seq_no}`}
                          </span>
                        </button>
                      );
                    })}
                    {/* 正在拖拽绘制的临时框 */}
                    {drawStart && drawCur && (
                      <div
                        style={{
                          left: `${Math.min(drawStart.x, drawCur.x) / 10}%`,
                          top: `${Math.min(drawStart.y, drawCur.y) / 10}%`,
                          width: `${Math.abs(drawCur.x - drawStart.x) / 10}%`,
                          height: `${Math.abs(drawCur.y - drawStart.y) / 10}%`,
                        }}
                        className="absolute border-2 border-dashed border-brand bg-brand/15 pointer-events-none"
                      />
                    )}
                  </div>
                ) : (
                  <div className="p-8 text-center text-xs text-ink-muted">暂无页面，请先在「三端采集池」上传或使用扫码入口采集</div>
                )}
              </div>

              {/* 右侧：切题裁剪列表 + 勾选错题 */}
              <div className="lg:col-span-5 space-y-3">
                <div className="card p-3.5 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-sm font-extrabold text-ink-primary">
                      本页切出的题目（{activePage?.cuts.length || 0} 道）
                    </div>
                    <div className="flex items-center gap-2 text-xs">
                      {activePage && activePage.cuts.length > 0 && (
                        <>
                          <button
                            type="button"
                            onClick={async () => {
                              await apiPost(`/api/cycles/${activeCycle!.id}/cuts/batch-select`, {
                                cut_ids: activePage.cuts.map((c) => c.id),
                                selected: true,
                              });
                              refreshAll();
                            }}
                            className="text-brand font-bold hover:underline"
                          >
                            全选本页
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              await apiPost(`/api/cycles/${activeCycle!.id}/cuts/batch-select`, {
                                cut_ids: activePage.cuts.map((c) => c.id),
                                selected: false,
                              });
                              refreshAll();
                            }}
                            className="text-ink-muted hover:text-ink-primary"
                          >
                            取消
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  {activePage?.cut_status === 'failed' && !cutBusy && (
                    <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800 space-y-1">
                      <div className="font-bold">这一页自动切题失败</div>
                      <div className="break-all">{activePage.cut_error || '没有返回原因'}</div>
                      <div>可以换一个切题引擎再点「立即汇总切题」，或在左侧原图上拖拽画框。</div>
                    </div>
                  )}

                  {activePage && activePage.cuts.length === 0 && activePage.cut_status !== 'failed' && !cutBusy && (
                    <div className="p-4 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-800 space-y-2">
                      <div>该页尚未切题。点击顶部「立即汇总切题」自动切题，或在左侧原图直接拖拽画框。</div>
                    </div>
                  )}

                  <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1">
                    {activePage?.cuts.map((c) => (
                      <div
                        key={c.id}
                        className={`rounded-xl border p-2.5 transition ${
                          c.is_selected_wrong ? 'border-rose-300 bg-rose-50/40' : 'border-border-light bg-subtle'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 mb-1.5">
                          <button
                            onClick={() => toggleCutWrong(c)}
                            className={`inline-flex items-center gap-1.5 text-xs font-bold ${
                              c.is_selected_wrong ? 'text-rose-700' : 'text-ink-primary'
                            }`}
                          >
                            {c.is_selected_wrong ? (
                              <CheckSquare className="w-4 h-4 text-rose-600" />
                            ) : (
                              <Square className="w-4 h-4 text-slate-400" />
                            )}
                            第 {c.seq_no} 题 {c.is_selected_wrong ? '（已选为错题）' : '（点此标为错题）'}
                          </button>
                          <button
                            onClick={async () => {
                              await apiDelete(`/api/cuts/${c.id}`);
                              refreshAll();
                            }}
                            className="text-xs text-ink-muted hover:text-rose-600"
                          >
                            删除框
                          </button>
                        </div>
                        {c.crop_url && (
                          <img
                            src={c.crop_url}
                            alt={`切题${c.seq_no}`}
                            className="w-full max-h-40 object-contain rounded-lg bg-white border border-border-light"
                          />
                        )}
                        {c.preview_text && <div className="text-[11px] text-ink-muted mt-1">{c.preview_text}</div>}
                      </div>
                    ))}
                  </div>
                </div>

                {/* 下一步行动条：霓虹科技卡通行动卡 */}
                <div className="card-neon p-4 space-y-3">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="inline-flex items-center gap-1.5 font-extrabold text-cyan-200">
                      <span className="px-2 py-0.5 rounded-full bg-cyan-400/20 border border-cyan-400/40 text-cyan-200">
                        已选 {selectedWrongCuts.length} 道错题
                      </span>
                    </span>
                    <span className="text-[11px] text-slate-300">未勾选题目不消耗算力</span>
                  </div>

                  <div className="space-y-2.5">
                    <select
                      value={parseEngine}
                      onChange={(e) => setParseEngine(e.target.value)}
                      className="w-full min-w-0 rounded-2xl bg-white/10 border-2 border-cyan-400/35 text-white text-xs font-semibold px-3 py-2.5 outline-none focus:border-cyan-300"
                    >
                      <option value="" className="text-slate-900">
                        结构化引擎：跟随系统默认配置
                      </option>
                      {enginesQ.data?.map((e) => (
                        <option key={e.name} value={e.name} className="text-slate-900">
                          {e.label}
                        </option>
                      ))}
                    </select>

                    <button
                      disabled={selectedWrongCuts.length === 0 || parseBusy}
                      onClick={() =>
                        toParseCuts.length === 0 ? setTab('wrong') : handleStructureSelected()
                      }
                      className="btn w-full py-2.5 rounded-2xl bg-gradient-to-r from-cyan-500 via-blue-500 to-violet-600 text-white text-sm font-extrabold shadow-[0_3px_0_0_#1e3a8a,0_6px_18px_rgba(34,211,238,0.35)] hover:brightness-110"
                    >
                      {parseBusy && parseJob?.status !== 'paused' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Wand2 className="w-4 h-4" />}
                      {parseBusy
                        ? parseJob
                          ? parseJob.status === 'paused'
                            ? '分析已暂停，在页面上方继续'
                            : `正在分析，已完成 ${jobStep(parseJob)} 题`
                          : '正在提交…'
                        : selectedWrongCuts.length > 0 && toParseCuts.length === 0
                          ? `已选 ${selectedWrongCuts.length} 题都分析完了，去看结果 →`
                          : `把已选 ${toParseCuts.length} 题送去结构化 + 分析错因 →`}
                    </button>
                    {parseBusy && parseJob?.status !== 'paused' && (
                      <div role="status" className="space-y-1.5">
                        <div className="h-1.5 rounded-full bg-white/15 overflow-hidden">
                          <div
                            className="h-full bg-cyan-300 transition-all duration-500"
                            style={{ width: `${parseJob?.total ? Math.max(4, (parseJob.progress / parseJob.total) * 100) : 4}%` }}
                          />
                        </div>
                        <div className="text-[11px] text-slate-200">几题同时分析，每题约 1 分钟，可以离开或刷新本页。</div>
                      </div>
                    )}
                    {!parseBusy && jobNote?.kind === 'parse' && (
                      <JobNote
                        note={jobNote}
                        onClose={() => setJobNote(null)}
                        onView={jobNote.ok ? () => setTab('wrong') : undefined}
                      />
                    )}
                  </div>
                </div>
              </div>
            </div>
          )}

          {tab === 'who' && (
            <AssignTab
              key={activeCycle.id}
              cycleId={activeCycle.id}
              cycleTitle={activeCycle.title}
              reading={Boolean(namesJob) || submitting === 'names'}
              engine=""
              onRead={handleReadNames}
              onChanged={refreshAll}
            />
          )}

          {/* TAB 4: 结构化 & 错因分析 */}
          {tab === 'wrong' && (() => {
            const wrongList = wrongQ.data || [];
            const validCheckedWrongs = checkedWrongIds.filter((wid) => wrongList.some((w) => w.id === wid));
            const allWrongsChecked = wrongList.length > 0 && validCheckedWrongs.length === wrongList.length;

            const toggleWrongCheck = (wid: number) => {
              setCheckedWrongIds((prev) => (prev.includes(wid) ? prev.filter((x) => x !== wid) : [...prev, wid]));
            };

            const syncAfterWrongDelete = (deletedIds: number[]) => {
              setCheckedWrongIds((prev) => prev.filter((id) => !deletedIds.includes(id)));
              qc.invalidateQueries({ queryKey: ['wrong-items', activeCycle?.id] });
              qc.invalidateQueries({ queryKey: ['cycles'] });
              qc.invalidateQueries({ queryKey: ['cycle-pages', activeCycle?.id] });
              qc.invalidateQueries({ queryKey: ['knowledge-graph'] });
              qc.invalidateQueries({ queryKey: ['nebula-items'] });
              qc.invalidateQueries({ queryKey: ['students'] });
            };

            const handleBatchDeleteWrongs = async () => {
              if (deletingWrongs || validCheckedWrongs.length === 0) return;
              const ok = window.confirm(
                `确定批量删除选中的 ${validCheckedWrongs.length} 道已结构化错题吗？\n\n` +
                  '删除后将从错题诊断和知识星云中移除，并取消对应切题框的错题勾选（原试卷切图仍会保留）。',
              );
              if (!ok) return;
              setDeletingWrongs(true);
              try {
                const res = await apiPost<{ ok: boolean; deleted: number[]; deleted_count: number }>(
                  '/api/wrong-items/batch-delete',
                  { ids: validCheckedWrongs },
                );
                syncAfterWrongDelete(res.deleted || validCheckedWrongs);
                toast(`已删除 ${res.deleted_count} 道已结构化错题`);
              } finally {
                setDeletingWrongs(false);
              }
            };

            return (
              <div className="space-y-3">
                <div className="card p-3.5 flex flex-wrap items-center justify-between gap-2">
                  <div className="text-sm font-bold flex flex-wrap items-center gap-2">
                    {wrongList.length > 0 && (
                      <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-ink-secondary cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={allWrongsChecked}
                          onChange={() =>
                            setCheckedWrongIds(allWrongsChecked ? [] : wrongList.map((w) => w.id))
                          }
                          className="w-4 h-4 accent-brand rounded"
                          aria-label="全选已结构化错题"
                        />
                        全选
                      </label>
                    )}
                    <span>已结构化错题与错因诊断（{wrongList.length} 题）</span>
                    {(activeCycle.book_ids?.length || 0) > 0 && (
                      <span className="px-2 py-0.5 rounded-full bg-blue-50 text-brand text-[11px] font-semibold">
                        已对应 {activeCycle.book_ids!.length} 本教辅
                      </span>
                    )}
                    {validCheckedWrongs.length > 0 && (
                      <button
                        type="button"
                        disabled={deletingWrongs}
                        onClick={handleBatchDeleteWrongs}
                        className="btn bg-rose-600 hover:bg-rose-700 text-white text-xs py-1 px-2.5 disabled:opacity-50"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                        {deletingWrongs ? '删除中…' : `删除已选 (${validCheckedWrongs.length})`}
                      </button>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      disabled={wrongList.length === 0 || !activeCycle}
                      onClick={() => {
                        setWrongExportStudent('__ALL__');
                        setWrongExportOpen(true);
                      }}
                      className="btn btn-soft text-xs"
                    >
                      <FileText className="w-3.5 h-3.5" /> 排版导出 HTML / PDF
                    </button>
                    <a
                      href={
                        activeCycle && wrongList.length > 0
                          ? `/api/cycles/${activeCycle.id}/wrong-items/mistake-report.html`
                          : undefined
                      }
                      target="_blank"
                      rel="noreferrer"
                      onClick={(e) => {
                        if (!activeCycle || wrongList.length === 0) e.preventDefault();
                      }}
                      className={`btn bg-amber-50 hover:bg-amber-100 text-amber-900 border border-amber-200 text-xs ${
                        wrongList.length === 0 ? 'opacity-50 pointer-events-none' : ''
                      }`}
                    >
                      <BarChart3 className="w-3.5 h-3.5" /> 错题分析报告
                    </a>
                    <button
                      disabled={wrongList.length === 0 || !activeCycle}
                      onClick={() =>
                        activeCycle &&
                        setQcardTarget({
                          title: `${activeCycle.title} · 错题原题`,
                          source_type: 'wrong_items',
                          cycle_id: activeCycle.id,
                        })
                      }
                      className="btn btn-outline text-xs"
                    >
                      <FileCode2 className="w-3.5 h-3.5" /> 转成题卡 (.qcards / .json)
                    </button>
                    <button
                      disabled={wrongList.length === 0}
                      onClick={handleComposeHandout}
                      className="btn btn-primary text-xs"
                    >
                      <Sparkles className="w-3.5 h-3.5" /> 匹配教辅题目并组合排版 →
                    </button>
                  </div>
                </div>

                {wrongList.map((w) => (
                  <WrongItemCard
                    key={w.id}
                    item={w}
                    checked={validCheckedWrongs.includes(w.id)}
                    onToggleCheck={() => toggleWrongCheck(w.id)}
                    fixedTags={dictQ.data?.fixed_error_tags || dictQ.data?.error_tags || []}
                    customTags={dictQ.data?.custom_error_tags || []}
                    parseEngine={parseEngine}
                    onDictChanged={() => qc.invalidateQueries({ queryKey: ['dictionaries'] })}
                    onChanged={() => {
                    qc.invalidateQueries({ queryKey: ['wrong-items', activeCycle?.id] });
                    qc.invalidateQueries({ queryKey: ['students'] });
                    qc.invalidateQueries({ queryKey: ['nebula-items'] });
                    qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
                  }}
                  onOpenSettings={() => navigate('/settings')}
                    onDeleted={() => syncAfterWrongDelete([w.id])}
                    onExportQcard={() =>
                      setQcardTarget({
                        title: `错题原题 #${w.id}`,
                        source_type: 'wrong_items',
                        wrong_item_ids: [w.id],
                      })
                    }
                  />
                ))}

                {wrongList.length === 0 && (
                  <div className="card p-8 text-center text-xs text-ink-muted">
                    请先在「② 只切题 · 选错题」页面勾选错题并点击「结构化 + 分析错因」。
                  </div>
                )}
              </div>
            );
          })()}
        </>
      )}

      {/* 历史错题收集管理（单删 / 批量删除）弹窗 */}
      {cycleMgrOpen && (() => {
        const allCycles = cyclesQ.data || [];
        const emptyCycles = allCycles.filter(isEmptyCycle);
        const q = cycleMgrSearch.trim().toLowerCase();
        const filtered = allCycles.filter((c) => {
          if (cycleMgrOnlyEmpty && !isEmptyCycle(c)) return false;
          if (q) {
            const hay = `#${c.id} ${c.id} ${c.class_name || ''} ${c.title || ''} ${c.subject || ''}`.toLowerCase();
            if (!hay.includes(q)) return false;
          }
          return true;
        });
        const validChecked = checkedCycleIds.filter((cid) => allCycles.some((c) => c.id === cid));
        const allFilteredChecked = filtered.length > 0 && filtered.every((c) => validChecked.includes(c.id));

        const toggleCycleCheck = (cid: number) => {
          setCheckedCycleIds((prev) => (prev.includes(cid) ? prev.filter((x) => x !== cid) : [...prev, cid]));
        };

        const handleDeleteOne = (c: Cycle) => handleDeleteCycleOne(c);
        const handleBatchDelete = () => handleDeleteCyclesByIds(validChecked, '批量删除选中的');

        return (
          <div
            onClick={() => setCycleMgrOpen(false)}
            className="fixed inset-0 z-40 bg-slate-900/55 backdrop-blur-[2px] flex items-center justify-center p-4"
          >
            <div
              onClick={(e) => e.stopPropagation()}
              className="card p-5 max-w-2xl w-full max-h-[85vh] flex flex-col gap-3 shadow-2xl"
            >
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-base font-extrabold text-ink-primary flex items-center gap-2">
                    <Trash2 className="w-4 h-4 text-rose-600" />
                    历史错题收集管理（共 {allCycles.length} 条）
                  </h3>
                  <p className="text-xs text-ink-muted mt-0.5">
                    可单独删除或勾选批量清理；删除后会同步清理照片与错题，并自动吊销对应云端收集链接。
                  </p>
                </div>
                <button onClick={() => setCycleMgrOpen(false)} className="btn btn-outline text-xs py-1 px-2.5">
                  <X className="w-3.5 h-3.5" /> 关闭
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <div className="relative flex-1 min-w-[180px]">
                  <Search className="w-3.5 h-3.5 text-ink-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    value={cycleMgrSearch}
                    onChange={(e) => setCycleMgrSearch(e.target.value)}
                    placeholder="搜索 #编号、班级或周集标题…"
                    className="input pl-8 pr-7 py-1.5 text-xs w-full"
                  />
                  {cycleMgrSearch && (
                    <button
                      type="button"
                      onClick={() => setCycleMgrSearch('')}
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
                <label className="flex items-center gap-1.5 text-xs text-ink-secondary cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={cycleMgrOnlyEmpty}
                    onChange={(e) => setCycleMgrOnlyEmpty(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  仅看空周集（{emptyCycles.length}）
                </label>
                {emptyCycles.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setCheckedCycleIds(emptyCycles.map((c) => c.id))}
                    className="btn btn-soft text-[11px] py-1 px-2.5"
                  >
                    一键勾选空周集 ({emptyCycles.length})
                  </button>
                )}
              </div>

              <div className="overflow-y-auto flex-1 space-y-1.5 pr-1 min-h-[180px]">
                {filtered.length === 0 ? (
                  <div className="text-center text-xs text-ink-muted py-10">暂无匹配的历史错题收集</div>
                ) : (
                  filtered.map((c) => {
                    const checked = validChecked.includes(c.id);
                    const isCurrent = activeCycle?.id === c.id;
                    const empty = isEmptyCycle(c);
                    return (
                      <div
                        key={c.id}
                        className={`p-3 rounded-xl border flex flex-wrap items-center justify-between gap-2 transition ${
                          checked
                            ? 'bg-rose-50/60 border-rose-300'
                            : isCurrent
                            ? 'bg-blue-50/50 border-brand/50'
                            : 'bg-subtle/60 border-border-light hover:bg-white'
                        }`}
                      >
                        <div className="flex items-center gap-2.5 min-w-0 flex-1">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleCycleCheck(c.id)}
                            className="rounded border-slate-300 w-4 h-4 cursor-pointer shrink-0"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5 text-xs">
                              <span className="px-1.5 py-0.2 rounded bg-white border border-border-light text-[10px] font-bold text-ink-muted">
                                #{c.id}
                              </span>
                              <span className="font-bold text-ink-primary truncate">
                                {c.class_name} · {c.title}
                              </span>
                              {isCurrent && (
                                <span className="px-1.5 py-0.2 rounded bg-brand text-white text-[10px] font-bold">
                                  当前查看
                                </span>
                              )}
                              {empty && (
                                <span className="px-1.5 py-0.2 rounded bg-slate-200 text-slate-600 text-[10px] font-bold">
                                  空周集
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-ink-muted mt-0.5 flex flex-wrap gap-2">
                              <span>{c.subject}</span>
                              <span>· {c.counts?.pages_count || 0} 页照片</span>
                              <span>· 已选错 {c.counts?.selected_wrong_cuts || 0} 题</span>
                              <span>· 已结构化 {c.counts?.wrong_items_count || 0} 题</span>
                              {(c.start_date || c.end_date) && (
                                <span>· {c.start_date} ~ {c.end_date}</span>
                              )}
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center gap-1.5 shrink-0">
                          {!isCurrent && (
                            <button
                              type="button"
                              onClick={() => {
                                selectCycle(c.id);
                                setCycleMgrOpen(false);
                              }}
                              className="btn btn-outline text-[11px] py-1 px-2"
                            >
                              切换查看
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={deletingCycles}
                            onClick={() => handleDeleteOne(c)}
                            className="btn btn-outline text-[11px] py-1 px-2 text-rose-600 hover:bg-rose-50 hover:border-rose-300"
                          >
                            <Trash2 className="w-3 h-3" /> 删除
                          </button>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>

              <div className="pt-3 border-t border-border-light flex flex-wrap items-center justify-between gap-2 text-xs">
                <label className="flex items-center gap-2 font-semibold text-ink-secondary cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={allFilteredChecked}
                    onChange={() => {
                      if (allFilteredChecked) {
                        const fSet = new Set(filtered.map((c) => c.id));
                        setCheckedCycleIds((prev) => prev.filter((id) => !fSet.has(id)));
                      } else {
                        setCheckedCycleIds((prev) => Array.from(new Set([...prev, ...filtered.map((c) => c.id)])));
                      }
                    }}
                    className="rounded border-slate-300 w-4 h-4"
                  />
                  全选当前显示（已选 {validChecked.length} 条）
                </label>
                <div className="flex items-center gap-2">
                  {validChecked.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setCheckedCycleIds([])}
                      className="btn btn-outline text-xs py-1.5 px-3"
                    >
                      取消选择
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={deletingCycles || validChecked.length === 0}
                    onClick={handleBatchDelete}
                    className="btn bg-rose-600 hover:bg-rose-700 text-white text-xs py-1.5 px-3.5 disabled:opacity-45"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    {deletingCycles ? '删除中…' : `批量删除已选 (${validChecked.length})`}
                  </button>
                </div>
              </div>
            </div>
          </div>
        );
      })()}

      {/* 错题重排导出 HTML/PDF & 按学生下载原题弹窗 */}
      {wrongExportOpen && activeCycle && (() => {
        const items = wrongQ.data || [];
        const stuCounts = new Map<string, number>();
        for (const w of items) {
          const sn = (w.student_name || '').trim() || '未指定学生';
          stuCounts.set(sn, (stuCounts.get(sn) || 0) + 1);
        }
        const stuList = Array.from(stuCounts.entries());
        const studentParam = wrongExportStudent === '__ALL__' ? '' : `&student=${encodeURIComponent(wrongExportStudent)}`;
        const studentQuery = wrongExportStudent === '__ALL__' ? '' : `?student=${encodeURIComponent(wrongExportStudent)}`;
        const filteredCount =
          wrongExportStudent === '__ALL__' ? items.length : stuCounts.get(wrongExportStudent) || 0;
        const baseHtmlUrl = `/api/cycles/${activeCycle.id}/wrong-items/export.html?group_mode=${wrongExportGroupMode}${studentParam}`;
        const reportUrl = `/api/cycles/${activeCycle.id}/wrong-items/mistake-report.html${studentQuery}`;
        const zipUrl = `/api/cycles/${activeCycle.id}/wrong-items/export-by-student.zip${studentQuery}`;
        return (
          <div
            onClick={() => setWrongExportOpen(false)}
            className="fixed inset-0 z-40 bg-slate-900/55 backdrop-blur-[2px] flex items-center justify-center p-4"
          >
            <div
              onClick={(e) => e.stopPropagation()}
              className="card p-5 max-w-xl w-full space-y-4 shadow-2xl"
            >
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-base font-extrabold text-ink-primary flex items-center gap-2">
                    <FileText className="w-4 h-4 text-brand" />
                    错题重排导出 & 按学生下载
                  </h3>
                  <p className="text-xs text-ink-muted mt-0.5">
                    {activeCycle.class_name} · {activeCycle.title}（共 {items.length} 道错题，{stuList.length} 位学生）
                  </p>
                </div>
                <button onClick={() => setWrongExportOpen(false)} className="btn btn-outline text-xs py-1 px-2.5">
                  <X className="w-3.5 h-3.5" /> 关闭
                </button>
              </div>

              <div className="space-y-2">
                <div className="text-xs font-bold text-ink-secondary">1. 选择导出学生范围</div>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() => setWrongExportStudent('__ALL__')}
                    className={`px-2.5 py-1 rounded-full border text-xs font-semibold transition ${
                      wrongExportStudent === '__ALL__'
                        ? 'bg-brand text-white border-brand'
                        : 'bg-white border-border-light text-ink-secondary hover:border-brand'
                    }`}
                  >
                    全部学生（{items.length}题）
                  </button>
                  {stuList.map(([name, cnt]) => (
                    <button
                      key={name}
                      type="button"
                      onClick={() => setWrongExportStudent(name)}
                      className={`px-2.5 py-1 rounded-full border text-xs font-semibold transition ${
                        wrongExportStudent === name
                          ? 'bg-brand text-white border-brand'
                          : 'bg-white border-border-light text-ink-secondary hover:border-brand'
                      }`}
                    >
                      {name}（{cnt}题）
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-2">
                <div className="text-xs font-bold text-ink-secondary">2. 排版分组方式（打开 HTML 后可一键打印为 A4 PDF）</div>
                <div className="grid grid-cols-3 gap-2 text-xs">
                  {(
                    [
                      ['by_student', '按学生分组', '每人独立换页打印'],
                      ['by_knowledge', '按知识点', '同类薄弱点汇总'],
                      ['flat', '顺序排列', '紧凑省纸排布'],
                    ] as const
                  ).map(([val, title, desc]) => (
                    <button
                      key={val}
                      type="button"
                      onClick={() => setWrongExportGroupMode(val)}
                      className={`p-2.5 rounded-xl border text-left transition ${
                        wrongExportGroupMode === val
                          ? 'bg-blue-50 border-brand text-brand shadow-sm'
                          : 'bg-subtle border-border-light text-ink-secondary hover:border-slate-300'
                      }`}
                    >
                      <div className="font-bold">{title}</div>
                      <div className="text-[10px] opacity-80 mt-0.5">{desc}</div>
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-2 pt-2 border-t border-border-light">
                <div className="text-xs font-bold text-ink-secondary">
                  3. 一键导出（当前范围：{filteredCount} 题）
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <a
                    href={`${baseHtmlUrl}&teacher=0`}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-primary text-xs justify-center"
                  >
                    <FileText className="w-3.5 h-3.5" /> 学生重练版 HTML（打印 PDF）
                  </a>
                  <a
                    href={`${baseHtmlUrl}&teacher=1`}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-soft text-xs justify-center"
                  >
                    <FileText className="w-3.5 h-3.5" /> 教师解析版 HTML（含答案错因）
                  </a>
                  <a
                    href={reportUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="btn bg-amber-50 hover:bg-amber-100 text-amber-900 border border-amber-200 text-xs justify-center"
                  >
                    <BarChart3 className="w-3.5 h-3.5" /> 错题分析报告（按学生筛选）
                  </a>
                  <a
                    href={`${baseHtmlUrl}&teacher=0&download=1`}
                    className="btn btn-outline text-xs justify-center"
                  >
                    <Download className="w-3.5 h-3.5" /> 直接下载排版 HTML 文件
                  </a>
                </div>
                <a
                  href={zipUrl}
                  className="btn bg-indigo-600 hover:bg-indigo-700 text-white text-xs w-full justify-center mt-1"
                >
                  <Download className="w-3.5 h-3.5" />
                  {wrongExportStudent === '__ALL__'
                    ? '按学生分文件夹打包下载 ZIP（原题截图 + 专属排版卷 + 分析报告）'
                    : `打包下载「${wrongExportStudent}」ZIP（原题截图 + 专属排版卷 + 分析报告）`}
                </a>
              </div>
            </div>
          </div>
        );
      })()}

      <QCardExportModal target={qcardTarget} onClose={() => setQcardTarget(null)} />
      <EngineQuickSetupModal
        open={Boolean(setupPrompt)}
        reason={setupPrompt?.reason}
        purpose={setupPrompt?.purpose || 'parse'}
        onClose={() => setSetupPrompt(null)}
        onResolved={() => {
          if (setupPrompt?.purpose === 'cut') setCutEngine('');
          else setParseEngine('');
          const retry = setupPrompt?.retry;
          if (retry) setTimeout(() => retry(), 120);
        }}
      />
    </div>
  );
}

/** 知识点名本身常带顿号、逗号（如“分子、原子的区别与联系”），先原样认出已有名称，剩下的再按逗号拆。 */
function parseKps(text: string, known: string[]): string[] {
  const found: Array<[number, string]> = [];
  let rest = text;
  for (const k of [...known].sort((a, b) => b.length - a.length)) {
    const at = k ? rest.indexOf(k) : -1;
    if (at < 0) continue;
    found.push([at, k]);
    rest = rest.slice(0, at) + '，'.repeat(k.length) + rest.slice(at + k.length);
  }
  for (const m of rest.matchAll(/[^，,；;]+/g)) if (m[0].trim()) found.push([m.index, m[0].trim()]);
  return [...new Set(found.sort((a, b) => a[0] - b[0]).map((x) => x[1]))];
}

function WrongItemCard({
  item,
  checked,
  onToggleCheck,
  fixedTags,
  customTags,
  parseEngine,
  onDictChanged,
  onChanged,
  onDeleted,
  onExportQcard,
  onOpenSettings,
}: {
  item: WrongItem;
  checked: boolean;
  onToggleCheck: () => void;
  fixedTags: string[];
  customTags: string[];
  parseEngine: string;
  onDictChanged: () => void;
  onChanged: () => void;
  onDeleted: () => void;
  onExportQcard: () => void;
  onOpenSettings: () => void;
}) {
  const [stem, setStem] = useState(item.stem_text);
  const [optionsText, setOptionsText] = useState((item.options || []).join('\n'));
  const [correctAns, setCorrectAns] = useState(item.correct_answer || '');
  const [kps, setKps] = useState(item.knowledge_points.join('，'));
  const [tags, setTags] = useState<string[]>(item.error_tags);
  const [analysis, setAnalysis] = useState(item.error_analysis);
  const [tip, setTip] = useState(item.teach_tip);
  const [editingText, setEditingText] = useState(false);
  const [newTag, setNewTag] = useState('');
  const [reanalyzing, setReanalyzing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [figBusyMode, setFigBusyMode] = useState<'' | 'ai_svg' | 'ai_image' | 'local_clean' | 'restore'>('');
  const [figPromptOpen, setFigPromptOpen] = useState(false);
  const [figInstruction, setFigInstruction] = useState('');

  useEffect(() => {
    setStem(item.stem_text);
    setOptionsText((item.options || []).join('\n'));
    setCorrectAns(item.correct_answer || '');
    setKps(item.knowledge_points.join('，'));
    setTags(item.error_tags);
    setAnalysis(item.error_analysis);
    setTip(item.teach_tip);
  }, [item]);

  const toggleTag = (t: string) => {
    setTags((prev) => (prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t]));
  };

  const handleAddCustomTag = async () => {
    const t = newTag.trim();
    if (!t) return;
    await apiPost('/api/dictionaries/error-tags', { tag: t });
    setNewTag('');
    setTags((prev) => (prev.includes(t) ? prev : [...prev, t]));
    onDictChanged();
    toast(`已添加自定义错因标签「${t}」`);
  };

  const handleRemoveCustomTag = async (t: string) => {
    await apiDelete(`/api/dictionaries/error-tags?tag=${encodeURIComponent(t)}`);
    setTags((prev) => prev.filter((x) => x !== t));
    onDictChanged();
  };

  const handleReanalyze = async () => {
    setReanalyzing(true);
    try {
      await apiPost(`/api/wrong-items/${item.id}/reanalyze`, { engine: parseEngine || undefined });
      toast('AI 已重新评判主观错因');
      onChanged();
    } finally {
      setReanalyzing(false);
    }
  };

  const save = async (confirm = false) => {
    await apiPatch(`/api/wrong-items/${item.id}`, {
      stem_text: stem,
      options: optionsText
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean),
      correct_answer: correctAns,
      knowledge_points: parseKps(kps, item.knowledge_points),
      error_tags: tags,
      error_analysis: analysis,
      teach_tip: tip,
      status: confirm ? 'confirmed' : item.status,
    });
    setEditingText(false);
    toast(confirm ? '已确认错因与结构化信息' : '已保存修改');
    onChanged();
  };

  const handleEnhanceFigure = async (mode: 'ai_svg' | 'ai_image' | 'local_clean') => {
    if (figBusyMode) return;
    setFigBusyMode(mode);
    try {
      const res = await apiPost<{ item: WrongItem; meta?: { summary?: string; model?: string; duration_ms?: number } }>(
        `/api/wrong-items/${item.id}/figure/enhance`,
        {
          mode,
          instruction: figInstruction.trim() || undefined,
        },
      );
      const label =
        mode === 'ai_svg' ? 'AI 矢量重绘完成' : mode === 'ai_image' ? 'AI 生图重绘完成' : '本地去红白底增强完成';
      toast(res.meta?.summary ? `${label}：${res.meta.summary}` : label);
      onChanged();
    } finally {
      setFigBusyMode('');
    }
  };

  const handleRestoreFigure = async () => {
    if (figBusyMode) return;
    setFigBusyMode('restore');
    try {
      await apiPost(`/api/wrong-items/${item.id}/figure/restore`, {});
      toast('已还原为原始截取配图');
      onChanged();
    } finally {
      setFigBusyMode('');
    }
  };

  const handleDelete = async () => {
    if (deleting) return;
    const preview = (item.stem_text || '').replace(/\s+/g, ' ').trim();
    const snippet = preview ? `\n「${preview.slice(0, 42)}${preview.length > 42 ? '…' : ''}」` : '';
    const ok = window.confirm(
      `确定删除这道已结构化错题吗？\n\n${item.student_name || '未指定学生'} · ${item.qtype}${snippet}\n\n删除后将从错题诊断和知识星云中移除，并取消对应切题框的错题勾选（原试卷切图仍会保留）。`,
    );
    if (!ok) return;
    setDeleting(true);
    try {
      await apiDelete(`/api/wrong-items/${item.id}`);
      toast('已删除该结构化错题');
      onDeleted();
    } finally {
      setDeleting(false);
    }
  };

  const extraItemTags = tags.filter((t) => !fixedTags.includes(t) && !customTags.includes(t));
  const allCustomTags = Array.from(new Set([...customTags, ...extraItemTags]));

  return (
    <div className="card p-4 grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-4 space-y-2">
        <div className="flex items-center justify-between gap-2 text-xs">
          <label className="inline-flex items-center gap-2 font-bold text-ink-primary cursor-pointer min-w-0">
            <input
              type="checkbox"
              checked={checked}
              onChange={onToggleCheck}
              className="w-4 h-4 accent-brand rounded shrink-0"
              aria-label={`选择错题 #${item.id}`}
            />
            <span className="truncate">{item.student_name || '未归属'} · {item.qtype}</span>
          </label>
          <div className="flex items-center gap-1.5 shrink-0">
            <span
              className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                item.status === 'confirmed' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'
              }`}
            >
              {item.status === 'confirmed' ? '已确认' : '草稿可修订'}
            </span>
            <button
              type="button"
              onClick={handleDelete}
              disabled={deleting}
              title="删除这道已结构化错题"
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border border-rose-200 bg-rose-50/70 text-rose-600 hover:bg-rose-100 hover:border-rose-300 transition disabled:opacity-50"
            >
              <Trash2 className="w-3 h-3" />
              {deleting ? '删除中…' : '删除'}
            </button>
          </div>
        </div>
        {item.crop_url && (
          <img
            src={item.crop_url}
            alt="错题原图"
            className="w-full max-h-64 object-contain rounded-xl border border-border-light bg-slate-50"
          />
        )}
        {item.handwritten_summary && (
          <div className="text-[11px] bg-slate-50 rounded-lg p-2.5 text-ink-secondary">
            <b>手写痕迹：</b>
            <MathText text={item.handwritten_summary} />
          </div>
        )}
      </div>

      <div className="lg:col-span-8 space-y-3">
        {/* 结构化题干 & 选项（默认渲染公式，支持点击切换编辑原文） */}
        <div className="rounded-xl border border-border-light bg-subtle/60 p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-ink-secondary">结构化题干与选项</span>
            <button
              type="button"
              onClick={() => setEditingText((v) => !v)}
              className="inline-flex items-center gap-1 text-xs font-semibold text-brand hover:underline"
            >
              <Edit3 className="w-3.5 h-3.5" /> {editingText ? '预览公式效果' : '编辑原文 / LaTeX'}
            </button>
          </div>

          {editingText ? (
            <div className="space-y-2">
              <AutoTextarea
                value={stem}
                onChange={(e) => setStem(e.target.value)}
                minRows={2}
                className="input"
                placeholder="题干原文（支持 $...$ LaTeX）"
              />
              <AutoTextarea
                value={optionsText}
                onChange={(e) => setOptionsText(e.target.value)}
                minRows={2}
                className="input text-xs"
                placeholder="选择题选项（每行一个，如 A. ...）"
              />
              <input
                value={correctAns}
                onChange={(e) => setCorrectAns(e.target.value)}
                className="input text-xs"
                placeholder="参考正确答案（选填）"
              />
            </div>
          ) : (
            <div className="space-y-1.5 text-sm text-ink-primary leading-relaxed">
              <div>
                <MathText text={stem} />
              </div>
              {optionsText.trim() && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 pl-2 pt-1 text-[13px] text-ink-secondary">
                  {optionsText
                    .split('\n')
                    .map((s) => s.trim())
                    .filter(Boolean)
                    .map((opt, idx) => (
                      <div key={idx} className="bg-white rounded-lg px-2.5 py-1 border border-border-light/80">
                        <MathText text={opt} />
                      </div>
                    ))}
                </div>
              )}

              {/* 题目配图预览 + AI 重绘 / 高清增强操作区 */}
              {(item.figure_url || item.crop_url) && (() => {
                const srcBadge: Record<string, { label: string; cls: string }> = {
                  ai_svg: { label: 'AI 矢量重绘', cls: 'bg-indigo-50 text-indigo-700 border-indigo-200' },
                  ai_image: { label: 'AI 生图重绘', cls: 'bg-violet-50 text-violet-700 border-violet-200' },
                  local_clean: { label: '去红白底增强', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
                };
                const badge = item.figure_source ? srcBadge[item.figure_source] : null;
                return (
                  <div className="rounded-xl border border-border-light bg-white p-2.5 space-y-2 mt-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-xs font-bold text-ink-secondary">
                        <ImageIcon className="w-3.5 h-3.5 text-brand" />
                        <span>{item.figure_url ? '题目配图' : '题目配图（暂未截取，可由 AI 从原图提取重绘）'}</span>
                        {badge && (
                          <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${badge.cls}`}>
                            {badge.label}
                          </span>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          disabled={Boolean(figBusyMode)}
                          onClick={() => handleEnhanceFigure('ai_svg')}
                          title="调用已配置的视觉大模型对照题干重绘纯白高清印刷配图（适合几何/函数/物理图）"
                          className="btn btn-soft text-[11px] py-1 px-2 disabled:opacity-50"
                        >
                          {figBusyMode === 'ai_svg' ? (
                            <Loader2 className="w-3 h-3 animate-spin" />
                          ) : (
                            <Wand2 className="w-3 h-3" />
                          )}
                          {figBusyMode === 'ai_svg' ? '矢量重绘中…' : 'AI 矢量重绘'}
                        </button>
                        <button
                          type="button"
                          disabled={Boolean(figBusyMode)}
                          onClick={() => handleEnhanceFigure('ai_image')}
                          title="调用单独配置的生图/图生图模型直接重绘（可在「引擎定时」页配置生图模型）"
                          className="btn btn-outline text-[11px] py-1 px-2 text-violet-700 border-violet-200 hover:bg-violet-50 disabled:opacity-50"
                        >
                          {figBusyMode === 'ai_image' ? (
                            <Loader2 className="w-3 h-3 animate-spin" />
                          ) : (
                            <Sparkles className="w-3 h-3" />
                          )}
                          {figBusyMode === 'ai_image' ? '生图重绘中…' : 'AI 生图重绘'}
                        </button>
                        {item.figure_url && (
                          <button
                            type="button"
                            disabled={Boolean(figBusyMode)}
                            onClick={() => handleEnhanceFigure('local_clean')}
                            title="免费离线：去除黑白卷面红笔批注、去灰阴影白底化并 2x 锐化"
                            className="btn btn-outline text-[11px] py-1 px-2 disabled:opacity-50"
                          >
                            {figBusyMode === 'local_clean' ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : (
                              <RefreshCw className="w-3 h-3" />
                            )}
                            {figBusyMode === 'local_clean' ? '增强中…' : '去红白底增强'}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => setFigPromptOpen((v) => !v)}
                          className="text-[11px] font-semibold text-ink-muted hover:text-brand px-1"
                        >
                          {figPromptOpen ? '收起微调' : '微调要求'}
                        </button>
                        {(item.figure_source || item.figure_orig_url) && (
                          <button
                            type="button"
                            disabled={Boolean(figBusyMode)}
                            onClick={handleRestoreFigure}
                            title="撤回 AI 重绘/增强，还原最初截取的配图"
                            className="btn btn-outline text-[11px] py-1 px-2 text-ink-secondary hover:text-rose-600 disabled:opacity-50"
                          >
                            <RotateCcw className="w-3 h-3" /> 还原原图
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={onOpenSettings}
                          className="text-[11px] text-ink-muted hover:text-brand underline px-1"
                          title="前往「引擎定时」配置生图模型或重绘所用 API"
                        >
                          配置模型
                        </button>
                      </div>
                    </div>

                    {figPromptOpen && (
                      <div className="flex gap-2">
                        <input
                          value={figInstruction}
                          onChange={(e) => setFigInstruction(e.target.value)}
                          placeholder="可选补充要求，如：补全顶点字母 A、B、C、D、E，去掉手写辅助线 DN 和红字"
                          className="input text-xs py-1"
                        />
                      </div>
                    )}

                    {item.figure_url && (
                      <div className="flex justify-center bg-slate-50/70 rounded-lg border border-border-light/70 p-2">
                        <img
                          src={item.figure_url}
                          alt="题目配图"
                          className="max-h-56 max-w-full object-contain rounded"
                        />
                      </div>
                    )}
                  </div>
                );
              })()}

              {correctAns && (
                <div className="text-xs text-emerald-700 bg-emerald-50/70 rounded-lg px-2.5 py-1 mt-1">
                  <b>核对参考答案：</b>
                  <MathText text={correctAns} />
                </div>
              )}
            </div>
          )}
        </div>

        <div>
          <label className="text-xs font-bold text-ink-secondary">知识点标签（逗号分隔，用于匹配教辅变式）</label>
          <input value={kps} onChange={(e) => setKps(e.target.value)} className="input mt-1" />
        </div>

        {/* 客观错因：固定标签 + 老师自定义标签 */}
        <div className="rounded-xl border border-border-light p-3 space-y-2">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <span className="text-xs font-bold text-ink-primary">
              客观错因标签（老师可点选或新增自定义标签）
            </span>
            <span className="text-[11px] text-ink-muted">已选 {tags.length} 个</span>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {fixedTags.map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => toggleTag(t)}
                className={`px-2.5 py-1 rounded-full text-xs font-semibold border transition ${
                  tags.includes(t)
                    ? 'bg-amber-100 border-amber-400 text-amber-900'
                    : 'bg-white border-border-light text-ink-muted hover:border-slate-300'
                }`}
              >
                {t}
              </button>
            ))}
            {allCustomTags.map((t) => (
              <span
                key={t}
                className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold border transition ${
                  tags.includes(t)
                    ? 'bg-purple-100 border-purple-400 text-purple-900'
                    : 'bg-purple-50/50 border-purple-200 text-purple-700'
                }`}
              >
                <button type="button" onClick={() => toggleTag(t)}>
                  {t}
                </button>
                {customTags.includes(t) && (
                  <button
                    type="button"
                    onClick={() => handleRemoveCustomTag(t)}
                    title="删除该自定义标签"
                    className="hover:text-rose-600"
                  >
                    <X className="w-3 h-3" />
                  </button>
                )}
              </span>
            ))}
          </div>

          <div className="flex gap-2 pt-1">
            <input
              value={newTag}
              onChange={(e) => setNewTag(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  handleAddCustomTag();
                }
              }}
              placeholder="输入自定义客观错因标签（如：化学史人物混淆）"
              className="input text-xs py-1.5"
            />
            <button type="button" onClick={handleAddCustomTag} className="btn btn-soft text-xs py-1.5 whitespace-nowrap">
              <Plus className="w-3.5 h-3.5" /> 添加标签
            </button>
          </div>
        </div>

        {/* 主观错因（AI 评判，根据选项错误推理学生错因） */}
        <div className="rounded-xl border border-blue-200/80 bg-blue-50/30 p-3 space-y-2.5">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <span className="text-xs font-bold text-brand">
              主观错因（AI 评判 · 根据错选选项或过程推理思维误区）
            </span>
            <button
              type="button"
              onClick={handleReanalyze}
              disabled={reanalyzing}
              className="btn btn-outline text-[11px] py-1 px-2.5"
            >
              <RefreshCw className={`w-3 h-3 ${reanalyzing ? 'animate-spin' : ''}`} />
              {reanalyzing ? 'AI 重判中…' : 'AI 重新评判'}
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <div className="space-y-1">
              <label className="text-[11px] font-bold text-ink-secondary">错因诊断（AI 推理 / 可人工微调）</label>
              <div className="text-xs text-ink-primary bg-white rounded-xl border border-border-light p-2.5 leading-relaxed">
                <MathText text={analysis} />
              </div>
              <AutoTextarea
                value={analysis}
                onChange={(e) => setAnalysis(e.target.value)}
                minRows={2}
                className="input text-xs"
                placeholder="编辑主观错因诊断"
              />
            </div>

            <div className="space-y-1">
              <label className="text-[11px] font-bold text-ink-secondary">课堂讲解提示（已渲染公式）</label>
              <div className="text-xs text-ink-primary bg-white rounded-xl border border-border-light p-2.5 leading-relaxed">
                <MathText text={tip || '暂无讲解提示'} />
              </div>
              <AutoTextarea
                value={tip}
                onChange={(e) => setTip(e.target.value)}
                minRows={2}
                className="input text-xs"
                placeholder="编辑课堂讲解提示"
              />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <div className="text-[11px] text-ink-muted">
            {item.engine && (
              <span>
                算力：<b className="font-mono text-ink-secondary">{item.model_name || item.engine}</b>
                {item.duration_ms ? ` · ${(item.duration_ms / 1000).toFixed(1)}s` : ''}
                {item.tokens_used ? ` · ${item.tokens_used.toLocaleString()} tokens` : ''}
              </span>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            <button onClick={onExportQcard} className="btn btn-soft text-xs">
              <FileCode2 className="w-3.5 h-3.5" /> 转题卡
            </button>
            <button onClick={() => save(false)} className="btn btn-outline text-xs">
              保存修改
            </button>
            <button onClick={() => save(true)} className="btn btn-primary text-xs">
              确认无误
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function JobNote({
  note,
  onClose,
  onView,
}: {
  note: { ok: boolean; text: string };
  onClose: () => void;
  onView?: () => void;
}) {
  return (
    <div
      role={note.ok ? 'status' : 'alert'}
      className={`flex items-start gap-2 rounded-xl border px-3 py-2 text-xs font-semibold ${
        note.ok ? 'bg-emerald-50 border-emerald-200 text-emerald-800' : 'bg-rose-50 border-rose-200 text-rose-800'
      }`}
    >
      <span className="flex-1 break-all">{note.text}</span>
      {onView && (
        <button type="button" onClick={onView} className="underline whitespace-nowrap">
          去看结果
        </button>
      )}
      <button type="button" onClick={onClose} aria-label="关闭提示">
        <X className="w-3.5 h-3.5" />
      </button>
    </div>
  );
}
