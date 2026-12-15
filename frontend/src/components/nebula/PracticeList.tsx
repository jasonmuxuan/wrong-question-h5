import type { UseQueryResult } from '@tanstack/react-query';
import type { BookQuestion } from '../../api/types';
import { MathText } from '../MathText';

export interface Practice {
  total: number;
  items: Array<BookQuestion & { link: { type: 'picked' | 'same' | 'near' | 'text'; kp: string; matched: string } }>;
  coverage: { books: number; pages: number; parsed_pages: number; questions: number };
}

function why({ type, kp, matched }: Practice['items'][number]['link']) {
  if (type === 'picked') return '老师在讲义里选过';
  if (type === 'same') return `同考“${kp}”`;
  if (type === 'near') return `知识点相近：${matched}`;
  return `题干提到“${kp}”`;
}

/** 教辅里的举一反三：只列有明确知识点关联的题，并写明为什么关联。 */
export function PracticeList({ query }: { query: UseQueryResult<Practice> }) {
  const { data, isError, refetch } = query;
  if (isError) {
    return (
      <p className="nb-note">
        没能读取教辅题。<button type="button" className="nb-small" onClick={() => refetch()}>重试</button>
      </p>
    );
  }
  if (!data) return <p className="nb-note">正在从教辅里找…</p>;
  const { coverage: c } = data;
  const scope = c.books ? `已拆 ${c.parsed_pages} 页（共 ${c.pages} 页）、${c.questions} 道题` : '';
  if (!data.items.length) {
    return (
      <div>
        <p style={{ fontWeight: 700, margin: '4px 0' }}>教辅里还没有考同一知识点的题</p>
        <p className="nb-note">
          {c.books
            ? `目前${scope}，其中没有和这道错题知识点对得上的。继续拆剩下的页后，会自动出现在这里。`
            : '还没有上传教辅。在“教辅拆题”里上传并拆题后，同类题会自动出现在这里。'}
        </p>
      </div>
    );
  }
  return (
    <div>
      <p className="nb-note">
        找到 {data.total} 道{data.total > data.items.length && `，先列最相关的 ${data.items.length} 道`}。教辅{scope}。
      </p>
      {data.items.map((q) => (
        <article className="nb-q" key={q.id}>
          <div className="nb-why">{why(q.link)}</div>
          <div className="nb-meta">
            {q.book_title} · 第 {q.book_page ?? q.pdf_page} 页{q.label && ` · ${q.label}`} · {q.qtype}
          </div>
          <MathText className="nb-stem" text={q.stem_text} />
          {q.options.map((o) => (
            <div className="nb-opt" key={o}>
              <MathText text={o} />
            </div>
          ))}
          {q.crop_url && (
            <details>
              <summary>看教辅原题</summary>
              <img src={q.crop_url} alt={`${q.book_title} 原题`} loading="lazy" />
            </details>
          )}
          {q.answer_text || q.analysis_text ? (
            <details>
              <summary>看答案</summary>
              <MathText text={[q.answer_text, q.analysis_text].filter(Boolean).join('\n')} />
            </details>
          ) : (
            <p className="nb-note" style={{ margin: '8px 0 0' }}>这道题拆题时没有拆出答案。</p>
          )}
        </article>
      ))}
    </div>
  );
}
