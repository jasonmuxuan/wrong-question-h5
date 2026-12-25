"""名册、作业归属、学生的举一反三记录。"""
from __future__ import annotations

import os
import tempfile
import time

os.environ.setdefault("WQH_DATA_DIR", tempfile.mkdtemp(prefix="wqh_stu_test_"))  # 绝不能指向真实数据

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import db, pdfutil, students  # noqa: E402
from app.config import FILES_DIR  # noqa: E402
from app.engines.mock import MockEngine  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
lan = TestClient(app, client=("192.168.1.9", 5000))


@pytest.fixture()
def cls():
    for t in ("students", "pages", "question_cuts", "wrong_items", "uploads", "cycles", "jobs", "work_units", "student_practice"):
        db.execute(f"DELETE FROM {t}")
    cid = client.post("/api/classes", json={"name": "八(3)"}).json()["id"]
    r = client.post("/api/students/bulk", json={"class_id": cid, "rows": [
        {"name": "陈语桐", "student_no": "01", "phone": "138 0000 2046"},
        {"name": "李明轩", "student_no": "02"},
        {"name": "李明轩", "student_no": "17"},
        {"name": "赵子涵", "student_no": "08"},
        {"name": "周子涵", "student_no": "09"},
        {"name": "王若溪"},
    ]})
    assert r.json()["created"] == 6
    return cid


def _sid(cid, name, no=None):
    return next(s["id"] for s in client.get(f"/api/students?class_id={cid}").json() if s["name"] == name and no in (None, s["student_no"]))


def _cycle(cid, n=1):
    cyc = client.post("/api/cycles", json={"class_id": cid}).json()["id"]
    up = db.insert("uploads", {"cycle_id": cyc, "class_id": cid, "original_name": "作业.pdf", "created_at": db.now()})
    pages = []
    for i in range(1, n + 1):
        f = FILES_DIR / "pages" / f"stu_{cyc}_{i}.png"
        f.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (300, 400), "white").save(f)
        pages.append(db.insert("pages", {"upload_id": up, "cycle_id": cyc, "source_page": i, "rel_path": pdfutil.rel(f), "width": 300, "height": 400, "created_at": db.now()}))
    return cyc, pages


@pytest.mark.parametrize("name,no,status,code,who", [
    ("陈语桐", "01", "auto", "", ("陈语桐", "01")),
    ("陈 语 桐", "", "auto", "", ("陈语桐", "01")),
    ("李明轩", "17", "auto", "", ("李明轩", "17")),
    ("李□轩", "02", "auto", "", ("李明轩", "02")),
    ("王若溪", "33", "auto", "", ("王若溪", "")),  # 名册没登记学号，姓名唯一
    ("李明轩", "", "need", "同名", None),
    ("李明轩", "99", "need", "同名", None),
    ("陈语桐", "02", "need", "对不上", None),
    ("陈语桐", "99", "need", "对不上", None),
    ("", "01", "need", "只有学号", None),
    ("□子涵", "", "need", "看不清", None),
    ("陈□桐", "", "need", "看不清", None),  # 只有一位可能也不自动定
    ("□□□", "", "need", "看不清", None),
    ("陈语彤", "", "need", "不在名册", None),
    ("刘一诺", "21", "need", "不在名册", None),
    ("", "", "need", "没写姓名", None),
])
def test_match_rules(cls, name, no, status, code, who):
    m = students.match(cls, name, no)
    assert (m["status"], m["code"]) == (status, code)
    assert m["student_id"] == (_sid(cls, *who) if who else None)


def test_cut_reads_name_and_assigns(cls, monkeypatch):
    cyc, pages = _cycle(cls, 4)
    reads = {1: ("陈语桐", "01"), 2: ("", ""), 3: ("", ""), 4: ("刘一诺", "21")}
    real = MockEngine.detect_question_cuts

    def cut(self, image, subject):
        n, no = reads[int(str(image).rsplit("_", 1)[1][0])]
        self.last_student = {"name": n, "student_no": no, "bbox": [10, 10, 200, 60]}
        return real(self, image, subject)

    monkeypatch.setattr(MockEngine, "detect_question_cuts", cut)
    jid = client.post(f"/api/cycles/{cyc}/summarize", json={"engine": "mock", "async": True}).json()["job_id"]
    for _ in range(100):
        if client.get(f"/api/jobs/{jid}").json()["status"] == "done":
            break
        time.sleep(0.03)
    a = client.get(f"/api/cycles/{cyc}/assignments").json()
    chen = _sid(cls, "陈语桐")
    assert a["pending"] == 3
    one, two, three, four = a["items"]
    assert one["student_id"] == chen and one["status"] == "auto" and one["name_bbox"] == [10, 10, 200, 60]
    assert two["code"] == "没写姓名" and two["candidates"] == [chen] and two["blank_after"] == [pages[2]]
    assert four["code"] == "不在名册"
    cuts = db.q("SELECT student_id FROM question_cuts WHERE page_id=?", pages[0])
    assert len(cuts) == 3 and {c["student_id"] for c in cuts} == {chen}

    # 老师把第 2、3 页一起归给陈语桐，第 4 页新建学生
    client.post(f"/api/cycles/{cyc}/assignments", json={"page_ids": pages[1:3], "student_id": chen})
    r = client.post(f"/api/cycles/{cyc}/assignments", json={"page_ids": [pages[3]], "new_student": {"name": "刘一诺", "student_no": "21"}})
    assert r.status_code == 200
    assert client.get(f"/api/cycles/{cyc}/assignments").json()["pending"] == 0
    # 重切读出别的名字，老师选过的不变
    reads[2] = ("李明轩", "02")
    client.post(f"/api/cycles/{cyc}/summarize", json={"engine": "mock", "force": True})
    assert db.q1("SELECT student_id FROM pages WHERE id=?", pages[1])["student_id"] == chen


def test_reassign_moves_everything(cls):
    cyc, (pid,) = _cycle(cls)
    a, b = _sid(cls, "陈语桐"), _sid(cls, "王若溪")
    client.post(f"/api/cycles/{cyc}/summarize", json={"engine": "mock"})
    client.post(f"/api/cycles/{cyc}/assignments", json={"page_ids": [pid], "student_id": a})
    cut = db.q1("SELECT id FROM question_cuts WHERE page_id=? ORDER BY id DESC", pid)["id"]
    w = client.post(f"/api/cycles/{cyc}/structure-wrong", json={"engine": "mock", "cut_ids": [cut]}).json()["items"][0]
    vid = db.insert("ai_variant_history", {"wrong_item_id": w["id"], "stem_text": "变式题", "created_at": db.now()})
    url = f"/api/wrong-items/{w['id']}/practice-records"
    assert client.put(url, json={"source_key": f"ai:{vid}", "status": "weak"}).status_code == 200
    assert client.put(url, json={"source_key": f"ai:{vid}", "status": "x"}).status_code == 400
    client.delete(f"/api/cuts/{cut}")  # 删了框，错题还是跟着这一页走
    client.post(f"/api/cycles/{cyc}/assignments", json={"page_ids": [pid], "student_id": b})
    assert client.get(f"/api/students/{a}/wrong-items").json() == []
    item = client.get(f"/api/students/{b}/wrong-items").json()[0]
    assert item["id"] == w["id"] and item["practice"] == {"total": 1, "ok": 0, "weak": 1}
    db.execute("DELETE FROM ai_variant_history WHERE id=?", vid)  # 来源删了，记录还在
    rec = [x for x in client.get(url).json() if x["source_key"] == f"ai:{vid}"]
    assert rec[0]["stem_text"] == "变式题" and rec[0]["status"] == "weak"
    client.delete(f"/api/wrong-items/{w['id']}")
    assert not db.q("SELECT id FROM student_practice WHERE wrong_item_id=?", w["id"])


def test_roster_rules(cls):
    r = client.post("/api/students", json={"class_id": cls, "name": "新同学", "student_no": "01"})
    assert r.status_code == 409 and "陈语桐" in r.json()["detail"]
    assert client.post("/api/students", json={"class_id": cls, "name": " "}).status_code == 400
    r = client.post("/api/students/bulk", json={"class_id": cls, "rows": [
        {"name": "王若溪", "student_no": "05"}, {"name": "陈语桐", "student_no": "01", "phone": "13900001111"}, {"name": "赵子涵"}, {"name": "新人", "student_no": "30"}]}).json()
    assert (r["created"], r["updated"], r["skipped"]) == (1, 2, ["赵子涵"])
    assert len(client.get(f"/api/students?class_id={cls}").json()) == 7


def test_phone_stays_private(cls):
    sid = _sid(cls, "陈语桐")
    assert "13800002046" not in client.get(f"/api/students?class_id={cls}").text
    assert client.get(f"/api/students/{sid}").json()["phone"] == "13800002046"
    body = lan.get(f"/api/students/{sid}").json()
    assert "phone" not in body and body["phone_masked"] == "138****2046"
    cyc, _ = _cycle(cls)
    tok = client.post("/api/collect-links", json={"cycle_id": cyc}).json()["token"]
    h5 = client.get(f"/api/h5/{tok}")
    assert "2046" not in h5.text and h5.json()["show_roster"] is False and h5.json()["students"] == []
    tok_roster = client.post("/api/collect-links", json={"cycle_id": cyc, "show_roster": True}).json()["token"]
    h5_roster = client.get(f"/api/h5/{tok_roster}")
    assert "2046" not in h5_roster.text and "李明轩（17）" in h5_roster.text


def test_h5_same_name_is_not_guessed(cls, tmp_path):
    cyc, _ = _cycle(cls)
    tok = client.post("/api/collect-links", json={"cycle_id": cyc}).json()["token"]
    f = tmp_path / "a.png"
    Image.new("RGB", (50, 50), "red").save(f)
    before_ids = {p["id"] for p in client.get(f"/api/cycles/{cyc}/pages").json()}
    r = client.post(f"/api/h5/{tok}/uploads", files={"files": ("a.png", f.read_bytes(), "image/png")}, data={"student_name": "李明轩"}).json()
    assert r["ok"] is True and r["pages_count"] == 1
    new_pages = [p for p in client.get(f"/api/cycles/{cyc}/pages").json() if p["id"] not in before_ids]
    assert len(new_pages) == 1 and new_pages[0]["student_id"] is None
    assert len([s for s in client.get(f"/api/students?class_id={cls}").json() if s["name"] == "李明轩"]) == 2


def test_delete_student_never_leaks_to_new_one(cls):
    cyc, (pid,) = _cycle(cls)
    sid = client.post("/api/students", json={"class_id": cls, "name": "要走的"}).json()["id"]
    client.post(f"/api/cycles/{cyc}/assignments", json={"page_ids": [pid], "student_id": sid})
    assert client.delete(f"/api/students/{sid}").status_code == 409
    assert client.delete(f"/api/students/{sid}?unassign=true").status_code == 200
    new = client.post("/api/students", json={"class_id": cls, "name": "新来的"}).json()["id"]
    assert new == sid and client.get(f"/api/students/{new}").json()["page_count"] == 0
    client.post(f"/api/cycles/{cyc}/assignments", json={"page_ids": [pid], "student_id": new})
    to = _sid(cls, "陈语桐")
    assert client.delete(f"/api/students/{new}?move_to={to}").status_code == 200
    assert db.q1("SELECT student_id FROM pages WHERE id=?", pid)["student_id"] == to


def test_roster_change_rematches_waiting_pages(cls):
    cyc, (pid,) = _cycle(cls)
    students.record_read(pid, {"name": "刘一诺", "student_no": "21", "bbox": None})
    assert db.q1("SELECT match_status FROM pages WHERE id=?", pid)["match_status"] == "need"
    assert client.post("/api/students", json={"class_id": cls, "name": "刘一诺", "student_no": "21"}).json()["rematched"] == 1
    assert db.q1("SELECT match_status FROM pages WHERE id=?", pid)["match_status"] == "auto"


def test_deleted_page_id_reuse_does_not_move_old_wrong_items(cls):
    a, b = _sid(cls, "陈语桐"), _sid(cls, "赵子涵")
    cyc, (pid,) = _cycle(cls)
    wid = db.insert("wrong_items", {"cycle_id": cyc, "class_id": cls, "student_id": a, "page_id": pid, "stem_text": "x", "created_at": db.now()})
    assert client.delete(f"/api/pages/{pid}").status_code == 200
    assert db.q1("SELECT page_id FROM wrong_items WHERE id=?", wid)["page_id"] is None
    _, (pid2,) = _cycle(cls)
    students.assign([pid2], b, "manual", "老师选择")
    assert db.q1("SELECT student_id FROM wrong_items WHERE id=?", wid)["student_id"] == a


def test_teacher_decision_survives_reread(cls):
    a, b = _sid(cls, "陈语桐"), _sid(cls, "赵子涵")
    _, (pid, p2) = _cycle(cls, 2)
    students.record_read(pid, {"name": "陈语桐", "student_no": "01"})
    students.record_read(pid, {"name": "", "student_no": ""})  # 重切没读清，不推翻
    assert db.q1("SELECT student_id FROM pages WHERE id=?", pid)["student_id"] == a
    client.delete(f"/api/students/{a}?move_to={b}")
    students.record_read(pid, {"name": "陈语桐", "student_no": "01"})
    assert db.q1("SELECT student_id FROM pages WHERE id=?", pid)["student_id"] == b
    students.record_read(p2, {"name": "赵子涵", "student_no": "08"})
    client.patch(f"/api/pages/{p2}", json={"student_id": None})
    students.rematch(cls)
    students.record_read(p2, {"name": "赵子涵", "student_no": "08"})
    assert db.q1("SELECT student_id FROM pages WHERE id=?", p2)["student_id"] is None


def test_mcp_never_returns_phone(cls):
    from app.mcp_server import _tool_list_cycles

    assert "2046" not in str(_tool_list_cycles({"class_id": cls})) and "2046" not in str(_tool_list_cycles({}))


def test_scheduler_respects_cancel(cls, monkeypatch):
    from app import scheduler

    cyc, _ = _cycle(cls)
    db.update("cycles", cyc, {"trigger_at": "2020-01-01T08:00", "auto_trigger": 1, "status": "collecting"})
    hits = []
    monkeypatch.setattr(scheduler, "queue_cut", lambda c, rows: hits.append(c["id"]))
    scheduler.check_due_cycles()
    assert hits == [cyc]
    db.insert("jobs", {"kind": "cut_pages", "ref_type": "cycle", "ref_id": cyc, "status": "canceled", "created_at": db.now(), "updated_at": db.now()})
    scheduler.check_due_cycles()
    assert hits == [cyc]
