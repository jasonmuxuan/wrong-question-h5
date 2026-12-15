import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { X } from 'lucide-react';
import { apiGet, apiPut, toast } from '../../api/client';
import type { WrongItem } from '../../api/types';
import { MathText } from '../MathText';
import { KpEditor } from './KpEditor';
import { PracticeList, type Practice } from './PracticeList';
import type { ItemKps, KpRef, Star } from './types';

interface Props {
  /** 从哪颗星打开；为 null 时是“还没有对应知识点”的题。 */
  star: Star | null;
  ids: number[];
  index: number;
  colorOf: (course: string) => string;
  onIndex: (i: number) => void;
  onGo: (kpId: string, itemId: number) => void;
  onClose: () => void;
}

/** correct_answer 形如 “B” 或 “B。因为……”，取开头的选项字母用于标出正确选项。 */
function answerLetters(s: string) {
  return new Set(/^\s*(?:答案|选)?[:：]?\s*([A-H]{1,8})(?![A-Za-z])/.exec(s)?.[1] || '');
}

export function WrongItemWindow({ star, ids, index, colorOf, onIndex, onGo, onClose }: Props) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [tab, setTab] = useState<'wrong' | 'practice'>('wrong');
  const [editing, setEditing] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const closeRef = useRef<HTMLButtonElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const id = ids[index];
  const focus = star?.name || '';

  const itemsQ = useQuery<WrongItem[]>({
    queryKey: ['nebula-items', ids.join(',')],
    queryFn: () => apiGet(`/api/wrong-items?ids=${ids.join(',')}`),
  });
  const kpsQ = useQuery<ItemKps>({ queryKey: ['nebula-kps', id], queryFn: () => apiGet(`/api/wrong-items/${id}/kps`) });
  const practiceQ = useQuery<Practice>({
    queryKey: ['nebula-practice', id, focus],
    queryFn: () => apiGet(`/api/wrong-items/${id}/practice?${new URLSearchParams({ focus })}`, true),
  });
  const w = itemsQ.data?.find((x) => x.id === id);

  useEffect(() => {
    closeRef.current?.focus({ preventScroll: true });
  }, [star?.id]);
  useEffect(() => {
    setEditing(false);
    bodyRef.current?.scrollTo(0, 0);
  }, [id, star?.id]);
  // 必须用花括号：新版 Chrome 的 scrollTo 返回 Promise，直接返回会被 React 当成清理函数调用而整页崩溃
  useEffect(() => {
    bodyRef.current?.scrollTo(0, 0);
  }, [tab]);
  useEffect(() => {
    if (!editing) return;
    // 编辑中按 Esc 只退出编辑；捕获阶段拦下，避免整个窗口被关掉
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      setEditing(false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [editing]);

  const refresh = () =>
    Promise.all(['knowledge-graph', 'nebula-items', 'nebula-kps', 'nebula-practice'].map((k) => qc.invalidateQueries({ queryKey: [k] })));
  const review = async (ref: KpRef, keep: boolean) => {
    setReviewing(true);
    try {
      // 以服务器上的最新列表为准，避免用旧列表把刚去掉的关联又写回去
      const cur = await apiGet<ItemKps>(`/api/wrong-items/${id}/kps`);
      const kps = cur.kps
        .filter((k) => keep || k.id !== ref.id)
        .map((k) => ({ course: k.course, kp_path: k.kp_path, status: k.id === ref.id ? 'confirmed' : k.status }));
      await apiPut(`/api/wrong-items/${id}/kps`, { course: cur.course, kps });
      toast(keep ? '已确认跨学科关联' : '已去掉这条关联');
      await refresh();
    } catch {
      /* 失败原因已由请求层提示 */
    } finally {
      setReviewing(false);
    }
  };

  const letters = answerLetters(w?.correct_answer || '');
  const marked = Boolean(w && letters.size && w.options.some((o) => letters.has(o.trim()[0])));

  return (
    <section
      className="nb-win"
      data-window
      role="dialog"
      aria-labelledby="nb-win-title"
    >
      <header>
        <div>
          <div className="nb-path">{star ? [star.course, ...star.path].join(' / ') : '未归类'}</div>
          <h2 id="nb-win-title">{star ? star.name : '还没有对应知识点的题'}</h2>
        </div>
        <button ref={closeRef} type="button" className="nb-x" aria-label="关闭" onClick={onClose}>
          <X size={18} />
        </button>
      </header>
      <div className="nb-pager">
        <span>第 {index + 1} 题，共 {ids.length} 题</span>
        <button type="button" className="nb-small" style={{ marginLeft: 'auto' }} disabled={index === 0} onClick={() => onIndex(index - 1)}>上一题</button>
        <button type="button" className="nb-small" disabled={index >= ids.length - 1} onClick={() => onIndex(index + 1)}>下一题</button>
      </div>
      {editing && kpsQ.data ? (
        <KpEditor key={id} itemId={id} data={kpsQ.data} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); refresh(); }} />
      ) : (
        <>
          <div className="nb-tabs" role="tablist">
            <button type="button" role="tab" aria-selected={tab === 'wrong'} onClick={() => setTab('wrong')}>错题</button>
            <button type="button" role="tab" aria-selected={tab === 'practice'} onClick={() => setTab('practice')}>
              教辅举一反三<em>{practiceQ.data ? `${practiceQ.data.total} 道` : ''}</em>
            </button>
          </div>
          <div className="nb-body" ref={bodyRef}>
            {tab === 'practice' ? (
              <PracticeList query={practiceQ} />
            ) : itemsQ.isError ? (
              <p className="nb-note">
                没能读取这道错题。<button type="button" className="nb-small" onClick={() => itemsQ.refetch()}>重试</button>
              </p>
            ) : !w ? (
              <p className="nb-note">{itemsQ.isLoading ? '正在打开错题…' : '这道错题已被删除。'}</p>
            ) : (
              <>
                <div className="nb-meta">
                  {[w.subject, w.qtype, w.cycle_title, w.student_name, w.status === 'draft' && '未确认'].filter(Boolean).join(' · ')}
                </div>
                <MathText className="nb-stem" text={w.stem_text} />
                {w.options.map((o) => {
                  const yes = letters.has(o.trim()[0]);
                  return (
                    <div key={o} className={`nb-opt ${yes ? 'yes' : ''}`}>
                      <MathText text={o} />
                      {yes && <small>正确答案</small>}
                    </div>
                  );
                })}
                <dl className="nb-ans">
                  {w.handwritten_summary && (<><dt>卷面记录</dt><dd><MathText text={w.handwritten_summary} /></dd></>)}
                  {w.correct_answer && !marked && (<><dt>正确答案</dt><dd style={{ color: 'var(--ok)' }}><MathText text={w.correct_answer} /></dd></>)}
                </dl>
                <h3>错因</h3>
                <div>{w.error_tags.map((t) => <span key={t} className="nb-et">{t}</span>)}</div>
                <MathText text={w.error_analysis} />

                <h3>
                  这道题考查的知识点
                  {kpsQ.data && <button type="button" onClick={() => setEditing(true)}>修改</button>}
                </h3>
                <div className="nb-kps">
                  {kpsQ.data?.kps.filter((k) => k.status === 'confirmed').map((k) => (
                    <button key={k.id} type="button" className="nb-kp" aria-current={k.id === star?.id} disabled={k.id === star?.id} onClick={() => onGo(k.id, id)}>
                      <i className="nb-dot" style={{ background: colorOf(k.course) }} />
                      {k.name}
                      {!k.is_primary && `（${k.subject}）`}
                    </button>
                  ))}
                  {kpsQ.data && !kpsQ.data.kps.some((k) => k.is_primary) && (
                    <p className="nb-note" style={{ margin: 0 }}>
                      识别结果是“{kpsQ.data.raw.join('、') || '空'}”，在知识点树里找不到。点“修改”选一个，它就会出现在星云里。
                    </p>
                  )}
                </div>
                {kpsQ.data?.kps.filter((k) => k.status === 'pending').map((k) => (
                  <div key={k.id} className="nb-pend">
                    <p>AI 认为这道题还用到了{k.subject}的“{k.name}”，对吗？</p>
                    <button type="button" className="nb-small" disabled={reviewing} onClick={() => review(k, true)}>对，保留</button>
                    <button type="button" className="nb-small" disabled={reviewing} onClick={() => review(k, false)}>不对，去掉</button>
                  </div>
                ))}

                {w.solution_analysis && (
                  <details>
                    <summary>看解析</summary>
                    <MathText text={w.solution_analysis} />
                  </details>
                )}
                {w.crop_url && (
                  <details>
                    <summary>看原图</summary>
                    <img src={w.crop_url} alt="错题原图" loading="lazy" />
                  </details>
                )}
              </>
            )}
          </div>
          <footer>
            <button type="button" className="nb-go" disabled={!w} onClick={() => navigate(`/handouts?wrong_item_ids=${id}&cycle_id=${w!.cycle_id}`)}>
              用这道题排讲义
            </button>
          </footer>
        </>
      )}
    </section>
  );
}
