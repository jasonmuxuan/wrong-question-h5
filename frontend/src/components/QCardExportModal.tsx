import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Clock, Copy, Download, Eye, FileCode2, History, Package, RefreshCw, Sparkles, Trash2, X } from 'lucide-react';
import { apiDelete, apiGet, apiPost, toast } from '../api/client';
import { QCardRichText } from './MathText';
import type { EngineInfo } from '../api/types';

interface ParsedQCard {
  id: string;
  questionNo?: string;
  questionType?: string;
  difficultyLevel?: string;
  stem?: string;
  options?: Array<{ label: string; text: string }>;
  answer?: string[];
  explanation?: string;
  knowledgePoints?: string[];
}

export interface QCardExportTarget {
  title: string;
  source_type: 'wrong_items' | 'book_questions' | 'handout' | 'ai_variants';
  cycle_id?: number;
  wrong_item_ids?: number[];
  book_id?: number;
  book_pages?: number[];
  book_question_ids?: number[];
  handout_id?: number;
  handout_scope?: 'wrong_and_variants' | 'variants_only' | 'wrong_only';
  ai_variant_ids?: number[];
}

interface HistorySummary {
  id: number;
  source_type: string;
  source_key: string;
  paper_name: string;
  filename_base: string;
  course_name: string;
  handout_scope: string;
  count: number;
  media_count: number;
  has_ai_enrich: boolean;
  enriched_count: number;
  engine: string;
  model: string;
  created_at: string;
}

interface HistoryDetail extends HistorySummary {
  qcards_text: string;
  json_text: string;
  request_params?: {
    course_name?: string;
    paper_name?: string;
    include_images?: boolean;
  };
}

interface LookupResponse {
  source_key: string;
  created_now: boolean;
  latest: HistoryDetail | null;
  history: HistorySummary[];
}

export function QCardExportModal({
  target,
  onClose,
}: {
  target: QCardExportTarget | null;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const coursesQ = useQuery<{ courses: Array<{ courseName: string }> }>({
    queryKey: ['qcard-courses'],
    queryFn: () => apiGet('/api/qcards/courses'),
    enabled: Boolean(target),
  });
  const enginesQ = useQuery<EngineInfo[]>({
    queryKey: ['engines'],
    queryFn: () => apiGet('/api/engines'),
    enabled: Boolean(target),
  });

  const [tab, setTab] = useState<'preview' | 'qcards' | 'json'>('preview');
  const [courseName, setCourseName] = useState('');
  const [paperName, setPaperName] = useState('');
  const [handoutScope, setHandoutScope] = useState<'wrong_and_variants' | 'variants_only' | 'wrong_only'>('wrong_and_variants');
  const [includeImages, setIncludeImages] = useState(false);
  const [engine, setEngine] = useState('');
  const [forceEnrich, setForceEnrich] = useState(true);

  const [sourceKey, setSourceKey] = useState('');
  const [activeRecord, setActiveRecord] = useState<HistoryDetail | null>(null);
  const [historyList, setHistoryList] = useState<HistorySummary[]>([]);
  const [showAllHistory, setShowAllHistory] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(true);

  const [loading, setLoading] = useState(false);
  const [converting, setConverting] = useState(false);
  const [enriching, setEnriching] = useState(false);
  const [copied, setCopied] = useState(false);

  const refreshHistory = useCallback(
    async (key: string, allMode: boolean) => {
      const qs = !allMode && key ? `?source_key=${encodeURIComponent(key)}&limit=30` : '?limit=40';
      const res = await apiGet<{ items: HistorySummary[] }>(`/api/qcards/history${qs}`);
      setHistoryList(res.items);
    },
    [],
  );

  const applyRecord = useCallback((rec: HistoryDetail | null) => {
    setActiveRecord(rec);
    if (rec?.request_params) {
      setCourseName(rec.request_params.course_name || '');
      setPaperName(rec.request_params.paper_name || '');
      setIncludeImages(Boolean(rec.request_params.include_images));
    }
  }, []);

  // 打开弹窗或切换讲义范围时：优先读取已有历史记录（不重复转换），仅首次无记录时生成并存入历史
  useEffect(() => {
    if (!target) {
      setActiveRecord(null);
      setHistoryList([]);
      setSourceKey('');
      return;
    }
    const scope = target.handout_scope || 'wrong_and_variants';
    setHandoutScope(scope);
    setCourseName('');
    setPaperName('');
    setIncludeImages(false);
    setShowAllHistory(false);

    let cancelled = false;
    setLoading(true);
    apiPost<LookupResponse>('/api/qcards/lookup', {
      source_type: target.source_type,
      cycle_id: target.cycle_id,
      wrong_item_ids: target.wrong_item_ids,
      book_id: target.book_id,
      book_pages: target.book_pages,
      book_question_ids: target.book_question_ids,
      handout_id: target.handout_id,
      handout_scope: target.source_type === 'handout' ? scope : undefined,
      ai_variant_ids: target.ai_variant_ids,
      auto_create: true,
    })
      .then((res) => {
        if (cancelled) return;
        setSourceKey(res.source_key);
        setHistoryList(res.history);
        applyRecord(res.latest);
        if (res.created_now) {
          toast('已首次转换并保存至题卡历史记录');
        }
      })
      .catch(() => {
        if (!cancelled) applyRecord(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [target, applyRecord]);

  useEffect(() => {
    if (!target || !sourceKey) return;
    refreshHistory(sourceKey, showAllHistory).catch(() => {});
  }, [target, sourceKey, showAllHistory, refreshHistory]);

  const parsedCards = useMemo<ParsedQCard[]>(() => {
    const raw = activeRecord?.qcards_text || '';
    if (!raw) return [];
    const cards: ParsedQCard[] = [];
    for (const line of raw.split('\n')) {
      const t = line.trim();
      if (!t) continue;
      try {
        const obj = JSON.parse(t);
        if (obj?.event === 'question' && obj?.data) {
          cards.push(obj.data as ParsedQCard);
        }
      } catch {
        /* 忽略非 JSON 行 */
      }
    }
    return cards;
  }, [activeRecord?.qcards_text]);

  if (!target) return null;

  const currentText = activeRecord ? (tab === 'json' ? activeRecord.json_text : activeRecord.qcards_text) : '';

  const handleLookupScope = async (nextScope: 'wrong_and_variants' | 'variants_only' | 'wrong_only') => {
    setHandoutScope(nextScope);
    setLoading(true);
    try {
      const res = await apiPost<LookupResponse>('/api/qcards/lookup', {
        source_type: target.source_type,
        cycle_id: target.cycle_id,
        wrong_item_ids: target.wrong_item_ids,
        book_id: target.book_id,
        book_pages: target.book_pages,
        book_question_ids: target.book_question_ids,
        handout_id: target.handout_id,
        handout_scope: nextScope,
        ai_variant_ids: target.ai_variant_ids,
        auto_create: true,
      });
      setSourceKey(res.source_key);
      applyRecord(res.latest);
      if (showAllHistory) {
        await refreshHistory(res.source_key, true);
      } else {
        setHistoryList(res.history);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleReconvert = async () => {
    setConverting(true);
    try {
      const saved = await apiPost<HistoryDetail>('/api/qcards/convert', {
        source_type: target.source_type,
        cycle_id: target.cycle_id,
        wrong_item_ids: target.wrong_item_ids,
        book_id: target.book_id,
        book_pages: target.book_pages,
        book_question_ids: target.book_question_ids,
        handout_id: target.handout_id,
        handout_scope: target.source_type === 'handout' ? handoutScope : undefined,
        ai_variant_ids: target.ai_variant_ids,
        course_name: courseName || undefined,
        paper_name: paperName.trim() || undefined,
        include_images: includeImages,
        save_history: true,
      });
      applyRecord(saved);
      await refreshHistory(saved.source_key, showAllHistory);
      toast(`已重新转换并存为历史记录 #${saved.id}`);
    } finally {
      setConverting(false);
    }
  };

  const handleEnrich = async () => {
    setEnriching(true);
    try {
      const saved = await apiPost<HistoryDetail>('/api/qcards/enrich', {
        source_type: target.source_type,
        cycle_id: target.cycle_id,
        wrong_item_ids: target.wrong_item_ids,
        book_id: target.book_id,
        book_pages: target.book_pages,
        book_question_ids: target.book_question_ids,
        handout_id: target.handout_id,
        handout_scope: target.source_type === 'handout' ? handoutScope : undefined,
        ai_variant_ids: target.ai_variant_ids,
        course_name: courseName || undefined,
        paper_name: paperName.trim() || undefined,
        include_images: includeImages,
        engine: engine || undefined,
        force: forceEnrich,
      });
      applyRecord(saved);
      await refreshHistory(saved.source_key, showAllHistory);
      qc.invalidateQueries({ queryKey: ['wrong-items'] });
      qc.invalidateQueries({ queryKey: ['book-questions'] });
      qc.invalidateQueries({ queryKey: ['handout'] });
      qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
      toast(
        saved.enriched_count
          ? `已生成 ${saved.enriched_count} 题标准答案与纯解题解析，已写入 .qcards/.json 并存为历史记录 #${saved.id}`
          : `已同步最新题目并存为历史记录 #${saved.id}`,
      );
    } finally {
      setEnriching(false);
    }
  };

  const handleLoadHistoryItem = async (id: number) => {
    setLoading(true);
    try {
      const rec = await apiGet<HistoryDetail>(`/api/qcards/history/${id}`);
      applyRecord(rec);
    } finally {
      setLoading(false);
    }
  };

  const handleDeleteHistoryItem = async (id: number) => {
    await apiDelete(`/api/qcards/history/${id}`);
    const next = historyList.filter((x) => x.id !== id);
    setHistoryList(next);
    if (activeRecord?.id === id) {
      if (next.length > 0) {
        await handleLoadHistoryItem(next[0].id);
      } else {
        setActiveRecord(null);
      }
    }
    toast('已删除该条题卡历史记录');
  };

  const handleCopy = async () => {
    if (!currentText) return;
    try {
      await navigator.clipboard.writeText(currentText);
      setCopied(true);
      toast(`已复制 ${tab === 'qcards' ? '.qcards (JSONL)' : '.json'} 内容`);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      toast('复制失败，请手动选中复制', 'err');
    }
  };

  const triggerHistoryDownload = (id: number, base: string, fmt: 'qcards' | 'json' | 'zip') => {
    const filename = fmt === 'zip' ? `${base}_题卡包.zip` : `${base}.${fmt}`;
    const a = document.createElement('a');
    a.href = `/api/qcards/history/${id}/download?format=${fmt}`;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast(`已下载 ${filename}`);
  };

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 bg-slate-900/55 backdrop-blur-[2px] flex items-center justify-center p-3 sm:p-4"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card p-4 sm:p-5 max-w-5xl w-full max-h-[92vh] flex flex-col gap-3 shadow-2xl"
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <FileCode2 className="w-5 h-5 text-indigo-600 shrink-0" />
            <div className="min-w-0">
              <div className="font-extrabold text-sm sm:text-base truncate flex items-center gap-2">
                题卡转换导出（{target.title}）
                {activeRecord && (
                  <span className="px-2 py-0.5 rounded-full text-[10.5px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200 shrink-0">
                    当前加载：历史 #{activeRecord.id}
                    {activeRecord.has_ai_enrich ? ' · 含AI答案解析' : ''}
                  </span>
                )}
              </div>
              <div className="text-[11px] text-ink-muted">
                已启用历史记录缓存：再次打开直接读取已保存版本，无需重复转换；AI 生成的答案解析会同步保存到 .qcards / .json 并留存历史
              </div>
            </div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              onClick={() => setHistoryOpen((v) => !v)}
              className="btn btn-soft text-xs py-1 px-2.5"
            >
              <History className="w-3.5 h-3.5" /> 历史记录 ({historyList.length})
            </button>
            <button onClick={onClose} className="btn btn-outline text-xs py-1 px-2.5">
              <X className="w-3.5 h-3.5" /> 关闭
            </button>
          </div>
        </div>

        {/* 参数控制栏（修改后点击「重新转换并存历史」生效，避免频繁重算） */}
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-2.5 bg-subtle/70 border border-border-light rounded-xl p-3">
          <div>
            <label className="block text-[11px] font-bold text-ink-muted mb-1">课程白名单（courseName）</label>
            <select
              value={courseName}
              onChange={(e) => setCourseName(e.target.value)}
              className="input text-xs py-1.5"
            >
              <option value="">自动识别（当前：{activeRecord?.course_name || '…'}）</option>
              {(coursesQ.data?.courses || []).map((c) => (
                <option key={c.courseName} value={c.courseName}>
                  {c.courseName}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[11px] font-bold text-ink-muted mb-1">题卡卷名 / 文件主名</label>
            <input
              value={paperName}
              onChange={(e) => setPaperName(e.target.value)}
              placeholder={activeRecord?.paper_name || '自动命名'}
              className="input text-xs py-1.5"
            />
          </div>
          {target.source_type === 'handout' ? (
            <div>
              <label className="block text-[11px] font-bold text-ink-muted mb-1">包含范围</label>
              <select
                value={handoutScope}
                onChange={(e) => handleLookupScope(e.target.value as 'wrong_and_variants' | 'variants_only' | 'wrong_only')}
                className="input text-xs py-1.5"
              >
                <option value="wrong_and_variants">错题原题 + 举一反三变式</option>
                <option value="variants_only">仅举一反三变式题</option>
                <option value="wrong_only">仅错题原题</option>
              </select>
            </div>
          ) : (
            <div className="flex items-end pb-1">
              <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-ink-secondary cursor-pointer">
                <input
                  type="checkbox"
                  checked={includeImages}
                  onChange={(e) => setIncludeImages(e.target.checked)}
                  className="rounded"
                />
                嵌入相对题图路径 (media/)
              </label>
            </div>
          )}
          <div className="flex items-end justify-end">
            <button
              onClick={handleReconvert}
              disabled={converting || enriching}
              className="btn btn-outline w-full sm:w-auto text-xs py-1.5 px-3 bg-white"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${converting ? 'animate-spin' : ''}`} />
              {converting ? '转换中…' : '重新转换并存历史'}
            </button>
          </div>
        </div>

        {/* AI 重新生成标准答案、纯解题解析与知识点匹配 */}
        <div className="flex flex-wrap items-center justify-between gap-2 bg-violet-50/70 border border-violet-200/80 rounded-xl px-3 py-2">
          <div className="text-[11px] text-violet-900 font-semibold">
            题目解析仅保留纯解题思路（不含错因）；AI 生成后会自动写入题卡 .qcards &amp; .json 并存为一条新历史记录
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select value={engine} onChange={(e) => setEngine(e.target.value)} className="input w-auto text-xs py-1">
              <option value="">引擎：默认配置</option>
              {(enginesQ.data || []).map((e) => (
                <option key={e.name} value={e.name}>
                  {e.label}
                </option>
              ))}
            </select>
            <label className="inline-flex items-center gap-1 text-[11px] text-ink-secondary cursor-pointer">
              <input
                type="checkbox"
                checked={forceEnrich}
                onChange={(e) => setForceEnrich(e.target.checked)}
                className="rounded"
              />
              全部重新生成
            </label>
            <button
              onClick={handleEnrich}
              disabled={enriching || loading || converting}
              className="btn bg-violet-600 hover:bg-violet-700 text-white text-xs py-1 px-3"
            >
              <Sparkles className={`w-3.5 h-3.5 ${enriching ? 'animate-spin' : ''}`} />
              {enriching ? '正在生成并存历史…' : 'AI 生成答案与解析并存历史'}
            </button>
          </div>
        </div>

        {/* 主区域：左侧/上方预览 + 可折叠历史记录列表 */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 flex-1 min-h-[260px] overflow-hidden">
          <div className={`${historyOpen ? 'lg:col-span-8' : 'lg:col-span-12'} flex flex-col gap-2 min-h-[240px] overflow-hidden`}>
            {/* 切换与操作栏 */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 flex-wrap">
                <button
                  onClick={() => setTab('preview')}
                  className={`px-3 py-1.5 rounded-lg text-xs font-bold transition flex items-center gap-1 ${
                    tab === 'preview' ? 'bg-indigo-600 text-white' : 'bg-white border border-border-light text-ink-secondary'
                  }`}
                >
                  <Eye className="w-3.5 h-3.5" /> 题卡渲染预览
                </button>
                <button
                  onClick={() => setTab('qcards')}
                  className={`px-3 py-1.5 rounded-lg text-xs font-bold transition ${
                    tab === 'qcards' ? 'bg-indigo-600 text-white' : 'bg-white border border-border-light text-ink-secondary'
                  }`}
                >
                  .qcards (JSONL)
                </button>
                <button
                  onClick={() => setTab('json')}
                  className={`px-3 py-1.5 rounded-lg text-xs font-bold transition ${
                    tab === 'json' ? 'bg-indigo-600 text-white' : 'bg-white border border-border-light text-ink-secondary'
                  }`}
                >
                  .json (整包)
                </button>
                {activeRecord && (
                  <span className="ml-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-[11px] font-bold">
                    共 {activeRecord.count} 题{activeRecord.media_count > 0 ? ` · ${activeRecord.media_count} 张配图` : ''}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                <button onClick={handleCopy} disabled={!currentText} className="btn btn-outline text-xs py-1 px-2.5">
                  {copied ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                  {copied ? '已复制' : '复制'}
                </button>
                <button
                  onClick={() => activeRecord && triggerHistoryDownload(activeRecord.id, activeRecord.filename_base, 'qcards')}
                  disabled={!activeRecord}
                  className="btn btn-primary text-xs py-1 px-2.5"
                >
                  <Download className="w-3.5 h-3.5" /> 下载 .qcards
                </button>
                <button
                  onClick={() => activeRecord && triggerHistoryDownload(activeRecord.id, activeRecord.filename_base, 'json')}
                  disabled={!activeRecord}
                  className="btn btn-soft text-xs py-1 px-2.5"
                >
                  <Download className="w-3.5 h-3.5" /> 下载 .json
                </button>
                <button
                  onClick={() => activeRecord && triggerHistoryDownload(activeRecord.id, activeRecord.filename_base, 'zip')}
                  disabled={!activeRecord}
                  className="btn btn-outline text-xs py-1 px-2.5"
                >
                  <Package className="w-3.5 h-3.5" /> 下载 .zip
                </button>
              </div>
            </div>

            {tab === 'preview' ? (
              <div className="flex-1 min-h-[220px] overflow-auto rounded-xl bg-slate-50 border border-border-light p-3 space-y-3">
                {loading ? (
                  <div className="text-xs text-ink-muted text-center py-8">正在读取并渲染题卡…</div>
                ) : parsedCards.length === 0 ? (
                  <div className="text-xs text-ink-muted text-center py-8">暂无可预览题卡，可点击「重新转换并存历史」</div>
                ) : (
                  parsedCards.map((card, idx) => (
                    <div key={card.id || idx} className="rounded-xl bg-white border border-border-light p-3.5 shadow-sm space-y-2">
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                        <span className="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 font-bold">
                          第 {card.questionNo || idx + 1} 题
                        </span>
                        {card.questionType && (
                          <span className="px-2 py-0.5 rounded-full bg-blue-50 text-brand font-semibold">
                            {card.questionType}
                          </span>
                        )}
                        {card.difficultyLevel && (
                          <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 font-medium">
                            {card.difficultyLevel}
                          </span>
                        )}
                        {(card.knowledgePoints || []).map((kp) => (
                          <span key={kp} className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700">
                            {kp}
                          </span>
                        ))}
                      </div>
                      <QCardRichText html={card.stem || ''} className="text-sm text-ink-primary" />
                      {card.options && card.options.length > 0 && (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 pl-1 pt-1 text-sm text-ink-primary">
                          {card.options.map((o) => (
                            <div key={o.label} className="flex items-baseline gap-1.5 rounded-lg bg-slate-50 px-2.5 py-1">
                              <span className="font-bold text-indigo-700 shrink-0">{o.label}.</span>
                              <QCardRichText html={o.text} className="inline" />
                            </div>
                          ))}
                        </div>
                      )}
                      {card.answer && card.answer.length > 0 && (
                        <div className="rounded-lg bg-emerald-50/80 border border-emerald-200 px-2.5 py-1.5 text-xs text-emerald-900 flex flex-wrap items-baseline gap-1.5">
                          <span className="font-bold shrink-0">参考答案：</span>
                          {card.answer.map((a, ai) => (
                            <QCardRichText key={ai} html={a} className="inline" />
                          ))}
                        </div>
                      )}
                      {card.explanation && (
                        <div className="rounded-lg bg-blue-50/60 border border-blue-100 px-2.5 py-1.5 text-xs text-ink-secondary">
                          <div className="font-bold text-blue-900 mb-0.5">解题解析：</div>
                          <QCardRichText html={card.explanation} />
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            ) : (
              <pre className="flex-1 min-h-[220px] overflow-auto rounded-xl bg-slate-900 text-slate-100 p-3.5 text-[11.5px] font-mono leading-relaxed select-all">
                {loading ? '正在读取题卡历史记录…' : currentText || '暂无内容，可点击「重新转换并存历史」'}
              </pre>
            )}
          </div>

          {historyOpen && (
            <div className="lg:col-span-4 border border-border-light rounded-xl bg-subtle/60 p-2.5 flex flex-col gap-2 min-h-[220px] overflow-hidden">
              <div className="flex items-center justify-between gap-2 px-0.5">
                <div className="text-xs font-bold text-ink-primary flex items-center gap-1">
                  <Clock className="w-3.5 h-3.5 text-indigo-600" /> 题卡转换历史
                </div>
                <button
                  onClick={() => setShowAllHistory((v) => !v)}
                  className="text-[11px] font-semibold text-indigo-600 hover:underline"
                >
                  {showAllHistory ? '仅看当前目标' : '查看全部历史'}
                </button>
              </div>

              <div className="flex-1 overflow-y-auto space-y-1.5 pr-0.5">
                {historyList.length === 0 ? (
                  <div className="text-xs text-ink-muted text-center py-6">暂无历史记录</div>
                ) : (
                  historyList.map((h) => {
                    const isActive = activeRecord?.id === h.id;
                    return (
                      <div
                        key={h.id}
                        onClick={() => handleLoadHistoryItem(h.id)}
                        className={`p-2.5 rounded-xl border cursor-pointer transition space-y-1.5 ${
                          isActive ? 'bg-white border-indigo-400 shadow-sm' : 'bg-white/75 border-border-light hover:border-indigo-200'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-1.5">
                          <div className="min-w-0">
                            <div className="text-xs font-bold text-ink-primary truncate" title={h.paper_name}>
                              #{h.id} {h.paper_name}
                            </div>
                            <div className="text-[10.5px] text-ink-muted mt-0.5 flex flex-wrap gap-1.5">
                              <span>{h.count} 题</span>
                              <span>·</span>
                              <span>{h.course_name}</span>
                              {h.has_ai_enrich ? (
                                <span className="px-1.5 py-0.2 rounded bg-violet-100 text-violet-800 font-semibold">
                                  AI答案解析{h.model ? ` (${h.model})` : ''}
                                </span>
                              ) : (
                                <span className="px-1.5 py-0.2 rounded bg-slate-100 text-slate-600">普通转换</span>
                              )}
                            </div>
                          </div>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              handleDeleteHistoryItem(h.id);
                            }}
                            className="text-ink-muted hover:text-rose-600 p-0.5 shrink-0"
                            title="删除历史记录"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>

                        <div className="flex items-center justify-between gap-1 text-[10.5px]">
                          <span className="text-ink-muted">{(h.created_at || '').replace('T', ' ').slice(0, 19)}</span>
                          <div className="flex gap-1" onClick={(e) => e.stopPropagation()}>
                            <button
                              onClick={() => triggerHistoryDownload(h.id, h.filename_base, 'qcards')}
                              className="px-1.5 py-0.5 rounded bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-semibold"
                            >
                              .qcards
                            </button>
                            <button
                              onClick={() => triggerHistoryDownload(h.id, h.filename_base, 'json')}
                              className="px-1.5 py-0.5 rounded bg-emerald-50 hover:bg-emerald-100 text-emerald-700 font-semibold"
                            >
                              .json
                            </button>
                            <button
                              onClick={() => triggerHistoryDownload(h.id, h.filename_base, 'zip')}
                              className="px-1.5 py-0.5 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold"
                            >
                              .zip
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
