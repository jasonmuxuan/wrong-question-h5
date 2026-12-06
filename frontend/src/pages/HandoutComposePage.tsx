import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowDown,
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
  Sparkles,
  Trash2,
  Wand2,
  X,
} from 'lucide-react';
import { apiDelete, apiGet, apiPatch, apiPost, toast } from '../api/client';
import { MathText } from '../components/MathText';
import { QCardExportModal, type QCardExportTarget } from '../components/QCardExportModal';
import type { Book, BookQuestion, Cycle, EngineInfo, Handout, HandoutItem } from '../api/types';

export function HandoutComposePage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();

  const [cycleId, setCycleId] = useState<string>('');
  const [groupMode, setGroupMode] = useState<'by_knowledge' | 'by_student' | 'flat'>('by_knowledge');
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

  const searchQ = useQuery<{ total: number; items: BookQuestion[] }>({
    queryKey: ['compose-search', bookQuery, bookFilterId, qtypeFilter, searchLimit],
    queryFn: () => {
      const params = new URLSearchParams();
      if (bookQuery.trim()) params.set('q', bookQuery.trim());
      if (bookFilterId) params.set('book_id', bookFilterId);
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

  const handleCompose = async () => {
    const cid = Number(cycleId || cyclesQ.data?.[0]?.id || 0);
    if (!cid) {
      toast('请先选择收集周期', 'err');
      return;
    }
    const h = await apiPost<Handout>('/api/handouts/compose', {
      cycle_id: cid,
      group_mode: groupMode,
      book_ids: (booksQ.data || []).map((b) => b.id),
    });
    toast('已自动匹配教辅变式题并生成讲义');
    qc.invalidateQueries({ queryKey: ['handouts'] });
    navigate(`/handouts/${h.id}`);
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

  const handout = detailQ.data;

  return (
    <div className="space-y-4">
      <div className="card p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-amber-400 via-orange-500 to-pink-500 flex items-center justify-center shadow-[0_6px_16px_rgba(245,158,11,0.3)] shrink-0">
            <FileSpreadsheet className="w-6 h-6 text-white" />
          </div>
          <div>
            <h1 className="text-lg font-extrabold flex items-center gap-2">
              搜题组合与上课讲义排版
              <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-amber-100 text-amber-800">
                双报告融合
              </span>
            </h1>
            <p className="text-xs text-ink-muted mt-0.5">
              按错因匹配教辅变式题 → 错题分析报告 &amp; 命题者说出卷报告 → 导出 A4 讲义 HTML / .gddoc.md
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select value={cycleId || cyclesQ.data?.[0]?.id || ''} onChange={(e) => setCycleId(e.target.value)} className="input w-auto text-xs">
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
          <button onClick={handleCompose} className="btn btn-primary text-xs">
            <Sparkles className="w-3.5 h-3.5" /> 按错题匹配教辅生成讲义
          </button>
        </div>
      </div>

      {/* 已有讲义列表切换 */}
      {handoutsQ.data && handoutsQ.data.length > 0 && (
        <div className="flex gap-2 overflow-x-auto pb-1">
          {handoutsQ.data.map((h) => (
            <div
              key={h.id}
              onClick={() => navigate(`/handouts/${h.id}`)}
              className={`px-3 py-1.5 rounded-xl border text-xs font-semibold cursor-pointer flex items-center gap-2 whitespace-nowrap ${
                activeId === h.id ? 'bg-brand text-white border-brand' : 'bg-white border-border-light text-ink-secondary'
              }`}
            >
              <span>{h.title} ({h.item_count}组)</span>
              <Trash2
                className="w-3 h-3 opacity-70 hover:opacity-100"
                onClick={async (e) => {
                  e.stopPropagation();
                  await apiDelete(`/api/handouts/${h.id}`);
                  qc.invalidateQueries({ queryKey: ['handouts'] });
                  if (activeId === h.id) navigate('/handouts');
                }}
              />
            </div>
          ))}
        </div>
      )}

      {/* 当前讲义编辑与导出 */}
      {handout && (
        <div className="space-y-3">
          <div className="card p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <div className="font-extrabold text-base">{handout.title}</div>
                <div className="text-xs text-ink-muted">{handout.subtitle}</div>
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
                    {it.candidates.length > 1 && (
                      <button
                        onClick={() => patchItem(it.id, { action: 'swap' })}
                        className="btn btn-outline text-xs py-1 px-2.5"
                      >
                        <RefreshCw className="w-3 h-3" /> 换一个候选 ({it.candidates.length})
                      </button>
                    )}
                    <button
                      onClick={() => {
                        setSearchTargetItem(it);
                        setBookQuery(it.wrong_item?.knowledge_points?.[0] || '');
                        setBookFilterId('');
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
                {(booksQ.data || []).map((b) => (
                  <option key={b.id} value={String(b.id)}>
                    {b.title}（{b.question_count}题）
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
