import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  BarChart3,
  BookOpen,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  FileCode2,
  FileSpreadsheet,
  FileText,
  History,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Wand2,
  X,
} from 'lucide-react';
import { apiDelete, apiGet, apiPatch, apiPost, toast } from '../api/client';
import { MathText } from '../components/MathText';
import { QCardExportModal, type QCardExportTarget } from '../components/QCardExportModal';
import type { Book, BookQuestion, Cycle, EngineInfo, Handout, HandoutItem } from '../api/types';

function shortenBookTitle(raw: string, maxLen = 22): string {
  const original = (raw || '').trim();
  if (!original) return '未命名教辅';
  let s = original
    // 去掉常见网站/来源尾注
    .replace(/\s*[-_—–·]\s*(?:组卷网|学科网|菁优网|21世纪教育|21cnjy|教习网|中小学教育网|百度文库)\s*$/i, '')
    .replace(/\s*[（(](?:组卷网|学科网|菁优网|教习网|人教版|北师大版|苏教版|沪教版|浙教版|鲁教版|冀教版|外研版)[）)]\s*/g, '')
    // 去掉省市县区等冗长行政区划前缀（保留后面的学校/机构名）
    .replace(/^(?:[\u4e00-\u9fa5]{2,4}(?:省|自治区|直辖市))?(?:[\u4e00-\u9fa5]{2,5}(?:市|自治州|地区|盟))?(?:[\u4e00-\u9fa5]{2,5}(?:县|区|旗|市))(?=.{4,})/, '')
    // 精简学年学期表达
    .replace(/20(\d{2})[~～\-—–]20(\d{2})学年?第一学期/g, '$1-$2上')
    .replace(/20(\d{2})[~～\-—–]20(\d{2})学年?第二学期/g, '$1-$2下')
    .replace(/20(\d{2})[~～\-—–]20(\d{2})学年?/g, '$1-$2')
    .replace(/\s+/g, ' ')
    .trim();
  if (!s) s = original;
  if (s.length > maxLen) {
    return `${s.slice(0, maxLen - 1)}…`;
  }
  return s;
}

function formatShortTime(iso?: string): string {
  if (!iso) return '';
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if (!m) return '';
  return `${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
}

export function HandoutComposePage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  // 从知识星云带过来的错题：只为这几道配题，由用户点击后才生成
  const [params, setParams] = useSearchParams();
  const focusWrongIds = (params.get('wrong_item_ids') || '').split(',').map(Number).filter((n) => n > 0);

  const [cycleId, setCycleId] = useState<string>(params.get('cycle_id') || '');
  const [groupMode, setGroupMode] = useState<'by_knowledge' | 'by_student' | 'flat'>('by_knowledge');
  const [selectedBookIds, setSelectedBookIds] = useState<number[]>([]);
  const [matchStrategy, setMatchStrategy] = useState<'best' | 'priority' | 'balanced'>('best');
  const [matchThreshold, setMatchThreshold] = useState<number>(0.3);
  const [preserveManual, setPreserveManual] = useState<boolean>(true);
  const [composing, setComposing] = useState(false);
  const [rematching, setRematching] = useState(false);
  const syncedCycleRef = useRef<number | null>(null);
  const [searchTargetItem, setSearchTargetItem] = useState<HandoutItem | null>(null);
  const [bookQuery, setBookQuery] = useState('');
  const [bookFilterId, setBookFilterId] = useState<string>('');
  const [qtypeFilter, setQtypeFilter] = useState<string>('');
  const [searchLimit, setSearchLimit] = useState<number>(30);
  const [expandedAnswerIds, setExpandedAnswerIds] = useState<Record<number, boolean>>({});
  const [generatingVariantId, setGeneratingVariantId] = useState<number | null>(null);
  const [variantModalItemId, setVariantModalItemId] = useState<number | null>(null);
  const [selectedVariantId, setSelectedVariantId] = useState<number | null>(null);
  const [reportEngine, setReportEngine] = useState('');
  const [enriching, setEnriching] = useState(false);
  const [qcardTarget, setQcardTarget] = useState<QCardExportTarget | null>(null);
  const [bookPickerOpen, setBookPickerOpen] = useState(false);
  const [bookPickerQuery, setBookPickerQuery] = useState('');
  const [bookPickerKind, setBookPickerKind] = useState<'all' | 'book' | 'paper'>('all');
  const [bookPickerSubject, setBookPickerSubject] = useState('');
  const [bookPickerOnlySelected, setBookPickerOnlySelected] = useState(false);
  const [showAllSelectedBooks, setShowAllSelectedBooks] = useState(false);
  const [handoutSearch, setHandoutSearch] = useState('');
  const [handoutCycleFilter, setHandoutCycleFilter] = useState<string>('');
  const [deletingHandoutId, setDeletingHandoutId] = useState<number | null>(null);

  const handoutsQ = useQuery<Handout[]>({ queryKey: ['handouts'], queryFn: () => apiGet('/api/handouts') });
  const cyclesQ = useQuery<Cycle[]>({ queryKey: ['cycles'], queryFn: () => apiGet('/api/cycles') });
  const booksQ = useQuery<Book[]>({ queryKey: ['books'], queryFn: () => apiGet('/api/books') });
  const enginesQ = useQuery<EngineInfo[]>({ queryKey: ['engines'], queryFn: () => apiGet('/api/engines') });

  const activeId = id ? Number(id) : handoutsQ.data?.[0]?.id;

  const detailQ = useQuery<Handout>({
    queryKey: ['handout', activeId],
    queryFn: () => apiGet(`/api/handouts/${activeId}`),
    enabled: Boolean(activeId),
  });

  const activeCycle = useMemo(() => {
    const list = cyclesQ.data || [];
    if (cycleId) return list.find((c) => c.id === Number(cycleId)) || list[0];
    if (detailQ.data?.cycle_id) return list.find((c) => c.id === detailQ.data!.cycle_id) || list[0];
    return list[0];
  }, [cyclesQ.data, cycleId, detailQ.data]);

  const books = booksQ.data || [];
  const handout = detailQ.data;

  // 当切换作业周期或教辅列表加载完成时，自动同步该作业对应的一对多教辅列表
  useEffect(() => {
    if (!activeCycle || books.length === 0) return;
    if (syncedCycleRef.current === activeCycle.id) return;
    syncedCycleRef.current = activeCycle.id;
    const validSet = new Set(books.map((b) => b.id));
    const saved = (activeCycle.book_ids || []).filter((bid) => validSet.has(bid));
    if (saved.length > 0) {
      setSelectedBookIds(saved);
      return;
    }
    if (handout && handout.cycle_id === activeCycle.id && (handout.book_ids || []).length > 0) {
      const fromHandout = (handout.book_ids || []).filter((bid) => validSet.has(bid));
      if (fromHandout.length > 0) {
        setSelectedBookIds(fromHandout);
        return;
      }
    }
    const sameSubject = books.filter((b) => b.subject === activeCycle.subject).map((b) => b.id);
    setSelectedBookIds(sameSubject.length > 0 ? sameSubject : books.map((b) => b.id));
  }, [activeCycle, books, handout]);

  // 同步当前讲义的匹配策略与阈值到控制栏
  useEffect(() => {
    if (!handout) return;
    if (handout.match_strategy) setMatchStrategy(handout.match_strategy);
    if (handout.match_threshold !== undefined && handout.match_threshold !== null) {
      setMatchThreshold(Number(handout.match_threshold));
    }
  }, [handout?.id]);

  const boundSearchBookIds = useMemo(() => {
    if (handout?.book_ids && handout.book_ids.length > 0) return handout.book_ids;
    return selectedBookIds;
  }, [handout?.book_ids, selectedBookIds]);

  const searchQ = useQuery<{ total: number; items: BookQuestion[] }>({
    queryKey: ['compose-search', bookQuery, bookFilterId, boundSearchBookIds.join(','), qtypeFilter, searchLimit],
    queryFn: () => {
      const params = new URLSearchParams();
      if (bookQuery.trim()) params.set('q', bookQuery.trim());
      if (bookFilterId === 'bound' && boundSearchBookIds.length > 0) {
        params.set('book_ids', boundSearchBookIds.join(','));
      } else if (bookFilterId && bookFilterId !== 'bound') {
        params.set('book_id', bookFilterId);
      }
      if (qtypeFilter) params.set('qtype', qtypeFilter);
      params.set('limit', String(searchLimit));
      return apiGet(`/api/book-questions?${params.toString()}`);
    },
    enabled: Boolean(searchTargetItem),
  });

  useEffect(() => {
    if (!searchTargetItem && !variantModalItemId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSearchTargetItem(null);
        setVariantModalItemId(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [searchTargetItem, variantModalItemId]);

  const quickKeywords = useMemo(() => {
    if (!searchTargetItem?.wrong_item) return [];
    const kps = searchTargetItem.wrong_item.knowledge_points || [];
    const raw: string[] = [...kps];
    for (const kp of kps) {
      if (kp.length >= 4) raw.push(kp.slice(0, 2));
    }
    const stem = searchTargetItem.wrong_item.stem_text || '';
    const m = stem.match(/[\u4e00-\u9fa5]{2,4}/g) || [];
    for (const w of m) {
      if (!['下列', '有关', '关于', '说法', '错误', '正确', '的是', '我国', '其中'].includes(w)) {
        raw.push(w);
        if (raw.length >= 8) break;
      }
    }
    return Array.from(new Set(raw.filter((x) => x.length >= 2))).slice(0, 7);
  }, [searchTargetItem]);

  const updateCycleBookBinding = async (nextIds: number[]) => {
    setSelectedBookIds(nextIds);
    if (!activeCycle) return;
    try {
      await apiPatch(`/api/cycles/${activeCycle.id}`, { book_ids: nextIds });
      qc.invalidateQueries({ queryKey: ['cycles'] });
    } catch {
      /* ignore silent save errors */
    }
  };

  const toggleBookSelection = (bid: number) => {
    const next = selectedBookIds.includes(bid)
      ? selectedBookIds.filter((x) => x !== bid)
      : [...selectedBookIds, bid];
    updateCycleBookBinding(next);
  };

  const bumpBookPriority = (bid: number) => {
    const idx = selectedBookIds.indexOf(bid);
    if (idx <= 0) return;
    const next = [...selectedBookIds];
    [next[idx - 1], next[idx]] = [next[idx], next[idx - 1]];
    updateCycleBookBinding(next);
  };

  const handleCompose = async () => {
    const cid = activeCycle?.id || 0;
    if (!cid) {
      toast('请先选择收集周期', 'err');
      return;
    }
    setComposing(true);
    try {
      const h = await apiPost<Handout>('/api/handouts/compose', {
        cycle_id: cid,
        ...(focusWrongIds.length > 0 && { wrong_item_ids: focusWrongIds }),
        group_mode: groupMode,
        book_ids: selectedBookIds,
        match_strategy: matchStrategy,
        match_threshold: matchThreshold,
        save_cycle_books: focusWrongIds.length === 0,
      });
      const matchedCount = (h.items || []).filter((x) => x.origin === 'book_match').length;
      toast(
        selectedBookIds.length === 0
          ? '已生成原题重练讲义'
          : `已按 ${selectedBookIds.length} 本教辅完成匹配（命中 ${matchedCount}/${h.items?.length || 0} 组）`,
      );
      qc.invalidateQueries({ queryKey: ['handouts'] });
      qc.invalidateQueries({ queryKey: ['cycles'] });
      navigate(`/handouts/${h.id}`);
    } finally {
      setComposing(false);
    }
  };

  const handleRematch = async () => {
    if (!handout) return;
    setRematching(true);
    try {
      const h = await apiPost<Handout>(`/api/handouts/${handout.id}/rematch`, {
        book_ids: selectedBookIds,
        match_strategy: matchStrategy,
        match_threshold: matchThreshold,
        preserve_manual: preserveManual,
        save_cycle_books: true,
      });
      const matchedCount = (h.items || []).filter((x) => x.origin === 'book_match').length;
      toast(
        selectedBookIds.length === 0
          ? '已按无教辅模式重配为原题重练'
          : `重新匹配完成（${selectedBookIds.length} 本教辅 · 命中 ${matchedCount}/${h.items?.length || 0} 组）`,
      );
      await qc.invalidateQueries({ queryKey: ['handout', activeId] });
      qc.invalidateQueries({ queryKey: ['handouts'] });
      qc.invalidateQueries({ queryKey: ['cycles'] });
    } finally {
      setRematching(false);
    }
  };

  const patchItem = async (iid: number, body: Record<string, unknown>) => {
    const updated = await apiPatch<HandoutItem>(`/api/handout-items/${iid}`, body);
    await qc.invalidateQueries({ queryKey: ['handout', activeId] });
    return updated;
  };

  const handleGenerateAiVariant = async (it: HandoutItem) => {
    setGeneratingVariantId(it.id);
    setTimeout(() => qc.invalidateQueries({ queryKey: ['telemetry-summary'] }), 250);
    try {
      // apply: false 先入历史表并弹出对比预览，由老师决定是否替换当前讲义题
      const res = await patchItem(it.id, { action: 'ai_variant', apply: false });
      await qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
      const newVid = res.generated_variant?.id ?? res.ai_variants?.[0]?.id ?? null;
      setVariantModalItemId(it.id);
      setSelectedVariantId(newVid);
      toast('已生成 AI 变式并存入历史记录，请预览后选择是否替换');
    } finally {
      setGeneratingVariantId(null);
    }
  };

  const moveItem = async (idx: number, dir: -1 | 1) => {
    const items = detailQ.data?.items || [];
    const target = idx + dir;
    if (target < 0 || target >= items.length) return;
    const ids = items.map((i) => i.id);
    [ids[idx], ids[target]] = [ids[target], ids[idx]];
    await apiPost(`/api/handouts/${activeId}/reorder`, { item_ids: ids });
    qc.invalidateQueries({ queryKey: ['handout', activeId] });
  };

  const selectedQuestionTotal = books
    .filter((b) => selectedBookIds.includes(b.id))
    .reduce((sum, b) => sum + (b.question_count || 0), 0);

  const selectedBookList = useMemo(() => {
    const map = new Map(books.map((b) => [b.id, b]));
    return selectedBookIds.map((bid) => map.get(bid)).filter((b): b is Book => Boolean(b));
  }, [books, selectedBookIds]);

  const bookSubjects = useMemo(
    () => Array.from(new Set(books.map((b) => b.subject).filter(Boolean))),
    [books],
  );

  const filteredBooks = useMemo(() => {
    const q = bookPickerQuery.trim().toLowerCase();
    return books.filter((b) => {
      if (bookPickerKind !== 'all' && (b.kind || 'book') !== bookPickerKind) return false;
      if (bookPickerSubject && b.subject !== bookPickerSubject) return false;
      if (bookPickerOnlySelected && !selectedBookIds.includes(b.id)) return false;
      if (q) {
        const hay = `${b.title} ${shortenBookTitle(b.title)} ${b.subject} ${b.grade} ${b.edition}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [books, bookPickerKind, bookPickerSubject, bookPickerOnlySelected, bookPickerQuery, selectedBookIds]);

  const filteredHandouts = useMemo(() => {
    const list = handoutsQ.data || [];
    const q = handoutSearch.trim().toLowerCase();
    return list.filter((h) => {
      if (handoutCycleFilter === 'current' && activeCycle && h.cycle_id !== activeCycle.id) return false;
      if (handoutCycleFilter && handoutCycleFilter !== 'current' && String(h.cycle_id || '') !== handoutCycleFilter) {
        return false;
      }
      if (q) {
        const booksText = (h.books || []).map((b) => `${b.title} ${shortenBookTitle(b.title)}`).join(' ');
        const hay = `#${h.id} ${h.id} ${h.title} ${h.subtitle || ''} ${h.cycle_title || ''} ${booksText}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [handoutsQ.data, handoutSearch, handoutCycleFilter, activeCycle]);

  const handleDeleteHandout = async (h: Handout) => {
    if (deletingHandoutId === h.id) return;
    setDeletingHandoutId(h.id);
    try {
      await apiDelete(`/api/handouts/${h.id}`);
      const remaining = (handoutsQ.data || []).filter((item) => item.id !== h.id);
      qc.removeQueries({ queryKey: ['handout', h.id] });
      await qc.invalidateQueries({ queryKey: ['handouts'] });
      if (activeId === h.id) {
        if (remaining.length > 0) {
          navigate(`/handouts/${remaining[0].id}`, { replace: true });
        } else {
          navigate('/handouts', { replace: true });
        }
      }
      toast(`已删除讲义 #${h.id}`);
    } finally {
      setDeletingHandoutId(null);
    }
  };

  const strategyLabelMap: Record<string, string> = {
    best: '综合最优',
    priority: '按顺位优先',
    balanced: '多本均衡',
  };

  return (
    <div className="space-y-4">
      <div className="card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-amber-400 via-orange-500 to-pink-500 flex items-center justify-center shadow-[0_6px_16px_rgba(245,158,11,0.3)] shrink-0">
              <FileSpreadsheet className="w-6 h-6 text-white" />
            </div>
            <div>
              <h1 className="text-lg font-extrabold flex items-center gap-2">
                搜题组合与上课讲义排版
                <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-amber-100 text-amber-800">
                  一对多教辅匹配
                </span>
              </h1>
              <p className="text-xs text-ink-muted mt-0.5">
                为本次作业绑定 1~多本教辅并选择匹配机制 → 自动匹配同类变式题 → 导出 A4 讲义 HTML / .gddoc.md
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              value={activeCycle?.id || ''}
              onChange={(e) => {
                syncedCycleRef.current = null;
                setCycleId(e.target.value);
                if (focusWrongIds.length > 0) setParams({});
              }}
              className="input w-auto text-xs"
            >
              {(cyclesQ.data || []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.class_name} · {c.title}
                </option>
              ))}
            </select>
            <select value={groupMode} onChange={(e) => setGroupMode(e.target.value as 'by_knowledge' | 'by_student' | 'flat')} className="input w-auto text-xs">
              <option value="by_knowledge">按知识点分组</option>
              <option value="by_student">按学生分组</option>
              <option value="flat">顺序排练</option>
            </select>
            <button disabled={composing} onClick={handleCompose} className="btn btn-primary text-xs">
              <Sparkles className={`w-3.5 h-3.5 ${composing ? 'animate-spin' : ''}`} />
              {composing ? '匹配生成中…' : '按所选教辅生成新讲义'}
            </button>
          </div>
        </div>

        {focusWrongIds.length > 0 && (
          <div className="flex flex-wrap items-center gap-3 rounded-2xl bg-violet-50 text-violet-900 border border-violet-200 px-3 py-2 text-sm">
            <span>只为从知识星云选的 {focusWrongIds.length} 道错题配题，点“按所选教辅生成新讲义”开始。</span>
            <button type="button" onClick={() => setParams({})} className="font-semibold underline underline-offset-2">
              改为整个周期
            </button>
          </div>
        )}

        {/* 作业 <-> 教辅 一对多对应与匹配机制设置 */}
        <div className="rounded-2xl bg-subtle/80 border border-border-light p-3 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-extrabold text-ink-primary flex items-center gap-1.5">
                <SlidersHorizontal className="w-3.5 h-3.5 text-brand" />
                作业对应教辅（支持 1 对多选）
              </span>
              <span className="px-2 py-0.5 rounded-full bg-blue-50 text-brand font-bold text-[11px]">
                已选 {selectedBookList.length}/{books.length} 本 · 共 {selectedQuestionTotal} 题
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <button
                type="button"
                onClick={() => setBookPickerOpen((v) => !v)}
                className={`px-2.5 py-1 rounded-lg border font-semibold flex items-center gap-1 transition ${
                  bookPickerOpen
                    ? 'bg-brand text-white border-brand'
                    : 'bg-white border-brand/40 text-brand hover:bg-blue-50'
                }`}
              >
                <Search className="w-3 h-3" />
                {bookPickerOpen ? '收起教辅库' : `筛选/选择教辅 (${books.length})`}
                {bookPickerOpen ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
              </button>
              {activeCycle?.subject && (
                <button
                  type="button"
                  onClick={() =>
                    updateCycleBookBinding(
                      books.filter((b) => b.subject === activeCycle.subject).map((b) => b.id),
                    )
                  }
                  className="px-2 py-1 rounded-lg bg-white border border-border-light hover:border-brand font-semibold"
                >
                  只选同科 ({activeCycle.subject})
                </button>
              )}
              <button
                type="button"
                onClick={() => updateCycleBookBinding(books.map((b) => b.id))}
                className="px-2 py-1 rounded-lg bg-white border border-border-light hover:border-brand font-semibold"
              >
                全选
              </button>
              {selectedBookList.length > 0 && (
                <button
                  type="button"
                  onClick={() => updateCycleBookBinding([])}
                  className="px-2 py-1 rounded-lg bg-white border border-border-light hover:border-rose-300 text-ink-secondary font-semibold"
                >
                  清空
                </button>
              )}
            </div>
          </div>

          {/* 已选教辅精简展示条（仅显示已选，避免教辅过多撑爆页面） */}
          {books.length === 0 ? (
            <div className="text-xs text-ink-muted py-1">
              当前暂无已上传教辅，请先去「教辅与试卷」上传并拆解至少一本教辅 PDF。
            </div>
          ) : selectedBookList.length === 0 ? (
            <div className="flex flex-wrap items-center gap-2 text-xs text-ink-muted bg-white/60 border border-dashed border-border-light rounded-xl px-3 py-2">
              <span>当前未绑定教辅（生成讲义时将使用原错题重练）。</span>
              <button
                type="button"
                onClick={() => setBookPickerOpen(true)}
                className="text-brand font-semibold hover:underline"
              >
                点击选择教辅/试卷
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              {(showAllSelectedBooks ? selectedBookList : selectedBookList.slice(0, 6)).map((b, orderIdx) => (
                <div
                  key={b.id}
                  title={`${b.title}（${b.kind === 'paper' ? '试卷' : '教辅'} · ${b.subject} · ${b.question_count}题）`}
                  className="max-w-full pl-2 pr-1.5 py-1 rounded-xl bg-white border border-brand/60 ring-1 ring-blue-100 text-xs flex items-center gap-1.5 shadow-sm"
                >
                  {matchStrategy === 'priority' ? (
                    <span className="w-4 h-4 rounded bg-brand text-white text-[10px] font-bold flex items-center justify-center shrink-0">
                      {orderIdx + 1}
                    </span>
                  ) : (
                    <span
                      className={`px-1 py-0.2 rounded text-[10px] font-bold shrink-0 ${
                        b.kind === 'paper' ? 'bg-amber-50 text-amber-700' : 'bg-blue-50 text-brand'
                      }`}
                    >
                      {b.kind === 'paper' ? '卷' : '辅'}
                    </span>
                  )}
                  <span className="font-semibold text-ink-primary truncate max-w-[200px] sm:max-w-[240px]">
                    {shortenBookTitle(b.title)}
                  </span>
                  <span className="text-[11px] text-ink-muted shrink-0">{b.question_count}题</span>
                  {matchStrategy === 'priority' && orderIdx > 0 && (
                    <button
                      type="button"
                      title="提高该教辅匹配优先级"
                      onClick={() => bumpBookPriority(b.id)}
                      className="p-0.5 rounded hover:bg-blue-50 text-brand shrink-0"
                    >
                      <ArrowLeft className="w-3 h-3" />
                    </button>
                  )}
                  <button
                    type="button"
                    title={`取消绑定「${b.title}」`}
                    onClick={() => toggleBookSelection(b.id)}
                    className="p-0.5 rounded-md text-ink-muted hover:text-rose-600 hover:bg-rose-50 transition shrink-0"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </div>
              ))}
              {selectedBookList.length > 6 && (
                <button
                  type="button"
                  onClick={() => setShowAllSelectedBooks((v) => !v)}
                  className="px-2.5 py-1 rounded-xl bg-white border border-border-light text-[11px] font-semibold text-brand hover:border-brand"
                >
                  {showAllSelectedBooks ? '收起多余项' : `+${selectedBookList.length - 6} 本更多`}
                </button>
              )}
            </div>
          )}

          {/* 可搜索/筛选的教辅库折叠面板 */}
          {bookPickerOpen && books.length > 0 && (
            <div className="rounded-xl bg-white border border-border-light p-2.5 space-y-2 shadow-sm">
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative flex-1 min-w-[180px]">
                  <Search className="w-3.5 h-3.5 text-ink-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    value={bookPickerQuery}
                    onChange={(e) => setBookPickerQuery(e.target.value)}
                    placeholder="搜索教辅或试卷名称、学科、年级…"
                    className="input pl-8 pr-7 py-1 text-xs w-full"
                  />
                  {bookPickerQuery && (
                    <button
                      type="button"
                      onClick={() => setBookPickerQuery('')}
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>

                <div className="flex items-center rounded-lg border border-border-light bg-subtle p-0.5 text-[11px]">
                  {(
                    [
                      ['all', '全部'],
                      ['book', '教辅'],
                      ['paper', '试卷'],
                    ] as const
                  ).map(([val, label]) => (
                    <button
                      key={val}
                      type="button"
                      onClick={() => setBookPickerKind(val)}
                      className={`px-2 py-0.5 rounded-md font-semibold transition ${
                        bookPickerKind === val ? 'bg-white text-brand shadow-sm' : 'text-ink-secondary hover:text-ink-primary'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>

                {bookSubjects.length > 1 && (
                  <select
                    value={bookPickerSubject}
                    onChange={(e) => setBookPickerSubject(e.target.value)}
                    className="input w-auto py-1 text-xs"
                  >
                    <option value="">全部学科</option>
                    {bookSubjects.map((sub) => (
                      <option key={sub} value={sub}>
                        {sub}
                      </option>
                    ))}
                  </select>
                )}

                <label className="flex items-center gap-1 text-[11px] text-ink-secondary cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={bookPickerOnlySelected}
                    onChange={(e) => setBookPickerOnlySelected(e.target.checked)}
                    className="rounded border-slate-300 text-brand focus:ring-brand"
                  />
                  仅看已选
                </label>

                <span className="text-[11px] text-ink-muted ml-auto">
                  显示 {filteredBooks.length}/{books.length} 本
                </span>
                {(bookPickerQuery || bookPickerKind !== 'all' || bookPickerSubject) && filteredBooks.length > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      const merged = Array.from(new Set([...selectedBookIds, ...filteredBooks.map((b) => b.id)]));
                      updateCycleBookBinding(merged);
                    }}
                    className="px-2 py-0.5 rounded-lg bg-blue-50 text-brand text-[11px] font-semibold hover:bg-blue-100"
                  >
                    勾选这 {filteredBooks.length} 本
                  </button>
                )}
              </div>

              {filteredBooks.length === 0 ? (
                <div className="text-center text-xs text-ink-muted py-5">
                  未找到匹配的教辅或试卷，
                  <button
                    type="button"
                    onClick={() => {
                      setBookPickerQuery('');
                      setBookPickerKind('all');
                      setBookPickerSubject('');
                      setBookPickerOnlySelected(false);
                    }}
                    className="text-brand font-semibold hover:underline ml-1"
                  >
                    重置筛选
                  </button>
                </div>
              ) : (
                <div className="max-h-56 overflow-y-auto pr-1 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-1.5">
                  {filteredBooks.map((b) => {
                    const orderIdx = selectedBookIds.indexOf(b.id);
                    const selected = orderIdx !== -1;
                    return (
                      <div
                        key={b.id}
                        title={b.title}
                        onClick={() => toggleBookSelection(b.id)}
                        className={`px-2.5 py-2 rounded-xl border text-xs cursor-pointer transition flex items-center gap-2 select-none min-w-0 ${
                          selected
                            ? 'bg-blue-50/50 border-brand text-ink-primary shadow-sm'
                            : 'bg-subtle/40 border-border-light text-ink-secondary hover:bg-white hover:border-slate-300'
                        }`}
                      >
                        <span
                          className={`w-4 h-4 rounded flex items-center justify-center border text-[10px] font-bold shrink-0 ${
                            selected ? 'bg-brand border-brand text-white' : 'bg-white border-slate-300'
                          }`}
                        >
                          {selected ? (matchStrategy === 'priority' ? orderIdx + 1 : <Check className="w-3 h-3" />) : ''}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="font-semibold text-ink-primary truncate">{shortenBookTitle(b.title, 26)}</div>
                          <div className="text-[11px] text-ink-muted flex items-center gap-1.5 mt-0.5">
                            <span
                              className={`px-1 rounded text-[10px] font-semibold ${
                                b.kind === 'paper' ? 'bg-amber-50 text-amber-700' : 'bg-slate-100 text-ink-secondary'
                              }`}
                            >
                              {b.kind === 'paper' ? '试卷' : '教辅'}
                            </span>
                            <span>{b.subject}</span>
                            <span>·</span>
                            <span>{b.question_count}题</span>
                            {b.question_count === 0 && (
                              <span className="px-1 rounded bg-amber-50 text-amber-700 text-[10px] font-semibold">
                                待拆题
                              </span>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          <div className="pt-1 border-t border-border-light/70 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-ink-secondary">匹配机制：</span>
              <select
                value={matchStrategy}
                onChange={(e) => setMatchStrategy(e.target.value as 'best' | 'priority' | 'balanced')}
                className="input w-auto text-xs py-1"
              >
                <option value="best">综合最优匹配（多本选最高分）</option>
                <option value="priority">按勾选顺位优先（先主书再辅书）</option>
                <option value="balanced">多本均衡轮配（分散命中各书）</option>
              </select>
              <select
                value={String(matchThreshold)}
                onChange={(e) => setMatchThreshold(Number(e.target.value))}
                className="input w-auto text-xs py-1"
              >
                <option value="0.15">宽松阈值 ≥15%（优先配出题）</option>
                <option value="0.3">标准阈值 ≥30%（默认推荐）</option>
                <option value="0.45">精准阈值 ≥45%（高相似才配）</option>
              </select>
            </div>

            {handout && (
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-1.5 text-[11px] text-ink-secondary cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={preserveManual}
                    onChange={(e) => setPreserveManual(e.target.checked)}
                    className="rounded border-slate-300 text-brand focus:ring-brand"
                  />
                  保留手动搜题/AI变式
                </label>
                <button
                  disabled={rematching}
                  onClick={handleRematch}
                  className="btn btn-soft text-xs py-1 px-3"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${rematching ? 'animate-spin' : ''}`} />
                  {rematching ? '重新匹配中…' : '按以上教辅与机制重配当前讲义'}
                </button>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 已有讲义列表切换（支持搜索、周期筛选与清晰删除） */}
      {handoutsQ.data && handoutsQ.data.length > 0 && (
        <div className="card p-3 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs">
              <span className="font-extrabold text-ink-primary">已生成讲义</span>
              <span className="px-2 py-0.5 rounded-full bg-slate-100 text-ink-secondary font-bold text-[11px]">
                {filteredHandouts.length === handoutsQ.data.length
                  ? `共 ${handoutsQ.data.length} 份`
                  : `筛选 ${filteredHandouts.length}/${handoutsQ.data.length} 份`}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-ink-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  value={handoutSearch}
                  onChange={(e) => setHandoutSearch(e.target.value)}
                  placeholder="搜索讲义标题、#编号、教辅…"
                  className="input pl-8 pr-7 py-1 text-xs w-52 sm:w-60"
                />
                {handoutSearch && (
                  <button
                    type="button"
                    onClick={() => setHandoutSearch('')}
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              <select
                value={handoutCycleFilter}
                onChange={(e) => setHandoutCycleFilter(e.target.value)}
                className="input w-auto py-1 text-xs"
              >
                <option value="">全部收集周期</option>
                {activeCycle && <option value="current">仅看当前周期（{activeCycle.title}）</option>}
                {(cyclesQ.data || []).map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.class_name} · {c.title}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {filteredHandouts.length === 0 ? (
            <div className="text-xs text-ink-muted py-2 text-center">
              没有符合筛选条件的讲义，
              <button
                type="button"
                onClick={() => {
                  setHandoutSearch('');
                  setHandoutCycleFilter('');
                }}
                className="text-brand font-semibold hover:underline ml-1"
              >
                显示全部
              </button>
            </div>
          ) : (
            <div className="flex gap-2 overflow-x-auto pb-1">
              {filteredHandouts.map((h) => {
                const isActive = activeId === h.id;
                const isDeleting = deletingHandoutId === h.id;
                const timeLabel = formatShortTime(h.created_at);
                return (
                  <div
                    key={h.id}
                    onClick={() => navigate(`/handouts/${h.id}`)}
                    title={`${h.title} (#${h.id} · ${h.item_count}组${timeLabel ? ` · ${timeLabel}` : ''})`}
                    className={`pl-2.5 pr-1.5 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer flex items-center gap-1.5 whitespace-nowrap transition shrink-0 ${
                      isActive
                        ? 'bg-brand text-white border-brand shadow-sm'
                        : 'bg-subtle/60 border-border-light text-ink-secondary hover:bg-white hover:border-slate-300'
                    }`}
                  >
                    <span
                      className={`px-1.5 py-0.2 rounded-md text-[10px] font-bold ${
                        isActive ? 'bg-white/20 text-white' : 'bg-white text-ink-muted border border-border-light'
                      }`}
                    >
                      #{h.id}
                    </span>
                    <span className="max-w-[180px] truncate">{h.title}</span>
                    <span className={`text-[11px] ${isActive ? 'text-white/85' : 'text-ink-muted'}`}>
                      ({h.item_count}组{timeLabel ? ` · ${timeLabel}` : ''})
                    </span>
                    <button
                      type="button"
                      disabled={isDeleting}
                      title={`删除讲义 #${h.id}`}
                      aria-label={`删除讲义 #${h.id}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        e.preventDefault();
                        handleDeleteHandout(h);
                      }}
                      className={`ml-0.5 p-1 rounded-lg transition shrink-0 ${
                        isActive
                          ? 'text-white/80 hover:text-white hover:bg-white/20'
                          : 'text-ink-muted hover:text-rose-600 hover:bg-rose-50'
                      } ${isDeleting ? 'opacity-40 cursor-wait' : ''}`}
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* 当前讲义编辑与导出 */}
      {handout && (
        <div className="space-y-3">
          <div className="card p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <div className="font-extrabold text-base">{handout.title}</div>
                <div className="text-xs text-ink-muted flex flex-wrap items-center gap-1.5">
                  <span>{handout.subtitle}</span>
                  {(handout.books || []).length > 0 && (
                    <span
                      title={handout.books!.map((b) => b.title).join('、')}
                      className="px-2 py-0.5 rounded-full bg-blue-50 text-brand font-semibold text-[11px] max-w-[360px] truncate"
                    >
                      对应教辅：{handout.books!.map((b) => shortenBookTitle(b.title, 18)).join('、')}
                    </span>
                  )}
                  <span className="px-2 py-0.5 rounded-full bg-slate-100 text-ink-secondary font-semibold text-[11px]">
                    {strategyLabelMap[handout.match_strategy || 'best'] || '综合最优'}
                    {handout.match_threshold != null ? ` · ≥${Math.round(handout.match_threshold * 100)}%` : ''}
                  </span>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <a
                  href={`/api/handouts/${handout.id}/export.html?teacher=0`}
                  target="_blank"
                  rel="noreferrer"
                  className="btn btn-outline text-xs"
                >
                  <ExternalLink className="w-3.5 h-3.5" /> 学生上课版 HTML
                </a>
                <a
                  href={`/api/handouts/${handout.id}/export.html?teacher=1`}
                  target="_blank"
                  rel="noreferrer"
                  className="btn btn-soft text-xs"
                >
                  <ExternalLink className="w-3.5 h-3.5" /> 教师讲解版 HTML
                </a>
                <a
                  href={`/api/handouts/${handout.id}/export.gddoc.md`}
                  className="btn btn-primary text-xs"
                >
                  <Download className="w-3.5 h-3.5" /> 导出 .gddoc.md（讲义编辑器）
                </a>
                <button
                  onClick={() =>
                    setQcardTarget({
                      title: `${handout.title} · 题卡`,
                      source_type: 'handout',
                      handout_id: handout.id,
                      handout_scope: 'wrong_and_variants',
                    })
                  }
                  className="btn bg-indigo-600 hover:bg-indigo-700 text-white text-xs"
                >
                  <FileCode2 className="w-3.5 h-3.5" /> 导出题卡 (.qcards / .json)
                </button>
              </div>
            </div>

            {/* 错题分析报告 + 出卷/命题者视角报告（融合 local skills） */}
            <div className="pt-3 border-t border-border-light flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <a
                  href={`/api/handouts/${handout.id}/mistake-report.html`}
                  target="_blank"
                  rel="noreferrer"
                  className="btn bg-amber-50 hover:bg-amber-100 text-amber-900 border border-amber-200 text-xs"
                >
                  <BarChart3 className="w-3.5 h-3.5" /> 错题分析报告（含图谱）
                </a>
                <a
                  href={`/api/handouts/${handout.id}/exam-report.html`}
                  target="_blank"
                  rel="noreferrer"
                  className="btn bg-indigo-50 hover:bg-indigo-100 text-indigo-900 border border-indigo-200 text-xs"
                >
                  <FileText className="w-3.5 h-3.5" /> 排版的出题报告（命题者说）
                </a>
                {handout.setter_report_json && (
                  <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-[11px] font-semibold">
                    已生成 AI 命题者剖析
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={reportEngine}
                  onChange={(e) => setReportEngine(e.target.value)}
                  className="input w-auto text-xs py-1.5"
                >
                  <option value="">剖析引擎：默认</option>
                  {enginesQ.data?.map((e) => (
                    <option key={e.name} value={e.name}>
                      {e.label}
                    </option>
                  ))}
                </select>
                <button
                  disabled={enriching}
                  onClick={async () => {
                    setEnriching(true);
                    setTimeout(() => qc.invalidateQueries({ queryKey: ['telemetry-summary'] }), 250);
                    try {
                      const res = await apiPost<{ count: number; model: string }>(
                        `/api/handouts/${handout.id}/exam-report/enrich`,
                        { engine: reportEngine || undefined },
                      );
                      toast(`已用 ${res.model} 生成 ${res.count} 题的《命题者说》深度剖析`);
                      qc.invalidateQueries({ queryKey: ['handout', activeId] });
                      qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
                    } finally {
                      setEnriching(false);
                    }
                  }}
                  className="btn btn-soft text-xs py-1.5"
                >
                  <Wand2 className={`w-3.5 h-3.5 ${enriching ? 'animate-spin' : ''}`} />
                  {enriching ? '正在生成命题剖析…' : 'AI 深度生成命题者剖析'}
                </button>
              </div>
            </div>
          </div>

          {(handout.items || []).map((it, idx) => (
            <div key={it.id} className={`card p-4 space-y-3 ${!it.included ? 'opacity-50' : ''}`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                  <span className="font-extrabold text-ink-primary">第 {idx + 1} 组</span>
                  {it.wrong_item?.student_name && (
                    <span className="px-2 py-0.5 rounded-full bg-slate-100 text-ink-secondary font-semibold">
                      {it.wrong_item.student_name}
                    </span>
                  )}
                  {(it.wrong_item?.knowledge_points || []).map((kp) => (
                    <span key={kp} className="px-2 py-0.5 rounded-full bg-blue-50 text-brand font-semibold">
                      {kp}
                    </span>
                  ))}
                  {(it.wrong_item?.error_tags || []).map((t) => (
                    <span key={t} className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 font-semibold">
                      {t}
                    </span>
                  ))}
                </div>
                <div className="flex items-center gap-1">
                  <button onClick={() => moveItem(idx, -1)} className="btn btn-outline text-xs p-1.5">
                    <ArrowUp className="w-3.5 h-3.5" />
                  </button>
                  <button onClick={() => moveItem(idx, 1)} className="btn btn-outline text-xs p-1.5">
                    <ArrowDown className="w-3.5 h-3.5" />
                  </button>
                  <button
                    onClick={() => patchItem(it.id, { action: 'toggle' })}
                    className="btn btn-outline text-xs py-1 px-2.5"
                  >
                    {it.included ? '移出本卷' : '恢复纳入'}
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                {/* 左：原错题与错因 */}
                <div className="rounded-xl bg-subtle border border-border-light p-3 space-y-1.5">
                  <div className="text-xs font-bold text-rose-700">原错题 & 错因诊断</div>
                  <div className="text-sm text-ink-primary">
                    <MathText text={it.wrong_item?.stem_text || ''} />
                  </div>
                  {it.wrong_item?.error_analysis && (
                    <div className="text-xs text-amber-900 bg-amber-50 rounded-lg p-2">
                      <b>主观错因：</b>
                      <MathText text={it.wrong_item.error_analysis} />
                    </div>
                  )}
                </div>

                {/* 右：匹配的变式题 */}
                <div className="rounded-xl bg-blue-50/40 border border-blue-200/70 p-3 space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-bold text-brand">
                      {it.origin === 'ai_variant'
                        ? 'AI 举一反三变式（需复核）'
                        : it.origin === 'original_only'
                        ? '原错题重练'
                        : `${it.origin === 'manual_search' ? '手动替换' : '教辅匹配'}：${it.book_question?.book_title || ''} P${it.book_question?.pdf_page || '?'}`}
                    </span>
                    <span className="text-[11px] text-ink-muted">{it.match_reason}</span>
                  </div>

                  {it.origin === 'ai_variant' ? (
                    <div className="space-y-2">
                      <div className="text-sm text-ink-primary">
                        <MathText text={it.custom_stem} />
                      </div>
                      {it.custom_options && it.custom_options.length > 0 && (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-1 text-xs text-ink-secondary">
                          {it.custom_options.map((opt, oi) => (
                            <div key={oi}>
                              <MathText text={opt} />
                            </div>
                          ))}
                        </div>
                      )}
                      {(it.custom_answer || it.custom_analysis) && (
                        <div className="rounded-lg bg-white/90 border border-blue-100 p-2 text-xs space-y-1 text-ink-secondary">
                          {it.custom_answer && (
                            <div>
                              <b className="text-emerald-700">答案：</b>
                              <MathText text={it.custom_answer} />
                            </div>
                          )}
                          {it.custom_analysis && (
                            <div>
                              <b className="text-brand">解析：</b>
                              <MathText text={it.custom_analysis} />
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  ) : it.origin === 'original_only' ? (
                    <div className="text-sm text-ink-secondary">将直接使用左侧原错题作为重练题。</div>
                  ) : (
                    <>
                      <div className="text-sm text-ink-primary">
                        <MathText text={it.book_question?.stem_text || ''} />
                      </div>
                      {it.book_question?.crop_url && (
                        <img
                          src={it.book_question.crop_url}
                          alt="匹配教辅题"
                          className="max-h-36 rounded-lg border bg-white object-contain"
                        />
                      )}
                    </>
                  )}

                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {it.candidates.length > 0 && (
                      <button
                        onClick={() => patchItem(it.id, { action: 'swap' })}
                        className="btn btn-outline text-xs py-1 px-2.5"
                      >
                        <RefreshCw className="w-3 h-3" />{' '}
                        {it.origin === 'original_only'
                          ? `选用候选 (${it.candidates.length})`
                          : `换一个候选 (${it.candidates.length})`}
                      </button>
                    )}
                    <button
                      onClick={() => {
                        setSearchTargetItem(it);
                        setBookQuery(it.wrong_item?.knowledge_points?.[0] || '');
                        setBookFilterId(boundSearchBookIds.length > 0 ? 'bound' : '');
                        setQtypeFilter('');
                        setSearchLimit(30);
                        setExpandedAnswerIds({});
                      }}
                      className="btn btn-soft text-xs py-1 px-2.5"
                    >
                      <Search className="w-3 h-3" /> 教辅搜题替换
                    </button>
                    <button
                      disabled={generatingVariantId === it.id}
                      onClick={() => handleGenerateAiVariant(it)}
                      className="btn btn-outline text-xs py-1 px-2.5"
                    >
                      <Sparkles className={`w-3 h-3 ${generatingVariantId === it.id ? 'animate-spin' : ''}`} />
                      {generatingVariantId === it.id ? '生成变式中…' : 'AI 变式'}
                    </button>
                    {(it.ai_variants?.length || 0) > 0 && (
                      <button
                        onClick={() => {
                          setVariantModalItemId(it.id);
                          setSelectedVariantId(it.ai_variants![0].id);
                        }}
                        className="btn bg-violet-50 hover:bg-violet-100 text-violet-800 border border-violet-200 text-xs py-1 px-2.5"
                      >
                        <History className="w-3 h-3" /> 变式历史 ({it.ai_variants!.length})
                      </button>
                    )}
                    <button
                      onClick={() => patchItem(it.id, { action: 'original_only' })}
                      className="btn btn-outline text-xs py-1 px-2.5"
                    >
                      原题重练
                    </button>
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* AI 变式预览对比 & 历史生成记录弹窗 */}
      {(() => {
        const vItem = (handout?.items || []).find((x) => x.id === variantModalItemId) || null;
        if (!vItem) return null;
        const variants = vItem.ai_variants || [];
        const activeVar = variants.find((v) => v.id === selectedVariantId) || variants[0] || null;
        const isCurrentlyApplied =
          vItem.origin === 'ai_variant' &&
          activeVar &&
          vItem.custom_stem.trim() === activeVar.stem_text.trim();

        return (
          <div
            onClick={() => setVariantModalItemId(null)}
            className="fixed inset-0 z-40 bg-slate-900/55 backdrop-blur-[2px] flex items-center justify-center p-4"
          >
            <div
              onClick={(e) => e.stopPropagation()}
              className="card p-4 sm:p-5 max-w-4xl w-full max-h-[88vh] flex flex-col gap-3 shadow-2xl"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <Sparkles className="w-4 h-4 text-violet-600 shrink-0" />
                  <span className="font-extrabold text-sm sm:text-base truncate">
                    AI 举一反三变式 · 预览与历史记录
                  </span>
                  <span className="px-2 py-0.5 rounded-full bg-violet-50 text-violet-700 text-[11px] font-bold shrink-0">
                    共留存 {variants.length} 版
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    disabled={generatingVariantId === vItem.id}
                    onClick={() => handleGenerateAiVariant(vItem)}
                    className="btn btn-soft text-xs py-1 px-2.5"
                  >
                    <Sparkles className={`w-3.5 h-3.5 ${generatingVariantId === vItem.id ? 'animate-spin' : ''}`} />
                    {generatingVariantId === vItem.id ? '生成中…' : '再生成一版'}
                  </button>
                  <button onClick={() => setVariantModalItemId(null)} className="btn btn-outline text-xs py-1 px-2.5">
                    <X className="w-3.5 h-3.5" /> 关闭
                  </button>
                </div>
              </div>

              {/* 原错题对照条 */}
              {vItem.wrong_item && (
                <div className="rounded-xl bg-rose-50/70 border border-rose-200/70 px-3 py-2 text-xs text-ink-primary">
                  <span className="font-bold text-rose-700 mr-1.5">原错题：</span>
                  <span className="text-ink-secondary">
                    <MathText text={vItem.wrong_item.stem_text} />
                  </span>
                </div>
              )}

              <div className="grid grid-cols-1 md:grid-cols-12 gap-3 flex-1 min-h-[280px] overflow-hidden">
                {/* 左侧：历史生成版本列表（永久保留，切题不丢） */}
                <div className="md:col-span-4 border border-border-light rounded-xl bg-subtle/60 p-2 overflow-y-auto space-y-1.5">
                  <div className="text-[11px] font-bold text-ink-muted px-1 pb-1">
                    历史生成记录（换教辅/原题后仍保留）
                  </div>
                  {variants.length === 0 ? (
                    <div className="text-xs text-ink-muted p-4 text-center">暂无生成记录</div>
                  ) : (
                    variants.map((v, vi) => {
                      const selected = activeVar?.id === v.id;
                      const applied =
                        vItem.origin === 'ai_variant' && vItem.custom_stem.trim() === v.stem_text.trim();
                      return (
                        <div
                          key={v.id}
                          onClick={() => setSelectedVariantId(v.id)}
                          className={`p-2.5 rounded-xl border cursor-pointer transition space-y-1 ${
                            selected
                              ? 'bg-white border-violet-400 shadow-sm'
                              : 'bg-white/60 border-border-light hover:bg-white'
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1 text-[11px]">
                            <span className="font-bold text-violet-700">
                              第 {variants.length - vi} 版 · {v.model_name || v.engine}
                            </span>
                            <div className="flex items-center gap-1">
                              {applied && (
                                <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-800 text-[10px] font-bold">
                                  当前使用
                                </span>
                              )}
                              <button
                                title="删除此条记录"
                                onClick={async (e) => {
                                  e.stopPropagation();
                                  await apiDelete(`/api/ai-variants/${v.id}`);
                                  await qc.invalidateQueries({ queryKey: ['handout', activeId] });
                                  if (selectedVariantId === v.id) setSelectedVariantId(null);
                                  toast('已删除该条变式历史记录');
                                }}
                                className="text-ink-muted hover:text-rose-600 p-0.5"
                              >
                                <Trash2 className="w-3 h-3" />
                              </button>
                            </div>
                          </div>
                          <div className="text-xs text-ink-primary line-clamp-2">{v.stem_text}</div>
                          <div className="text-[10px] text-ink-muted">{(v.created_at || '').replace('T', ' ').slice(0, 19)}</div>
                        </div>
                      );
                    })
                  )}
                </div>

                {/* 右侧：当前选中 AI 变式完整详情 + 是否替换操作 */}
                <div className="md:col-span-8 border border-border-light rounded-xl bg-white p-4 flex flex-col justify-between gap-3 overflow-y-auto">
                  {activeVar ? (
                    <>
                      <div className="space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-border-light">
                          <div className="text-xs font-bold text-violet-700">
                            模型：{activeVar.model_name || activeVar.engine} · 生成时间：
                            {(activeVar.created_at || '').replace('T', ' ').slice(0, 19)}
                          </div>
                          {isCurrentlyApplied && (
                            <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 text-[11px] font-bold">
                              当前已替换到讲义
                            </span>
                          )}
                        </div>

                        <div className="text-sm text-ink-primary leading-relaxed">
                          <MathText text={activeVar.stem_text} />
                        </div>

                        {activeVar.options && activeVar.options.length > 0 && (
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-xs text-ink-secondary bg-subtle rounded-xl p-3">
                            {activeVar.options.map((opt, oi) => (
                              <div key={oi}>
                                <MathText text={opt} />
                              </div>
                            ))}
                          </div>
                        )}

                        {(activeVar.answer_text || activeVar.analysis_text) && (
                          <div className="rounded-xl bg-violet-50/50 border border-violet-200/70 p-3 text-xs space-y-1.5 text-ink-secondary">
                            {activeVar.answer_text && (
                              <div>
                                <b className="text-emerald-700">参考答案：</b>
                                <MathText text={activeVar.answer_text} />
                              </div>
                            )}
                            {activeVar.analysis_text && (
                              <div>
                                <b className="text-brand">详细解析：</b>
                                <MathText text={activeVar.analysis_text} />
                              </div>
                            )}
                          </div>
                        )}
                      </div>

                      <div className="pt-3 border-t border-border-light flex flex-wrap items-center justify-between gap-2">
                        <div className="text-[11px] text-ink-muted">
                          说明：所有生成结果已自动存入本组历史记录，后续即使改用教辅题也不会丢失。
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <button
                            onClick={() =>
                              setQcardTarget({
                                title: `AI 举一反三变式 #${activeVar.id}`,
                                source_type: 'ai_variants',
                                ai_variant_ids: [activeVar.id],
                              })
                            }
                            className="btn btn-outline text-xs"
                          >
                            <FileCode2 className="w-3.5 h-3.5" /> 转题卡
                          </button>
                          <button
                            onClick={() => setVariantModalItemId(null)}
                            className="btn btn-outline text-xs"
                          >
                            保留当前讲义题，仅存历史
                          </button>
                          <button
                            onClick={async () => {
                              await patchItem(vItem.id, { action: 'apply_ai_variant', variant_id: activeVar.id });
                              setVariantModalItemId(null);
                              toast('已将该 AI 变式题替换到当前讲义组');
                            }}
                            className="btn btn-primary text-xs"
                          >
                            <Check className="w-3.5 h-3.5" /> {isCurrentlyApplied ? '保持使用此变式' : '确认替换到讲义'}
                          </button>
                        </div>
                      </div>
                    </>
                  ) : (
                    <div className="text-center text-xs text-ink-muted py-12">请选择或生成一版 AI 变式题预览</div>
                  )}
                </div>
              </div>
            </div>
          </div>
        );
      })()}

      {/* 搜题替换弹窗 */}
      {searchTargetItem && (
        <div
          onClick={() => setSearchTargetItem(null)}
          className="fixed inset-0 z-40 bg-slate-900/55 backdrop-blur-[2px] flex items-center justify-center p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="card p-4 sm:p-5 max-w-4xl w-full max-h-[88vh] flex flex-col gap-3 shadow-2xl"
          >
            {/* 头部 */}
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <BookOpen className="w-4 h-4 text-brand shrink-0" />
                <span className="font-extrabold text-sm sm:text-base truncate">从已拆教辅库搜题替换</span>
                <span className="px-2 py-0.5 rounded-full bg-blue-50 text-brand text-[11px] font-bold shrink-0">
                  {searchQ.isFetching ? '检索中…' : `命中 ${searchQ.data?.total ?? 0} 题`}
                </span>
              </div>
              <button onClick={() => setSearchTargetItem(null)} className="btn btn-outline text-xs py-1 px-2.5">
                <X className="w-3.5 h-3.5" /> 关闭
              </button>
            </div>

            {/* 原错题对照条 */}
            {searchTargetItem.wrong_item && (
              <div className="rounded-xl bg-rose-50/70 border border-rose-200/70 px-3 py-2 text-xs text-ink-primary flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <span className="font-bold text-rose-700 mr-1.5">当前原错题：</span>
                  <span className="line-clamp-2 text-ink-secondary">
                    <MathText text={searchTargetItem.wrong_item.stem_text} />
                  </span>
                </div>
                {searchTargetItem.wrong_item.qtype && (
                  <span className="px-2 py-0.5 rounded-full bg-white border border-rose-200 text-rose-700 font-semibold shrink-0">
                    {searchTargetItem.wrong_item.qtype}
                  </span>
                )}
              </div>
            )}

            {/* 搜索与筛选栏 */}
            <div className="grid grid-cols-1 sm:grid-cols-12 gap-2">
              <div className="sm:col-span-6 relative">
                <Search className="w-4 h-4 text-ink-muted absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                <input
                  autoFocus
                  value={bookQuery}
                  onChange={(e) => {
                    setBookQuery(e.target.value);
                    setSearchLimit(30);
                  }}
                  placeholder="输入关键词（支持空格组合如：化学 科学家），留空看全库"
                  className="input pl-9 pr-8 text-xs w-full"
                />
                {bookQuery && (
                  <button
                    onClick={() => setBookQuery('')}
                    title="清空关键词看全部"
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink-primary"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              <select
                value={bookFilterId}
                onChange={(e) => {
                  setBookFilterId(e.target.value);
                  setSearchLimit(30);
                }}
                className="sm:col-span-3 input text-xs"
              >
                <option value="">全部已拆教辅（{booksQ.data?.reduce((s, b) => s + (b.question_count || 0), 0) || 0}题）</option>
                {boundSearchBookIds.length > 0 && (
                  <option value="bound">当前作业对应教辅（{boundSearchBookIds.length}本）</option>
                )}
                {(booksQ.data || []).map((b) => (
                  <option key={b.id} value={String(b.id)} title={b.title}>
                    {shortenBookTitle(b.title, 26)}（{b.question_count}题）
                  </option>
                ))}
              </select>
              <select
                value={qtypeFilter}
                onChange={(e) => {
                  setQtypeFilter(e.target.value);
                  setSearchLimit(30);
                }}
                className="sm:col-span-3 input text-xs"
              >
                <option value="">全部题型</option>
                <option value="选择题">选择题</option>
                <option value="填空题">填空题</option>
                <option value="解答题">解答题</option>
                <option value="实验题">实验题</option>
                <option value="计算题">计算题</option>
              </select>
            </div>

            {/* 快捷推荐关键词标签 + 浏览全库 */}
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="text-ink-muted font-semibold">快捷搜：</span>
              <button
                onClick={() => {
                  setBookQuery('');
                  setQtypeFilter('');
                }}
                className={`px-2.5 py-0.5 rounded-full border font-semibold transition ${
                  !bookQuery.trim()
                    ? 'bg-brand text-white border-brand'
                    : 'bg-subtle border-border-light text-ink-secondary hover:border-brand'
                }`}
              >
                ✨ 全部已拆题
              </button>
              {quickKeywords.map((kw) => (
                <button
                  key={kw}
                  onClick={() => setBookQuery(kw)}
                  className={`px-2.5 py-0.5 rounded-full border font-semibold transition ${
                    bookQuery.trim() === kw
                      ? 'bg-brand text-white border-brand'
                      : 'bg-blue-50/70 border-blue-200 text-brand hover:bg-blue-100'
                  }`}
                >
                  {kw}
                </button>
              ))}
            </div>

            {/* 搜索结果列表 */}
            <div className="overflow-y-auto space-y-2.5 pr-1 flex-1 min-h-[240px]">
              {searchQ.isLoading ? (
                <div className="text-center py-12 text-xs text-ink-muted">正在检索已拆教辅库…</div>
              ) : (searchQ.data?.items || []).length === 0 ? (
                <div className="rounded-2xl border border-dashed border-border-light bg-subtle/60 p-8 text-center space-y-3">
                  <div className="text-sm font-bold text-ink-primary">
                    未在已拆教辅库中找到匹配「{bookQuery || '当前筛选'}」的题目
                  </div>
                  <div className="text-xs text-ink-muted">
                    提示：已拆入库的题共 {booksQ.data?.reduce((s, b) => s + (b.question_count || 0), 0) || 0} 道（仅包含已执行「拆题」的教辅页）。可以点下方按钮直接按页码浏览全库或换短词重试。
                  </div>
                  <div className="flex justify-center gap-2">
                    {bookQuery && (
                      <button onClick={() => setBookQuery('')} className="btn btn-primary text-xs">
                        清空关键词，浏览全部已拆题目
                      </button>
                    )}
                    {qtypeFilter && (
                      <button onClick={() => setQtypeFilter('')} className="btn btn-outline text-xs">
                        不限题型
                      </button>
                    )}
                  </div>
                </div>
              ) : (
                <>
                  {(searchQ.data?.items || []).map((bq) => {
                    const isCurrent = searchTargetItem.book_question_id === bq.id;
                    const ansOpen = Boolean(expandedAnswerIds[bq.id]);
                    const previewImg = bq.figure_url || bq.crop_url;
                    return (
                      <div
                        key={bq.id}
                        className={`border rounded-xl p-3 flex flex-col gap-2 transition ${
                          isCurrent
                            ? 'border-emerald-400 bg-emerald-50/40'
                            : 'border-border-light bg-subtle/70 hover:bg-white hover:border-blue-300'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="space-y-1.5 min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5 text-xs">
                              <span className="font-bold text-brand">
                                {bq.book_title} · 第{bq.pdf_page}页 · {bq.label}
                              </span>
                              <span className="px-1.5 py-0.5 rounded bg-slate-100 text-ink-secondary text-[10px] font-semibold">
                                {bq.qtype}
                              </span>
                              {isCurrent && (
                                <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-800 text-[10px] font-bold flex items-center gap-0.5">
                                  <Check className="w-3 h-3" /> 当前使用中
                                </span>
                              )}
                            </div>
                            <div className="text-sm text-ink-primary leading-relaxed">
                              <MathText text={bq.stem_text} />
                            </div>
                            {bq.options && bq.options.length > 0 && (
                              <div className="grid grid-cols-1 sm:grid-cols-2 gap-1 text-xs text-ink-secondary pt-0.5">
                                {bq.options.map((opt, oi) => (
                                  <div key={oi} className="truncate">
                                    <MathText text={opt} />
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>

                          <div className="flex flex-col items-end gap-2 shrink-0">
                            <button
                              onClick={async () => {
                                await patchItem(searchTargetItem.id, { action: 'use_book', book_question_id: bq.id });
                                setSearchTargetItem(null);
                                toast('已替换选中教辅题');
                              }}
                              className={`btn text-xs ${isCurrent ? 'btn-soft' : 'btn-primary'}`}
                            >
                              {isCurrent ? '保持选用' : '选用替换'}
                            </button>
                            {previewImg && (
                              <img
                                src={previewImg}
                                alt={bq.label}
                                className="max-h-24 max-w-[140px] rounded-lg border bg-white object-contain"
                              />
                            )}
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-border-light/60">
                          <div className="flex flex-wrap gap-1">
                            {(bq.knowledge_points || []).map((kp) => (
                              <button
                                key={kp}
                                onClick={() => setBookQuery(kp)}
                                className="px-2 py-0.5 rounded-full bg-white border border-border-light text-[10px] text-ink-secondary hover:border-brand hover:text-brand"
                              >
                                {kp}
                              </button>
                            ))}
                          </div>
                          {(bq.answer_text || bq.analysis_text) && (
                            <button
                              onClick={() =>
                                setExpandedAnswerIds((prev) => ({ ...prev, [bq.id]: !prev[bq.id] }))
                              }
                              className="text-[11px] text-brand font-semibold flex items-center gap-0.5 hover:underline"
                            >
                              {ansOpen ? (
                                <>
                                  <ChevronUp className="w-3 h-3" /> 收起答案解析
                                </>
                              ) : (
                                <>
                                  <ChevronDown className="w-3 h-3" /> 看答案解析
                                </>
                              )}
                            </button>
                          )}
                        </div>

                        {ansOpen && (bq.answer_text || bq.analysis_text) && (
                          <div className="rounded-lg bg-white border border-border-light p-2.5 text-xs space-y-1 text-ink-secondary">
                            {bq.answer_text && (
                              <div>
                                <b className="text-emerald-700">参考答案：</b>
                                <MathText text={bq.answer_text} />
                              </div>
                            )}
                            {bq.analysis_text && (
                              <div>
                                <b className="text-brand">解析：</b>
                                <MathText text={bq.analysis_text} />
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {searchQ.data && searchQ.data.total > (searchQ.data.items?.length || 0) && (
                    <div className="pt-1 text-center">
                      <button
                        onClick={() => setSearchLimit((n) => n + 30)}
                        className="btn btn-outline text-xs"
                      >
                        加载更多（当前已显示 {searchQ.data.items.length} / 共 {searchQ.data.total} 题）
                      </button>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        </div>
      )}

      <QCardExportModal target={qcardTarget} onClose={() => setQcardTarget(null)} />
    </div>
  );
}
