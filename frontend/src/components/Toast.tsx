import { useEffect, useState } from 'react';
import { onToast } from '../api/client';

export function ToastContainer() {
  const [items, setItems] = useState<Array<{ id: number; text: string; kind: 'ok' | 'err' }>>([]);

  useEffect(() => {
    return onToast((item) => {
      setItems((prev) => [...prev.slice(-3), item]);
      setTimeout(() => {
        setItems((prev) => prev.filter((x) => x.id !== item.id));
      }, 3200);
    });
  }, []);

  if (items.length === 0) return null;
  return (
    <div className="fixed top-4 right-4 left-4 md:left-auto z-50 flex flex-col gap-2 pointer-events-none items-center md:items-end">
      {items.map((it) => (
        <div
          key={it.id}
          className={`pointer-events-auto px-4 py-2.5 rounded-xl text-sm font-semibold shadow-lg border ${
            it.kind === 'err'
              ? 'bg-rose-50 border-rose-200 text-rose-800'
              : 'bg-slate-900 border-slate-800 text-white'
          }`}
        >
          {it.text}
        </div>
      ))}
    </div>
  );
}
