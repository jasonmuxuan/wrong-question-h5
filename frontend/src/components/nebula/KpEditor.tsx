import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { apiGet, apiPut, toast } from '../../api/client';
import type { ItemKps, KpRef } from './types';

type Row = Pick<KpRef, 'course' | 'kp_path' | 'name' | 'status'>;

interface Props {
  itemId: number;
  data: ItemKps;
  onSaved: () => void;
  onCancel: () => void;
}

/** 改知识点：只能从课程知识点树里选，保存后星云立即更新。 */
export function KpEditor({ itemId, data, onSaved, onCancel }: Props) {
  const [course, setCourse] = useState(data.course || data.courses[0] || '');
  const [rows, setRows] = useState<Row[]>(data.kps);
  const [from, setFrom] = useState(course);
  const [q, setQ] = useState('');
  const [saving, setSaving] = useState(false);

  const found = useQuery<Array<{ course: string; kp_path: string; name: string; path: string[] }>>({
    queryKey: ['kp-search', from, q.trim()],
    queryFn: () => apiGet(`/api/knowledge-points?${new URLSearchParams({ course: from, q: q.trim(), limit: '12' })}`),
    enabled: Boolean(from && q.trim()),
  });

  const changeCourse = (c: string) => {
    setRows(rows.filter((r) => r.course !== course));
    setCourse(c);
    setFrom(c);
  };
  const has = (r: { course: string; kp_path: string }) => rows.some((x) => x.course === r.course && x.kp_path === r.kp_path);
  const lost = data.unmatched;
  const own = rows.filter((r) => r.course === course).length;

  const save = async () => {
    setSaving(true);
    try {
      await apiPut(`/api/wrong-items/${itemId}/kps`, {
        course,
        kps: rows.map(({ course: c, kp_path, status }) => ({ course: c, kp_path, status })),
      });
      toast('知识点已更新');
      onSaved();
    } catch {
      /* 失败原因已由请求层提示，保留当前编辑内容 */
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div className="nb-body nb-edit">
        <label htmlFor="nb-course" style={{ marginTop: 0 }}>这道题的学科</label>
        <select id="nb-course" autoFocus className="nb-ctl" value={course} onChange={(e) => changeCourse(e.target.value)}>
          {data.courses.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>

        <label>考查的知识点</label>
        {lost.length > 0 && <p className="nb-note">识别到但知识点树里没有的：{lost.join('；')}。改动知识点并保存后，这些会去掉。</p>}
        {own === 0 && <p className="nb-note">还没有{course}的知识点，请在下面搜索添加。</p>}
        <ul>
          {rows.map((r) => (
            <li key={r.course + r.kp_path}>
              <div>
                {r.name}
                <small>
                  {r.course}
                  {r.course !== course && '（跨学科）'} / {r.kp_path.split(' / ').slice(0, -1).join(' / ')}
                </small>
              </div>
              <button type="button" aria-label={`移除 ${r.name}`} onClick={() => setRows(rows.filter((x) => x !== r))}>
                <X size={16} />
              </button>
            </li>
          ))}
        </ul>

        <label htmlFor="nb-kpq">添加知识点</label>
        <div style={{ display: 'flex', gap: 8 }}>
          <select className="nb-ctl" style={{ width: 130, flex: 'none' }} aria-label="从哪门课找" value={from} onChange={(e) => setFrom(e.target.value)}>
            {data.courses.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
          <input id="nb-kpq" className="nb-ctl" type="search" placeholder="输入知识点名称" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <ul>
          {q.trim() &&
            (found.data || []).map((r) => (
              <li key={r.kp_path}>
                <div>
                  {r.name}
                  <small>{r.path.join(' / ')}</small>
                </div>
                <button
                  type="button"
                  className="nb-small"
                  style={{ background: '#223056' }}
                  disabled={has(r)}
                  onClick={() => setRows([...rows, { ...r, status: 'confirmed' }])}
                >
                  {has(r) ? '已添加' : '添加'}
                </button>
              </li>
            ))}
        </ul>
        {q.trim() && found.data?.length === 0 && <p className="nb-note">{from}里没有“{q.trim()}”，换个说法试试。</p>}
      </div>
      <footer>
        <button type="button" className="nb-go" disabled={saving || own === 0} onClick={save}>
          {saving ? '保存中…' : '保存'}
        </button>
        <button type="button" className="nb-alt" onClick={onCancel}>取消</button>
      </footer>
    </>
  );
}
