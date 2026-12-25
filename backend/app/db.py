"""SQLite 建表与线程安全连接工具（WAL 模式 + FTS5）。"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from .config import DB_PATH

JSON_FIELDS = {
    "bbox",
    "figure_bbox",
    "options",
    "knowledge_points",
    "error_tags",
    "payload",
    "result",
    "candidates",
    "custom_options",
    "book_ids",
    "pages_json",
    "name_bbox",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS classes(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  grade TEXT DEFAULT '',
  subject TEXT DEFAULT '数学',
  schedule_weekday INTEGER DEFAULT 4,
  schedule_time TEXT DEFAULT '20:00',
  auto_trigger INTEGER DEFAULT 1,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS students(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  class_id INTEGER NOT NULL,
  note TEXT DEFAULT '',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_students_class ON students(class_id);

CREATE TABLE IF NOT EXISTS cycles(
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  class_id INTEGER NOT NULL,
  subject TEXT DEFAULT '数学',
  start_date TEXT DEFAULT '',
  end_date TEXT DEFAULT '',
  trigger_at TEXT DEFAULT '',
  auto_trigger INTEGER DEFAULT 1,
  book_ids TEXT DEFAULT '[]',
  status TEXT DEFAULT 'collecting',
  last_summarized_at TEXT,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_cycles_class ON cycles(class_id);

CREATE TABLE IF NOT EXISTS collect_links(
  id INTEGER PRIMARY KEY,
  token TEXT UNIQUE NOT NULL,
  class_id INTEGER NOT NULL,
  cycle_id INTEGER NOT NULL,
  role TEXT DEFAULT 'any',
  label TEXT DEFAULT '',
  active INTEGER DEFAULT 1,
  expires_at TEXT,
  created_at TEXT
);

-- 本机删除过的云端链接 token：拉取时据此回执丢弃其残留提交（不认识的 token 只跳过，防多机共用密钥误删）
CREATE TABLE IF NOT EXISTS deleted_cloud_tokens(
  token TEXT PRIMARY KEY,
  deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS uploads(
  id INTEGER PRIMARY KEY,
  cycle_id INTEGER NOT NULL,
  class_id INTEGER NOT NULL,
  student_id INTEGER,
  uploader_role TEXT DEFAULT 'student',
  uploader_name TEXT DEFAULT '',
  note TEXT DEFAULT '',
  original_name TEXT,
  rel_path TEXT,
  sha256 TEXT,
  kind TEXT DEFAULT 'image',
  page_count INTEGER DEFAULT 1,
  status TEXT DEFAULT 'uploaded',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_uploads_cycle ON uploads(cycle_id);

CREATE TABLE IF NOT EXISTS pages(
  id INTEGER PRIMARY KEY,
  upload_id INTEGER NOT NULL,
  cycle_id INTEGER NOT NULL,
  student_id INTEGER,
  uploader_role TEXT DEFAULT 'student',
  source_page INTEGER DEFAULT 1,
  rel_path TEXT,
  width INTEGER DEFAULT 0,
  height INTEGER DEFAULT 0,
  rotation INTEGER DEFAULT 0,
  cut_status TEXT DEFAULT 'pending',
  cut_engine TEXT DEFAULT '',
  cut_error TEXT DEFAULT '',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_pages_cycle ON pages(cycle_id);

CREATE TABLE IF NOT EXISTS question_cuts(
  id INTEGER PRIMARY KEY,
  page_id INTEGER NOT NULL,
  cycle_id INTEGER NOT NULL,
  student_id INTEGER,
  seq_no INTEGER DEFAULT 1,
  bbox TEXT NOT NULL,
  crop_rel_path TEXT,
  preview_text TEXT DEFAULT '',
  is_selected_wrong INTEGER DEFAULT 0,
  structured_status TEXT DEFAULT 'pending',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_cuts_page ON question_cuts(page_id);
CREATE INDEX IF NOT EXISTS ix_cuts_cycle ON question_cuts(cycle_id);

CREATE TABLE IF NOT EXISTS wrong_items(
  id INTEGER PRIMARY KEY,
  cut_id INTEGER UNIQUE,
  cycle_id INTEGER NOT NULL,
  class_id INTEGER NOT NULL,
  student_id INTEGER,
  subject TEXT DEFAULT '数学',
  stem_text TEXT DEFAULT '',
  qtype TEXT DEFAULT '解答题',
  options TEXT DEFAULT '[]',
  knowledge_points TEXT DEFAULT '[]',
  crop_rel_path TEXT,
  figure_rel_path TEXT,
  handwritten_summary TEXT DEFAULT '',
  correct_answer TEXT DEFAULT '',
  error_tags TEXT DEFAULT '[]',
  error_analysis TEXT DEFAULT '',
  teach_tip TEXT DEFAULT '',
  status TEXT DEFAULT 'draft',
  engine TEXT DEFAULT '',
  model_name TEXT DEFAULT '',
  duration_ms INTEGER DEFAULT 0,
  tokens_used INTEGER DEFAULT 0,
  created_at TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_wrong_cycle ON wrong_items(cycle_id);
CREATE TABLE IF NOT EXISTS wrong_item_kps(
  id INTEGER PRIMARY KEY,
  wrong_item_id INTEGER NOT NULL,
  course TEXT NOT NULL,
  kp_path TEXT NOT NULL,
  kp_name TEXT NOT NULL,
  is_primary INTEGER DEFAULT 1,
  source TEXT DEFAULT 'ai',
  status TEXT DEFAULT 'confirmed',
  created_at TEXT,
  UNIQUE(wrong_item_id, course, kp_path)
);
CREATE INDEX IF NOT EXISTS ix_wik_kp ON wrong_item_kps(course, kp_path);
-- 错题 id 会被 SQLite 复用，任何途径删除错题都必须同时清掉知识点关联
CREATE TRIGGER IF NOT EXISTS trg_wrong_items_del_kps AFTER DELETE ON wrong_items
BEGIN DELETE FROM wrong_item_kps WHERE wrong_item_id=OLD.id; END;

CREATE TABLE IF NOT EXISTS books(
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  subject TEXT DEFAULT '数学',
  grade TEXT DEFAULT '',
  edition TEXT DEFAULT '',
  original_name TEXT,
  rel_path TEXT,
  sha256 TEXT,
  page_count INTEGER DEFAULT 0,
  has_text_layer INTEGER DEFAULT 0,
  has_outline INTEGER DEFAULT 0,
  page_offset INTEGER DEFAULT 0,
  status TEXT DEFAULT 'ready',
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS book_toc(
  id INTEGER PRIMARY KEY,
  book_id INTEGER NOT NULL,
  title TEXT,
  level INTEGER DEFAULT 1,
  book_page INTEGER,
  pdf_page INTEGER,
  sort_key REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS book_pages(
  id INTEGER PRIMARY KEY,
  book_id INTEGER NOT NULL,
  pdf_page INTEGER NOT NULL,
  status TEXT DEFAULT 'pending',
  error TEXT,
  question_count INTEGER DEFAULT 0,
  updated_at TEXT,
  UNIQUE(book_id, pdf_page)
);
CREATE TABLE IF NOT EXISTS book_parse_batches(
  id INTEGER PRIMARY KEY,
  book_id INTEGER NOT NULL,
  pages_spec TEXT DEFAULT '',
  pages_json TEXT DEFAULT '[]',
  page_count INTEGER DEFAULT 0,
  question_count INTEGER DEFAULT 0,
  engine TEXT DEFAULT '',
  model_name TEXT DEFAULT '',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_parse_batches_book ON book_parse_batches(book_id, id DESC);
CREATE TABLE IF NOT EXISTS book_questions(
  id INTEGER PRIMARY KEY,
  book_id INTEGER NOT NULL,
  pdf_page INTEGER NOT NULL,
  label TEXT DEFAULT '',
  stem_text TEXT DEFAULT '',
  qtype TEXT DEFAULT '解答题',
  options TEXT DEFAULT '[]',
  difficulty INTEGER DEFAULT 3,
  knowledge_points TEXT DEFAULT '[]',
  answer_text TEXT DEFAULT '',
  analysis_text TEXT DEFAULT '',
  bbox TEXT,
  figure_bbox TEXT,
  crop_rel_path TEXT,
  figure_rel_path TEXT,
  chapter TEXT DEFAULT '',
  verified INTEGER DEFAULT 0,
  created_at TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS book_questions_fts USING fts5(
  stem_text, knowledge_points, chapter, tokenize='trigram'
);

CREATE TABLE IF NOT EXISTS handouts(
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  subtitle TEXT DEFAULT '',
  cycle_id INTEGER,
  class_id INTEGER,
  group_mode TEXT DEFAULT 'by_knowledge',
  include_original INTEGER DEFAULT 1,
  include_error_analysis INTEGER DEFAULT 1,
  book_ids TEXT DEFAULT '[]',
  match_strategy TEXT DEFAULT 'best',
  match_threshold REAL,
  setter_report_json TEXT DEFAULT '',
  status TEXT DEFAULT 'draft',
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS handout_items(
  id INTEGER PRIMARY KEY,
  handout_id INTEGER NOT NULL,
  wrong_item_id INTEGER,
  sort_key REAL DEFAULT 0,
  origin TEXT DEFAULT 'book_match',
  book_question_id INTEGER,
  custom_title TEXT DEFAULT '',
  custom_stem TEXT DEFAULT '',
  custom_options TEXT DEFAULT '[]',
  custom_answer TEXT DEFAULT '',
  custom_analysis TEXT DEFAULT '',
  match_score REAL DEFAULT 0,
  match_reason TEXT DEFAULT '',
  candidates TEXT DEFAULT '[]',
  included INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ai_variant_history(
  id INTEGER PRIMARY KEY,
  wrong_item_id INTEGER,
  handout_item_id INTEGER,
  stem_text TEXT DEFAULT '',
  options TEXT DEFAULT '[]',
  answer_text TEXT DEFAULT '',
  analysis_text TEXT DEFAULT '',
  engine TEXT DEFAULT '',
  model_name TEXT DEFAULT '',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_ai_var_wrong ON ai_variant_history(wrong_item_id);
CREATE INDEX IF NOT EXISTS ix_ai_var_item ON ai_variant_history(handout_item_id);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY,
  kind TEXT,
  status TEXT DEFAULT 'queued',
  progress INTEGER DEFAULT 0,
  total INTEGER DEFAULT 0,
  message TEXT DEFAULT '',
  error TEXT,
  payload TEXT,
  result TEXT,
  ref_type TEXT,
  ref_id INTEGER,
  created_at TEXT,
  updated_at TEXT
);
-- 并行队列：一页（或一题）一条
CREATE TABLE IF NOT EXISTS work_units(
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL,
  group_key TEXT NOT NULL,
  title TEXT DEFAULT '',
  ref_id INTEGER,
  page_no INTEGER DEFAULT 0,
  status TEXT DEFAULT 'queued',
  attempts INTEGER DEFAULT 0,
  not_before REAL DEFAULT 0,
  error TEXT DEFAULT '',
  result TEXT DEFAULT '{}',
  duration_ms INTEGER DEFAULT 0,
  created_at TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_units_job ON work_units(job_id, status);
CREATE INDEX IF NOT EXISTS ix_units_status ON work_units(status, group_key);
-- 学生做举一反三的情况，跟着错题走；学生由错题决定，改归属时不用另外搬
CREATE TABLE IF NOT EXISTS student_practice(
  id INTEGER PRIMARY KEY,
  wrong_item_id INTEGER NOT NULL,
  source_key TEXT NOT NULL,
  title TEXT DEFAULT '',
  stem_text TEXT DEFAULT '',
  options TEXT DEFAULT '[]',
  answer_text TEXT DEFAULT '',
  analysis_text TEXT DEFAULT '',
  status TEXT DEFAULT 'todo',
  created_at TEXT,
  updated_at TEXT,
  UNIQUE(wrong_item_id, source_key)
);
-- 学生编号会被复用，删学生时必须把名下内容改成未指定，否则会算到新学生头上
CREATE TRIGGER IF NOT EXISTS trg_students_del AFTER DELETE ON students
BEGIN
  UPDATE pages SET student_id=NULL, match_status='need', match_reason='' WHERE student_id=OLD.id;
  UPDATE question_cuts SET student_id=NULL WHERE student_id=OLD.id;
  UPDATE wrong_items SET student_id=NULL WHERE student_id=OLD.id;
  UPDATE uploads SET student_id=NULL WHERE student_id=OLD.id;
END;
-- 页编号同样会复用，删页后错题不能再指向它
CREATE TRIGGER IF NOT EXISTS trg_pages_del AFTER DELETE ON pages
BEGIN UPDATE wrong_items SET page_id=NULL WHERE page_id=OLD.id; END;
CREATE TRIGGER IF NOT EXISTS trg_wrong_items_del_practice AFTER DELETE ON wrong_items
BEGIN DELETE FROM student_practice WHERE wrong_item_id=OLD.id; END;
CREATE TRIGGER IF NOT EXISTS trg_wrong_items_del_refs AFTER DELETE ON wrong_items
BEGIN
  UPDATE handout_items SET wrong_item_id=NULL WHERE wrong_item_id=OLD.id;
  UPDATE ai_variant_history SET wrong_item_id=NULL WHERE wrong_item_id=OLD.id;
END;
CREATE TABLE IF NOT EXISTS engine_runs(
  id INTEGER PRIMARY KEY,
  task_label TEXT DEFAULT '',
  engine TEXT DEFAULT '',
  engine_label TEXT DEFAULT '',
  model TEXT DEFAULT '',
  status TEXT DEFAULT 'done',
  duration_ms INTEGER DEFAULT 0,
  image_count INTEGER DEFAULT 0,
  input_tokens INTEGER,
  output_tokens INTEGER,
  total_tokens INTEGER,
  error TEXT DEFAULT '',
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS qcard_exports(
  id INTEGER PRIMARY KEY,
  source_type TEXT NOT NULL,
  source_key TEXT NOT NULL,
  paper_name TEXT NOT NULL,
  filename_base TEXT NOT NULL,
  course_name TEXT DEFAULT '',
  handout_scope TEXT DEFAULT '',
  question_count INTEGER DEFAULT 0,
  media_count INTEGER DEFAULT 0,
  has_ai_enrich INTEGER DEFAULT 0,
  enriched_count INTEGER DEFAULT 0,
  engine TEXT DEFAULT '',
  model_name TEXT DEFAULT '',
  qcards_text TEXT NOT NULL,
  json_text TEXT NOT NULL,
  media_files_json TEXT DEFAULT '[]',
  request_params_json TEXT DEFAULT '{}',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_qcard_exports_key ON qcard_exports(source_key, id DESC);
"""

_local = threading.local()


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def ago(hours: float) -> str:
    return (datetime.now(timezone.utc).astimezone() - timedelta(hours=hours)).isoformat(timespec="seconds")


@contextmanager
def tx():
    """把多条写入合成一次提交；已在事务里时直接并入外层。"""
    c = conn()
    if c.in_transaction:
        yield
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        c.execute("ROLLBACK")
        raise
    c.execute("COMMIT")


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=OFF")
        c.execute("PRAGMA busy_timeout=30000")
        _local.conn = c
    return c


MIGRATIONS = [
    ("wrong_items", "correct_answer", "TEXT DEFAULT ''"),
    ("wrong_items", "solution_analysis", "TEXT DEFAULT ''"),
    ("wrong_items", "model_name", "TEXT DEFAULT ''"),
    ("wrong_items", "duration_ms", "INTEGER DEFAULT 0"),
    ("wrong_items", "tokens_used", "INTEGER DEFAULT 0"),
    ("handouts", "setter_report_json", "TEXT DEFAULT ''"),
    ("cycles", "book_ids", "TEXT DEFAULT '[]'"),
    ("handouts", "book_ids", "TEXT DEFAULT '[]'"),
    ("handouts", "match_strategy", "TEXT DEFAULT 'best'"),
    ("handouts", "match_threshold", "REAL"),
    ("jobs", "pause_reason", "TEXT DEFAULT ''"),
    ("students", "student_no", "TEXT DEFAULT ''"),
    ("students", "phone", "TEXT DEFAULT ''"),
    ("books", "kind", "TEXT DEFAULT 'book'"),
    ("pages", "name_read", "TEXT DEFAULT ''"),
    ("pages", "no_read", "TEXT DEFAULT ''"),
    ("pages", "name_bbox", "TEXT"),
    ("pages", "match_status", "TEXT DEFAULT ''"),
    ("pages", "match_reason", "TEXT DEFAULT ''"),
    ("wrong_items", "page_id", "INTEGER"),
    ("wrong_items", "figure_orig_rel_path", "TEXT"),
    ("wrong_items", "figure_source", "TEXT DEFAULT ''"),
    ("collect_links", "student_id", "INTEGER"),
    ("collect_links", "student_name", "TEXT DEFAULT ''"),
    ("collect_links", "show_roster", "INTEGER DEFAULT 0"),
    ("collect_links", "is_cloud", "INTEGER DEFAULT 0"),
    ("collect_links", "cloud_url", "TEXT DEFAULT ''"),
    ("uploads", "external_id", "TEXT DEFAULT ''"),
]


def init() -> None:
    conn().executescript(SCHEMA)
    for table, col, decl in MIGRATIONS:
        cols = {r["name"] for r in conn().execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in cols:
            conn().execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    conn().execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_students_no ON students(class_id, student_no) WHERE student_no!=''")
    conn().execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_uploads_ext ON uploads(external_id) WHERE external_id!=''")
    conn().execute(
        "UPDATE wrong_items SET page_id=(SELECT page_id FROM question_cuts c WHERE c.id=wrong_items.cut_id) "
        "WHERE page_id IS NULL AND cut_id IS NOT NULL"
    )
    conn().execute("UPDATE wrong_items SET page_id=NULL WHERE page_id IS NOT NULL AND page_id NOT IN (SELECT id FROM pages)")


def row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in JSON_FIELDS & d.keys():
        v = d[k]
        if isinstance(v, str):
            try:
                d[k] = json.loads(v)
            except Exception:
                pass
    return d


def rows(rs) -> list[dict]:
    return [row(r) for r in rs]


def q(sql: str, *args) -> list[dict]:
    return rows(conn().execute(sql, args).fetchall())


def q1(sql: str, *args) -> dict | None:
    return row(conn().execute(sql, args).fetchone())


def _enc(v):
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, bool):
        return int(v)
    return v


def insert(table: str, data: dict) -> int:
    keys = list(data)
    cur = conn().execute(
        f"INSERT INTO {table}({','.join(keys)}) VALUES({','.join('?' * len(keys))})",
        [_enc(data[k]) for k in keys],
    )
    return cur.lastrowid


def update(table: str, id_: int, data: dict) -> None:
    if not data:
        return
    keys = list(data)
    conn().execute(
        f"UPDATE {table} SET {','.join(k + '=?' for k in keys)} WHERE id=?",
        [_enc(data[k]) for k in keys] + [id_],
    )


def execute(sql: str, *args):
    return conn().execute(sql, args)
