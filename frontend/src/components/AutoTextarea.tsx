import { useEffect, useRef } from 'react';
import type { TextareaHTMLAttributes } from 'react';

export function AutoTextarea({
  value,
  className = '',
  minRows = 2,
  ...rest
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { minRows?: number }) {
  const ref = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  }, [value]);

  return (
    <textarea
      ref={ref}
      rows={minRows}
      value={value}
      onInput={(e) => {
        const el = e.currentTarget;
        el.style.height = 'auto';
        el.style.height = `${el.scrollHeight}px`;
      }}
      className={`overflow-hidden resize-none ${className}`}
      {...rest}
    />
  );
}
