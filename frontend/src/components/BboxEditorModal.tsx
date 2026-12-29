import { useEffect, useRef, useState } from 'react';
import { Crop, ImageOff, Save, X } from 'lucide-react';
import type { BookQuestion } from '../api/types';

type Box = [number, number, number, number];

interface Props {
  question: BookQuestion | null;
  onClose: () => void;
  onSave: (qid: number, patch: { bbox?: Box | null; figure_bbox?: Box | null }) => Promise<void>;
}

export function BboxEditorModal({ question, onClose, onSave }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<'bbox' | 'figure'>('bbox');
  const [bbox, setBbox] = useState<Box | null>(null);
  const [figBox, setFigBox] = useState<Box | null>(null);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [dragCur, setDragCur] = useState<{ x: number; y: number } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!question) return;
    setBbox(question.bbox ? ([...question.bbox] as Box) : null);
    setFigBox(question.figure_bbox ? ([...question.figure_bbox] as Box) : null);
    setMode('bbox');
    setDragStart(null);
    setDragCur(null);
  }, [question]);

  if (!question) return null;

  const toNorm = (clientX: number, clientY: number) => {
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return { x: 0, y: 0 };
    const x = Math.max(0, Math.min(1000, ((clientX - rect.left) / rect.width) * 1000));
    const y = Math.max(0, Math.min(1000, ((clientY - rect.top) / rect.height) * 1000));
    return { x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10 };
  };

  const liveDraft: Box | null =
    dragStart && dragCur
      ? [
          Math.min(dragStart.x, dragCur.x),
          Math.min(dragStart.y, dragCur.y),
          Math.max(dragStart.x, dragCur.x),
          Math.max(dragStart.y, dragCur.y),
        ]
      : null;

  const finishDrag = () => {
    if (liveDraft && liveDraft[2] - liveDraft[0] >= 12 && liveDraft[3] - liveDraft[1] >= 12) {
      if (mode === 'bbox') setBbox(liveDraft);
      else setFigBox(liveDraft);
    }
    setDragStart(null);
    setDragCur(null);
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave(question.id, { bbox, figure_bbox: figBox });
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const boxStyle = (b: Box) => ({
    left: `${b[0] / 10}%`,
    top: `${b[1] / 10}%`,
    width: `${(b[2] - b[0]) / 10}%`,
    height: `${(b[3] - b[1]) / 10}%`,
  });

  const activeBbox = mode === 'bbox' && liveDraft ? liveDraft : bbox;
  const activeFig = mode === 'figure' && liveDraft ? liveDraft : figBox;

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-sm flex items-center justify-center p-3">
      <div className="bg-white rounded-3xl border-2 border-[#d9e5ff] shadow-2xl w-full max-w-4xl max-h-[92vh] flex flex-col overflow-hidden">
        <div className="px-4 py-3 border-b border-border-light flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Crop className="w-4 h-4 text-brand" />
            <span className="font-extrabold text-sm text-ink-primary">
              修正切题范围 · {question.label || `#${question.id}`}（P{question.pdf_page}）
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <button
              type="button"
              onClick={() => setMode('bbox')}
              className={`px-3 py-1 rounded-xl border font-bold transition ${
                mode === 'bbox' ? 'bg-blue-600 text-white border-blue-600' : 'bg-white border-slate-200 text-ink-secondary'
              }`}
            >
              拖框：整题区域（蓝）
            </button>
            <button
              type="button"
              onClick={() => setMode('figure')}
              className={`px-3 py-1 rounded-xl border font-bold transition ${
                mode === 'figure' ? 'bg-emerald-600 text-white border-emerald-600' : 'bg-white border-slate-200 text-ink-secondary'
              }`}
            >
              拖框：独立配图（绿）
            </button>
            {figBox && (
              <button
                type="button"
                onClick={() => setFigBox(null)}
                className="px-2.5 py-1 rounded-xl border border-rose-200 bg-rose-50 text-rose-700 font-bold flex items-center gap-1"
              >
                <ImageOff className="w-3.5 h-3.5" /> 清除误切配图
              </button>
            )}
            <button
              type="button"
              disabled={saving}
              onClick={handleSave}
              className="btn btn-primary text-xs py-1 px-3"
            >
              <Save className="w-3.5 h-3.5" /> {saving ? '保存中…' : '保存重裁'}
            </button>
            <button type="button" onClick={onClose} className="p-1.5 rounded-xl hover:bg-slate-100 text-ink-muted">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="px-4 py-1.5 bg-blue-50/70 text-[11.5px] text-ink-secondary border-b border-border-light">
          在下方原页图片上直接按住鼠标拖动即可重新框选；蓝框为整题截图，绿框为题目配图（若误切了纯文字，点右上角「清除误切配图」即可）。
        </div>

        <div className="flex-1 overflow-auto p-4 bg-slate-100 flex justify-center">
          <div
            ref={wrapRef}
            className="relative inline-block select-none cursor-crosshair shadow-md bg-white"
            onPointerDown={(e) => {
              e.currentTarget.setPointerCapture(e.pointerId);
              const pt = toNorm(e.clientX, e.clientY);
              setDragStart(pt);
              setDragCur(pt);
            }}
            onPointerMove={(e) => {
              if (!dragStart) return;
              setDragCur(toNorm(e.clientX, e.clientY));
            }}
            onPointerUp={() => finishDrag()}
            onPointerCancel={() => finishDrag()}
          >
            <img
              src={`${question.page_url}?dpi=180`}
              alt={`第 ${question.pdf_page} 页`}
              draggable={false}
              className="block max-w-full max-h-[72vh] w-auto h-auto pointer-events-none"
            />
            {activeBbox && (
              <div
                style={boxStyle(activeBbox)}
                className="absolute border-2 border-blue-600 bg-blue-500/15 pointer-events-none"
              >
                <span className="absolute -top-5 left-0 px-1.5 py-0.5 text-[10px] font-bold bg-blue-600 text-white rounded">
                  整题区域
                </span>
              </div>
            )}
            {activeFig && (
              <div
                style={boxStyle(activeFig)}
                className="absolute border-2 border-emerald-600 bg-emerald-500/15 pointer-events-none"
              >
                <span className="absolute -top-5 left-0 px-1.5 py-0.5 text-[10px] font-bold bg-emerald-600 text-white rounded">
                  题目配图
                </span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
