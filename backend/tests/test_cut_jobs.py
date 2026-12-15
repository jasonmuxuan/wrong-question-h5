"""切题与结构化任务：失败要报出来、重切不丢已选框、重复提交被拒、MinerU 端口误判。"""
from __future__ import annotations

import os
import tempfile
import threading
import time

os.environ.setdefault("WQH_DATA_DIR", tempfile.mkdtemp(prefix="wqh_cut_test_"))  # 绝不能指向真实数据

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import db, jobs, pdfutil  # noqa: E402
from app.config import FILES_DIR  # noqa: E402
from app.engines.base import EngineError  # noqa: E402
from app.engines.mock import MockEngine  # noqa: E402
from app.engines.remote import MinerULocalEngine  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


@pytest.fixture()
def cyc():
    cid = db.insert("classes", {"name": "切题班", "subject": "数学", "created_at": db.now()})
    cyc = db.insert("cycles", {"title": "第1周", "class_id": cid, "subject": "数学", "created_at": db.now()})
    pages = []
    for i in range(2):
        f = FILES_DIR / "pages" / f"cut_{cyc}_{i}.png"
        f.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (400, 600), "white").save(f)
        up = db.insert("uploads", {"cycle_id": cyc, "class_id": cid, "created_at": db.now()})
        pages.append(
            db.insert(
                "pages",
                {"upload_id": up, "cycle_id": cyc, "rel_path": pdfutil.rel(f), "width": 400, "height": 600, "created_at": db.now()},
            )
        )
    return {"id": cyc, "pages": pages}


def _cut(cyc, **body):
    return client.post(f"/api/cycles/{cyc['id']}/summarize", json={"engine": "mock", **body})


def _wait(jid):
    for _ in range(100):
        j = client.get(f"/api/jobs/{jid}").json()
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(0.05)
    raise AssertionError("任务没有结束")


def test_all_pages_failed_is_reported(cyc, monkeypatch):
    def boom(self, image, subject):
        raise EngineError("本地 MinerU 404: Not Found")

    monkeypatch.setattr(MockEngine, "detect_question_cuts", boom)
    r = _cut(cyc)
    assert r.status_code == 502 and "404" in r.json()["detail"]
    assert db.q1("SELECT status FROM cycles WHERE id=?", cyc["id"])["status"] != "summarized"
    assert db.q1("SELECT status FROM engine_runs ORDER BY id DESC LIMIT 1")["status"] == "failed"
    j = _wait(_cut(cyc, **{"async": True}).json()["job_id"])
    assert j["status"] == "failed" and "404" in j["error"]


def test_empty_result_is_a_failure(cyc, monkeypatch):
    monkeypatch.setattr(MockEngine, "detect_question_cuts", lambda self, image, subject: [])
    assert "没有识别到题目" in _cut(cyc).json()["detail"]


def test_partial_failure(cyc, monkeypatch):
    real = MockEngine.detect_question_cuts
    bad = f"cut_{cyc['id']}_1"

    def half(self, image, subject):
        if bad in str(image):
            raise EngineError("超时")
        return real(self, image, subject)

    monkeypatch.setattr(MockEngine, "detect_question_cuts", half)
    r = _cut(cyc).json()
    assert (r["done_pages"], r["failed_pages"], r["error"]) == (1, 1, "超时")


def test_recut_keeps_selected_manual_and_structured(cyc):
    pid = cyc["pages"][0]
    assert _cut(cyc).json()["total_cuts"] == 6
    auto = db.q("SELECT * FROM question_cuts WHERE page_id=? ORDER BY seq_no", pid)
    client.patch(f"/api/cuts/{auto[1]['id']}", json={"is_selected_wrong": True})
    manual = client.post(f"/api/pages/{pid}/cuts", json={"bbox": [0, 0, 300, 40], "is_selected_wrong": False}).json()
    before = {
        i: pdfutil.abs_path(db.q1("SELECT crop_rel_path c FROM question_cuts WHERE id=?", i)["c"]).read_bytes()
        for i in (auto[1]["id"], manual["id"])
    }
    r = _cut(cyc, force=True).json()
    assert r["kept_cuts"] == 2 and r["total_cuts"] == 5
    rows = db.q("SELECT * FROM question_cuts WHERE page_id=?", pid)
    ids = {x["id"] for x in rows}
    assert set(before) <= ids and auto[0]["id"] not in ids
    assert len({x["seq_no"] for x in rows}) == len(rows) == 4
    for i, data in before.items():
        assert pdfutil.abs_path(db.q1("SELECT crop_rel_path c FROM question_cuts WHERE id=?", i)["c"]).read_bytes() == data
    # 再切一次：上一次的自动框仍应被替换，而不是越积越多
    _cut(cyc, force=True)
    assert len(db.q("SELECT id FROM question_cuts WHERE page_id=?", pid)) == 4


def test_failed_recut_keeps_old_boxes(cyc, monkeypatch):
    _cut(cyc)
    before = db.q("SELECT id FROM question_cuts WHERE cycle_id=? ORDER BY id", cyc["id"])

    def boom(*a, **k):
        raise EngineError("x")

    monkeypatch.setattr(MockEngine, "detect_question_cuts", boom)
    _cut(cyc, force=True)
    assert db.q("SELECT id FROM question_cuts WHERE cycle_id=? ORDER BY id", cyc["id"]) == before


@pytest.mark.parametrize("kind", ["cut", "structure"])
def test_duplicate_submit_rejected(cyc, monkeypatch, kind):
    _cut(cyc)
    db.execute("UPDATE question_cuts SET is_selected_wrong=1 WHERE cycle_id=?", cyc["id"])
    gate = threading.Event()
    name = "detect_question_cuts" if kind == "cut" else "structure_and_diagnose"
    real = getattr(MockEngine, name)

    def slow(self, *a, **k):
        gate.wait(5)
        return real(self, *a, **k)

    monkeypatch.setattr(MockEngine, name, slow)
    path = f"/api/cycles/{cyc['id']}/" + ("summarize" if kind == "cut" else "structure-wrong")
    body = {"engine": "mock", "async": True, "force": True}
    first = client.post(path, json=body)
    try:
        assert first.status_code == 200
        assert client.post(path, json=body).status_code == 409
        assert client.post(path, json={**body, "async": False}).status_code == 409
    finally:
        gate.set()
    assert _wait(first.json()["job_id"])["status"] == "done"
    time.sleep(0.05)
    again = client.post(path, json=body)
    assert again.status_code == 200
    _wait(again.json()["job_id"])


def test_structure_continues_after_one_failure(cyc, monkeypatch):
    _cut(cyc)
    db.execute("UPDATE question_cuts SET is_selected_wrong=1 WHERE page_id=?", cyc["pages"][0])
    real, n = MockEngine.structure_and_diagnose, []

    def flaky(self, *a, **k):
        n.append(1)
        if len(n) == 1:
            raise EngineError("图片损坏")
        return real(self, *a, **k)

    monkeypatch.setattr(MockEngine, "structure_and_diagnose", flaky)
    path = f"/api/cycles/{cyc['id']}/structure-wrong"
    j = _wait(client.post(path, json={"engine": "mock", "async": True}).json()["job_id"])
    assert (j["result"]["count"], j["result"]["failed"]) == (2, 1) and "图片损坏" in j["result"]["error"]
    assert client.post(path, json={"engine": "mock"}).json()["count"] == 1  # 重试只补失败的那题
    r = client.post(path, json={"engine": "mock"})
    assert r.status_code == 400 and "都分析过了" in r.json()["detail"]


def test_busy_key_released_when_canceled_before_start():
    gate = threading.Event()
    blockers = [jobs.submit("t", "t", 0, lambda j: gate.wait(5) and None) for _ in range(4)]
    jid = jobs.submit("t", "t", 0, lambda j: {}, exclusive_key="t:1")
    jobs.cancel(jid)
    gate.set()
    for b in [*blockers, jid]:
        _wait(b)
    time.sleep(0.05)
    assert jobs.claim("t:1")
    jobs.release("t:1")


@pytest.mark.parametrize("paths,is_mineru", [({"/v1/chat/completions": {}}, False), ({"/file_parse": {}}, True)])
def test_mineru_not_confused_with_other_service(monkeypatch, paths, is_mineru):
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={"paths": paths}))
    eng = MinerULocalEngine({"base_url": "http://127.0.0.1:8000"})
    monkeypatch.setattr(eng, "_has_inprocess_sdk", lambda: True)
    assert eng._http_server_alive("http://127.0.0.1:8000") is is_mineru
    assert eng._use_inprocess() is not is_mineru


def test_deleted_cut_does_not_overwrite_old_wrong_item(cyc):
    _cut(cyc)
    last = db.q1("SELECT MAX(id) m FROM question_cuts")["m"]
    path = f"/api/cycles/{cyc['id']}/structure-wrong"
    old = client.post(path, json={"engine": "mock", "cut_ids": [last]}).json()["items"][0]
    client.delete(f"/api/cuts/{last}")
    new = client.post(f"/api/pages/{cyc['pages'][1]}/cuts", json={"bbox": [0, 0, 500, 100]}).json()
    assert new["id"] == last  # SQLite 会复用编号
    item = client.post(path, json={"engine": "mock", "cut_ids": [new["id"]]}).json()["items"][0]
    assert item["id"] != old["id"] and db.q1("SELECT id FROM wrong_items WHERE id=?", old["id"])


def test_rotate_moves_boxes_and_blocked_while_cutting(cyc):
    pid = cyc["pages"][0]
    c = client.post(f"/api/pages/{pid}/cuts", json={"bbox": [100, 200, 300, 400]}).json()
    box = lambda: db.q1("SELECT bbox FROM question_cuts WHERE id=?", c["id"])["bbox"]  # noqa: E731
    client.patch(f"/api/pages/{pid}", json={"rotation": 90})
    assert box() == [600, 100, 800, 300]
    client.patch(f"/api/pages/{pid}", json={"rotation": 270})
    assert box() == [100, 200, 300, 400]
    with jobs.exclusive(f"cut:{cyc['id']}", "x"):
        assert client.patch(f"/api/pages/{pid}", json={"rotation": 90}).status_code == 409


def test_mineru_reports_vlm_failure_and_empty_page(monkeypatch, tmp_path):
    img = tmp_path / "a.png"
    Image.new("RGB", (100, 100), "white").save(img)
    eng = MinerULocalEngine({})
    monkeypatch.setattr(eng, "_parse_mineru_result", lambda p: ([], ""))
    assert eng.detect_question_cuts(img, "数学") == []

    class Bad:
        def structure_and_diagnose(self, *a, **k):
            raise EngineError("视觉模型超时")

    monkeypatch.setattr(eng, "_fallback_vlm", lambda: Bad())
    with pytest.raises(EngineError, match="超时"):
        eng.structure_and_diagnose(img, "数学")
