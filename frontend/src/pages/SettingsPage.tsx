import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, CheckCircle2, Clock, Cloud, Copy, Cpu, ExternalLink, Image as ImageIcon, Link2, Plug, RefreshCw, Save, Sparkles, Terminal, Wifi, Zap } from 'lucide-react';
import { apiGet, apiPost, apiPut, toast } from '../api/client';
import { AutoTextarea } from '../components/AutoTextarea';
import type { EngineInfo } from '../api/types';
import type { EnginePreset } from '../components/EngineQuickSetupModal';

interface LocalDiscovery {
  tiku_agent: {
    installed: boolean;
    binary: string;
    detected_model: string;
    available_models: Array<{ id: string; images: boolean }>;
    note: string;
  };
  codex_cli: {
    installed: boolean;
    binary: string;
    version: string;
    logged_in: boolean;
    detected_model: string;
    detected_effort: string;
    suggested_models: string[];
  };
  antigravity_cli: {
    installed: boolean;
    binary: string;
    logged_in: boolean;
    detected_model: string;
    available_models: Array<{ id: string; label: string }>;
  };
  ollama?: {
    installed: boolean;
    base_url: string;
    models: string[];
    vision_models: string[];
    recommended?: string;
  };
}

interface SettingsData {
  default_cut_engine: string;
  default_parse_engine: string;
  match_threshold: number;
  weekly_schedule: {
    enabled: boolean;
    weekday: number;
    time: string;
    auto_cut: boolean;
  };
  figure_enhance?: {
    mode: 'ai_svg' | 'ai_image' | 'local_clean';
    svg_engine: string;
    image_provider: 'openai_edits' | 'openai_chat_image' | 'gemini_image';
    reuse_openai_auth: boolean;
    image_base_url: string;
    image_api_key_set?: boolean;
    image_api_key_masked?: string;
    image_model: string;
    timeout: number;
  };
  public_base_url?: string;
  cloud_inbox?: {
    enabled: boolean;
    base_url: string;
    sync_secret_set?: boolean;
    sync_secret_masked?: string;
    auto_pull: boolean;
    pull_interval_sec: number;
    default_show_roster: boolean;
  };
  engines: {
    tiku_agent: { command: string; agent_dir: string; model: string; effort: string; timeout: number };
    codex_cli?: { command: string; model: string; reasoning_effort: string };
    antigravity_cli?: { command: string; model: string; effort: string };
    mineru_cloud: { api_token_set?: boolean; api_token_masked?: string; base_url: string; model_version: string };
    mineru_local: { base_url: string; backend: string };
    gemini_api: { api_key_set?: boolean; api_key_masked?: string; model: string; base_url: string };
    openai_compat: { api_key_set?: boolean; api_key_masked?: string; model: string; base_url: string };
  };
}

interface McpInfo {
  http_url: string;
  lan_mcp_urls: string[];
  data_dir: string;
  tools: Array<{ name: string; description: string }>;
  workbuddy: {
    detected: boolean;
    config_path: string;
    connected: boolean;
    mode: 'streamableHttp' | 'stdio' | null;
  };
  snippets: {
    streamableHttp: string;
    stdio: string;
  };
}

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

export function SettingsPage() {
  const qc = useQueryClient();
  const settingsQ = useQuery<SettingsData>({ queryKey: ['settings'], queryFn: () => apiGet('/api/settings') });
  const enginesQ = useQuery<EngineInfo[]>({ queryKey: ['engines'], queryFn: () => apiGet('/api/engines') });
  const discoveryQ = useQuery<LocalDiscovery>({
    queryKey: ['local-discovery'],
    queryFn: () => apiGet('/api/engines/local-discovery'),
  });
  const mcpQ = useQuery<McpInfo>({
    queryKey: ['mcp-info'],
    queryFn: () => apiGet('/api/mcp/info'),
  });
  const presetsQ = useQuery<{ presets: EnginePreset[] }>({
    queryKey: ['engine-presets'],
    queryFn: () => apiGet('/api/engines/presets'),
  });

  const [mcpTab, setMcpTab] = useState<'streamableHttp' | 'stdio'>('streamableHttp');
  const [mcpCopied, setMcpCopied] = useState<string>('');
  const [mcpInstalling, setMcpInstalling] = useState<string>('');

  const [form, setForm] = useState<SettingsData | null>(null);
  const [mineruToken, setMineruToken] = useState('');
  const [geminiKey, setGeminiKey] = useState('');
  const [openaiKey, setOpenaiKey] = useState('');
  const [figImageKey, setFigImageKey] = useState('');
  const [cloudSecret, setCloudSecret] = useState('');
  const [cloudShareCode, setCloudShareCode] = useState('');
  const [cloudApplying, setCloudApplying] = useState(false);
  const [inviteName, setInviteName] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [inviteRedeeming, setInviteRedeeming] = useState(false);
  const [cloudTesting, setCloudTesting] = useState(false);
  const [cloudPulling, setCloudPulling] = useState(false);
  const [cloudTestRes, setCloudTestRes] = useState<{ ok: boolean; message: string } | null>(null);
  const [testingName, setTestingName] = useState<string>('');
  const [discovering, setDiscovering] = useState(false);
  const [rawSnippet, setRawSnippet] = useState('');
  const [selectedPreset, setSelectedPreset] = useState('');
  const [setDefaultOnQuick, setSetDefaultOnQuick] = useState(true);
  const [quickBusy, setQuickBusy] = useState(false);
  const [shareToken, setShareToken] = useState('');
  const [quickResult, setQuickResult] = useState<{
    detected: { engine: string; base_url: string; model: string; key_masked: string };
    models: string[];
    test?: { ok: boolean; message: string } | null;
  } | null>(null);
  const [openaiModels, setOpenaiModels] = useState<string[]>([]);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [testResult, setTestResult] = useState<Record<string, { ok: boolean; message: string }>>({});

  useEffect(() => {
    if (settingsQ.data) setForm(settingsQ.data);
  }, [settingsQ.data]);

  const handleSave = async () => {
    if (!form) return;
    await apiPut('/api/settings', {
      default_cut_engine: form.default_cut_engine,
      default_parse_engine: form.default_parse_engine,
      match_threshold: Number(form.match_threshold),
      weekly_schedule: form.weekly_schedule,
      figure_enhance: {
        mode: form.figure_enhance?.mode || 'ai_svg',
        svg_engine: form.figure_enhance?.svg_engine || 'auto',
        image_provider: form.figure_enhance?.image_provider || 'openai_edits',
        reuse_openai_auth: form.figure_enhance?.reuse_openai_auth ?? true,
        image_base_url: form.figure_enhance?.image_base_url || '',
        image_model: form.figure_enhance?.image_model || '',
        timeout: Number(form.figure_enhance?.timeout || 180),
        ...(figImageKey ? { image_api_key: figImageKey } : {}),
      },
      public_base_url: form.public_base_url || '',
      cloud_inbox: {
        enabled: Boolean(form.cloud_inbox?.enabled),
        base_url: form.cloud_inbox?.base_url || '',
        auto_pull: form.cloud_inbox?.auto_pull ?? true,
        pull_interval_sec: Number(form.cloud_inbox?.pull_interval_sec || 120),
        default_show_roster: Boolean(form.cloud_inbox?.default_show_roster),
        ...(cloudSecret ? { sync_secret: cloudSecret } : {}),
      },
      engines: {
        tiku_agent: form.engines.tiku_agent,
        codex_cli: form.engines.codex_cli,
        antigravity_cli: form.engines.antigravity_cli,
        mineru_cloud: {
          base_url: form.engines.mineru_cloud.base_url,
          model_version: form.engines.mineru_cloud.model_version,
          ...(mineruToken ? { api_token: mineruToken } : {}),
        },
        mineru_local: form.engines.mineru_local,
        gemini_api: {
          base_url: form.engines.gemini_api.base_url,
          model: form.engines.gemini_api.model,
          ...(geminiKey ? { api_key: geminiKey } : {}),
        },
        openai_compat: {
          base_url: form.engines.openai_compat.base_url,
          model: form.engines.openai_compat.model,
          ...(openaiKey ? { api_key: openaiKey } : {}),
        },
      },
    });
    setMineruToken('');
    setGeminiKey('');
    setOpenaiKey('');
    setFigImageKey('');
    setCloudSecret('');
    toast('引擎与定时规则已保存');
    qc.invalidateQueries({ queryKey: ['settings'] });
    qc.invalidateQueries({ queryKey: ['engines'] });
    qc.invalidateQueries({ queryKey: ['system-info'] });
  };

  const handleAutoConnectLocal = async (setDefault?: 'codex_cli' | 'antigravity_cli' | 'tiku_agent' | 'ollama') => {
    setDiscovering(true);
    try {
      const res = await apiPost<{ settings: SettingsData; discovery: LocalDiscovery }>(
        '/api/engines/local-autoconnect',
        {
          refresh: true,
          ...(setDefault === 'tiku_agent' ? {
            tiku_model: form?.engines.tiku_agent?.model || undefined,
            tiku_effort: form?.engines.tiku_agent?.effort || undefined,
          } : {}),
          codex_model: form?.engines.codex_cli?.model || undefined,
          codex_effort: form?.engines.codex_cli?.reasoning_effort || undefined,
          antigravity_model: form?.engines.antigravity_cli?.model || undefined,
          antigravity_effort: form?.engines.antigravity_cli?.effort || undefined,
          ...(setDefault ? { set_default: setDefault } : {}),
        },
      );
      setForm(res.settings);
      qc.setQueryData(['local-discovery'], res.discovery);
      qc.setQueryData(['settings'], res.settings);
      qc.invalidateQueries({ queryKey: ['settings'] });
      qc.invalidateQueries({ queryKey: ['engines'] });
      const labelMap: Record<string, string> = {
        tiku_agent: '本地题库 Agent',
        codex_cli: '本地 Codex',
        antigravity_cli: '本地 Antigravity',
        ollama: '本地 Ollama',
      };
      toast(
        setDefault
          ? `已读取本机算力并设为默认（${labelMap[setDefault] || setDefault}）`
          : '已读取本机题库 Agent、Codex、Antigravity 与 Ollama 配置',
      );
    } finally {
      setDiscovering(false);
    }
  };

  const runTest = async (name: string) => {
    setTestingName(name);
    try {
      if (name === 'tiku_agent' && form) {
        await apiPut('/api/settings', { engines: { tiku_agent: form.engines.tiku_agent } });
        qc.invalidateQueries({ queryKey: ['engines'] });
      }
      const res = await apiPost<{ ok: boolean; message: string }>(`/api/engines/${name}/test`);
      setTestResult((prev) => ({ ...prev, [name]: res }));
      qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
    } finally {
      setTestingName('');
    }
  };

  const handleSetCutEngine = async (engineName: string, label: string) => {
    await apiPut('/api/settings', {
      default_cut_engine: engineName,
      default_parse_engine: engineName,
    });
    setForm((prev) =>
      prev ? { ...prev, default_cut_engine: engineName, default_parse_engine: engineName } : prev,
    );
    qc.invalidateQueries({ queryKey: ['settings'] });
    qc.invalidateQueries({ queryKey: ['engines'] });
    qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
    toast(`已将 ${label} 设为默认切题与拆教辅引擎（0 Token）`);
  };

  const handleQuickParse = async () => {
    if (!rawSnippet.trim() && !selectedPreset) return;
    setQuickBusy(true);
    try {
      const res = await apiPost<{
        detected: { engine: string; base_url: string; model: string; key_masked: string };
        models: string[];
        test?: { ok: boolean; message: string } | null;
        settings: SettingsData;
      }>('/api/engines/quick-parse', {
        raw_text: rawSnippet,
        preset: selectedPreset || undefined,
        save: true,
        test: true,
        set_default: setDefaultOnQuick,
      });
      setForm(res.settings);
      setQuickResult(res);
      if (res.models.length > 0) setOpenaiModels(res.models);
      if (res.test) setTestResult((prev) => ({ ...prev, [res.detected.engine]: res.test! }));
      setRawSnippet('');
      qc.invalidateQueries({ queryKey: ['settings'] });
      qc.invalidateQueries({ queryKey: ['engines'] });
      qc.invalidateQueries({ queryKey: ['telemetry-summary'] });
      toast(`已识别 ${res.detected.engine} 并接入（模型：${res.detected.model || '默认'}）`);
    } finally {
      setQuickBusy(false);
    }
  };

  const handleExportShareToken = async () => {
    const res = await apiPost<{ token: string; engine: string; model: string }>('/api/engines/share-token', {});
    setShareToken(res.token);
    try {
      await navigator.clipboard.writeText(res.token);
      toast('已生成并复制配置口令（WQHCFG:...），对方粘贴即可一键启用');
    } catch {
      toast('已生成配置口令，请手动复制下方口令');
    }
  };

  const handleFetchOpenAIModels = async () => {
    if (!form) return;
    setFetchingModels(true);
    try {
      const res = await apiPost<{ models: string[]; recommended: string }>('/api/engines/openai_compat/models', {
        base_url: form.engines.openai_compat.base_url,
        ...(openaiKey ? { api_key: openaiKey } : {}),
      });
      setOpenaiModels(res.models);
      if (!form.engines.openai_compat.model && res.recommended) {
        setForm({
          ...form,
          engines: { ...form.engines, openai_compat: { ...form.engines.openai_compat, model: res.recommended } },
        });
      }
      toast(`已拉取到 ${res.models.length} 个可用模型`);
    } finally {
      setFetchingModels(false);
    }
  };

  const handleCopyMcp = async (label: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setMcpCopied(label);
      toast(`已复制 ${label}`);
      setTimeout(() => setMcpCopied((cur) => (cur === label ? '' : cur)), 2000);
    } catch {
      toast('复制失败，请手动选中复制', 'err');
    }
  };

  const handleInstallWorkBuddy = async (mode: 'streamableHttp' | 'stdio') => {
    setMcpInstalling(mode);
    try {
      const res = await apiPost<McpInfo>('/api/mcp/workbuddy-install', { mode });
      qc.setQueryData(['mcp-info'], res);
      setMcpTab(mode);
      toast(
        mode === 'streamableHttp'
          ? '已将 HTTP MCP 链接写入 WorkBuddy 配置（重启或刷新 WorkBuddy 生效）'
          : '已将 stdio 本地直连配置写入 WorkBuddy（重启或刷新 WorkBuddy 生效）',
      );
    } finally {
      setMcpInstalling('');
    }
  };

  const defaultPowerLabel = (name: string) => {
    const cut = settingsQ.data?.default_cut_engine === name;
    const parse = settingsQ.data?.default_parse_engine === name;
    if (cut && parse) return '当前正在使用算力';
    if (cut) return '当前用于切题';
    if (parse) return '当前用于结构化 / 教辅拆题';
    return '设为默认算力';
  };

  const powerInUse = (name: string) =>
    settingsQ.data?.default_cut_engine === name || settingsQ.data?.default_parse_engine === name;

  if (!form) return <div className="p-6 text-xs text-ink-muted">正在加载配置…</div>;

  return (
    <div className="space-y-4 max-w-3xl">
      <div className="card p-4 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-violet-500 via-indigo-500 to-cyan-500 flex items-center justify-center shadow-neon-violet shrink-0">
            <Cpu className="w-6 h-6 text-white" />
          </div>
          <div>
            <h1 className="text-lg font-extrabold flex items-center gap-2">
              算力引擎与定时汇总设置
              <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-violet-100 text-violet-800">
                LOCAL + CLOUD
              </span>
            </h1>
            <p className="text-xs text-ink-muted mt-0.5">
              自动接入本地题库 Agent / Codex / Antigravity 算力，或配置 MinerU / 第三方视觉 API
            </p>
          </div>
        </div>
        <button onClick={handleSave} className="btn btn-primary text-xs">
          <Save className="w-4 h-4" /> 保存配置
        </button>
      </div>

      {/* 一键粘贴识别接入（支持复制整段 Key / URL / curl 自动解析） */}
      <div className="card-neon p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-extrabold flex items-center gap-1.5 text-white">
              <Zap className="w-4 h-4 text-cyan-300" /> 一键粘贴接入模型 API（自动识别 Key · 地址 · 模型）
            </div>
            <div className="text-[11px] text-cyan-100/80 mt-0.5">
              直接把中转站/官方给的整段文字粘进来（含 sk-...、https://api.../v1、AIza... 或 curl 命令），不用逐格手填
            </div>
          </div>
          <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-cyan-200 cursor-pointer">
            <input
              type="checkbox"
              checked={setDefaultOnQuick}
              onChange={(e) => setSetDefaultOnQuick(e.target.checked)}
              className="rounded"
            />
            接入后设为默认算力
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] font-semibold text-cyan-200">常用预设（选平台后只需粘 Key）：</span>
          {(presetsQ.data?.presets || []).map((p) => (
            <button
              key={p.id}
              type="button"
              onClick={() => {
                setSelectedPreset((cur) => (cur === p.id ? '' : p.id));
                if (p.engine === 'openai_compat' && form) {
                  setForm({
                    ...form,
                    engines: {
                      ...form.engines,
                      openai_compat: { ...form.engines.openai_compat, base_url: p.base_url, model: p.model },
                    },
                  });
                }
              }}
              className={`px-2 py-0.5 rounded-full text-[11px] font-bold border transition ${
                selectedPreset === p.id
                  ? 'bg-cyan-400 text-slate-900 border-cyan-300'
                  : 'bg-white/10 text-cyan-100 border-cyan-400/30 hover:bg-white/20'
              }`}
              title={p.note}
            >
              {p.name}（{p.tag}）
            </button>
          ))}
        </div>

        <AutoTextarea
          value={rawSnippet}
          onChange={(e) => setRawSnippet(e.target.value)}
          minRows={2}
          placeholder={
            selectedPreset
              ? `已选预设，只需粘贴 API Key（或 WQHCFG:... 分享口令）即可`
              : `直接粘贴整段内容 / 分享口令（WQHCFG:...），例如：\nsk-xxxxxx   https://api.siliconflow.cn/v1   Qwen/Qwen2.5-VL-72B-Instruct`
          }
          className="w-full rounded-2xl bg-white/10 border-2 border-cyan-400/35 text-white placeholder:text-slate-300/70 px-3.5 py-2.5 text-xs outline-none focus:border-cyan-300"
        />

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-[11px] text-cyan-100/75 flex flex-wrap items-center gap-2">
            <span>
              {quickResult
                ? `已识别：${quickResult.detected.engine} ｜ ${quickResult.detected.base_url} ｜ Key: ${quickResult.detected.key_masked}${
                    quickResult.models.length ? ` ｜ 拉取到 ${quickResult.models.length} 个模型` : ''
                  }`
                : '支持智谱(免费)/硅基流动/阿里云/OpenAI/Gemini/Ollama/MinerU/分享口令(WQHCFG:...)'}
            </span>
            {(() => {
              const activePresetObj = (presetsQ.data?.presets || []).find((p) => p.id === selectedPreset);
              if (!activePresetObj?.apply_url) return null;
              return (
                <a
                  href={activePresetObj.apply_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-cyan-400/20 hover:bg-cyan-400/30 border border-cyan-300/40 text-cyan-100 font-semibold transition"
                >
                  前往 {activePresetObj.name} 官网获取 Token <ExternalLink className="w-3 h-3" />
                </a>
              );
            })()}
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={handleExportShareToken}
              className="btn bg-white/10 hover:bg-white/20 border border-cyan-300/40 text-cyan-100 text-xs py-2 px-3"
              title="把当前已配好的云端 Key 生成一行口令发给 Windows/Mac 同事"
            >
              生成配置分享口令
            </button>
            <button
              onClick={handleQuickParse}
              disabled={quickBusy || (!rawSnippet.trim() && !selectedPreset)}
              className="btn bg-gradient-to-r from-cyan-500 to-blue-500 text-white text-xs py-2 px-4 shadow-neon-blue"
            >
              <Sparkles className="w-3.5 h-3.5" /> {quickBusy ? '正在解析并测试…' : '一键识别并接入'}
            </button>
          </div>
        </div>
        {shareToken && (
          <div className="rounded-xl bg-slate-950/60 border border-cyan-400/30 p-2.5 text-[11px] text-cyan-200 space-y-1">
            <div className="font-bold">分享口令（仅限发给信任的同事/本校老师，对方粘贴到上方框点接入即可）：</div>
            <div className="font-mono break-all select-all text-white">{shareToken}</div>
          </div>
        )}
        {quickResult?.test && <TestBadge res={quickResult.test} />}
      </div>

      {/* 默认引擎与定时汇总 */}
      <div className="card p-4 space-y-3">
        <div className="text-sm font-bold flex items-center gap-1.5">
          <Clock className="w-4 h-4 text-brand" /> 每周自动汇总触发规则
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <label className="flex items-center gap-2 text-xs font-semibold">
            <input
              type="checkbox"
              checked={form.weekly_schedule.enabled}
              onChange={(e) =>
                setForm({ ...form, weekly_schedule: { ...form.weekly_schedule, enabled: e.target.checked } })
              }
            />
            开启每周定时自动切题
          </label>
          <select
            value={form.weekly_schedule.weekday}
            onChange={(e) =>
              setForm({ ...form, weekly_schedule: { ...form.weekly_schedule, weekday: Number(e.target.value) } })
            }
            className="input text-xs"
          >
            {WEEKDAYS.map((w, idx) => (
              <option key={w} value={idx}>
                每{w}
              </option>
            ))}
          </select>
          <input
            type="time"
            value={form.weekly_schedule.time}
            onChange={(e) =>
              setForm({ ...form, weekly_schedule: { ...form.weekly_schedule, time: e.target.value } })
            }
            className="input text-xs"
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-border-light">
          <div>
            <label className="text-xs font-bold text-ink-secondary">默认「只切题」引擎</label>
            <select
              value={form.default_cut_engine}
              onChange={(e) => setForm({ ...form, default_cut_engine: e.target.value })}
              className="input mt-1 text-xs"
            >
              {enginesQ.data?.map((e) => (
                <option key={e.name} value={e.name}>
                  {e.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-xs font-bold text-ink-secondary">默认「错题结构化 / 教辅拆题」引擎</label>
            <select
              value={form.default_parse_engine}
              onChange={(e) => setForm({ ...form, default_parse_engine: e.target.value })}
              className="input mt-1 text-xs"
            >
              {enginesQ.data?.map((e) => (
                <option key={e.name} value={e.name}>
                  {e.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {/* 本机算力自动读取：Codex & Antigravity */}
      <div className="card p-4 border-brand/30 bg-blue-soft/20 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-bold flex items-center gap-1.5 text-ink-primary">
              <Terminal className="w-4 h-4 text-brand" /> 本机算力自动读取与连接（免填 API Key）
            </div>
            <div className="text-[11px] text-ink-muted mt-0.5">
              自动读取本地题库 Agent（pi）、Codex CLI 与 Antigravity CLI (`agy`) 的模型与登录配置
            </div>
          </div>
          <button
            onClick={() => handleAutoConnectLocal()}
            disabled={discovering}
            className="btn btn-primary text-xs py-1.5 px-3"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${discovering ? 'animate-spin' : ''}`} />
            {discovering ? '正在读取本机模型…' : '自动读取并连接'}
          </button>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="rounded-xl border border-border-light bg-white p-3.5 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="font-bold text-xs text-ink-primary">本地题库 Agent（pi）</div>
              <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                discoveryQ.data?.tiku_agent?.available_models.length ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'}`}>
                {discoveryQ.isLoading ? '正在检测…' : discoveryQ.data?.tiku_agent?.available_models.length
                  ? `已读取 ${discoveryQ.data.tiku_agent.available_models.length} 个模型` : '未就绪'}
              </span>
            </div>
            <p className="text-[11px] text-ink-muted">复用题库 Agent 的登录与额度；测试连通会保存当前模型选择。</p>
            {discoveryQ.data?.tiku_agent?.note && <p className="text-xs text-amber-700">{discoveryQ.data.tiku_agent.note}</p>}
            {discoveryQ.isError && <p className="text-xs text-amber-700">读取失败，请刷新或重启服务。</p>}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <select aria-label="题库 Agent 模型" className="input text-xs min-w-0"
                value={form.engines.tiku_agent.model}
                onChange={(e) => setForm({ ...form, engines: { ...form.engines,
                  tiku_agent: { ...form.engines.tiku_agent, model: e.target.value } } })}>
                <option value="">请选择题库模型</option>
                {form.engines.tiku_agent.model && !discoveryQ.data?.tiku_agent?.available_models.some(m => m.id === form.engines.tiku_agent.model) &&
                  <option value={form.engines.tiku_agent.model}>{form.engines.tiku_agent.model}（待刷新确认）</option>}
                {discoveryQ.data?.tiku_agent?.available_models.map(m => <option key={m.id} value={m.id} disabled={!m.images}>
                  {m.id}{!m.images ? '（不支持图片）' : ''}
                </option>)}
              </select>
              <select aria-label="题库 Agent 思考档位" className="input text-xs"
                value={form.engines.tiku_agent.effort}
                onChange={(e) => setForm({ ...form, engines: { ...form.engines,
                  tiku_agent: { ...form.engines.tiku_agent, effort: e.target.value } } })}>
                {['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'].map(x => <option key={x} value={x}>思考：{x}</option>)}
              </select>
            </div>
            <div className="flex gap-2">
              <button onClick={() => handleAutoConnectLocal('tiku_agent')} disabled={discovering || testingName !== ''}
                aria-pressed={powerInUse('tiku_agent')}
                className={`btn text-xs py-1 px-2.5 flex-1 ${powerInUse('tiku_agent') ? 'btn-primary' : 'btn-soft'}`}>
                {defaultPowerLabel('tiku_agent')}
              </button>
              <button onClick={() => runTest('tiku_agent')} disabled={testingName !== '' || discovering || !form.engines.tiku_agent.model}
                className="btn btn-outline text-xs py-1 px-2.5">
                <Wifi className="w-3.5 h-3.5" /> {testingName === 'tiku_agent' ? '测试中…' : '测试连通'}
              </button>
            </div>
            {testResult.tiku_agent && <TestBadge res={testResult.tiku_agent} />}
          </div>
          {/* 本地 Codex CLI */}
          <div className="rounded-xl border border-border-light bg-white p-3.5 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="font-bold text-xs text-ink-primary">本地 Codex CLI</div>
              <span
                className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                  discoveryQ.data?.codex_cli.installed && discoveryQ.data?.codex_cli.logged_in
                    ? 'bg-emerald-50 text-emerald-700'
                    : 'bg-amber-50 text-amber-700'
                }`}
              >
                {discoveryQ.isLoading
                  ? '正在检测…'
                  : discoveryQ.isError
                  ? '后端未更新或接口不可达（请重启服务）'
                  : discoveryQ.data?.codex_cli.installed
                  ? discoveryQ.data.codex_cli.logged_in
                    ? `已就绪 ${discoveryQ.data.codex_cli.version}`
                    : '已安装 · 未登录'
                  : '未检测到 codex'}
              </span>
            </div>
            {discoveryQ.data?.codex_cli.binary && (
              <div className="text-[11px] text-ink-muted truncate">路径：{discoveryQ.data.codex_cli.binary}</div>
            )}
            <div className="grid grid-cols-2 gap-2">
              <select
                value={form.engines.codex_cli?.model ?? ''}
                onChange={(e) =>
                  setForm({
                    ...form,
                    engines: {
                      ...form.engines,
                      codex_cli: {
                        command: form.engines.codex_cli?.command || 'codex',
                        reasoning_effort: form.engines.codex_cli?.reasoning_effort || 'medium',
                        model: e.target.value,
                      },
                    },
                  })
                }
                className="input text-xs"
              >
                <option value="">
                  跟随本机默认 ({discoveryQ.data?.codex_cli.detected_model || 'auto'})
                </option>
                {(discoveryQ.data?.codex_cli.suggested_models || []).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
              <select
                value={form.engines.codex_cli?.reasoning_effort || 'medium'}
                onChange={(e) =>
                  setForm({
                    ...form,
                    engines: {
                      ...form.engines,
                      codex_cli: {
                        command: form.engines.codex_cli?.command || 'codex',
                        model: form.engines.codex_cli?.model || '',
                        reasoning_effort: e.target.value,
                      },
                    },
                  })
                }
                className="input text-xs"
              >
                <option value="low">推理：low</option>
                <option value="medium">推理：medium</option>
                <option value="high">推理：high</option>
              </select>
            </div>
            <div className="flex gap-2">
              <button
                onClick={() => handleAutoConnectLocal('codex_cli')}
                disabled={discovering || testingName !== ''}
                aria-pressed={powerInUse('codex_cli')}
                className={`btn text-xs py-1 px-2.5 flex-1 ${powerInUse('codex_cli') ? 'btn-primary' : 'btn-soft'}`}
              >
                {defaultPowerLabel('codex_cli')}
              </button>
              <button
                onClick={() => runTest('codex_cli')}
                disabled={testingName === 'codex_cli'}
                className="btn btn-outline text-xs py-1 px-2.5"
              >
                <Wifi className="w-3.5 h-3.5" /> {testingName === 'codex_cli' ? '测试中…' : '测试连通'}
              </button>
            </div>
            {testResult.codex_cli && <TestBadge res={testResult.codex_cli} />}
          </div>

          {/* 本地 Antigravity CLI */}
          <div className="rounded-xl border border-border-light bg-white p-3.5 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="font-bold text-xs text-ink-primary">本地 Antigravity CLI (`agy`)</div>
              <span
                className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                  discoveryQ.data?.antigravity_cli.installed
                    ? 'bg-emerald-50 text-emerald-700'
                    : 'bg-amber-50 text-amber-700'
                }`}
              >
                {discoveryQ.isLoading
                  ? '正在检测…'
                  : discoveryQ.isError
                  ? '后端未更新或接口不可达（请重启服务）'
                  : discoveryQ.data?.antigravity_cli.installed
                  ? `已发现 ${discoveryQ.data.antigravity_cli.available_models.length} 个模型`
                  : '未检测到 agy'}
              </span>
            </div>
            {discoveryQ.data?.antigravity_cli.binary && (
              <div className="text-[11px] text-ink-muted truncate">路径：{discoveryQ.data.antigravity_cli.binary}</div>
            )}
            <div className="grid grid-cols-2 gap-2">
              <select
                value={form.engines.antigravity_cli?.model || ''}
                onChange={(e) =>
                  setForm({
                    ...form,
                    engines: {
                      ...form.engines,
                      antigravity_cli: {
                        command: form.engines.antigravity_cli?.command || 'agy',
                        effort: form.engines.antigravity_cli?.effort || 'medium',
                        model: e.target.value,
                      },
                    },
                  })
                }
                className="input text-xs"
              >
                {(discoveryQ.data?.antigravity_cli.available_models || []).length > 0 ? (
                  discoveryQ.data!.antigravity_cli.available_models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))
                ) : (
                  <option value={form.engines.antigravity_cli?.model || 'gemini-4-neon-medium'}>
                    {form.engines.antigravity_cli?.model || 'gemini-4-neon-medium'}
                  </option>
                )}
              </select>
              <select
                value={form.engines.antigravity_cli?.effort || 'medium'}
                onChange={(e) =>
                  setForm({
                    ...form,
                    engines: {
                      ...form.engines,
                      antigravity_cli: {
                        command: form.engines.antigravity_cli?.command || 'agy',
                        model: form.engines.antigravity_cli?.model || 'gemini-4-neon-medium',
                        effort: e.target.value,
                      },
                    },
                  })
                }
                className="input text-xs"
              >
                <option value="low">思考：low</option>
                <option value="medium">思考：medium</option>
                <option value="high">思考：high</option>
              </select>
            </div>
            <div className="flex gap-2">
              <button
                onClick={() => handleAutoConnectLocal('antigravity_cli')}
                disabled={discovering || testingName !== ''}
                aria-pressed={powerInUse('antigravity_cli')}
                className={`btn text-xs py-1 px-2.5 flex-1 ${powerInUse('antigravity_cli') ? 'btn-primary' : 'btn-soft'}`}
              >
                {defaultPowerLabel('antigravity_cli')}
              </button>
              <button
                onClick={() => runTest('antigravity_cli')}
                disabled={testingName === 'antigravity_cli'}
                className="btn btn-outline text-xs py-1 px-2.5"
              >
                <Wifi className="w-3.5 h-3.5" /> {testingName === 'antigravity_cli' ? '测试中…' : '测试连通'}
              </button>
            </div>
            {testResult.antigravity_cli && <TestBadge res={testResult.antigravity_cli} />}
          </div>

          {/* 本地 Ollama（Windows / Mac 通用免 Key） */}
          <div className="rounded-xl border border-border-light bg-white p-3.5 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="font-bold text-xs text-ink-primary">本地 Ollama（Windows / Mac 免 Key）</div>
              <span
                className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                  discoveryQ.data?.ollama?.installed
                    ? 'bg-emerald-50 text-emerald-700'
                    : 'bg-slate-100 text-slate-600'
                }`}
              >
                {discoveryQ.isLoading
                  ? '正在检测…'
                  : discoveryQ.data?.ollama?.installed
                  ? `已运行 · ${discoveryQ.data.ollama.models.length} 个模型`
                  : '未检测到 11434 端口'}
              </span>
            </div>
            <div className="text-[11px] text-ink-muted">
              {discoveryQ.data?.ollama?.installed
                ? `推荐视觉模型：${discoveryQ.data.ollama.recommended || '请先 ollama pull qwen2.5vl:7b'}`
                : 'Windows 用户安装 Ollama 并执行 ollama pull qwen2.5vl:7b 后即可离线免 Key 使用'}
            </div>
            <div className="flex gap-2">
              <button
                onClick={() => handleAutoConnectLocal('ollama')}
                disabled={discovering || !discoveryQ.data?.ollama?.installed}
                className="btn btn-soft text-xs py-1 px-2.5 flex-1"
              >
                一键接入 Ollama 为默认算力
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Docling 本地开源版面引擎 */}
      {(() => {
        const doclingInfo = (enginesQ.data || []).find((e) => e.name === 'docling');
        const isCutDefault = form.default_cut_engine === 'docling';
        return (
          <div className="card p-5 space-y-3 border-emerald-200/80 bg-gradient-to-br from-emerald-50/60 via-white to-cyan-50/40">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-slate-900 flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-emerald-600" />
                  Docling 本地开源 PDF/版面引擎（0 Token 切题 & 拆教辅）
                </h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  本机直接运行版面识别与 RapidOCR：适合扫描版教辅批量拆题、配图坐标定位与自动切题框（完全不消耗大模型 Token）；数学复杂分式与手写错因诊断建议保留右侧云端 VLM。
                </p>
              </div>
              <span
                className={`tag ${
                  doclingInfo?.configured ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'
                }`}
              >
                {doclingInfo?.configured ? `已就绪 · ${doclingInfo.model || 'docling'}` : doclingInfo?.note || '未安装'}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={() => handleSetCutEngine('docling', 'Docling')}
                className={`btn text-xs py-1.5 px-3 ${isCutDefault ? 'btn-primary' : 'btn-soft'}`}
              >
                {isCutDefault ? '当前已是默认切题/拆教辅引擎' : '设为默认切题/拆教辅（0 Token）'}
              </button>
              <button
                onClick={() => runTest('docling')}
                disabled={testingName === 'docling'}
                className="btn btn-outline text-xs py-1.5 px-3"
              >
                <Wifi className="w-3.5 h-3.5" /> {testingName === 'docling' ? '检测中…' : '测试连通'}
              </button>
            </div>
            {testResult.docling && <TestBadge res={testResult.docling} />}
          </div>
        );
      })()}

      {/* MinerU Cloud */}
      <div className="card p-4 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="space-y-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <div className="text-sm font-bold">MinerU 云端 API (v4)</div>
              {form.engines.mineru_cloud.api_token_set && (
                <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-[11px] font-semibold">
                  已配置 ({form.engines.mineru_cloud.api_token_masked})
                </span>
              )}
            </div>
            <div className="text-xs text-ink-muted flex flex-wrap items-center gap-1.5">
              <span>在 MinerU 官网 API 管理页创建并复制 Token：</span>
              <a
                href="https://mineru.net/apiManage/token"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-brand hover:underline font-semibold"
              >
                https://mineru.net/apiManage/token <ExternalLink className="w-3 h-3" />
              </a>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <a
              href="https://mineru.net/apiManage/token"
              target="_blank"
              rel="noreferrer"
              className="btn btn-outline text-xs py-1 px-2.5"
            >
              <ExternalLink className="w-3.5 h-3.5" /> 前往 MinerU 官网
            </a>
            <button onClick={() => runTest('mineru_cloud')} className="btn btn-soft text-xs py-1 px-2.5">
              <Wifi className="w-3.5 h-3.5" /> 测试连通
            </button>
          </div>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          <input
            type="password"
            value={mineruToken}
            onChange={(e) => setMineruToken(e.target.value)}
            placeholder={form.engines.mineru_cloud.api_token_set ? `已配置 (${form.engines.mineru_cloud.api_token_masked})，留空保持不变` : '输入 MinerU Bearer Token'}
            className="input text-xs"
          />
          <select
            value={form.engines.mineru_cloud.model_version}
            onChange={(e) =>
              setForm({
                ...form,
                engines: { ...form.engines, mineru_cloud: { ...form.engines.mineru_cloud, model_version: e.target.value } },
              })
            }
            className="input text-xs"
          >
            <option value="vlm">model_version: vlm（多模态高精度）</option>
            <option value="pipeline">model_version: pipeline</option>
          </select>
        </div>
        {testResult.mineru_cloud && <TestBadge res={testResult.mineru_cloud} />}
      </div>

      {/* MinerU Local */}
      {(() => {
        const mineruInfo = (enginesQ.data || []).find((e) => e.name === 'mineru_local');
        const isCutDefault = form.default_cut_engine === 'mineru_local';
        return (
          <div className="card p-5 space-y-3 border-indigo-200/80 bg-gradient-to-br from-indigo-50/50 via-white to-sky-50/40">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-slate-900 flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-indigo-600" />
                  MinerU 4.3 本地开源引擎（公式 LaTeX + Apple GPU + 0 Token）
                </h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  已直连内置 MinerU 4.3 SDK：开箱默认 `basic`（内置 858MB 小模型极速版，离线免下载、0 Token、约 3~5s/页，支持数学分式/根式转 LaTeX）；若本机已下载 1.2B VLM 可切换 `standard`。填写外部 `mineru-api` 地址时优先走远程服务。
                </p>
              </div>
              <span
                className={`tag ${
                  mineruInfo?.configured ? 'bg-indigo-50 text-indigo-700' : 'bg-slate-100 text-slate-500'
                }`}
              >
                {mineruInfo?.configured ? `已就绪 · ${mineruInfo.model || 'mineru-4.3'}` : mineruInfo?.note || '未就绪'}
              </span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <input
                value={form.engines.mineru_local.base_url}
                onChange={(e) =>
                  setForm({
                    ...form,
                    engines: { ...form.engines, mineru_local: { ...form.engines.mineru_local, base_url: e.target.value } },
                  })
                }
                placeholder="默认直连内置 SDK（或填写 http://外部mineru-api:8000）"
                className="input text-xs"
              />
              <select
                value={form.engines.mineru_local.backend || 'basic'}
                onChange={(e) =>
                  setForm({
                    ...form,
                    engines: { ...form.engines, mineru_local: { ...form.engines.mineru_local, backend: e.target.value } },
                  })
                }
                className="input text-xs"
              >
                <option value="basic">basic（默认 · 内置极速小模型组 · 离线免下载 · 0 Token）</option>
                <option value="standard">standard（混合 1.2B VLM · 含手写字母/高精公式 · 需额外模型）</option>
                <option value="pipeline">pipeline（兼容旧版/远程服务模式）</option>
              </select>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                onClick={() => handleSetCutEngine('mineru_local', 'MinerU 4.3')}
                className={`btn text-xs py-1.5 px-3 ${isCutDefault ? 'btn-primary' : 'btn-soft'}`}
              >
                {isCutDefault ? '当前已是默认切题/拆教辅引擎' : '设为默认切题/拆教辅（0 Token）'}
              </button>
              <button
                onClick={() => runTest('mineru_local')}
                disabled={testingName === 'mineru_local'}
                className="btn btn-outline text-xs py-1.5 px-3"
              >
                <Wifi className="w-3.5 h-3.5" /> {testingName === 'mineru_local' ? '检测中…' : '测试连通'}
              </button>
            </div>
            {testResult.mineru_local && <TestBadge res={testResult.mineru_local} />}
          </div>
        );
      })()}

      {/* 第三方 OpenAI 兼容视觉 API */}
      <div className="card p-4 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-sm font-bold">第三方 OpenAI 兼容视觉 API（GPT / HaoAI / Qwen-VL / 豆包 / 中转）</div>
          <div className="flex gap-2">
            <button
              onClick={handleFetchOpenAIModels}
              disabled={fetchingModels}
              className="btn btn-outline text-xs py-1 px-2.5"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${fetchingModels ? 'animate-spin' : ''}`} />
              {fetchingModels ? '拉取中…' : '拉取可用模型'}
            </button>
            <button onClick={() => runTest('openai_compat')} className="btn btn-soft text-xs py-1 px-2.5">
              <Wifi className="w-3.5 h-3.5" /> 测试连通
            </button>
          </div>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
          <input
            value={form.engines.openai_compat.base_url}
            onChange={(e) =>
              setForm({
                ...form,
                engines: { ...form.engines, openai_compat: { ...form.engines.openai_compat, base_url: e.target.value } },
              })
            }
            placeholder="Base URL（如 https://api.hao.ai/v1）"
            className="input text-xs"
          />
          {openaiModels.length > 0 ? (
            <select
              value={form.engines.openai_compat.model}
              onChange={(e) =>
                setForm({
                  ...form,
                  engines: { ...form.engines, openai_compat: { ...form.engines.openai_compat, model: e.target.value } },
                })
              }
              className="input text-xs"
            >
              {openaiModels.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          ) : (
            <input
              value={form.engines.openai_compat.model}
              onChange={(e) =>
                setForm({
                  ...form,
                  engines: { ...form.engines, openai_compat: { ...form.engines.openai_compat, model: e.target.value } },
                })
              }
              placeholder="模型名（如 gpt-6.1-sol / gpt-4o）"
              className="input text-xs"
            />
          )}
          <input
            type="password"
            value={openaiKey}
            onChange={(e) => setOpenaiKey(e.target.value)}
            placeholder={form.engines.openai_compat.api_key_set ? `已配置 (${form.engines.openai_compat.api_key_masked})` : '输入 API Key'}
            className="input text-xs"
          />
        </div>
        {testResult.openai_compat && <TestBadge res={testResult.openai_compat} />}
      </div>

      {/* Gemini API */}
      <div className="card p-4 space-y-2.5">
        <div className="flex items-center justify-between">
          <div className="text-sm font-bold">Gemini API（视觉直连）</div>
          <button onClick={() => runTest('gemini_api')} className="btn btn-soft text-xs py-1 px-2.5">
            <Wifi className="w-3.5 h-3.5" /> 测试连通
          </button>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
          <input
            value={form.engines.gemini_api.base_url}
            onChange={(e) =>
              setForm({
                ...form,
                engines: { ...form.engines, gemini_api: { ...form.engines.gemini_api, base_url: e.target.value } },
              })
            }
            placeholder="Base URL"
            className="input text-xs"
          />
          <input
            value={form.engines.gemini_api.model}
            onChange={(e) =>
              setForm({
                ...form,
                engines: { ...form.engines, gemini_api: { ...form.engines.gemini_api, model: e.target.value } },
              })
            }
            placeholder="模型名"
            className="input text-xs"
          />
          <input
            type="password"
            value={geminiKey}
            onChange={(e) => setGeminiKey(e.target.value)}
            placeholder={form.engines.gemini_api.api_key_set ? `已配置 (${form.engines.gemini_api.api_key_masked})` : '输入 Gemini API Key'}
            className="input text-xs"
          />
        </div>
        {testResult.gemini_api && <TestBadge res={testResult.gemini_api} />}
      </div>

      {/* 题目配图 AI 重绘与高清增强配置 */}
      <div className="card p-4 space-y-3 border-2 border-violet-200/80 bg-gradient-to-br from-white via-white to-violet-50/40">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-extrabold flex items-center gap-1.5 text-slate-900">
              <ImageIcon className="w-4 h-4 text-violet-600" /> 题目配图 AI 重绘与高清增强
            </div>
            <div className="text-[11px] text-ink-muted mt-0.5">
              用于清理试卷截图中的手写涂画、红笔批注与发灰阴影：可复用已有视觉 API 生成印刷级高清配图，也可单独配置生图模型。
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
          <div>
            <label className="font-bold text-ink-secondary">默认重绘 / 增强模式</label>
            <select
              value={form.figure_enhance?.mode || 'ai_svg'}
              onChange={(e) =>
                setForm({
                  ...form,
                  figure_enhance: {
                    mode: e.target.value as 'ai_svg' | 'ai_image' | 'local_clean',
                    svg_engine: form.figure_enhance?.svg_engine || 'auto',
                    image_provider: form.figure_enhance?.image_provider || 'openai_edits',
                    reuse_openai_auth: form.figure_enhance?.reuse_openai_auth ?? true,
                    image_base_url: form.figure_enhance?.image_base_url || '',
                    image_api_key_set: form.figure_enhance?.image_api_key_set,
                    image_api_key_masked: form.figure_enhance?.image_api_key_masked,
                    image_model: form.figure_enhance?.image_model || '',
                    timeout: form.figure_enhance?.timeout || 180,
                  },
                })
              }
              className="input mt-1 text-xs"
            >
              <option value="ai_svg">AI 矢量重绘（推荐：几何/函数/物理图，清晰无乱码）</option>
              <option value="ai_image">AI 生图模型重绘（独立生图/图生图 API）</option>
              <option value="local_clean">本地去红白底增强（免费离线，仅限黑白卷面）</option>
            </select>
          </div>
          <div>
            <label className="font-bold text-ink-secondary">AI 矢量重绘所用视觉模型</label>
            <select
              value={form.figure_enhance?.svg_engine || 'auto'}
              onChange={(e) =>
                setForm({
                  ...form,
                  figure_enhance: {
                    mode: form.figure_enhance?.mode || 'ai_svg',
                    svg_engine: e.target.value,
                    image_provider: form.figure_enhance?.image_provider || 'openai_edits',
                    reuse_openai_auth: form.figure_enhance?.reuse_openai_auth ?? true,
                    image_base_url: form.figure_enhance?.image_base_url || '',
                    image_api_key_set: form.figure_enhance?.image_api_key_set,
                    image_api_key_masked: form.figure_enhance?.image_api_key_masked,
                    image_model: form.figure_enhance?.image_model || '',
                    timeout: form.figure_enhance?.timeout || 180,
                  },
                })
              }
              className="input mt-1 text-xs"
            >
              <option value="auto">自动沿用已配置的视觉 API（优先 OpenAI 兼容 / Gemini）</option>
              <option value="openai_compat">OpenAI 兼容视觉 API（{form.engines.openai_compat.model || '未填'}）</option>
              <option value="gemini_api">Gemini API（{form.engines.gemini_api.model || '未填'}）</option>
              <option value="tiku_agent">本地题库 Agent</option>
              <option value="codex_cli">本地 Codex CLI</option>
              <option value="antigravity_cli">本地 Antigravity CLI</option>
            </select>
          </div>
        </div>

        {/* 独立生图 / 图生图模型配置 */}
        <div className="rounded-xl border border-violet-200/80 bg-white/90 p-3 space-y-2.5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-bold text-ink-primary">独立生图 / 图生图模型配置（供「AI 生图重绘」按钮使用）</span>
            <label className="inline-flex items-center gap-1.5 font-semibold text-violet-700 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={form.figure_enhance?.reuse_openai_auth ?? true}
                onChange={(e) =>
                  setForm({
                    ...form,
                    figure_enhance: {
                      mode: form.figure_enhance?.mode || 'ai_svg',
                      svg_engine: form.figure_enhance?.svg_engine || 'auto',
                      image_provider: form.figure_enhance?.image_provider || 'openai_edits',
                      reuse_openai_auth: e.target.checked,
                      image_base_url: form.figure_enhance?.image_base_url || '',
                      image_api_key_set: form.figure_enhance?.image_api_key_set,
                      image_api_key_masked: form.figure_enhance?.image_api_key_masked,
                      image_model: form.figure_enhance?.image_model || '',
                      timeout: form.figure_enhance?.timeout || 180,
                    },
                  })
                }
                className="w-4 h-4 accent-violet-600 rounded"
              />
              复用上方已配置的 API 地址与 Key
            </label>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            <div>
              <label className="text-[11px] font-bold text-ink-secondary">生图接口协议</label>
              <select
                value={form.figure_enhance?.image_provider || 'openai_edits'}
                onChange={(e) =>
                  setForm({
                    ...form,
                    figure_enhance: {
                      mode: form.figure_enhance?.mode || 'ai_svg',
                      svg_engine: form.figure_enhance?.svg_engine || 'auto',
                      image_provider: e.target.value as 'openai_edits' | 'openai_chat_image' | 'gemini_image',
                      reuse_openai_auth: form.figure_enhance?.reuse_openai_auth ?? true,
                      image_base_url: form.figure_enhance?.image_base_url || '',
                      image_api_key_set: form.figure_enhance?.image_api_key_set,
                      image_api_key_masked: form.figure_enhance?.image_api_key_masked,
                      image_model: form.figure_enhance?.image_model || '',
                      timeout: form.figure_enhance?.timeout || 180,
                    },
                  })
                }
                className="input mt-1 text-xs"
              >
                <option value="openai_edits">OpenAI 图像编辑 (/images/edits · gpt-image-1 等)</option>
                <option value="openai_chat_image">Chat 多模态返图 (/chat/completions · 中转站 Gemini Image / Nano Banana)</option>
                <option value="gemini_image">Gemini 原生生图 (generateContent IMAGE)</option>
              </select>
            </div>
            <div>
              <label className="text-[11px] font-bold text-ink-secondary">生图模型名称</label>
              <input
                value={form.figure_enhance?.image_model || ''}
                onChange={(e) =>
                  setForm({
                    ...form,
                    figure_enhance: {
                      mode: form.figure_enhance?.mode || 'ai_svg',
                      svg_engine: form.figure_enhance?.svg_engine || 'auto',
                      image_provider: form.figure_enhance?.image_provider || 'openai_edits',
                      reuse_openai_auth: form.figure_enhance?.reuse_openai_auth ?? true,
                      image_base_url: form.figure_enhance?.image_base_url || '',
                      image_api_key_set: form.figure_enhance?.image_api_key_set,
                      image_api_key_masked: form.figure_enhance?.image_api_key_masked,
                      image_model: e.target.value,
                      timeout: form.figure_enhance?.timeout || 180,
                    },
                  })
                }
                placeholder="如 gpt-image-1 / gemini-2.5-flash-image / nano-banana"
                className="input mt-1 text-xs"
              />
            </div>
          </div>

          {(form.figure_enhance?.reuse_openai_auth ?? true) ? (
            <div className="rounded-lg bg-violet-50/70 border border-violet-100 px-3 py-2 text-[11px] text-violet-900">
              {(form.figure_enhance?.image_provider || 'openai_edits') === 'gemini_image' ? (
                <>
                  当前显式复用上方 <b>Gemini API</b> 凭证：地址{' '}
                  <code className="px-1 rounded bg-white">{form.engines.gemini_api.base_url || '未填'}</code>，Key{' '}
                  <b>{form.engines.gemini_api.api_key_set ? form.engines.gemini_api.api_key_masked : '未配置'}</b>。
                </>
              ) : (
                <>
                  当前显式复用上方 <b>OpenAI 兼容 API</b> 凭证：地址{' '}
                  <code className="px-1 rounded bg-white">{form.engines.openai_compat.base_url || '未填'}</code>，Key{' '}
                  <b>{form.engines.openai_compat.api_key_set ? form.engines.openai_compat.api_key_masked : '未配置'}</b>
                  ，只需在上方填入生图模型名并保存即可。
                </>
              )}
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              <div>
                <label className="text-[11px] font-bold text-ink-secondary">独立生图 API 地址 (Base URL)</label>
                <input
                  value={form.figure_enhance?.image_base_url || ''}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      figure_enhance: {
                        mode: form.figure_enhance?.mode || 'ai_svg',
                        svg_engine: form.figure_enhance?.svg_engine || 'auto',
                        image_provider: form.figure_enhance?.image_provider || 'openai_edits',
                        reuse_openai_auth: false,
                        image_base_url: e.target.value,
                        image_api_key_set: form.figure_enhance?.image_api_key_set,
                        image_api_key_masked: form.figure_enhance?.image_api_key_masked,
                        image_model: form.figure_enhance?.image_model || '',
                        timeout: form.figure_enhance?.timeout || 180,
                      },
                    })
                  }
                  placeholder="https://api.example.com/v1"
                  className="input mt-1 text-xs"
                />
              </div>
              <div>
                <label className="text-[11px] font-bold text-ink-secondary">独立生图 API Key</label>
                <input
                  type="password"
                  value={figImageKey}
                  onChange={(e) => setFigImageKey(e.target.value)}
                  placeholder={
                    form.figure_enhance?.image_api_key_set
                      ? `已配置 (${form.figure_enhance.image_api_key_masked})，留空保持不变`
                      : '输入独立生图 API Key'
                  }
                  className="input mt-1 text-xs"
                />
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 云端家长收集箱（方案 B · 外网 24h 收图与本机同步） */}
      <div className="card p-4 space-y-3 border-2 border-cyan-200/80 bg-gradient-to-br from-white via-white to-cyan-50/40">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-extrabold flex items-center gap-1.5 text-slate-900">
              <Cloud className="w-4 h-4 text-cyan-600" /> 云端家长收集箱（24h 外网收图 · 方案 B）
              {form.cloud_inbox?.enabled && form.cloud_inbox?.base_url && form.cloud_inbox?.sync_secret_set && (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-emerald-100 text-emerald-800">
                  已配置
                </span>
              )}
            </div>
            <div className="text-[11px] text-ink-muted mt-0.5">
              本机关机时家长也能通过云端 HTTPS 链接交错题；部署包位于项目 <code className="px-1 rounded bg-slate-100">wrong-question-h5/云端收集箱/</code>。
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={cloudTesting}
              onClick={async () => {
                setCloudTesting(true);
                try {
                  const res = await apiPost<{ ok: boolean; message: string }>('/api/cloud-inbox/test', {
                    base_url: form.cloud_inbox?.base_url || '',
                    sync_secret: cloudSecret || undefined,
                  });
                  setCloudTestRes(res);
                } finally {
                  setCloudTesting(false);
                }
              }}
              className="btn btn-soft text-xs py-1 px-2.5"
            >
              <Wifi className="w-3.5 h-3.5" /> {cloudTesting ? '检测中…' : '测试连通'}
            </button>
            <button
              type="button"
              disabled={cloudPulling}
              onClick={async () => {
                setCloudPulling(true);
                try {
                  const res = await apiPost<{ ok: boolean; message: string }>('/api/cloud-inbox/pull', {});
                  setCloudTestRes({ ok: res.ok, message: res.message });
                  toast(res.message, res.ok ? 'ok' : 'err');
                  qc.invalidateQueries({ queryKey: ['cycles'] });
                } finally {
                  setCloudPulling(false);
                }
              }}
              className="btn btn-outline text-xs py-1 px-2.5 bg-white"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${cloudPulling ? 'animate-spin' : ''}`} />
              {cloudPulling ? '拉取中…' : '立即拉取'}
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4 text-xs">
          <label className="flex items-center gap-2 font-semibold cursor-pointer select-none">
            <input
              type="checkbox"
              checked={Boolean(form.cloud_inbox?.enabled)}
              onChange={(e) =>
                setForm({
                  ...form,
                  cloud_inbox: {
                    enabled: e.target.checked,
                    base_url: form.cloud_inbox?.base_url || '',
                    sync_secret_set: form.cloud_inbox?.sync_secret_set,
                    sync_secret_masked: form.cloud_inbox?.sync_secret_masked,
                    auto_pull: form.cloud_inbox?.auto_pull ?? true,
                    pull_interval_sec: form.cloud_inbox?.pull_interval_sec || 120,
                    default_show_roster: Boolean(form.cloud_inbox?.default_show_roster),
                  },
                })
              }
            />
            启用云端家长收集箱
          </label>
          <label className="flex items-center gap-2 font-semibold cursor-pointer select-none">
            <input
              type="checkbox"
              checked={form.cloud_inbox?.auto_pull ?? true}
              onChange={(e) =>
                setForm({
                  ...form,
                  cloud_inbox: {
                    enabled: Boolean(form.cloud_inbox?.enabled),
                    base_url: form.cloud_inbox?.base_url || '',
                    sync_secret_set: form.cloud_inbox?.sync_secret_set,
                    sync_secret_masked: form.cloud_inbox?.sync_secret_masked,
                    auto_pull: e.target.checked,
                    pull_interval_sec: form.cloud_inbox?.pull_interval_sec || 120,
                    default_show_roster: Boolean(form.cloud_inbox?.default_show_roster),
                  },
                })
              }
            />
            后台自动拉取新提交
          </label>
          <label className="flex items-center gap-2 text-ink-secondary cursor-pointer select-none">
            <input
              type="checkbox"
              checked={Boolean(form.cloud_inbox?.default_show_roster)}
              onChange={(e) =>
                setForm({
                  ...form,
                  cloud_inbox: {
                    enabled: Boolean(form.cloud_inbox?.enabled),
                    base_url: form.cloud_inbox?.base_url || '',
                    sync_secret_set: form.cloud_inbox?.sync_secret_set,
                    sync_secret_masked: form.cloud_inbox?.sync_secret_masked,
                    auto_pull: form.cloud_inbox?.auto_pull ?? true,
                    pull_interval_sec: form.cloud_inbox?.pull_interval_sec || 120,
                    default_show_roster: e.target.checked,
                  },
                })
              }
            />
            新建链接默认展示班级花名册（默认关，保护隐私）
          </label>
        </div>

        {/* 新老师自助开通（姓名 + 邀请码 -> 自动分配专属密钥并直连） */}
        <div className="rounded-xl bg-white border border-cyan-300/80 p-3 space-y-2">
          <div className="text-xs font-bold text-slate-800">
            新老师自助开通（无需配置服务器或复制密钥，默认接入 <code className="px-1 rounded bg-slate-100">{form.cloud_inbox?.base_url || 'https://cuoti.opopai.com'}</code>）
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={inviteName}
              onChange={(e) => setInviteName(e.target.value)}
              placeholder="老师姓名（如：张老师）"
              className="input text-xs w-40"
            />
            <input
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value.toUpperCase())}
              placeholder="邀请码（如：WQH-XXXX-XXXX）"
              className="input text-xs flex-1 min-w-[180px] font-mono uppercase"
            />
            <button
              type="button"
              disabled={inviteRedeeming || !inviteName.trim() || !inviteCode.trim()}
              onClick={async () => {
                setInviteRedeeming(true);
                try {
                  const res = await apiPost<{ ok: boolean; message: string; settings: SettingsData }>(
                    '/api/cloud-inbox/register-invite',
                    {
                      name: inviteName.trim(),
                      invite_code: inviteCode.trim(),
                      base_url: form.cloud_inbox?.base_url || 'https://cuoti.opopai.com',
                    },
                  );
                  setForm(res.settings);
                  setInviteName('');
                  setInviteCode('');
                  setCloudSecret('');
                  setCloudTestRes({ ok: true, message: res.message });
                  toast(res.message);
                  qc.invalidateQueries({ queryKey: ['settings'] });
                  qc.invalidateQueries({ queryKey: ['system-info'] });
                } finally {
                  setInviteRedeeming(false);
                }
              }}
              className="btn btn-primary text-xs py-1.5 px-3.5 shrink-0"
            >
              {inviteRedeeming ? '开通中…' : '立即开通并直连'}
            </button>
          </div>
        </div>

        <details className="text-xs">
          <summary className="cursor-pointer text-ink-muted hover:text-ink-primary font-semibold select-none">
            高级 / 已有密钥或 WQHINBOX 接入码手动配置
          </summary>
          <div className="space-y-2.5 pt-2.5">
            <div className="flex flex-wrap items-center gap-2 rounded-xl bg-white/80 border border-cyan-200 p-2.5">
              <input
                value={cloudShareCode}
                onChange={(e) => setCloudShareCode(e.target.value)}
                placeholder="粘贴管理员发来的一键接入码（WQHINBOX:...）"
                className="input text-xs flex-1 min-w-[220px]"
              />
              <button
                type="button"
                disabled={cloudApplying || !cloudShareCode.trim()}
                onClick={async () => {
                  setCloudApplying(true);
                  try {
                    const res = await apiPost<{ ok: boolean; message: string; settings: SettingsData }>(
                      '/api/cloud-inbox/apply-code',
                      { code: cloudShareCode.trim() },
                    );
                    setForm(res.settings);
                    setCloudShareCode('');
                    setCloudSecret('');
                    setCloudTestRes({ ok: true, message: res.message });
                    toast(res.message);
                    qc.invalidateQueries({ queryKey: ['settings'] });
                    qc.invalidateQueries({ queryKey: ['system-info'] });
                  } finally {
                    setCloudApplying(false);
                  }
                }}
                className="btn btn-soft text-xs py-1.5 px-3 shrink-0"
              >
                {cloudApplying ? '接入中…' : '接入码连接'}
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
              <input
                value={form.cloud_inbox?.base_url || ''}
                onChange={(e) =>
                  setForm({
                    ...form,
                    cloud_inbox: {
                      enabled: Boolean(form.cloud_inbox?.enabled),
                      base_url: e.target.value,
                      sync_secret_set: form.cloud_inbox?.sync_secret_set,
                      sync_secret_masked: form.cloud_inbox?.sync_secret_masked,
                      auto_pull: form.cloud_inbox?.auto_pull ?? true,
                      pull_interval_sec: form.cloud_inbox?.pull_interval_sec || 120,
                      default_show_roster: Boolean(form.cloud_inbox?.default_show_roster),
                    },
                  })
                }
                placeholder="云端收集箱地址（如 https://cuoti.opopai.com）"
                className="input text-xs sm:col-span-1"
              />
              <input
                type="password"
                value={cloudSecret}
                onChange={(e) => setCloudSecret(e.target.value)}
                placeholder={
                  form.cloud_inbox?.sync_secret_set
                    ? `已配置 (${form.cloud_inbox.sync_secret_masked})，留空不变`
                    : '同步密钥 SYNC_SECRET'
                }
                className="input text-xs sm:col-span-1"
              />
              <input
                value={form.public_base_url || ''}
                onChange={(e) => setForm({ ...form, public_base_url: e.target.value })}
                placeholder="对外显示链接前缀（留空同云端地址）"
                className="input text-xs sm:col-span-1"
              />
            </div>
          </div>
        </details>
        {cloudTestRes && <TestBadge res={cloudTestRes} />}
      </div>

      {/* MCP 数据接入（WorkBuddy / 外部 AI 客户端） */}
      {mcpQ.data && (
        <div className="card p-4 space-y-3 border-2 border-indigo-200/80 bg-gradient-to-br from-white via-white to-indigo-50/40">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-extrabold flex items-center gap-1.5 text-slate-900">
                <Plug className="w-4 h-4 text-indigo-600" /> MCP 数据服务链接（接入 WorkBuddy / AI 客户端）
                <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-emerald-100 text-emerald-800">
                  {mcpQ.data.tools.length} 个工具已就绪
                </span>
              </div>
              <div className="text-[11px] text-ink-muted mt-0.5">
                让 WorkBuddy 直接检索你已结构化的错题、教辅题库、讲义内容与原题截图（数据目录：{mcpQ.data.data_dir}）
              </div>
            </div>
            <span
              className={`px-2.5 py-1 rounded-full text-[11px] font-bold ${
                mcpQ.data.workbuddy.connected
                  ? 'bg-indigo-100 text-indigo-800'
                  : 'bg-slate-100 text-slate-600'
              }`}
            >
              {mcpQ.data.workbuddy.connected
                ? `WorkBuddy 已接入（${mcpQ.data.workbuddy.mode === 'streamableHttp' ? 'HTTP 链接' : 'stdio 直连'}）`
                : 'WorkBuddy 尚未配置'}
            </span>
          </div>

          {/* HTTP MCP 链接 */}
          <div className="rounded-2xl border border-indigo-100 bg-white/90 p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-bold flex items-center gap-1.5 text-slate-800">
                <Link2 className="w-3.5 h-3.5 text-indigo-600" /> Streamable HTTP MCP 链接
              </div>
              <div className="flex flex-wrap gap-1.5">
                <button
                  onClick={() => handleCopyMcp('MCP 链接', mcpQ.data.http_url)}
                  className="btn btn-outline text-xs py-1 px-2.5"
                >
                  {mcpCopied === 'MCP 链接' ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                  {mcpCopied === 'MCP 链接' ? '已复制' : '复制链接'}
                </button>
                <button
                  onClick={() => handleInstallWorkBuddy('streamableHttp')}
                  disabled={mcpInstalling !== ''}
                  className="btn btn-primary text-xs py-1 px-2.5"
                >
                  {mcpInstalling === 'streamableHttp' ? '写入中…' : '一键以 HTTP 链接接入 WorkBuddy'}
                </button>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <code className="flex-1 min-w-[220px] rounded-xl bg-slate-900 text-cyan-300 px-3 py-2 text-xs font-mono select-all overflow-x-auto">
                {mcpQ.data.http_url}
              </code>
            </div>
            {mcpQ.data.lan_mcp_urls.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-ink-muted">
                <span>局域网 MCP 链接：</span>
                {mcpQ.data.lan_mcp_urls.map((u) => (
                  <button
                    key={u}
                    onClick={() => handleCopyMcp(u, u)}
                    className="px-2 py-0.5 rounded-lg bg-slate-100 hover:bg-indigo-50 text-slate-700 font-mono transition"
                    title="点击复制局域网 MCP 链接"
                  >
                    {u}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* 配置 JSON 与 stdio 离线模式 */}
          <div className="rounded-2xl border border-slate-200 bg-slate-50/80 p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <button
                  onClick={() => setMcpTab('streamableHttp')}
                  className={`px-2.5 py-1 rounded-lg text-xs font-bold transition ${
                    mcpTab === 'streamableHttp' ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600 border border-slate-200'
                  }`}
                >
                  HTTP 链接配置
                </button>
                <button
                  onClick={() => setMcpTab('stdio')}
                  className={`px-2.5 py-1 rounded-lg text-xs font-bold transition ${
                    mcpTab === 'stdio' ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600 border border-slate-200'
                  }`}
                >
                  stdio 本地直连（免开网页服务）
                </button>
              </div>
              <div className="flex flex-wrap gap-1.5">
                <button
                  onClick={() => handleCopyMcp('MCP JSON 配置', mcpQ.data.snippets[mcpTab])}
                  className="btn btn-outline text-xs py-1 px-2.5 bg-white"
                >
                  {mcpCopied === 'MCP JSON 配置' ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
                  {mcpCopied === 'MCP JSON 配置' ? '已复制' : '复制配置 JSON'}
                </button>
                <button
                  onClick={() => handleInstallWorkBuddy('stdio')}
                  disabled={mcpInstalling !== ''}
                  className="btn btn-soft text-xs py-1 px-2.5"
                >
                  {mcpInstalling === 'stdio' ? '写入中…' : '切换 WorkBuddy 为 stdio 直连'}
                </button>
              </div>
            </div>
            <pre className="rounded-xl bg-slate-900 text-slate-100 p-3 text-[11px] font-mono overflow-x-auto leading-relaxed select-all">
              {mcpQ.data.snippets[mcpTab]}
            </pre>
            <div className="flex flex-wrap gap-1.5 pt-1">
              {mcpQ.data.tools.map((t) => (
                <span
                  key={t.name}
                  title={t.description}
                  className="px-2 py-0.5 rounded-md bg-white border border-slate-200 text-[10.5px] font-mono text-slate-700"
                >
                  {t.name}
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function TestBadge({ res }: { res: { ok: boolean; message: string } }) {
  return (
    <div
      className={`rounded-xl px-3 py-2 text-xs font-semibold flex items-center gap-1.5 ${
        res.ok ? 'bg-emerald-50 text-emerald-800 border border-emerald-200' : 'bg-rose-50 text-rose-800 border border-rose-200'
      }`}
    >
      <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
      {res.message}
    </div>
  );
}
