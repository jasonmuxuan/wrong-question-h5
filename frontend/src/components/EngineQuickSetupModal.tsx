import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Cpu, ExternalLink, Sparkles, Terminal, X, Zap } from 'lucide-react';
import { apiGet, apiPost, apiPut, toast } from '../api/client';
import type { EngineInfo } from '../api/types';

export interface EnginePreset {
  id: string;
  name: string;
  tag: string;
  engine: string;
  base_url: string;
  model: string;
  no_key: boolean;
  apply_url: string;
  note: string;
}

interface OllamaInfo {
  installed: boolean;
  base_url: string;
  models: string[];
  vision_models: string[];
  recommended?: string;
}

/**
 * 切题/拆题/结构化引擎未配置时的就地引导弹窗：
 * 1) 列出本机已就绪的免 Key 引擎（MinerU / Docling / CLI / Ollama），一键切换并继续；
 * 2) 提供国内主流视觉平台（智谱免费 GLM-4V-Flash / 硅基流动 / 阿里云百炼 / 豆包）与配置口令一键接入。
 */
export function EngineQuickSetupModal({
  open,
  reason,
  purpose = 'parse',
  onClose,
  onResolved,
}: {
  open: boolean;
  reason?: string;
  purpose?: 'cut' | 'parse';
  onClose: () => void;
  onResolved?: () => void;
}) {
  const qc = useQueryClient();
  const [selectedPresetId, setSelectedPresetId] = useState('zhipu');
  const [rawInput, setRawInput] = useState('');
  const [busy, setBusy] = useState(false);

  const enginesQ = useQuery<EngineInfo[]>({
    queryKey: ['engines'],
    queryFn: () => apiGet('/api/engines'),
    enabled: open,
  });
  const presetsQ = useQuery<{ presets: EnginePreset[] }>({
    queryKey: ['engine-presets'],
    queryFn: () => apiGet('/api/engines/presets'),
    enabled: open,
  });
  const discoveryQ = useQuery<{ ollama?: OllamaInfo }>({
    queryKey: ['local-discovery'],
    queryFn: () => apiGet('/api/engines/local-discovery'),
    enabled: open,
  });

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const readyLocalEngines = (enginesQ.data || []).filter(
    (e) => e.configured && e.name !== 'mock' && e.kind !== 'api',
  );
  const ollama = discoveryQ.data?.ollama;
  const presets = presetsQ.data?.presets || [];
  const activePreset = presets.find((p) => p.id === selectedPresetId) || presets[0];

  const finishAndRetry = async (msg: string) => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['settings'] }),
      qc.invalidateQueries({ queryKey: ['engines'] }),
      qc.invalidateQueries({ queryKey: ['telemetry-summary'] }),
    ]);
    toast(msg);
    onClose();
    if (onResolved) onResolved();
  };

  const handleUseReadyEngine = async (eng: EngineInfo) => {
    setBusy(true);
    try {
      await apiPut('/api/settings', {
        default_cut_engine: eng.name,
        default_parse_engine: eng.name,
      });
      await finishAndRetry(`已切换默认引擎为「${eng.label}」`);
    } finally {
      setBusy(false);
    }
  };

  const handleUseOllama = async () => {
    setBusy(true);
    try {
      await apiPost('/api/engines/local-autoconnect', { set_default: 'ollama' });
      await finishAndRetry(`已自动连接本机 Ollama（${ollama?.recommended || '本地视觉'}）`);
    } finally {
      setBusy(false);
    }
  };

  const handleQuickApply = async () => {
    const isShareCode = /WQHCFG:/i.test(rawInput);
    if (!isShareCode && !activePreset?.no_key && !rawInput.trim()) {
      toast('请先粘贴 API Key 或分享口令（WQHCFG:...）', 'err');
      return;
    }
    setBusy(true);
    try {
      const res = await apiPost<{
        detected: { engine: string; model: string };
        test?: { ok: boolean; message: string } | null;
      }>('/api/engines/quick-parse', {
        raw_text: rawInput.trim(),
        preset: isShareCode ? '' : selectedPresetId,
        save: true,
        test: true,
        set_default: true,
      });
      if (res.test && !res.test.ok) {
        toast(`已保存，但连通测试失败：${res.test.message}`, 'err');
        return;
      }
      setRawInput('');
      await finishAndRetry(
        `已接入 ${res.detected.model || res.detected.engine} 并设为默认${purpose === 'cut' ? '切题' : '拆题'}引擎`,
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card p-4 sm:p-5 max-w-2xl w-full max-h-[90vh] overflow-y-auto space-y-4 shadow-2xl"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-cyan-500 to-indigo-600 flex items-center justify-center shrink-0">
              <Cpu className="w-5 h-5 text-white" />
            </div>
            <div>
              <h2 className="text-base font-extrabold text-ink-primary">10 秒快速启用 AI / 拆题引擎</h2>
              <p className="text-xs text-ink-muted">
                {reason || '当前默认引擎尚未配置 API Key，可直接选用本机免费引擎或粘贴国内平台 Key'}
              </p>
            </div>
          </div>
          <button onClick={onClose} className="btn btn-outline text-xs py-1 px-2">
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* 区块 1：本机已就绪引擎（免 Key 一键启用） */}
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50/50 p-3.5 space-y-2">
          <div className="text-xs font-extrabold text-emerald-900 flex items-center gap-1.5">
            <Terminal className="w-4 h-4 text-emerald-600" />
            方式一：本机已就绪引擎（免填 Key · 点击直接继续）
          </div>
          {readyLocalEngines.length > 0 || ollama?.installed ? (
            <div className="flex flex-wrap gap-2">
              {readyLocalEngines.map((eng) => (
                <button
                  key={eng.name}
                  disabled={busy}
                  onClick={() => handleUseReadyEngine(eng)}
                  className="btn bg-white hover:bg-emerald-100/70 border border-emerald-300 text-emerald-900 text-xs py-1.5 px-3"
                >
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                  <span>{eng.label}</span>
                  {eng.model && <span className="text-[10px] text-emerald-700">({eng.model})</span>}
                </button>
              ))}
              {ollama?.installed && (
                <button
                  disabled={busy}
                  onClick={handleUseOllama}
                  className="btn bg-white hover:bg-emerald-100/70 border border-emerald-300 text-emerald-900 text-xs py-1.5 px-3"
                >
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                  <span>本机 Ollama（{ollama.recommended || '离线免Key'}）</span>
                </button>
              )}
            </div>
          ) : (
            <div className="text-xs text-emerald-900/80 leading-relaxed">
              当前电脑（常见于 Windows 新装机）暂未检测到本机 OCR / Ollama。推荐直接用下方
              <b>「智谱清言免费 GLM-4V-Flash」</b>，无需安装大模型即可使用。
            </div>
          )}
        </div>

        {/* 区块 2：国内视觉平台一键预设 + 口令导入 */}
        <div className="rounded-2xl border border-blue-200 bg-blue-50/40 p-3.5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-extrabold text-ink-primary flex items-center gap-1.5">
              <Zap className="w-4 h-4 text-brand" />
              方式二：选平台一键预设（自动填地址和模型，只需贴 1 个 Key）
            </div>
            {activePreset?.apply_url && (
              <a
                href={activePreset.apply_url}
                target="_blank"
                rel="noreferrer"
                className="text-[11px] font-semibold text-brand hover:underline flex items-center gap-1"
              >
                去领 {activePreset.name} Key <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            {presets.map((p) => {
              const active = selectedPresetId === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => setSelectedPresetId(p.id)}
                  className={`text-left rounded-xl border p-2.5 transition ${
                    active
                      ? 'bg-white border-brand ring-2 ring-blue-100 shadow-sm'
                      : 'bg-white/75 border-border-light hover:border-slate-300'
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="font-bold text-xs text-ink-primary truncate">{p.name}</span>
                    <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 text-[10px] font-bold shrink-0">
                      {p.tag}
                    </span>
                  </div>
                  <div className="text-[10.5px] text-ink-muted truncate mt-1">{p.model}</div>
                </button>
              );
            })}
          </div>

          {activePreset && (
            <div className="rounded-xl bg-white/90 border border-border-light px-3 py-2 text-[11px] text-ink-secondary space-y-0.5">
              <div>
                <b>地址：</b>
                <code className="text-brand">{activePreset.base_url}</code> · <b>模型：</b>
                <code>{activePreset.model}</code>
              </div>
              <div className="text-ink-muted">{activePreset.note}</div>
            </div>
          )}

          <div className="space-y-2">
            <input
              value={rawInput}
              onChange={(e) => setRawInput(e.target.value)}
              placeholder={
                activePreset?.no_key
                  ? '本地 Ollama 可留空直接点下方启用（或粘入 WQHCFG:... 口令）'
                  : '直接粘贴 API Key，或粘贴管理员发来的 WQHCFG:... 分享口令 / 整段配置'
              }
              className="input text-xs w-full bg-white"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[11px] text-ink-muted">
                Windows / macOS 通用：配置后自动设为默认并立即重试刚才的操作
              </span>
              <div className="flex gap-2">
                <button onClick={onClose} className="btn btn-outline text-xs">
                  稍后再配
                </button>
                <button disabled={busy} onClick={handleQuickApply} className="btn btn-primary text-xs">
                  <Sparkles className="w-3.5 h-3.5" />
                  {busy ? '正在测试并保存…' : '测试、保存并立即继续'}
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
