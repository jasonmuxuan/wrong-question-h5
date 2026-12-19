"""错题星航 · 独立云端家长收集箱（物理隔离于教师工作台）。

仅暴露：
1) GET  /health                               健康检查
2) GET  /h5/{token}                           家长端轻量 H5 提交页（移动端/微信友好）
3) GET  /api/h5/{token}                       读取当前收集链接信息（无他生记录、默认无花名册）
4) POST /api/h5/{token}/uploads               提交错题照片/PDF（含大小/数量/频率/过期/角色/学生校验）
5) /api/sync/*                                仅供教师本机工作台带 X-Sync-Secret 调用的同步接口
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

VERSION = "1.2.0"
APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", APP_DIR / "data")).resolve()
FILES_DIR = DATA_DIR / "files"
DB_PATH = DATA_DIR / "inbox.db"
STATIC_DIR = APP_DIR / "static"

SYNC_SECRET = os.environ.get("SYNC_SECRET", "").strip()
MAX_FILE_MB = max(1, int(os.environ.get("MAX_FILE_MB", "15")))
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024
MAX_FILES_PER_UPLOAD = max(1, int(os.environ.get("MAX_FILES_PER_UPLOAD", "12")))
RATE_LIMIT_PER_MIN = max(5, int(os.environ.get("RATE_LIMIT_PER_MIN", "30")))
RETAIN_PULLED_DAYS = max(1, int(os.environ.get("RETAIN_PULLED_DAYS", "7")))

ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif", ".pdf"}

FILES_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

_local = threading.local()
_rate_lock = threading.Lock()
_cleanup_lock = threading.Lock()
_hits: dict[str, deque[float]] = defaultdict(deque)
_last_cleanup_ts = 0.0


def _sniff_valid_magic(head: bytes, ext: str) -> bool:
    if ext == ".pdf":
        return head.startswith(b"%PDF-")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if ext == ".webp":
        return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".bmp":
        return head.startswith(b"BM")
    if ext in (".tif", ".tiff"):
        return head.startswith((b"II*\x00", b"MM\x00*"))
    return False


def _client_ip(request: Request) -> str:
    # Caddyfile 已覆盖 X-Forwarded-For 为 {remote_host}，仅取最右侧（直接反代写入）防伪造
    xff = (request.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        return xff.split(",")[-1].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=30000")
        _local.conn = c
    return c


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _mask_secret(raw: str) -> str:
    if len(raw) <= 8:
        return "••••"
    return f"{raw[:4]}…{raw[-3:]}"


def init_db() -> None:
    c = _conn()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS teachers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT DEFAULT '',
            invite_code TEXT DEFAULT '',
            secret_hash TEXT UNIQUE NOT NULL,
            secret_prefix TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            max_links INTEGER DEFAULT 200,
            max_pending INTEGER DEFAULT 500,
            created_at TEXT,
            last_seen_at TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS invite_codes (
            code TEXT PRIMARY KEY,
            label TEXT DEFAULT '',
            max_uses INTEGER DEFAULT 1,
            used_count INTEGER DEFAULT 0,
            max_links INTEGER DEFAULT 200,
            max_pending INTEGER DEFAULT 500,
            active INTEGER DEFAULT 1,
            expires_at TEXT DEFAULT '',
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS links (
            token TEXT PRIMARY KEY,
            teacher_id TEXT DEFAULT 'default',
            label TEXT DEFAULT '',
            class_name TEXT DEFAULT '',
            cycle_title TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            start_date TEXT DEFAULT '',
            end_date TEXT DEFAULT '',
            trigger_at TEXT DEFAULT '',
            role_lock TEXT DEFAULT 'any',
            student_lock_name TEXT DEFAULT '',
            show_roster INTEGER DEFAULT 0,
            roster_json TEXT DEFAULT '[]',
            local_cycle_id INTEGER DEFAULT 0,
            local_student_id INTEGER,
            active INTEGER DEFAULT 1,
            expires_at TEXT DEFAULT '',
            created_at TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT NOT NULL,
            teacher_id TEXT DEFAULT 'default',
            local_cycle_id INTEGER DEFAULT 0,
            local_student_id INTEGER,
            uploader_role TEXT DEFAULT 'parent',
            uploader_name TEXT DEFAULT '',
            student_name TEXT DEFAULT '',
            note TEXT DEFAULT '',
            direct_wrong INTEGER DEFAULT 0,
            client_ip TEXT DEFAULT '',
            status TEXT DEFAULT 'pending',
            pulled_at TEXT DEFAULT '',
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_submissions_status ON submissions(status, id);

        CREATE TABLE IF NOT EXISTS submission_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            submission_id INTEGER NOT NULL,
            original_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            mime_type TEXT DEFAULT '',
            size_bytes INTEGER DEFAULT 0,
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_sub_files_sid ON submission_files(submission_id);
        """
    )
    # 平滑迁移旧版表结构
    t_cols = {r["name"] for r in c.execute("PRAGMA table_info(teachers)").fetchall()}
    if "phone" not in t_cols:
        c.execute("ALTER TABLE teachers ADD COLUMN phone TEXT DEFAULT ''")
    if "invite_code" not in t_cols:
        c.execute("ALTER TABLE teachers ADD COLUMN invite_code TEXT DEFAULT ''")
    for table in ("links", "submissions"):
        cols = {r["name"] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
        if "teacher_id" not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN teacher_id TEXT DEFAULT 'default'")
        c.execute(f"UPDATE {table} SET teacher_id='default' WHERE teacher_id IS NULL OR teacher_id=''")
    c.execute("CREATE INDEX IF NOT EXISTS ix_links_teacher ON links(teacher_id, active)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_submissions_teacher_status ON submissions(teacher_id, status, id)")

    # 若配置了环境变量 SYNC_SECRET，自动维护 default 主账号以兼容存量链接
    if SYNC_SECRET:
        now = _now()
        c.execute(
            """INSERT INTO teachers(id, name, secret_hash, secret_prefix, active, max_links, max_pending, created_at)
               VALUES ('default', '主账号', ?, ?, 1, 500, 1000, ?)
               ON CONFLICT(id) DO UPDATE SET
                   secret_hash=excluded.secret_hash,
                   secret_prefix=excluded.secret_prefix""",
            (_hash_secret(SYNC_SECRET), _mask_secret(SYNC_SECRET), now),
        )


init_db()


def _q(sql: str, *args) -> list[dict[str, Any]]:
    return [dict(r) for r in _conn().execute(sql, args).fetchall()]


def _q1(sql: str, *args) -> dict[str, Any] | None:
    r = _conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def _is_expired(expires_at: str | None) -> bool:
    if not expires_at:
        return False
    try:
        exp_dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        now_dt = datetime.now(exp_dt.tzinfo) if exp_dt.tzinfo else datetime.now()
        return exp_dt < now_dt
    except ValueError:
        return str(expires_at) < _now()


def _validate_link(token: str) -> dict[str, Any]:
    lk = _q1("SELECT * FROM links WHERE token=? AND active=1", token)
    if not lk:
        raise HTTPException(404, "采集链接无效或已停用")
    if _is_expired(lk.get("expires_at")):
        raise HTTPException(410, "采集链接已过期")
    return lk


def _check_rate(key: str) -> None:
    now = time.monotonic()
    with _rate_lock:
        if len(_hits) > 2000:
            stale = [k for k, v in _hits.items() if not v or now - v[-1] > 60.0]
            for sk in stale:
                _hits.pop(sk, None)
        dq = _hits[key]
        while dq and now - dq[0] > 60.0:
            dq.popleft()
        if len(dq) >= RATE_LIMIT_PER_MIN:
            raise HTTPException(429, "提交过于频繁，请稍后再试")
        dq.append(now)


def _require_sync_auth(
    x_sync_secret: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    candidate = (x_sync_secret or "").strip()
    if not candidate and authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()
    if not candidate:
        raise HTTPException(401, "缺少同步密钥")
    cand_hash = _hash_secret(candidate)
    t = _q1("SELECT * FROM teachers WHERE secret_hash=?", cand_hash)
    if not t or not hmac.compare_digest(t["secret_hash"], cand_hash):
        # 检查是否根本未初始化任何教师账号
        cnt = _q1("SELECT COUNT(*) n FROM teachers")["n"]
        if cnt == 0:
            raise HTTPException(503, "云端收集箱尚未初始化任何教师密钥")
        raise HTTPException(401, "同步密钥无效")
    if not int(t.get("active", 1)):
        raise HTTPException(403, "该老师接入密钥已被停用，请联系管理员")
    _conn().execute("UPDATE teachers SET last_seen_at=? WHERE id=?", (_now(), t["id"]))
    return t


def _cleanup_old_pulled() -> int:
    """清理已拉取且超过保留天数的临时文件，避免小盘云主机爆盘。"""
    global _last_cleanup_ts
    now = time.monotonic()
    if now - _last_cleanup_ts < 3600:
        return 0
    if not _cleanup_lock.acquire(blocking=False):
        return 0
    try:
        if time.monotonic() - _last_cleanup_ts < 3600:
            return 0
        _last_cleanup_ts = time.monotonic()
        cutoff = (datetime.now() - timedelta(days=RETAIN_PULLED_DAYS)).isoformat(timespec="seconds")
        old_subs = _q("SELECT id FROM submissions WHERE status='pulled' AND pulled_at!='' AND pulled_at<?", cutoff)
        removed = 0
        for s in old_subs:
            files = _q("SELECT id, stored_name FROM submission_files WHERE submission_id=?", s["id"])
            for f in files:
                p = (FILES_DIR / f["stored_name"]).resolve()
                if p.is_relative_to(FILES_DIR.resolve()) and p.is_file():
                    p.unlink(missing_ok=True)
                    removed += 1
            _conn().execute("DELETE FROM submission_files WHERE submission_id=?", (s["id"],))
            _conn().execute("DELETE FROM submissions WHERE id=?", (s["id"],))
        # 顺带清理异常中断残留的 1 小时前 tmp* 文件
        stale_ts = time.time() - 3600
        for p in FILES_DIR.iterdir():
            if p.is_file() and p.name.startswith("tmp") and p.stat().st_mtime < stale_ts:
                p.unlink(missing_ok=True)
                removed += 1
        return removed
    finally:
        _cleanup_lock.release()


def _storage_bytes_for_teacher(teacher_id: str) -> int:
    row = _q1(
        """SELECT COALESCE(SUM(f.size_bytes), 0) total
           FROM submission_files f
           JOIN submissions s ON s.id=f.submission_id
           WHERE s.teacher_id=?""",
        teacher_id,
    )
    return int(row["total"] if row else 0)


app = FastAPI(title="错题星航云端收集箱", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/", response_class=HTMLResponse)
def root_page():
    return """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>错题收集入口</title>
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif;background:#f4f7ff;color:#1e293b;padding:24px;box-sizing:border-box}
.card{max-width:380px;width:100%;background:#fff;border-radius:20px;padding:28px 24px;box-shadow:0 12px 32px rgba(37,99,235,.08);text-align:center}
h1{margin:0 0 8px;font-size:19px}p{margin:0;font-size:13px;color:#64748b;line-height:1.6}</style></head>
<body><div class="card"><h1>错题收集服务运行中</h1><p>请通过老师发送的专属链接或二维码进入提交页面。</p></div></body></html>"""


@app.get("/health")
def health():
    t_cnt = _q1("SELECT COUNT(*) n FROM teachers WHERE active=1")["n"]
    return {"ok": True, "version": VERSION, "sync_ready": bool(t_cnt > 0)}


@app.get("/h5/{token}", response_class=HTMLResponse)
def h5_page(token: str):
    page = STATIC_DIR / "index.html"
    if not page.is_file():
        return HTMLResponse("<h1>收集页面缺失</h1>", status_code=500)
    return HTMLResponse(
        page.read_text("utf-8"),
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/api/h5/{token}")
def h5_info(token: str, request: Request):
    _check_rate(f"info:{_client_ip(request)}")
    lk = _validate_link(token)
    locked_name = (lk.get("student_lock_name") or "").strip()
    show_roster = bool(lk.get("show_roster")) and not locked_name
    roster = []
    if show_roster:
        try:
            roster = json.loads(lk.get("roster_json") or "[]")
        except Exception:
            roster = []
    return JSONResponse(
        {
            "token": lk["token"],
            "label": lk.get("label") or "",
            "role_lock": lk.get("role_lock") or "any",
            "class_name": lk.get("class_name") or "",
            "cycle_title": lk.get("cycle_title") or "",
            "subject": lk.get("subject") or "",
            "start_date": lk.get("start_date") or "",
            "end_date": lk.get("end_date") or "",
            "trigger_at": lk.get("trigger_at") or "",
            "locked_student_name": locked_name,
            "show_roster": show_roster,
            "students": roster,
            "max_file_mb": MAX_FILE_MB,
            "max_files": MAX_FILES_PER_UPLOAD,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/h5/{token}/uploads")
def h5_upload(
    token: str,
    request: Request,
    files: list[UploadFile] = File(...),
    student_id: int | None = Form(None),
    student_name: str = Form(""),
    uploader_role: str = Form("parent"),
    uploader_name: str = Form(""),
    note: str = Form(""),
    direct_wrong: bool = Form(False),
):
    client_ip = _client_ip(request)
    _check_rate(f"up:{client_ip}:{token}")
    lk = _validate_link(token)
    _cleanup_old_pulled()

    owner_id = str(lk.get("teacher_id") or "default")
    owner = _q1("SELECT active, max_pending FROM teachers WHERE id=?", owner_id)
    if owner and not int(owner.get("active", 1)):
        raise HTTPException(403, "该收集链接已暂停使用")
    max_pending = int(owner["max_pending"]) if owner and owner.get("max_pending") else 500
    cur_pending = _q1("SELECT COUNT(*) n FROM submissions WHERE teacher_id=? AND status='pending'", owner_id)["n"]
    if cur_pending >= max_pending:
        raise HTTPException(429, "待老师收取的错题已达上限，请提醒老师先打开软件拉取")

    if not files:
        raise HTTPException(400, "请至少选择一张错题照片或 PDF")
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(400, f"单次最多上传 {MAX_FILES_PER_UPLOAD} 个文件")

    locked_role = lk.get("role_lock") or "any"
    role = locked_role if locked_role in ("parent", "student", "teacher") else (uploader_role if uploader_role in ("parent", "student", "teacher") else "parent")

    locked_name = (lk.get("student_lock_name") or "").strip()
    if locked_name:
        final_student_name = locked_name
        final_local_student_id = lk.get("local_student_id")
    elif lk.get("show_roster"):
        try:
            roster = json.loads(lk.get("roster_json") or "[]")
        except Exception:
            roster = []
        roster_map = {int(r["id"]): str(r["name"])[:40] for r in roster if isinstance(r, dict) and r.get("id") is not None}
        if student_id is not None:
            if int(student_id) not in roster_map:
                raise HTTPException(400, "所选学生不在当前班级名单中")
            final_local_student_id = int(student_id)
            final_student_name = roster_map[int(student_id)]
        else:
            final_student_name = student_name.strip()[:40]
            final_local_student_id = None
    else:
        final_student_name = student_name.strip()[:40]
        final_local_student_id = None

    if not final_student_name:
        raise HTTPException(400, "请填写学生姓名")

    saved_entries: list[tuple[str, str, str, int]] = []
    tmp_paths: list[Path] = []
    try:
        for f in files:
            orig_name = Path(f.filename or "photo.jpg").name[:120]
            ext = Path(orig_name).suffix.lower()
            if ext not in ALLOWED_EXT:
                raise HTTPException(400, f"不支持的文件格式：{orig_name}（仅支持 JPG/PNG/WEBP/PDF，iPhone HEIC 请转 JPG 或直接拍照）")
            stored_name = f"{secrets.token_hex(12)}{ext}"
            dst = (FILES_DIR / stored_name).resolve()
            if not dst.is_relative_to(FILES_DIR.resolve()):
                raise HTTPException(400, "非法文件名")

            size = 0
            head = b""
            with tempfile.NamedTemporaryFile(dir=FILES_DIR, delete=False, suffix=ext) as tf:
                tmp_p = Path(tf.name)
                tmp_paths.append(tmp_p)
                while True:
                    chunk = f.file.read(1 << 20)
                    if not chunk:
                        break
                    if not head:
                        head = chunk[:16]
                    size += len(chunk)
                    if size > MAX_FILE_BYTES:
                        raise HTTPException(413, f"单个文件不能超过 {MAX_FILE_MB}MB")
                    tf.write(chunk)
            if size == 0:
                raise HTTPException(400, f"文件为空：{orig_name}")
            if not _sniff_valid_magic(head, ext):
                raise HTTPException(400, f"文件内容与扩展名不符：{orig_name}")
            tmp_p.replace(dst)
            tmp_paths.remove(tmp_p)
            saved_entries.append((orig_name, stored_name, (f.content_type or "")[:80], size))
    except HTTPException:
        for p in tmp_paths:
            p.unlink(missing_ok=True)
        for _, stored_name, _, _ in saved_entries:
            (FILES_DIR / stored_name).unlink(missing_ok=True)
        raise

    now = _now()
    cur = _conn().execute(
        """INSERT INTO submissions(
            token, teacher_id, local_cycle_id, local_student_id, uploader_role, uploader_name,
            student_name, note, direct_wrong, client_ip, status, created_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,'pending',?)""",
        (
            lk["token"],
            owner_id,
            int(lk.get("local_cycle_id") or 0),
            final_local_student_id,
            role,
            (uploader_name or final_student_name or role).strip()[:40],
            final_student_name,
            note.strip()[:300],
            int(bool(direct_wrong)),
            client_ip[:64],
            now,
        ),
    )
    sid = int(cur.lastrowid)
    for orig_name, stored_name, mime_type, size in saved_entries:
        _conn().execute(
            "INSERT INTO submission_files(submission_id, original_name, stored_name, mime_type, size_bytes, created_at) VALUES (?,?,?,?,?,?)",
            (sid, orig_name, stored_name, mime_type, size, now),
        )
    return {"ok": True, "submission_id": sid, "files_count": len(saved_entries)}


def _check_invite_rate(ip: str) -> None:
    """更严格的邀请码接口限流：单 IP 每分钟最多 10 次，防止暴力猜码。"""
    now = time.monotonic()
    key = f"inv:{ip}"
    with _rate_lock:
        if len(_hits) > 2000:
            stale = [k for k, v in _hits.items() if not v or now - v[-1] > 60.0]
            for sk in stale:
                _hits.pop(sk, None)
        dq = _hits[key]
        while dq and now - dq[0] > 60.0:
            dq.popleft()
        if len(dq) >= 10:
            raise HTTPException(429, "尝试过于频繁，请 1 分钟后再试")
        dq.append(now)


@app.post("/api/auth/redeem-invite")
def redeem_invite(body: dict[str, Any], request: Request):
    """老师用「姓名 + 邀请码」自助开通独立云端账号并返回专属密钥（仅本次响应返回明文）。"""
    _check_invite_rate(_client_ip(request))
    name = str(body.get("name") or "").strip()[:40]
    code = str(body.get("invite_code") or "").strip().upper()
    phone = str(body.get("phone") or "").strip()[:20]
    if not name:
        raise HTTPException(400, "请输入老师姓名")
    if not code or len(code) < 4:
        raise HTTPException(400, "请输入有效的邀请码")

    inv = _q1("SELECT * FROM invite_codes WHERE code=?", code)
    if not inv or not int(inv.get("active", 1)):
        raise HTTPException(404, "邀请码无效或已停用")
    if _is_expired(inv.get("expires_at")):
        raise HTTPException(410, "该邀请码已过期，请联系管理员重新获取")

    # 原子扣减使用次数，防止并发请求超发
    cur = _conn().execute(
        "UPDATE invite_codes SET used_count=used_count+1 WHERE code=? AND active=1 AND used_count<max_uses",
        (code,),
    )
    if cur.rowcount != 1:
        raise HTTPException(409, "该邀请码使用次数已满，请联系管理员")

    tid = f"t_{secrets.token_hex(4)}"
    raw_secret = secrets.token_urlsafe(32)
    try:
        _conn().execute(
            """INSERT INTO teachers(
                id, name, phone, invite_code, secret_hash, secret_prefix,
                active, max_links, max_pending, created_at
            ) VALUES (?,?,?,?,?,?,1,?,?,?)""",
            (
                tid,
                name,
                phone,
                code,
                _hash_secret(raw_secret),
                _mask_secret(raw_secret),
                int(inv.get("max_links") or 200),
                int(inv.get("max_pending") or 500),
                _now(),
            ),
        )
    except Exception:
        _conn().execute("UPDATE invite_codes SET used_count=MAX(0, used_count-1) WHERE code=?", (code,))
        raise

    return {
        "ok": True,
        "teacher_id": tid,
        "teacher_name": name,
        "sync_secret": raw_secret,
        "max_links": int(inv.get("max_links") or 200),
        "max_pending": int(inv.get("max_pending") or 500),
    }


# ───────────── 以下接口仅供各老师本机错题星航凭专属密钥调用（按 teacher_id 严格隔离） ─────────────

@app.get("/api/sync/ping")
def sync_ping(teacher: dict[str, Any] = Depends(_require_sync_auth)):
    _cleanup_old_pulled()
    tid = teacher["id"]
    links_count = _q1("SELECT COUNT(*) n FROM links WHERE teacher_id=? AND active=1", tid)["n"]
    pending_count = _q1("SELECT COUNT(*) n FROM submissions WHERE teacher_id=? AND status='pending'", tid)["n"]
    pulled_count = _q1("SELECT COUNT(*) n FROM submissions WHERE teacher_id=? AND status='pulled'", tid)["n"]
    return {
        "ok": True,
        "version": VERSION,
        "teacher_id": tid,
        "teacher_name": teacher["name"],
        "links_count": links_count,
        "pending_submissions": pending_count,
        "pulled_submissions": pulled_count,
        "storage_mb": round(_storage_bytes_for_teacher(tid) / (1024 * 1024), 2),
        "retain_pulled_days": RETAIN_PULLED_DAYS,
    }


@app.post("/api/sync/links")
def sync_upsert_link(body: dict[str, Any], teacher: dict[str, Any] = Depends(_require_sync_auth)):
    tid = teacher["id"]
    token = str(body.get("token") or "").strip()
    if not token or len(token) < 8 or not all(ch.isalnum() or ch in "-_" for ch in token):
        raise HTTPException(400, "非法的 token 格式")
    existing = _q1("SELECT teacher_id FROM links WHERE token=?", token)
    if existing and str(existing.get("teacher_id") or "default") != tid:
        raise HTTPException(409, "该链接 token 已被其他账号占用")
    if not existing and bool(body.get("active", True)):
        cur_links = _q1("SELECT COUNT(*) n FROM links WHERE teacher_id=? AND active=1", tid)["n"]
        if cur_links >= int(teacher.get("max_links") or 200):
            raise HTTPException(429, "有效收集链接数量已达配额上限，请先停用旧链接")
    now = _now()
    roster = body.get("roster") or []
    safe_roster = [
        {"id": int(r["id"]), "name": str(r["name"])[:40]}
        for r in roster
        if isinstance(r, dict) and r.get("id") is not None and r.get("name")
    ]
    role_lock = str(body.get("role_lock") or "any")
    if role_lock not in ("parent", "student", "teacher", "any"):
        role_lock = "any"
    _conn().execute(
        """INSERT INTO links(
            token, teacher_id, label, class_name, cycle_title, subject, start_date, end_date, trigger_at,
            role_lock, student_lock_name, show_roster, roster_json, local_cycle_id, local_student_id,
            active, expires_at, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(token) DO UPDATE SET
            label=excluded.label,
            class_name=excluded.class_name,
            cycle_title=excluded.cycle_title,
            subject=excluded.subject,
            start_date=excluded.start_date,
            end_date=excluded.end_date,
            trigger_at=excluded.trigger_at,
            role_lock=excluded.role_lock,
            student_lock_name=excluded.student_lock_name,
            show_roster=excluded.show_roster,
            roster_json=excluded.roster_json,
            local_cycle_id=excluded.local_cycle_id,
            local_student_id=excluded.local_student_id,
            active=excluded.active,
            expires_at=excluded.expires_at,
            updated_at=excluded.updated_at
        WHERE links.teacher_id=excluded.teacher_id""",
        (
            token,
            tid,
            str(body.get("label") or "")[:80],
            str(body.get("class_name") or "")[:80],
            str(body.get("cycle_title") or "")[:120],
            str(body.get("subject") or "")[:32],
            str(body.get("start_date") or "")[:32],
            str(body.get("end_date") or "")[:32],
            str(body.get("trigger_at") or "")[:32],
            role_lock,
            str(body.get("student_lock_name") or "")[:40],
            int(bool(body.get("show_roster"))),
            json.dumps(safe_roster, ensure_ascii=False),
            int(body.get("local_cycle_id") or 0),
            int(body["local_student_id"]) if body.get("local_student_id") else None,
            int(bool(body.get("active", True))),
            str(body.get("expires_at") or "")[:32],
            now,
            now,
        ),
    )
    return {"ok": True, "token": token}


@app.post("/api/sync/links/{token}/revoke")
def sync_revoke_link(token: str, teacher: dict[str, Any] = Depends(_require_sync_auth)):
    _conn().execute("UPDATE links SET active=0, updated_at=? WHERE token=? AND teacher_id=?", (_now(), token, teacher["id"]))
    return {"ok": True, "token": token}


@app.get("/api/sync/submissions")
def sync_list_submissions(
    status: str = "pending",
    limit: int = 50,
    after_id: int = 0,
    teacher: dict[str, Any] = Depends(_require_sync_auth),
):
    tid = teacher["id"]
    st = status if status in ("pending", "pulled") else "pending"
    lim = max(1, min(200, int(limit)))
    after = max(0, int(after_id))
    total_pending = _q1("SELECT COUNT(*) n FROM submissions WHERE teacher_id=? AND status='pending'", tid)["n"]
    subs = _q(
        "SELECT * FROM submissions WHERE teacher_id=? AND status=? AND id>? ORDER BY id ASC LIMIT ?",
        tid,
        st,
        after,
        lim,
    )
    for s in subs:
        s["direct_wrong"] = bool(s.get("direct_wrong"))
        s["files"] = _q(
            "SELECT id, original_name, mime_type, size_bytes, created_at FROM submission_files WHERE submission_id=? ORDER BY id",
            s["id"],
        )
    return {"total_pending": total_pending, "items": subs}


@app.get("/api/sync/submissions/{sid}/files/{fid}")
def sync_download_file(sid: int, fid: int, teacher: dict[str, Any] = Depends(_require_sync_auth)):
    row = _q1(
        """SELECT f.original_name, f.stored_name, f.mime_type
           FROM submission_files f
           JOIN submissions s ON s.id=f.submission_id
           WHERE f.id=? AND f.submission_id=? AND s.teacher_id=?""",
        fid,
        sid,
        teacher["id"],
    )
    if not row:
        raise HTTPException(404, "文件不存在")
    path = (FILES_DIR / row["stored_name"]).resolve()
    if not path.is_relative_to(FILES_DIR.resolve()) or not path.is_file():
        raise HTTPException(404, "文件已清理或缺失")
    return FileResponse(path, filename=row["original_name"], media_type=row["mime_type"] or "application/octet-stream")


@app.post("/api/sync/submissions/ack")
def sync_ack_submissions(body: dict[str, Any], teacher: dict[str, Any] = Depends(_require_sync_auth)):
    ids = [int(x) for x in (body.get("ids") or []) if str(x).isdigit()]
    if not ids:
        return {"ok": True, "acked": 0}
    now = _now()
    placeholders = ",".join("?" * len(ids))
    cur = _conn().execute(
        f"UPDATE submissions SET status='pulled', pulled_at=? WHERE teacher_id=? AND id IN ({placeholders})",
        (now, teacher["id"], *ids),
    )
    return {"ok": True, "acked": int(cur.rowcount or 0)}
