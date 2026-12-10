import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, CheckSquare, FileCode2, FileUp, History, Layers, Search, Sparkles, Square, Trash2, X } from 'lucide-react';
import { apiDelete, apiGet, apiPost, isEngineConfigError, toast, uploadWithProgress } from '../api/client';
import { MascotBot } from '../components/CartoonArt';
import { EngineQuickSetupModal } from '../components/EngineQuickSetupModal';
import { MathText } from '../components/MathText';
import { QCardExportModal, type QCardExportTarget } from '../components/QCardExportModal';
import type { Book, BookParseBatch, BookParsedPageSummary, BookQuestion, EngineInfo, JobInfo } from '../api/types';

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

export function BooksPage() {
  const qc = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);

  const [selectedBookId, setSelectedBookId] = useState<number | null>(null);
  const [checkedBookIds, setCheckedBookIds] = useState<number[]>([]);
  const [pagesSpec, setPagesSpec] = useState('1-5');
  const [engine, setEngine] = useState('');
  const [searchQ, setSearchQ] = useState('');
  const [searchScope, setSearchScope] = useState<'current' | 'checked' | 'all'>('current');
  const [pageFilterSpec, setPageFilterSpec] = useState('');
  const [pageLimit, setPageLimit] = useState(60);
  const [busy, setBusy] = useState('');
  const [activeJob, setActiveJob] = useState<JobInfo | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [qcardTarget, setQcardTarget] = useState<QCardExportTarget | null>(null);
  const [setupPrompt, setSetupPrompt] = useState<{ reason: string; retry?: () => void } | null>(null);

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
    setPageLimit(60);
  }, [activeBook?.id]);

  const effectiveSearchScope =
    searchScope === 'checked' && validCheckedIds.length === 0 ? 'current' : searchScope;

  const filteredPagesList = useMemo(
    () => (effectiveSearchScope === 'current' && pageFilterSpec.trim() ? expandPagesSpec(pageFilterSpec, activeBook?.page_count || 99999) : []),
    [effectiveSearchScope, pageFilterSpec, activeBook?.page_count],
  );

  const questionsQ = useQuery<{ total: number; items: BookQuestion[] }>({
    queryKey: [
      'book-questions',
      effectiveSearchScope,
      activeBook?.id,
      validCheckedIds.join(','),
      effectiveSearchScope === 'current' ? pageFilterSpec.trim() : '',
      searchQ,
      pageLimit,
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
      params.set('limit', String(pageLimit));
      return apiGet(`/api/book-questions?${params.toString()}`);
    },
    enabled: books.length > 0,
  });

  useEffect(() => {
    if (!activeJob || !['queued', 'running'].includes(activeJob.status)) return;
    const timer = window.setInterval(async () => {
      try {
        const j = await apiGet<JobInfo>(`/api/jobs/${activeJob.id}`, true);
        setActiveJob(j);
        qc.invalidateQueries({ queryKey: ['books'] });
        qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
        if (!['queued', 'running'].includes(j.status)) {
          window.clearInterval(timer);
          qc.invalidateQueries({ queryKey: ['book-questions'] });
          qc.invalidateQueries({ queryKey: ['book-parse-batches'] });
          if (j.status === 'done') {
            toast(j.message || '教辅拆题完成');
          } else if (j.status === 'failed') {
            toast(j.error || j.message || '拆题失败', 'err');
          } else if (j.status === 'canceled') {
            toast('已取消拆题任务');
          }
        }
      } catch {
        window.clearInterval(timer);
      }
    }, 900);
    return () => window.clearInterval(timer);
  }, [activeJob, qc]);

  const toggleCheckedBook = (bid: number) => {
    setCheckedBookIds((prev) => (prev.includes(bid) ? prev.filter((x) => x !== bid) : [...prev, bid]));
  };

  const handleUploadBooks = async (files: FileList | File[] | null) => {
    if (!files || files.length === 0) return;
    const allFiles = Array.from(files);
    const pdfs = allFiles.filter((f) => f.name.toLowerCase().endsWith('.pdf'));
    if (pdfs.length === 0) {
      toast('请选择 PDF 格式的教辅文件', 'err');
      return;
    }
    if (pdfs.length < allFiles.length) {
      toast(`已忽略 ${allFiles.length - pdfs.length} 个非 PDF 文件`, 'err');
    }

    const uploaded: Book[] = [];
    try {
      for (let i = 0; i < pdfs.length; i += 1) {
        const f = pdfs[i];
        const fd = new FormData();
        fd.append('file', f);
        fd.append('title', f.name.replace(/\.pdf$/i, ''));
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
            : `已批量上传 ${uploaded.length} 本教辅并自动勾选，可直接批量拆题`,
        );
      }
    } finally {
      setBusy('');
    }
  };

  const handleParsePages = async (all = false) => {
    const targetIds = validCheckedIds.length > 0 ? validCheckedIds : activeBook ? [activeBook.id] : [];
    if (targetIds.length === 0) return;

    if (targetIds.length > 1 || all) {
      setBusy(
        targetIds.length > 1
          ? `正在提交 ${targetIds.length} 本教辅批量拆题任务…`
          : `正在提交《${activeBook?.title || ''}》全书拆题任务…`,
      );
      try {
        const res = await apiPost<{
          job_id?: number;
          queued_books?: number;
          queued_pages?: number;
          pages?: number;
          questions?: number;
          message?: string;
        }>('/api/books/batch-parse', {
          book_ids: targetIds,
          all,
          pages: all ? undefined : pagesSpec,
          engine: engine || undefined,
          async: true,
        });
        if (res.job_id) {
          setActiveJob({
            id: res.job_id,
            kind: 'books_batch_parse',
            status: 'running',
            progress: 0,
            total: res.queued_pages || 0,
            message: `已启动 ${res.queued_books || targetIds.length} 本教辅拆题（共 ${res.queued_pages || 0} 页）`,
          });
        } else {
          toast(res.message || '所选页均已拆题');
        }
      } catch (err) {
        if (isEngineConfigError(err)) {
          setSetupPrompt({
            reason: err instanceof Error ? err.message : '拆题引擎未配置',
            retry: () => handleParsePages(all),
          });
        }
      } finally {
        setBusy('');
      }
      return;
    }

    const bid = targetIds[0];
    setBusy(`正在拆解第 ${pagesSpec} 页…`);
    try {
      const res = await apiPost<{ pages: number; questions: number; message?: string }>(`/api/books/${bid}/parse`, {
        all: false,
        pages: pagesSpec,
        engine: engine || undefined,
      });
      toast(res.message || `拆题完成：处理 ${res.pages} 页，入库 ${res.questions} 题`);
      if (res.pages > 0 && validCheckedIds.length <= 1) {
        setSearchScope('current');
        setPageFilterSpec(pagesSpec.trim());
        setPageLimit(60);
      }
      qc.invalidateQueries({ queryKey: ['books'] });
      qc.invalidateQueries({ queryKey: ['book-questions'] });
      qc.invalidateQueries({ queryKey: ['book-parse-batches'] });
      qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
    } catch (err) {
      if (isEngineConfigError(err)) {
        setSetupPrompt({
          reason: err instanceof Error ? err.message : '拆题引擎未配置',
          retry: () => handleParsePages(all),
        });
      }
    } finally {
      setBusy('');
    }
  };

  const defaultParseInfo = (enginesQ.data || []).find(
    (e) => e.name === (engine || settingsQ.data?.default_parse_engine),
  );
  const needsEngineSetup = Boolean(
    defaultParseInfo && (!defaultParseInfo.configured || defaultParseInfo.name === 'mock'),
  );

  const isJobRunning = Boolean(activeJob && ['queued', 'running'].includes(activeJob.status));
  const parseTargetCount = validCheckedIds.length > 0 ? validCheckedIds.length : activeBook ? 1 : 0;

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
              教辅 PDF 拆题与检索库
              <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-emerald-100 text-emerald-800">
                支持多本上传拆题
              </span>
            </h1>
            <p className="text-xs text-ink-muted mt-0.5">
              可一次多选或拖拽多本教辅 PDF 上传 → 勾选多本批量按页/全书拆题入库 → 为错题一对多匹配同类变式
            </p>
          </div>
        </div>
        <button onClick={() => fileRef.current?.click()} className="btn btn-primary text-xs">
          <FileUp className="w-4 h-4" /> 上传教辅 PDF（支持多选）
        </button>
        <input
          ref={fileRef}
          type="file"
          accept=".pdf"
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

      {activeJob && (
        <div
          className={`card p-3.5 space-y-2 border ${
            activeJob.status === 'failed'
              ? 'bg-rose-50 border-rose-200'
              : activeJob.status === 'done'
              ? 'bg-emerald-50 border-emerald-200'
              : 'bg-blue-50/80 border-blue-200'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="font-bold text-ink-primary flex items-center gap-2">
              <Layers className="w-4 h-4 text-brand" />
              <span>{activeJob.message}</span>
            </div>
            <div className="flex items-center gap-2">
              <span className="font-semibold text-ink-secondary">
                {activeJob.progress} / {activeJob.total || 1} 页
              </span>
              {isJobRunning ? (
                <button
                  onClick={async () => {
                    await apiPost(`/api/jobs/${activeJob.id}/cancel`);
                    toast('正在取消批量拆题任务…');
                  }}
                  className="btn btn-outline text-[11px] py-0.5 px-2 text-rose-600"
                >
                  取消任务
                </button>
              ) : (
                <button onClick={() => setActiveJob(null)} className="text-ink-muted hover:text-ink-primary">
                  <X className="w-4 h-4" />
                </button>
              )}
            </div>
          </div>
          <div className="h-2 rounded-full bg-white/80 overflow-hidden border border-slate-200">
            <div
              className={`h-full transition-all duration-300 ${
                activeJob.status === 'failed'
                  ? 'bg-rose-500'
                  : activeJob.status === 'done'
                  ? 'bg-emerald-500'
                  : 'bg-brand'
              }`}
              style={{
                width: `${
                  activeJob.total > 0 ? Math.min(100, Math.round((activeJob.progress / activeJob.total) * 100)) : 0
                }%`,
              }}
            />
          </div>
        </div>
      )}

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
                      title="勾选参与多本批量拆题或联合检索"
                      className="mt-1 h-4 w-4 rounded border-slate-300 text-brand focus:ring-brand cursor-pointer shrink-0"
                    />
                    <div className="min-w-0">
                      <div className="font-bold text-sm text-ink-primary break-words">{b.title}</div>
                      <div className="text-xs text-ink-muted mt-1 flex flex-wrap gap-2">
                        <span>{b.page_count} 页</span>
                        <span>{b.has_text_layer ? '有文字层' : '扫描版'}</span>
                        <span className="text-emerald-700 font-medium">
                          已拆 {b.parsed_pages}/{b.page_count} 页
                        </span>
                        <span className="text-brand font-semibold">共 {b.question_count} 题</span>
                      </div>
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
              <div>尚未上传教辅 PDF，可一次拖入或多选多本 PDF 上传。</div>
            </div>
          )}
        </div>

        {/* 右侧拆题与题目检索 */}
        <div className="lg:col-span-8 space-y-3">
          {activeBook && (
            <div className="card p-4 space-y-3">
              {/* 拆题目标提示条 */}
              <div className="rounded-xl bg-subtle border border-border-light px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-bold text-ink-primary">
                    {validCheckedIds.length > 0
                      ? `批量拆题目标（已勾选 ${validCheckedIds.length} 本）：`
                      : `当前浏览教辅：`}
                  </span>
                  {validCheckedIds.length > 0 ? (
                    books
                      .filter((b) => validCheckedIds.includes(b.id))
                      .map((b) => (
                        <span
                          key={b.id}
                          className="px-2 py-0.5 rounded-full bg-blue-50 border border-blue-200 text-brand font-semibold"
                        >
                          {b.title}
                        </span>
                      ))
                  ) : (
                    <span className="px-2 py-0.5 rounded-full bg-white border border-border-light text-ink-secondary font-semibold">
                      {activeBook.title}（勾选左侧复选框可多本同时拆题）
                    </span>
                  )}
                </div>
                {validCheckedIds.length > 0 && (
                  <button
                    onClick={() => setCheckedBookIds([])}
                    className="text-[11px] text-ink-muted hover:text-ink-primary underline"
                  >
                    仅拆当前浏览
                  </button>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <input
                  value={pagesSpec}
                  onChange={(e) => setPagesSpec(e.target.value)}
                  placeholder="页码如 1-5,8"
                  className="input w-32 text-xs"
                />
                <select value={engine} onChange={(e) => setEngine(e.target.value)} className="input w-auto text-xs">
                  <option value="">拆题引擎：默认</option>
                  {enginesQ.data?.map((e) => (
                    <option key={e.name} value={e.name}>
                      {e.label}
                    </option>
                  ))}
                </select>
                <button
                  disabled={isJobRunning || parseTargetCount === 0}
                  onClick={() => handleParsePages(false)}
                  className="btn btn-primary text-xs"
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  {validCheckedIds.length > 1
                    ? `批量拆解指定页 (${validCheckedIds.length}本)`
                    : '拆解指定页'}
                </button>
                <button
                  disabled={isJobRunning || parseTargetCount === 0}
                  onClick={() => handleParsePages(true)}
                  className="btn btn-soft text-xs"
                >
                  {validCheckedIds.length > 1
                    ? `批量全书拆题 (${validCheckedIds.length}本)`
                    : '全书拆题'}
                </button>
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
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <div className="relative flex-1 min-w-[220px]">
                  <Search className="w-4 h-4 text-ink-muted absolute left-3 top-2.5" />
                  <input
                    value={searchQ}
                    onChange={(e) => {
                      setSearchQ(e.target.value);
                      setPageLimit(60);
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
                          setPageLimit(60);
                        }}
                        placeholder="指定页码如 64-75"
                        className="input w-28 text-xs py-1 px-2 bg-white"
                      />
                      {(parseBatchesQ.data?.parsed_pages || []).length > 0 && (
                        <select
                          value={/^\d+$/.test(pageFilterSpec.trim()) ? pageFilterSpec.trim() : ''}
                          onChange={(e) => {
                            setPageFilterSpec(e.target.value);
                            setPageLimit(60);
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
                        setPageLimit(60);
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
                            setPageLimit(Math.max(60, batch.question_count || 60));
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

              <div className="flex items-center justify-between text-xs text-ink-muted">
                <span>
                  当前显示 {questionsQ.data?.items?.length || 0} / 命中 {questionsQ.data?.total || 0} 题
                  {effectiveSearchScope === 'current' && pageFilterSpec.trim() ? `（页码筛选：${pageFilterSpec.trim()}）` : ''}
                </span>
                {effectiveSearchScope === 'current' && pageFilterSpec.trim() && (
                  <button
                    onClick={() => {
                      setPageFilterSpec('');
                      setPageLimit(60);
                    }}
                    className="text-brand hover:underline font-semibold"
                  >
                    查看全部页码
                  </button>
                )}
              </div>

              <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1">
                {(questionsQ.data?.items || []).map((q) => (
                  <div key={q.id} className="border border-border-light rounded-xl p-3 bg-subtle space-y-2">
                    <div className="flex items-center justify-between text-xs">
                      <div className="flex flex-wrap gap-1.5 items-center">
                        {effectiveSearchScope !== 'current' && q.book_title && (
                          <span className="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 font-semibold text-[11px]">
                            {q.book_title}
                          </span>
                        )}
                        <span className="font-bold text-ink-primary">{q.label}</span>
                        <span className="px-2 py-0.5 rounded-full bg-white border text-[11px]">P{q.pdf_page}</span>
                        <span className="px-2 py-0.5 rounded-full bg-blue-50 text-brand text-[11px] font-semibold">{q.qtype}</span>
                        {q.knowledge_points.map((kp) => (
                          <span key={kp} className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-[11px]">
                            {kp}
                          </span>
                        ))}
                      </div>
                      <button
                        onClick={() =>
                          setQcardTarget({
                            title: `教辅题 #${q.id} (${q.label || `P${q.pdf_page}`})`,
                            source_type: 'book_questions',
                            book_question_ids: [q.id],
                          })
                        }
                        className="btn btn-outline text-[11px] py-0.5 px-2 shrink-0"
                      >
                        <FileCode2 className="w-3 h-3" /> 转题卡
                      </button>
                    </div>
                    <div className="text-sm text-ink-primary">
                      <MathText text={q.stem_text} />
                    </div>
                    {q.crop_url && (
                      <img src={q.crop_url} alt={q.label} className="max-h-40 rounded-lg border bg-white object-contain" />
                    )}
                    {q.answer_text && (
                      <div className="text-xs text-emerald-700">
                        答案：<MathText text={q.answer_text} />
                      </div>
                    )}
                  </div>
                ))}
                {(questionsQ.data?.total || 0) > (questionsQ.data?.items?.length || 0) && (
                  <div className="pt-2 text-center">
                    <button
                      onClick={() => setPageLimit((n) => n + 60)}
                      className="btn btn-outline text-xs"
                    >
                      加载更多（已显示 {questionsQ.data!.items.length} / 共 {questionsQ.data!.total} 题）
                    </button>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>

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
