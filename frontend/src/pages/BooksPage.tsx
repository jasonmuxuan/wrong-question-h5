import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, CheckSquare, ChevronLeft, ChevronRight, Crop, FileCode2, FileUp, History, Image as ImageIcon, RefreshCw, Search, Sparkles, Square, Trash2, Wrench } from 'lucide-react';
import { apiDelete, apiGet, apiPatch, apiPost, isEngineConfigError, toast, uploadWithProgress } from '../api/client';
import { BboxEditorModal } from '../components/BboxEditorModal';
import { MascotBot } from '../components/CartoonArt';
import { EngineQuickSetupModal } from '../components/EngineQuickSetupModal';
import { MathText, splitFallbackOptions } from '../components/MathText';
import { ConcurrencyPicker, QueuePanel } from '../components/QueuePanel';
import { QCardExportModal, type QCardExportTarget } from '../components/QCardExportModal';
import type { Book, BookParseBatch, BookParsedPageSummary, BookQuestion, EngineInfo } from '../api/types';

function expandPagesSpec(spec: string, maxPage = 99999): number[] {
  const out = new Set<number>();
  for (const part of spec.split(/[,，\s]+/)) {
    if (!part) continue;
    const m = /^(\d+)-(\d+)$/.exec(part);
    if (m) {
      const a = Number(m[1]);
      const b = Number(m[2]);
      for (let x = Math.min(a, b); x <= Math.max(a, b); x += 1) {
        if (x >= 1 && x <= maxPage) out.add(x);
      }
    } else if (/^\d+$/.test(part)) {
      const x = Number(part);
      if (x >= 1 && x <= maxPage) out.add(x);
    }
  }
  return Array.from(out).sort((a, b) => a - b);
}

const QUESTIONS_PAGE_SIZE = 15;

function buildPageNumbers(current: number, total: number): Array<number | 'ellipsis'> {
  if (total <= 7) {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  const pages: Array<number | 'ellipsis'> = [1];
  const start = Math.max(2, current - 1);
  const end = Math.min(total - 1, current + 1);
  if (start > 2) pages.push('ellipsis');
  for (let p = start; p <= end; p += 1) pages.push(p);
  if (end < total - 1) pages.push('ellipsis');
  pages.push(total);
  return pages;
}

export function BooksPage() {
  const qc = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const questionListRef = useRef<HTMLDivElement>(null);

  const [selectedBookId, setSelectedBookId] = useState<number | null>(null);
  const [checkedBookIds, setCheckedBookIds] = useState<number[]>([]);
  const [pagesSpec, setPagesSpec] = useState<Record<number, string>>({});
  const [engine, setEngine] = useState('');
  const [searchQ, setSearchQ] = useState('');
  const [searchScope, setSearchScope] = useState<'current' | 'checked' | 'all'>('current');
  const [pageFilterSpec, setPageFilterSpec] = useState('');
  const [currentPage, setCurrentPage] = useState(1);
  const [jumpPageInput, setJumpPageInput] = useState('');
  const [busy, setBusy] = useState('');
  const [dragOver, setDragOver] = useState(false);
  const [qcardTarget, setQcardTarget] = useState<QCardExportTarget | null>(null);
  const [setupPrompt, setSetupPrompt] = useState<{ reason: string; retry?: () => void } | null>(null);
  const [editingBoxQ, setEditingBoxQ] = useState<BookQuestion | null>(null);
  const [expandedCrops, setExpandedCrops] = useState<Record<number, boolean>>({});
  const [repairingFormulas, setRepairingFormulas] = useState(false);

  const booksQ = useQuery<Book[]>({ queryKey: ['books'], queryFn: () => apiGet('/api/books') });
  const enginesQ = useQuery<EngineInfo[]>({ queryKey: ['engines'], queryFn: () => apiGet('/api/engines') });
  const settingsQ = useQuery<{ default_parse_engine: string }>({
    queryKey: ['settings'],
    queryFn: () => apiGet('/api/settings'),
  });

  const books = booksQ.data || [];
  const activeBook = books.find((b) => b.id === selectedBookId) || books[0];
  const validCheckedIds = checkedBookIds.filter((id) => books.some((b) => b.id === id));

  const parseBatchesQ = useQuery<{ batches: BookParseBatch[]; parsed_pages: BookParsedPageSummary[] }>({
    queryKey: ['book-parse-batches', activeBook?.id],
    queryFn: () => apiGet(`/api/books/${activeBook!.id}/parse-batches`),
    enabled: Boolean(activeBook?.id),
  });

  useEffect(() => {
    setPageFilterSpec('');
    setCurrentPage(1);
  }, [activeBook?.id]);

  const effectiveSearchScope =
    searchScope === 'checked' && validCheckedIds.length === 0 ? 'current' : searchScope;

  const checkedIdsKey = validCheckedIds.join(',');

  useEffect(() => {
    setCurrentPage(1);
  }, [effectiveSearchScope, checkedIdsKey, pageFilterSpec, searchQ]);

  const filteredPagesList = useMemo(
    () => (effectiveSearchScope === 'current' && pageFilterSpec.trim() ? expandPagesSpec(pageFilterSpec, activeBook?.page_count || 99999) : []),
    [effectiveSearchScope, pageFilterSpec, activeBook?.page_count],
  );

  const questionsQ = useQuery<{ total: number; items: BookQuestion[] }>({
    queryKey: [
      'book-questions',
      effectiveSearchScope,
      activeBook?.id,
      checkedIdsKey,
      effectiveSearchScope === 'current' ? pageFilterSpec.trim() : '',
      searchQ,
      currentPage,
      QUESTIONS_PAGE_SIZE,
    ],
    queryFn: () => {
      const params = new URLSearchParams();
      if (effectiveSearchScope === 'current' && activeBook?.id) {
        params.set('book_id', String(activeBook.id));
        if (pageFilterSpec.trim()) params.set('pages', pageFilterSpec.trim());
      } else if (effectiveSearchScope === 'checked' && validCheckedIds.length > 0) {
        params.set('book_ids', validCheckedIds.join(','));
      }
      if (searchQ.trim()) params.set('q', searchQ.trim());
      params.set('limit', String(QUESTIONS_PAGE_SIZE));
      params.set('offset', String((currentPage - 1) * QUESTIONS_PAGE_SIZE));
      return apiGet(`/api/book-questions?${params.toString()}`);
    },
    placeholderData: (prev) => prev,
    enabled: books.length > 0,
  });

  const totalQuestions = questionsQ.data?.total || 0;
  const totalPages = Math.max(1, Math.ceil(totalQuestions / QUESTIONS_PAGE_SIZE));
  const safePage = Math.min(currentPage, totalPages);
  const pageStartIdx = totalQuestions === 0 ? 0 : (safePage - 1) * QUESTIONS_PAGE_SIZE + 1;
  const pageEndIdx = totalQuestions === 0 ? 0 : Math.min(totalQuestions, pageStartIdx + (questionsQ.data?.items?.length || 0) - 1);

  useEffect(() => {
    if (currentPage > totalPages) {
      setCurrentPage(totalPages);
    }
  }, [currentPage, totalPages]);

  const goToPage = (p: number) => {
    const target = Math.max(1, Math.min(totalPages, p));
    if (target === currentPage) return;
    setCurrentPage(target);
    questionListRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const toggleCheckedBook = (bid: number) => {
    setCheckedBookIds((prev) => (prev.includes(bid) ? prev.filter((x) => x !== bid) : [...prev, bid]));
  };

  const handleUploadBooks = async (files: FileList | File[] | null) => {
    if (!files || files.length === 0) return;
    const allFiles = Array.from(files);
    const pdfs = allFiles.filter((f) => /\.(pdf|png|jpe?g|webp|bmp)$/i.test(f.name));
    if (pdfs.length === 0) {
      toast('请选择 PDF 或图片文件', 'err');
      return;
    }
    if (pdfs.length < allFiles.length) {
      toast(`已忽略 ${allFiles.length - pdfs.length} 个不支持的文件`, 'err');
    }

    const uploaded: Book[] = [];
    try {
      for (let i = 0; i < pdfs.length; i += 1) {
        const f = pdfs[i];
        const fd = new FormData();
        fd.append('file', f);
        fd.append('title', f.name.replace(/\.[a-z]+$/i, ''));
        setBusy(`正在上传第 ${i + 1}/${pdfs.length} 本《${f.name}》（0%）…`);
        const b = await uploadWithProgress<Book>('/api/books', fd, (pct) => {
          setBusy(`正在上传第 ${i + 1}/${pdfs.length} 本《${f.name}》（${pct}%）…`);
        });
        uploaded.push(b);
      }
      if (uploaded.length > 0) {
        setSelectedBookId(uploaded[uploaded.length - 1].id);
        setCheckedBookIds((prev) => Array.from(new Set([...prev, ...uploaded.map((b) => b.id)])));
        await qc.invalidateQueries({ queryKey: ['books'] });
        toast(
          uploaded.length === 1
            ? `已上传《${uploaded[0].title}》（共 ${uploaded[0].page_count} 页）`
            : `已上传 ${uploaded.length} 份并勾选，可以直接开始拆`,
        );
      }
    } finally {
      setBusy('');
    }
  };

  const targets = validCheckedIds.length > 0 ? books.filter((b) => validCheckedIds.includes(b.id)) : activeBook ? [activeBook] : [];

  const handleStart = async () => {
    if (!targets.length || busy) return;
    setBusy('正在提交…');
    try {
      const res = await apiPost<{ job_id?: number; queued_books?: number; queued_pages?: number; message?: string }>('/api/books/batch-parse', {
        books: targets.map((b) => ({ id: b.id, pages: (pagesSpec[b.id] || '').trim() })),
        engine: engine || undefined,
        async: true,
      });
      toast(res.job_id ? `开始拆 ${res.queued_books} 份，共 ${res.queued_pages} 页` : res.message || '这些页都拆过了');
      if (res.job_id) setCheckedBookIds([]);
      qc.invalidateQueries({ queryKey: ['queue'] });
      qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
    } catch (err) {
      if (isEngineConfigError(err)) {
        setSetupPrompt({ reason: err instanceof Error ? err.message : '拆题引擎未配置', retry: () => handleStart() });
      }
    } finally {
      setBusy('');
    }
  };

  const handleReparsePage = async (bookId: number, pdfPage: number) => {
    try {
      const impact = await apiGet<{ question_count: number; verified_count: number; handout_refs: number }>(
        `/api/books/${bookId}/pages/${pdfPage}/impact`,
      );
      if (impact.verified_count > 0 || impact.handout_refs > 0) {
        const ok = window.confirm(
          `第 ${pdfPage} 页已有 ${impact.verified_count} 题经过人工校对、${impact.handout_refs} 处被讲义引用。重拆将覆盖本页题目（已组讲义中同题号会自动重绑，其余自动保留文字快照防空白），确定继续吗？`,
        );
        if (!ok) return;
      }
      const res = await apiPost<{ job_id?: number; message?: string }>(`/api/books/${bookId}/parse`, {
        pages: String(pdfPage),
        force: true,
        engine: engine || undefined,
        async: true,
      });
      toast(res.job_id ? `已提交重拆第 ${pdfPage} 页` : res.message || '已提交重拆');
      qc.invalidateQueries({ queryKey: ['queue'] });
    } catch (err) {
      if (isEngineConfigError(err)) {
        setSetupPrompt({ reason: err instanceof Error ? err.message : '拆题引擎未配置' });
      }
    }
  };

  const handleRepairFormulas = async () => {
    if (repairingFormulas) return;
    setRepairingFormulas(true);
    try {
      const res = await apiPost<{ fixed_book_questions: number; fixed_wrong_items: number; fixed_handout_items: number }>(
        '/api/system/repair-formulas',
        {},
      );
      const total = res.fixed_book_questions + res.fixed_wrong_items + res.fixed_handout_items;
      toast(total > 0 ? `已修复 ${total} 条历史公式/选项（教辅 ${res.fixed_book_questions} · 错题 ${res.fixed_wrong_items}）` : '全部公式均正常，无需修复');
      qc.invalidateQueries({ queryKey: ['book-questions'] });
      qc.invalidateQueries({ queryKey: ['wrong-items'] });
    } finally {
      setRepairingFormulas(false);
    }
  };

  const openPage = (bookId: number, page: number) => {
    setSelectedBookId(bookId);
    setSearchScope('current');
    setSearchQ('');
    // 切换文件时会清空页码筛选，等切换完成后再填
    window.setTimeout(() => {
      setPageFilterSpec(String(page));
      document.getElementById('book-questions')?.scrollIntoView({ behavior: 'smooth' });
    }, 60);
  };

  const defaultParseInfo = (enginesQ.data || []).find(
    (e) => e.name === (engine || settingsQ.data?.default_parse_engine),
  );
  const needsEngineSetup = Boolean(
    defaultParseInfo && (!defaultParseInfo.configured || defaultParseInfo.name === 'mock'),
  );

  return (
    <div
      className="space-y-4"
      onDragOver={(e) => {
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget.contains(e.relatedTarget as Node)) return;
        setDragOver(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        handleUploadBooks(e.dataTransfer.files);
      }}
    >
      <div
        className={`card p-4 flex flex-wrap items-center justify-between gap-3 transition ${
          dragOver ? 'border-brand ring-2 ring-blue-200 bg-blue-50/40' : ''
        }`}
      >
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-emerald-400 via-teal-500 to-cyan-600 flex items-center justify-center shadow-[0_6px_16px_rgba(16,185,129,0.3)] shrink-0">
            <BookOpen className="w-6 h-6 text-white" />
          </div>
          <div>
            <h1 className="text-lg font-extrabold flex items-center gap-2">
              教辅与试卷拆题
            </h1>
            <p className="text-xs text-ink-muted mt-0.5">勾选几份一起拆，同时处理，拆好的题进入检索库</p>
          </div>
        </div>
        <button onClick={() => fileRef.current?.click()} className="btn btn-primary text-xs">
          <FileUp className="w-4 h-4" /> 上传文件（可多选）
        </button>
        <input
          ref={fileRef}
          type="file"
          accept=".pdf,image/*"
          multiple
          className="hidden"
          onChange={(e) => {
            handleUploadBooks(e.target.files);
            e.target.value = '';
          }}
        />
      </div>

      {busy && <div className="card p-3 bg-blue-50 border-blue-200 text-xs font-semibold text-brand">{busy}</div>}

      {needsEngineSetup && defaultParseInfo && (
        <div className="card p-3 bg-amber-50/90 border-amber-200 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="text-amber-900">
            {!defaultParseInfo.configured
              ? `当前默认拆题引擎「${defaultParseInfo.label}」未配置（${defaultParseInfo.note || '未填写 API Key'}）`
              : '当前默认拆题引擎为「内置演示 Mock」（仅生成样例题，正式拆教辅请切换真实引擎）'}
          </div>
          <button
            onClick={() =>
              setSetupPrompt({
                reason: !defaultParseInfo.configured
                  ? `当前默认引擎「${defaultParseInfo.label}」尚未配置：${defaultParseInfo.note || '未填 Key'}`
                  : '请选择本机免费引擎，或粘贴国内平台免费视觉 Key（10 秒完成）',
              })
            }
            className="btn btn-primary text-xs py-1 px-3"
          >
            10 秒配置 / 切换免费引擎
          </button>
        </div>
      )}

      <QueuePanel onOpenPage={openPage} />

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* 左侧教辅列表（支持多选批量拆题 + 单本点击浏览） */}
        <div className="lg:col-span-4 space-y-2.5">
          {books.length > 0 && (
            <div className="card p-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex items-center gap-1.5">
                <button
                  onClick={() =>
                    setCheckedBookIds(
                      validCheckedIds.length === books.length ? [] : books.map((b) => b.id),
                    )
                  }
                  className="btn btn-outline text-[11px] py-1 px-2"
                >
                  {validCheckedIds.length === books.length ? (
                    <>
                      <CheckSquare className="w-3.5 h-3.5 text-brand" /> 取消全选
                    </>
                  ) : (
                    <>
                      <Square className="w-3.5 h-3.5" /> 全选 ({books.length})
                    </>
                  )}
                </button>
                <button
                  onClick={() =>
                    setCheckedBookIds(
                      books.filter((b) => b.parsed_pages < b.page_count).map((b) => b.id),
                    )
                  }
                  className="btn btn-soft text-[11px] py-1 px-2"
                >
                  选未拆完
                </button>
              </div>
              <span className="text-[11px] font-bold text-brand">
                已勾 {validCheckedIds.length} / {books.length} 本
              </span>
            </div>
          )}

          {books.map((b) => {
            const checked = validCheckedIds.includes(b.id);
            const isViewing = activeBook?.id === b.id;
            return (
              <div
                key={b.id}
                onClick={() => setSelectedBookId(b.id)}
                className={`card p-3.5 cursor-pointer transition ${
                  isViewing ? 'border-brand ring-2 ring-blue-100' : 'hover:border-slate-300'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start gap-2.5 min-w-0">
                    <input
                      type="checkbox"
                      checked={checked}
                      onClick={(e) => e.stopPropagation()}
                      onChange={() => toggleCheckedBook(b.id)}
                      aria-label={`选择 ${b.title}`}
                      className="mt-1 h-4 w-4 rounded border-slate-300 text-brand focus:ring-brand cursor-pointer shrink-0"
                    />
                    <div className="min-w-0">
                      <div className="font-bold text-sm text-ink-primary break-words">{b.title}</div>
                      <div className="text-xs text-ink-muted mt-1 flex flex-wrap gap-2">
                        <button
                          type="button"
                          title={`点击改成${b.kind === 'paper' ? '教辅' : '试卷'}`}
                          onClick={async (e) => {
                            e.stopPropagation();
                            await apiPatch(`/api/books/${b.id}`, { kind: b.kind === 'paper' ? 'book' : 'paper' });
                            qc.invalidateQueries({ queryKey: ['books'] });
                          }}
                          className="px-1.5 rounded bg-blue-50 text-blue-800 font-bold"
                        >
                          {b.kind === 'paper' ? '试卷' : '教辅'}
                        </button>
                        <span>{b.page_count} 页</span>
                        <span>{b.has_text_layer ? '有文字层' : '扫描版'}</span>
                        <span className="text-emerald-700 font-medium">
                          已拆 {b.parsed_pages}/{b.page_count} 页
                        </span>
                        <span className="text-brand font-semibold">共 {b.question_count} 题</span>
                        {b.failed_pages > 0 && <span className="text-rose-700">{b.failed_pages} 页没拆成</span>}
                      </div>
                      {checked && (
                        <label className="mt-2 flex items-center gap-2 text-xs" onClick={(e) => e.stopPropagation()}>
                          页码
                          <input
                            value={pagesSpec[b.id] || ''}
                            onChange={(e) => setPagesSpec((p) => ({ ...p, [b.id]: e.target.value }))}
                            placeholder={`全部（1-${b.page_count}）`}
                            className="input w-36 text-xs py-1"
                          />
                        </label>
                      )}
                    </div>
                  </div>
                  <button
                    onClick={async (e) => {
                      e.stopPropagation();
                      await apiDelete(`/api/books/${b.id}`);
                      setCheckedBookIds((prev) => prev.filter((x) => x !== b.id));
                      qc.invalidateQueries({ queryKey: ['books'] });
                      qc.invalidateQueries({ queryKey: ['book-questions'] });
                    }}
                    className="text-ink-muted hover:text-rose-600 shrink-0"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
          {books.length === 0 && (
            <div className="card p-6 text-center flex flex-col items-center gap-2 text-xs text-ink-muted">
              <MascotBot mood="happy" size={56} />
              <div>还没有文件。把教辅或试卷拖进来，可以一次多份。</div>
            </div>
          )}
        </div>

        {/* 右侧拆题与题目检索 */}
        <div id="book-questions" className="lg:col-span-8 space-y-3 scroll-mt-4">
          {activeBook && (
            <div className="card p-4 space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <button disabled={Boolean(busy) || !targets.length} onClick={handleStart} className="btn btn-primary text-xs">
                  <Sparkles className="w-3.5 h-3.5" />
                  {targets.length > 1 ? `开始拆这 ${targets.length} 份` : `开始拆《${targets[0]?.title.slice(0, 12) || ''}${(targets[0]?.title.length || 0) > 12 ? '…' : ''}》`}
                </button>
                <select aria-label="拆题引擎" value={engine} onChange={(e) => setEngine(e.target.value)} className="input w-auto max-w-[220px] text-xs">
                  <option value="">拆题引擎：默认</option>
                  {enginesQ.data?.map((e) => (
                    <option key={e.name} value={e.name}>
                      {e.label}
                    </option>
                  ))}
                </select>
                <ConcurrencyPicker />
                <span className="basis-full text-xs text-ink-muted">
                  {validCheckedIds.length > 0 ? '可以在左边给每份填页码；拆过的页会自动跳过。' : '在左边勾选几份，可以一起拆；拆过的页会自动跳过。'}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {(activeBook.question_count || 0) > 0 && (
                  <button
                    onClick={() =>
                      setQcardTarget({
                        title: `《${activeBook.title}》全书题卡 (${activeBook.question_count} 题)`,
                        source_type: 'book_questions',
                        book_id: activeBook.id,
                      })
                    }
                    className="btn btn-outline text-xs"
                  >
                    <FileCode2 className="w-3.5 h-3.5" /> 当前书转题卡 (.qcards/.json)
                  </button>
                )}
                {searchQ.trim() && (questionsQ.data?.items?.length || 0) > 0 && (
                  <button
                    onClick={() =>
                      setQcardTarget({
                        title: `检索「${searchQ.trim()}」命中题卡 (${questionsQ.data!.items.length} 题)`,
                        source_type: 'book_questions',
                        book_question_ids: questionsQ.data!.items.map((x) => x.id),
                      })
                    }
                    className="btn btn-outline text-xs"
                  >
                    <FileCode2 className="w-3.5 h-3.5" /> 检索结果转题卡
                  </button>
                )}
                <button
                  onClick={handleRepairFormulas}
                  disabled={repairingFormulas}
                  title="一键修复历史已入库题目中被损坏的公式（如 racα2、begincases、裸 \\frac）并补拆选项"
                  className="btn btn-soft text-xs"
                >
                  <Wrench className={`w-3.5 h-3.5 ${repairingFormulas ? 'animate-spin' : ''}`} />
                  {repairingFormulas ? '修复中…' : '修复历史公式'}
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <div className="relative flex-1 min-w-[220px]">
                  <Search className="w-4 h-4 text-ink-muted absolute left-3 top-2.5" />
                  <input
                    value={searchQ}
                    onChange={(e) => {
                      setSearchQ(e.target.value);
                      setCurrentPage(1);
                    }}
                    placeholder="输入题干关键词或知识点搜题（FTS5 全文检索）"
                    className="input pl-9"
                  />
                </div>
                <div className="flex items-center gap-1 text-xs">
                  <button
                    onClick={() => setSearchScope('current')}
                    className={`px-2.5 py-1.5 rounded-xl border font-semibold transition ${
                      effectiveSearchScope === 'current'
                        ? 'bg-brand text-white border-brand'
                        : 'bg-white border-border-light text-ink-secondary'
                    }`}
                  >
                    当前教辅
                  </button>
                  {validCheckedIds.length > 0 && (
                    <button
                      onClick={() => setSearchScope('checked')}
                      className={`px-2.5 py-1.5 rounded-xl border font-semibold transition ${
                        effectiveSearchScope === 'checked'
                          ? 'bg-brand text-white border-brand'
                          : 'bg-white border-border-light text-ink-secondary'
                      }`}
                    >
                      已勾 ({validCheckedIds.length}本)
                    </button>
                  )}
                  {books.length > 1 && (
                    <button
                      onClick={() => setSearchScope('all')}
                      className={`px-2.5 py-1.5 rounded-xl border font-semibold transition ${
                        effectiveSearchScope === 'all'
                          ? 'bg-brand text-white border-brand'
                          : 'bg-white border-border-light text-ink-secondary'
                      }`}
                    >
                      全部教辅
                    </button>
                  )}
                </div>
              </div>

              {/* 已拆解页码范围记录切换 + 导出当前范围 QCard */}
              {effectiveSearchScope === 'current' && (
                <div className="rounded-xl bg-subtle/80 border border-border-light p-2.5 space-y-2 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 font-bold text-ink-primary">
                      <History className="w-3.5 h-3.5 text-brand" />
                      <span>拆解记录与页码切换（点击可切换查看 & 导出题卡）</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <input
                        value={pageFilterSpec}
                        onChange={(e) => {
                          setPageFilterSpec(e.target.value);
                          setCurrentPage(1);
                        }}
                        placeholder="指定页码如 64-75"
                        className="input w-28 text-xs py-1 px-2 bg-white"
                      />
                      {(parseBatchesQ.data?.parsed_pages || []).length > 0 && (
                        <select
                          value={/^\d+$/.test(pageFilterSpec.trim()) ? pageFilterSpec.trim() : ''}
                          onChange={(e) => {
                            setPageFilterSpec(e.target.value);
                            setCurrentPage(1);
                          }}
                          className="input w-auto text-xs py-1 bg-white"
                        >
                          <option value="">按已拆单页切换 ({parseBatchesQ.data?.parsed_pages.length}页)</option>
                          {parseBatchesQ.data!.parsed_pages.map((p) => (
                            <option key={p.pdf_page} value={String(p.pdf_page)}>
                              第 {p.pdf_page} 页（{p.question_count} 题）
                            </option>
                          ))}
                        </select>
                      )}
                      {filteredPagesList.length > 0 && (questionsQ.data?.total || 0) > 0 && (
                        <button
                          onClick={() =>
                            setQcardTarget({
                              title: `《${activeBook.title}》P${pageFilterSpec.trim()} 题卡 (${questionsQ.data!.total} 题)`,
                              source_type: 'book_questions',
                              book_id: activeBook.id,
                              book_pages: filteredPagesList,
                            })
                          }
                          className="btn btn-primary text-[11px] py-1 px-2.5"
                        >
                          <FileCode2 className="w-3.5 h-3.5" /> 所选页码转题卡 ({questionsQ.data!.total} 题)
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      onClick={() => {
                        setPageFilterSpec('');
                        setCurrentPage(1);
                      }}
                      className={`px-2.5 py-1 rounded-lg border font-semibold transition ${
                        !pageFilterSpec.trim()
                          ? 'bg-brand text-white border-brand'
                          : 'bg-white border-border-light text-ink-secondary hover:border-brand'
                      }`}
                    >
                      全部已拆（{activeBook.parsed_pages}页 · {activeBook.question_count}题）
                    </button>
                    {(parseBatchesQ.data?.batches || []).map((batch) => {
                      const active = pageFilterSpec.trim() === batch.pages_spec;
                      const ts = (batch.created_at || '').replace('T', ' ').slice(5, 16);
                      return (
                        <button
                          key={`${batch.id}-${batch.pages_spec}`}
                          onClick={() => {
                            setPageFilterSpec(batch.pages_spec);
                            setCurrentPage(1);
                          }}
                          title={`拆解时间：${(batch.created_at || '').replace('T', ' ').slice(0, 19)}${batch.model_name ? ` · ${batch.model_name}` : ''}`}
                          className={`px-2.5 py-1 rounded-lg border font-semibold transition flex items-center gap-1.5 ${
                            active
                              ? 'bg-brand text-white border-brand'
                              : 'bg-white border-border-light text-ink-primary hover:border-brand'
                          }`}
                        >
                          <span>P{batch.pages_spec}</span>
                          <span className={`text-[10px] ${active ? 'text-blue-100' : 'text-ink-muted'}`}>
                            {batch.question_count}题{ts ? ` · ${ts}` : ''}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-muted">
                <div className="flex flex-wrap items-center gap-2">
                  <span>
                    {totalQuestions > 0
                      ? `第 ${pageStartIdx}-${pageEndIdx} 题 / 共 ${totalQuestions} 题（每页 ${QUESTIONS_PAGE_SIZE} 题）`
                      : '命中 0 题'}
                    {effectiveSearchScope === 'current' && pageFilterSpec.trim() ? ` · 页码筛选：${pageFilterSpec.trim()}` : ''}
                  </span>
                  {questionsQ.isFetching && <span className="text-brand font-semibold">加载中…</span>}
                  {effectiveSearchScope === 'current' && pageFilterSpec.trim() && (
                    <button
                      onClick={() => {
                        setPageFilterSpec('');
                        setCurrentPage(1);
                      }}
                      className="text-brand hover:underline font-semibold"
                    >
                      查看全部页码
                    </button>
                  )}
                </div>
                {totalPages > 1 && (
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={safePage <= 1}
                      onClick={() => goToPage(safePage - 1)}
                      className="px-2 py-0.5 rounded-lg border border-border-light bg-white text-ink-secondary hover:border-brand disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-0.5"
                    >
                      <ChevronLeft className="w-3.5 h-3.5" /> 上一页
                    </button>
                    <span className="px-2 font-semibold text-ink-primary">
                      {safePage} / {totalPages}
                    </span>
                    <button
                      type="button"
                      disabled={safePage >= totalPages}
                      onClick={() => goToPage(safePage + 1)}
                      className="px-2 py-0.5 rounded-lg border border-border-light bg-white text-ink-secondary hover:border-brand disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-0.5"
                    >
                      下一页 <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                )}
              </div>

              <div ref={questionListRef} className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1">
                {(questionsQ.data?.items || []).map((q) => {
                  const fallback = q.options && q.options.length > 0 ? { stem: q.stem_text, options: q.options } : splitFallbackOptions(q.stem_text);
                  const showCrop = Boolean(expandedCrops[q.id]);
                  return (
                    <div key={q.id} className="border border-border-light rounded-xl p-3 bg-subtle space-y-2">
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <div className="flex flex-wrap gap-1.5 items-center">
                          {effectiveSearchScope !== 'current' && q.book_title && (
                            <span className="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 font-semibold text-[11px]">
                              {q.book_title}
                            </span>
                          )}
                          <span className="font-bold text-ink-primary">{q.label}</span>
                          <span className="px-2 py-0.5 rounded-full bg-white border text-[11px]">P{q.pdf_page}</span>
                          <span className="px-2 py-0.5 rounded-full bg-blue-50 text-brand text-[11px] font-semibold">{q.qtype}</span>
                          {q.verified && (
                            <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 text-[11px] font-semibold">已校对</span>
                          )}
                          {q.knowledge_points.map((kp) => (
                            <span key={kp} className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-[11px]">
                              {kp}
                            </span>
                          ))}
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() => setEditingBoxQ(q)}
                            title="在原页图上重新框选整题区域或题目配图"
                            className="btn btn-outline text-[11px] py-0.5 px-2"
                          >
                            <Crop className="w-3 h-3" /> 修框
                          </button>
                          <button
                            type="button"
                            onClick={() => handleReparsePage(q.book_id, q.pdf_page)}
                            title={`使用最新算法重新拆解第 ${q.pdf_page} 页`}
                            className="btn btn-outline text-[11px] py-0.5 px-2"
                          >
                            <RefreshCw className="w-3 h-3" /> 重拆P{q.pdf_page}
                          </button>
                          <button
                            onClick={() =>
                              setQcardTarget({
                                title: `教辅题 #${q.id} (${q.label || `P${q.pdf_page}`})`,
                                source_type: 'book_questions',
                                book_question_ids: [q.id],
                              })
                            }
                            className="btn btn-outline text-[11px] py-0.5 px-2"
                          >
                            <FileCode2 className="w-3 h-3" /> 转题卡
                          </button>
                        </div>
                      </div>

                      <div className="text-sm text-ink-primary leading-relaxed">
                        <MathText text={fallback.stem} />
                      </div>

                      {fallback.options.length > 0 && (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 pl-1 text-sm text-ink-primary">
                          {fallback.options.map((opt, oi) => (
                            <div key={oi} className="rounded-lg bg-white/90 border border-border-light/80 px-2.5 py-1">
                              <MathText text={opt} />
                            </div>
                          ))}
                        </div>
                      )}

                      {q.figure_url && (
                        <div className="space-y-1">
                          <div className="text-[11px] text-emerald-700 font-semibold flex items-center gap-1">
                            <ImageIcon className="w-3 h-3" /> 题目配图
                          </div>
                          <img
                            src={q.figure_url}
                            alt={`${q.label}配图`}
                            loading="lazy"
                            decoding="async"
                            className="max-h-44 rounded-lg border bg-white object-contain"
                          />
                        </div>
                      )}

                      {q.crop_url && (
                        <div>
                          <button
                            type="button"
                            onClick={() => setExpandedCrops((prev) => ({ ...prev, [q.id]: !prev[q.id] }))}
                            className="text-[11px] text-ink-muted hover:text-brand font-semibold underline-offset-2 hover:underline"
                          >
                            {showCrop ? '收起原页切图对照' : '查看原页切图对照'}
                          </button>
                          {showCrop && (
                            <img
                              src={q.crop_url}
                              alt={q.label}
                              loading="lazy"
                              decoding="async"
                              className="mt-1.5 max-h-48 rounded-lg border bg-white object-contain"
                            />
                          )}
                        </div>
                      )}

                      {q.answer_text && (
                        <div className="text-xs text-emerald-700">
                          答案：<MathText text={q.answer_text} />
                        </div>
                      )}
                      {q.analysis_text && (
                        <details className="text-xs text-ink-secondary">
                          <summary className="cursor-pointer font-semibold text-brand hover:underline">查看解析</summary>
                          <div className="mt-1 rounded-lg bg-white/80 border border-border-light p-2 leading-relaxed">
                            <MathText text={q.analysis_text} />
                          </div>
                        </details>
                      )}
                    </div>
                  );
                })}
              </div>

              {totalPages > 1 && (
                <div className="pt-2 border-t border-border-light flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="text-ink-muted">
                    第 {safePage} / {totalPages} 页 · 共 {totalQuestions} 题
                  </span>
                  <div className="flex flex-wrap items-center gap-1">
                    <button
                      type="button"
                      disabled={safePage <= 1}
                      onClick={() => goToPage(safePage - 1)}
                      className="px-2.5 py-1 rounded-lg border border-border-light bg-white text-ink-secondary hover:border-brand disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-0.5 font-semibold"
                    >
                      <ChevronLeft className="w-3.5 h-3.5" /> 上一页
                    </button>
                    {buildPageNumbers(safePage, totalPages).map((item, idx) =>
                      item === 'ellipsis' ? (
                        <span key={`e-${idx}`} className="px-1.5 text-ink-muted">
                          …
                        </span>
                      ) : (
                        <button
                          key={item}
                          type="button"
                          onClick={() => goToPage(item)}
                          className={`min-w-[28px] px-2 py-1 rounded-lg border font-semibold transition ${
                            item === safePage
                              ? 'bg-brand text-white border-brand shadow-sm'
                              : 'bg-white border-border-light text-ink-secondary hover:border-brand'
                          }`}
                        >
                          {item}
                        </button>
                      ),
                    )}
                    <button
                      type="button"
                      disabled={safePage >= totalPages}
                      onClick={() => goToPage(safePage + 1)}
                      className="px-2.5 py-1 rounded-lg border border-border-light bg-white text-ink-secondary hover:border-brand disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-0.5 font-semibold"
                    >
                      下一页 <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        const n = Number(jumpPageInput);
                        if (Number.isFinite(n) && n >= 1) {
                          goToPage(Math.floor(n));
                          setJumpPageInput('');
                        }
                      }}
                      className="flex items-center gap-1 ml-1"
                    >
                      <input
                        value={jumpPageInput}
                        onChange={(e) => setJumpPageInput(e.target.value.replace(/\D/g, ''))}
                        placeholder="页码"
                        className="input w-14 py-1 px-2 text-xs text-center bg-white"
                      />
                      <button type="submit" className="px-2 py-1 rounded-lg border border-border-light bg-white hover:border-brand font-semibold text-ink-secondary">
                        跳转
                      </button>
                    </form>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      <BboxEditorModal
        question={editingBoxQ}
        onClose={() => setEditingBoxQ(null)}
        onSave={async (qid, patch) => {
          await apiPatch(`/api/book-questions/${qid}`, patch);
          toast('已重新裁剪并保存');
          qc.invalidateQueries({ queryKey: ['book-questions'] });
        }}
      />
      <QCardExportModal target={qcardTarget} onClose={() => setQcardTarget(null)} />
      <EngineQuickSetupModal
        open={Boolean(setupPrompt)}
        reason={setupPrompt?.reason}
        purpose="parse"
        onClose={() => setSetupPrompt(null)}
        onResolved={() => {
          setEngine('');
          const retry = setupPrompt?.retry;
          if (retry) setTimeout(() => retry(), 120);
        }}
      />
    </div>
  );
}
