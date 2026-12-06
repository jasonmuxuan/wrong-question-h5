import { useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, FileCode2, FileUp, Search, Sparkles, Trash2 } from 'lucide-react';
import { apiDelete, apiGet, apiPost, toast, uploadWithProgress } from '../api/client';
import { MascotBot } from '../components/CartoonArt';
import { MathText } from '../components/MathText';
import { QCardExportModal, type QCardExportTarget } from '../components/QCardExportModal';
import type { Book, BookQuestion, EngineInfo } from '../api/types';

export function BooksPage() {
  const qc = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);

  const [selectedBookId, setSelectedBookId] = useState<number | null>(null);
  const [pagesSpec, setPagesSpec] = useState('1-5');
  const [engine, setEngine] = useState('');
  const [searchQ, setSearchQ] = useState('');
  const [busy, setBusy] = useState('');
  const [qcardTarget, setQcardTarget] = useState<QCardExportTarget | null>(null);

  const booksQ = useQuery<Book[]>({ queryKey: ['books'], queryFn: () => apiGet('/api/books') });
  const enginesQ = useQuery<EngineInfo[]>({ queryKey: ['engines'], queryFn: () => apiGet('/api/engines') });

  const activeBook = booksQ.data?.find((b) => b.id === selectedBookId) || booksQ.data?.[0];

  const questionsQ = useQuery<{ total: number; items: BookQuestion[] }>({
    queryKey: ['book-questions', activeBook?.id, searchQ],
    queryFn: () =>
      apiGet(`/api/book-questions?book_id=${activeBook?.id || ''}&q=${encodeURIComponent(searchQ)}&limit=40`),
    enabled: Boolean(booksQ.data && booksQ.data.length > 0),
  });

  const handleUploadBook = async (files: FileList | null) => {
    const f = files?.[0];
    if (!f) return;
    const fd = new FormData();
    fd.append('file', f);
    fd.append('title', f.name.replace(/\.pdf$/i, ''));
    setBusy('正在上传并探测教辅 PDF…');
    try {
      const b = await uploadWithProgress<Book>('/api/books', fd);
      setSelectedBookId(b.id);
      toast(`已上传《${b.title}》（共 ${b.page_count} 页）`);
      qc.invalidateQueries({ queryKey: ['books'] });
    } finally {
      setBusy('');
    }
  };

  const handleParsePages = async (all = false) => {
    if (!activeBook) return;
    setBusy(all ? '正在全书拆题…' : `正在拆解第 ${pagesSpec} 页…`);
    try {
      const res = await apiPost<{ pages: number; questions: number }>(`/api/books/${activeBook.id}/parse`, {
        all,
        pages: all ? undefined : pagesSpec,
        engine: engine || undefined,
      });
      toast(`拆题完成：处理 ${res.pages} 页，入库 ${res.questions} 题`);
      qc.invalidateQueries({ queryKey: ['books'] });
      qc.invalidateQueries({ queryKey: ['book-questions'] });
      qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
    } finally {
      setBusy('');
    }
  };

  return (
    <div className="space-y-4">
      <div className="card p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-emerald-400 via-teal-500 to-cyan-600 flex items-center justify-center shadow-[0_6px_16px_rgba(16,185,129,0.3)] shrink-0">
            <BookOpen className="w-6 h-6 text-white" />
          </div>
          <div>
            <h1 className="text-lg font-extrabold flex items-center gap-2">
              教辅 PDF 拆题与检索库
              <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-emerald-100 text-emerald-800">
                FTS5 极速搜题
              </span>
            </h1>
            <p className="text-xs text-ink-muted mt-0.5">
              上传本地教辅 PDF → MinerU / 视觉 API 按页拆题入库 → 为本周错题匹配同类变式题
            </p>
          </div>
        </div>
        <button onClick={() => fileRef.current?.click()} className="btn btn-primary text-xs">
          <FileUp className="w-4 h-4" /> 上传教辅 PDF
        </button>
        <input
          ref={fileRef}
          type="file"
          accept=".pdf"
          className="hidden"
          onChange={(e) => {
            handleUploadBook(e.target.files);
            e.target.value = '';
          }}
        />
      </div>

      {busy && <div className="card p-3 bg-blue-50 border-blue-200 text-xs font-semibold text-brand">{busy}</div>}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* 左侧教辅列表 */}
        <div className="lg:col-span-4 space-y-2.5">
          {(booksQ.data || []).map((b) => (
            <div
              key={b.id}
              onClick={() => setSelectedBookId(b.id)}
              className={`card p-3.5 cursor-pointer transition ${
                activeBook?.id === b.id ? 'border-brand ring-2 ring-blue-100' : 'hover:border-slate-300'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="font-bold text-sm text-ink-primary">{b.title}</div>
                <button
                  onClick={async (e) => {
                    e.stopPropagation();
                    await apiDelete(`/api/books/${b.id}`);
                    qc.invalidateQueries({ queryKey: ['books'] });
                  }}
                  className="text-ink-muted hover:text-rose-600"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
              <div className="text-xs text-ink-muted mt-1 flex flex-wrap gap-2">
                <span>{b.page_count} 页</span>
                <span>{b.has_text_layer ? '有文字层' : '扫描版'}</span>
                <span className="text-brand font-semibold">已拆 {b.question_count} 题</span>
              </div>
            </div>
          ))}
          {(!booksQ.data || booksQ.data.length === 0) && (
            <div className="card p-6 text-center flex flex-col items-center gap-2 text-xs text-ink-muted">
              <MascotBot mood="happy" size={56} />
              <div>尚未上传教辅 PDF，可先上传一本或去「周集切题」加载演示数据。</div>
            </div>
          )}
        </div>

        {/* 右侧拆题与题目检索 */}
        <div className="lg:col-span-8 space-y-3">
          {activeBook && (
            <div className="card p-4 space-y-3">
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
                <button onClick={() => handleParsePages(false)} className="btn btn-primary text-xs">
                  <Sparkles className="w-3.5 h-3.5" /> 拆解指定页
                </button>
                <button onClick={() => handleParsePages(true)} className="btn btn-soft text-xs">
                  全书拆题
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
                    <FileCode2 className="w-3.5 h-3.5" /> 全书转题卡 (.qcards/.json)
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

              <div className="relative">
                <Search className="w-4 h-4 text-ink-muted absolute left-3 top-2.5" />
                <input
                  value={searchQ}
                  onChange={(e) => setSearchQ(e.target.value)}
                  placeholder="输入题干关键词或知识点搜题（FTS5 全文检索）"
                  className="input pl-9"
                />
              </div>

              <div className="text-xs text-ink-muted">命中 {questionsQ.data?.total || 0} 题</div>

              <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1">
                {(questionsQ.data?.items || []).map((q) => (
                  <div key={q.id} className="border border-border-light rounded-xl p-3 bg-subtle space-y-2">
                    <div className="flex items-center justify-between text-xs">
                      <div className="flex flex-wrap gap-1.5 items-center">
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
              </div>
            </div>
          )}
        </div>
      </div>

      <QCardExportModal target={qcardTarget} onClose={() => setQcardTarget(null)} />
    </div>
  );
}
