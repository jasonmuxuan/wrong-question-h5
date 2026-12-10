type Listener = (msg: { id: number; text: string; kind: 'ok' | 'err' }) => void;

let _tid = 1;
const listeners = new Set<Listener>();

export function onToast(fn: Listener) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function isEngineConfigError(err: unknown): boolean {
  const msg = err instanceof Error ? err.message : String(err || '');
  return /未配置|未填写.*(?:API Key|Token)|尚未登录|未检测到|auth\.json|本地免密/i.test(msg);
}

export function toast(text: string, kind: 'ok' | 'err' = 'ok') {
  const id = _tid++;
  listeners.forEach((fn) => fn({ id, text, kind }));
}

async function handleRes<T>(res: Response, silent = false): Promise<T> {
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`;
    try {
      const j = await res.json();
      if (j?.detail) msg = j.detail;
    } catch {
      /* ignore */
    }
    if (!silent) toast(msg, 'err');
    throw new Error(msg);
  }
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('application/json')) return (await res.json()) as T;
  return (await res.text()) as unknown as T;
}

export async function apiGet<T>(path: string, silent = false): Promise<T> {
  return handleRes<T>(await fetch(path), silent);
}

export async function apiPost<T>(path: string, body?: unknown, silent = false): Promise<T> {
  return handleRes<T>(
    await fetch(path, {
      method: 'POST',
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    }),
    silent,
  );
}

export async function apiPatch<T>(path: string, body: unknown, silent = false): Promise<T> {
  return handleRes<T>(
    await fetch(path, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
    silent,
  );
}

export async function apiPut<T>(path: string, body: unknown, silent = false): Promise<T> {
  return handleRes<T>(
    await fetch(path, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
    silent,
  );
}

export async function apiDelete<T = { ok: boolean }>(path: string, silent = false): Promise<T> {
  return handleRes<T>(await fetch(path, { method: 'DELETE' }), silent);
}

export function uploadWithProgress<T>(
  url: string,
  fd: FormData,
  onProgress?: (pct: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && onProgress) onProgress(Math.round((ev.loaded / ev.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as T);
        } catch {
          reject(new Error('响应解析失败'));
        }
      } else {
        let msg = `上传失败 (${xhr.status})`;
        try {
          msg = JSON.parse(xhr.responseText)?.detail || msg;
        } catch {
          /* ignore */
        }
        toast(msg, 'err');
        reject(new Error(msg));
      }
    };
    xhr.onerror = () => {
      toast('网络错误', 'err');
      reject(new Error('网络错误'));
    };
    xhr.send(fd);
  });
}
