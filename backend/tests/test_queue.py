"""并行队列：多份文件一起拆、额度暂停、重试、重启续跑。"""
from __future__ import annotations

import os
import tempfile
import threading
import time

os.environ.setdefault("WQH_DATA_DIR", tempfile.mkdtemp(prefix="wqh_queue_test_"))  # 绝不能指向真实数据

import pymupdf  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, workqueue  # noqa: E402
from app.engines.base import EngineError, QuotaExceeded  # noqa: E402
from app.engines.mock import MockEngine  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
_n = 0


def _book(pages: int, title: str = "练习册") -> int:
    global _n
    _n += 1
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page(width=300, height=400).insert_text((20, 40), f"book{_n} page{i + 1}")
    r = client.post("/api/books", files={"file": (f"{title}{_n}.pdf", doc.tobytes(), "application/pdf")})
    assert r.status_code == 200
    return r.json()["id"]


def _job(jid, *until, secs=20):
    for _ in range(int(secs / 0.03)):
        j = client.get(f"/api/jobs/{jid}").json()
        if j["status"] in (until or ("done", "failed", "canceled", "paused")):
            return j
        time.sleep(0.03)
    raise AssertionError(f"任务没有到达 {until}：{j}")


def _start(ids, **body):
    r = client.post("/api/books/batch-parse", json={"book_ids": ids, "all": True, "engine": "mock", "async": True, **body})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    for t in ("jobs", "work_units", "books", "book_pages", "book_questions", "book_parse_batches"):
        db.execute(f"DELETE FROM {t}")
    monkeypatch.setattr(workqueue, "RETRY_WAIT", 0.05)
    workqueue.set_concurrency(8)
    yield
    for _ in range(200):
        if not workqueue._active:
            return
        time.sleep(0.03)
    raise AssertionError("队列没有清空")


@pytest.fixture()
def engine(monkeypatch):
    """可控的假引擎：记录同时在跑的页，可按页抛错。"""

    class Ctl:
        now: list = []
        peak = 0
        calls: list = []
        groups_together = 0
        delay = 0.05
        hook = staticmethod(lambda key: None)

    c = Ctl()
    c.now, c.calls = [], []
    lock = threading.Lock()

    def parse(self, image, subject, text=None):
        key = f"{image.parent.name} page{int(image.stem[1:5])}"
        with lock:
            c.now.append(key)
            c.calls.append(key)
            c.peak = max(c.peak, len(c.now))
            c.groups_together = max(c.groups_together, len({k.split()[0] for k in c.now}))
        try:
            time.sleep(c.delay)
            c.hook(key)
            self.last_usage = {"model": "t", "total_tokens": 10}
            return [{"label": "1", "stem_text": key, "qtype": "解答题", "knowledge_points": ["测试"]}]
        finally:
            with lock:
                c.now.remove(key)

    monkeypatch.setattr(MockEngine, "parse_book_page", parse)
    return c


def test_three_books_of_twenty_pages_together(engine):
    ids = [_book(20), _book(24), _book(28)]
    t0 = time.time()
    res = _start(ids)
    assert res["queued_pages"] == 72
    job = _job(res["job_id"])
    spent = time.time() - t0
    assert job["status"] == "done" and job["progress"] == 72 and job["result"]["questions"] == 72
    assert 6 <= engine.peak <= 8 and engine.groups_together == 3
    assert spent < 72 * engine.delay  # 比逐页快
    assert len(engine.calls) == len(set(engine.calls)) == 72  # 每页只处理一次
    for bid, n in zip(ids, (20, 24, 28)):
        stems = [r["stem_text"] for r in db.q("SELECT stem_text FROM book_questions WHERE book_id=?", bid)]
        assert len(stems) == len(set(stems)) == n
        assert db.q1("SELECT COUNT(*) n FROM book_pages WHERE book_id=? AND status='done'", bid)["n"] == n
    run = db.q1("SELECT * FROM engine_runs ORDER BY id DESC LIMIT 1")
    assert run["total_tokens"] == 720 and run["image_count"] == 72 and run["status"] == "done"
    assert _start(ids).get("job_id") is None  # 都拆过了，不重复扣额度


def test_books_advance_evenly(engine):
    ids = [_book(20), _book(20), _book(20)]
    jid = _start(ids)["job_id"]
    while len(engine.calls) < 30:
        time.sleep(0.01)
    per = [sum(k.startswith(p) for k in engine.calls[:30]) for p in {k.split()[0] for k in engine.calls}]
    assert len(per) == 3 and max(per) - min(per) <= 4
    _job(jid)


def test_quota_pauses_everything_and_resumes(engine):
    ids = [_book(10), _book(10)]
    out = {"on": True}

    def hook(key):
        if out["on"] and len(engine.calls) > 8:
            raise QuotaExceeded("Codex 额度已用尽")

    engine.hook = hook
    jid = _start(ids)["job_id"]
    other = _start([_book(5)])["job_id"]
    assert _job(jid, "paused")["pause_reason"] == "quota"
    _job(other, "paused")
    while workqueue._active:
        time.sleep(0.02)
    calls = len(engine.calls)
    time.sleep(0.3)
    assert len(engine.calls) == calls  # 停下后不再发请求
    assert not db.q("SELECT id FROM book_pages WHERE status='failed'")  # 没拆到的页不算失败
    done = db.q1("SELECT COUNT(*) n FROM book_pages WHERE status='done'")["n"]
    assert 0 < done < 25
    out["on"] = False
    engine.calls.clear()
    assert client.post(f"/api/queue/{jid}/resume", json={}).status_code == 200
    client.post(f"/api/queue/{other}/resume", json={})
    assert _job(jid, "done")["progress"] == 20
    _job(other, "done")
    assert len(engine.calls) == 25 - done  # 拆好的不重来


def test_transient_retry_then_fail_then_manual_retry(engine):
    bad = {"n": 0, "ok": False}

    def hook(key):
        if key.endswith("page2"):
            bad["n"] += 1
            if not bad["ok"]:
                raise EngineError("Codex CLI 超时（300 秒）")

    engine.hook = hook
    bid = _book(3)
    jid = _start([bid])["job_id"]
    job = _job(jid)
    assert bad["n"] == 3 and job["status"] == "done" and job["result"]["failed"] == 1
    assert db.q1("SELECT error FROM book_pages WHERE book_id=? AND status='failed'", bid)["error"].startswith("Codex CLI 超时")
    bad["ok"] = True
    unit = next(u for j in client.get("/api/queue").json()["jobs"] for g in j["groups"] for u in g["units"] if u["status"] == "failed")
    client.post(f"/api/queue/{jid}/retry", json={"unit_id": unit["id"]})
    time.sleep(0.05)
    assert _job(jid, "done")["result"]["failed"] == 0
    batches = db.q("SELECT pages_json FROM book_parse_batches WHERE book_id=? ORDER BY id", bid)
    assert [b["pages_json"] for b in batches] == [[1, 3], [2]]


def test_rate_limit_lowers_concurrency(engine):
    hit = {"n": 0}

    def hook(key):
        if hit["n"] < 1:
            hit["n"] += 1
            raise EngineError("HTTP 429 Too Many Requests")

    engine.hook = hook
    jid = _start([_book(12)])["job_id"]
    assert _job(jid)["result"]["failed"] == 0
    assert client.get("/api/queue").json()["limit"] == 4


def test_restart_waits_for_teacher(engine):
    engine.delay = 0.2
    jid = _start([_book(20)])["job_id"]
    time.sleep(0.3)
    client.post(f"/api/queue/{jid}/pause")
    while workqueue._active:
        time.sleep(0.02)
    # 模拟处理中被杀掉：记录停在 running
    db.execute("UPDATE jobs SET status='running' WHERE id=?", jid)
    db.execute("UPDATE work_units SET status='running' WHERE id=(SELECT MIN(id) FROM work_units WHERE job_id=? AND status='queued')", jid)
    workqueue.recover()
    j = client.get(f"/api/jobs/{jid}").json()
    assert (j["status"], j["pause_reason"]) == ("paused", "restart")
    client.post(f"/api/queue/{jid}/resume", json={})
    assert _job(jid, "done")["progress"] == 20
    assert len(engine.calls) == len(set(engine.calls)) == 20
    db.execute("UPDATE jobs SET status='running' WHERE id=?", jid)  # 存完最后一页、还没收尾时被关掉
    workqueue.recover()
    assert client.get(f"/api/jobs/{jid}").json()["status"] == "done"


def test_cancel_and_duplicate_and_live_concurrency(engine):
    engine.delay = 0.15
    bid = _book(20)
    jid = _start([bid])["job_id"]
    assert "已经在处理中" in _start([bid])["message"]
    assert client.patch("/api/queue", json={"concurrency": 2}).json()["concurrency"] == 2
    time.sleep(0.4)
    assert len(engine.now) <= 2
    client.post(f"/api/jobs/{jid}/cancel")
    while workqueue._active:
        time.sleep(0.02)
    n = len(engine.calls)
    time.sleep(0.3)
    assert len(engine.calls) == n < 20
    assert db.q1("SELECT COUNT(*) n FROM book_questions WHERE book_id=?", bid)["n"] == n  # 在跑的也存下来了
    assert client.patch("/api/queue", json={"concurrency": 99}).status_code == 400


def test_failed_reparse_keeps_old_questions(engine):
    bid = _book(1)
    _job(_start([bid])["job_id"])

    def hook(key):
        raise EngineError("图片损坏")

    engine.hook = hook
    assert _job(_start([bid], force=True)["job_id"])["status"] == "failed"
    assert db.q1("SELECT status FROM book_pages WHERE book_id=?", bid)["status"] == "done"
    assert db.q1("SELECT COUNT(*) n FROM book_questions WHERE book_id=?", bid)["n"] == 1


def test_per_book_pages_and_image_upload(engine, tmp_path):
    from PIL import Image

    a, b = _book(20), _book(20, "期中试卷")
    assert client.get(f"/api/books/{b}").json()["kind"] == "paper"
    res = client.post("/api/books/batch-parse", json={"books": [{"id": a, "pages": "1-3"}, {"id": b, "pages": "20"}], "engine": "mock", "async": True}).json()
    assert res["queued_pages"] == 4
    _job(res["job_id"])
    assert client.post("/api/books/batch-parse", json={"books": [{"id": a, "pages": "abc"}], "engine": "mock"}).status_code == 400
    img = tmp_path / "x.png"
    Image.new("RGB", (300, 400), "white").save(img)
    r = client.post("/api/books", files={"file": ("卷子.png", img.read_bytes(), "image/png")})
    assert r.status_code == 200 and r.json()["page_count"] == 1


def test_quota_words_in_question_text_are_not_quota():
    assert workqueue.is_quota("insufficient_quota") and workqueue.is_quota("Codex 额度已用尽")
    assert not workqueue.is_quota("无法从引擎输出中解析 JSON：小明的公交卡余额不足")


def test_cancel_then_resubmit_does_not_double_process(engine):
    engine.delay = 0.4
    bid = _book(12)
    jid = _start([bid])["job_id"]
    time.sleep(0.15)
    client.post(f"/api/queue/{jid}/cancel")
    res = _start([bid])  # 手上的页还没做完，新任务只收其余的
    assert 0 < res["queued_pages"] < 12
    _job(res["job_id"])
    for _ in range(100):
        if not workqueue._active:
            break
        time.sleep(0.03)
    assert len(engine.calls) == len(set(engine.calls)) == 12


def test_old_paused_job_stays_visible(engine):
    engine.delay = 0.2
    old = _start([_book(20)])["job_id"]
    client.post(f"/api/queue/{old}/pause")
    for _ in range(14):
        _job(_start([_book(1)])["job_id"])
    assert old in [j["id"] for j in client.get("/api/queue").json()["jobs"]]
    client.post(f"/api/queue/{old}/cancel")
