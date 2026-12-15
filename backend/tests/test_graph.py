"""知识星云：关联写入、图谱、改关联、搜索与教辅举一反三。"""
from __future__ import annotations

import os
import tempfile

os.environ["WQH_DATA_DIR"] = tempfile.mkdtemp(prefix="wqh_graph_test_")  # 绝不能指向真实数据

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import backfill_kps, db, kpgraph  # noqa: E402
from app.config import FILES_DIR  # noqa: E402
from app.engines.base import VLMBaseEngine  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
HIST = "物质的化学变化 / 走进化学 / 化学发展史"


@pytest.fixture()
def base():
    for t in ("wrong_items", "wrong_item_kps", "classes", "students", "cycles", "books", "book_questions", "handout_items"):
        db.execute(f"DELETE FROM {t}")
    cid = db.insert("classes", {"name": "初二三班", "subject": "数学", "created_at": db.now()})
    cyc = db.insert("cycles", {"title": "第1周", "class_id": cid, "subject": "数学", "created_at": db.now()})
    sid = db.insert("students", {"name": "小甲", "class_id": cid, "created_at": db.now()})
    return {"cid": cid, "cyc": cyc, "sid": sid}


def add(base, kps, cross=None, known=False, **kw):
    wid = db.insert(
        "wrong_items",
        {"cycle_id": base["cyc"], "class_id": base["cid"], "subject": "数学", "stem_text": "题", "knowledge_points": kps, "created_at": db.now(), **kw},
    )
    kpgraph.sync_item(wid, cross=cross, subject_known=known)
    return wid


def test_paths_keep_duplicates():
    names = [p[-1] for p in kpgraph.course_paths("初中历史")]
    assert len(names) > len(set(names))
    assert len(kpgraph.course_paths("初中历史")) == len(set(kpgraph.course_paths("初中历史")))


def test_near_names_never_swap_meaning():
    """真实引擎返回过的名称：近似匹配不能把一次函数认成二次函数。"""
    assert kpgraph.locate("初中数学", "待定系数法求一次函数解析式") == () or all(
        "二次" not in p[-1] for p in kpgraph.locate("初中数学", "待定系数法求一次函数解析式")
    )
    assert [p[-1] for p in kpgraph.locate("初中化学", "侯氏联合制碱法")] == ["侯氏制碱法"]
    assert [p[-1] for p in kpgraph.locate("初中物理", "重力与质量的关系")] == ["重力的大小与质量的关系"]


def test_subject_corrected_and_graph(base):
    a = add(base, ["化学发展史", "化学研究对象", "催化剂"], student_id=base["sid"])
    b = add(base, ["化学发展史", "催化剂"])
    c = add(base, ["数学综合"])
    assert db.q1("SELECT subject FROM wrong_items WHERE id=?", a)["subject"] == "化学"
    g = client.get("/api/knowledge-graph").json()
    nodes = {n["id"]: n for n in g["nodes"]}
    assert nodes[f"初中化学|{HIST}"]["wrong_count"] == 2
    assert g["stats"] == {"wrong_items": 3, "kps": 3, "cross_items": 0, "unmapped_items": 1}
    assert g["unmapped"] == [{"wrong_item_id": c, "raw": ["数学综合"]}]
    assert not any(n["name"] == "数学综合" for n in g["nodes"])
    co = [e for e in g["edges"] if e["type"] == "co"]
    assert len(co) == 3 and sorted(e["weight"] for e in co) == [1, 1, 2]
    assert all(e["a"] in nodes and e["b"] in nodes for e in g["edges"])
    # 按学生筛选与错题列表一致
    g1 = client.get("/api/knowledge-graph", params={"student_id": base["sid"]}).json()
    assert [i["id"] for i in g1["items"]] == [w["id"] for w in client.get("/api/wrong-items", params={"student_id": base["sid"]}).json()] == [a]
    assert {w["id"] for w in client.get("/api/wrong-items", params={"ids": f"{a},{b}"}).json()} == {a, b}
    assert client.get("/api/wrong-items", params={"ids": ""}).json() == []
    assert client.get("/api/wrong-items", params={"ids": "x"}).status_code == 400


def test_empty(base):
    g = client.get("/api/knowledge-graph").json()
    assert g["nodes"] == [] and g["stats"]["wrong_items"] == 0


def test_cross_pending_then_confirm(base):
    math = next(p for p in kpgraph.course_paths("初中数学") if "一次函数" in p[-1])
    wid = add(
        base, ["密度的计算与应用", "浮力"], known=True, subject="物理",
        cross=[{"subject": "数学", "name": math[-1]}, {"subject": "数学", "name": "根本不存在的知识点名称"}],
    )
    g = client.get("/api/knowledge-graph").json()
    cross = [e for e in g["edges"] if e["type"] == "cross"]
    assert cross and all(e["status"] == "pending" for e in cross) and g["stats"]["cross_items"] == 1
    cur = client.get(f"/api/wrong-items/{wid}/kps").json()
    assert cur["course"] == "初中物理" and sum(not k["is_primary"] for k in cur["kps"]) == 1
    body = {"course": cur["course"], "kps": [{**k, "status": "confirmed"} for k in cur["kps"]]}
    assert client.put(f"/api/wrong-items/{wid}/kps", json=body).status_code == 200
    g = client.get("/api/knowledge-graph").json()
    assert all(e["status"] == "confirmed" for e in g["edges"])
    # 老师确认过的题，AI 再次同步不覆盖
    kpgraph.sync_item(wid, cross=[], subject_known=True)
    assert client.get("/api/knowledge-graph").json()["stats"]["cross_items"] == 1


def test_put_rejects_bad_input_without_partial_write(base):
    wid = add(base, ["化学发展史", "催化剂"])
    before = client.get(f"/api/wrong-items/{wid}/kps").json()
    ok = {"course": "初中化学", "kp_path": HIST}
    for kps in ([ok, {"course": "初中化学", "kp_path": "瞎编"}], [ok, {"course": "初中炼金", "kp_path": HIST}], []):
        assert client.put(f"/api/wrong-items/{wid}/kps", json={"course": "初中化学", "kps": kps}).status_code == 400
    assert client.get(f"/api/wrong-items/{wid}/kps").json() == before
    assert client.put("/api/wrong-items/99999/kps", json={}).status_code == 404


def test_search(base):
    r = client.get("/api/knowledge-points", params={"course": "初中物理", "q": "浮力", "limit": 5}).json()
    assert 0 < len(r) <= 5 and all("浮力" in x["name"] for x in r)
    assert client.get("/api/knowledge-points", params={"course": "初中炼金"}).status_code == 400


def test_delete_paths_leave_nothing(base):
    a = add(base, ["化学发展史", "催化剂"])
    add(base, ["化学发展史", "催化剂"])
    client.delete(f"/api/wrong-items/{a}")
    assert not db.q("SELECT * FROM wrong_item_kps WHERE wrong_item_id=?", a)
    client.delete(f"/api/cycles/{base['cyc']}")
    assert not db.q("SELECT * FROM wrong_item_kps")


def test_patch_resyncs(base):
    wid = add(base, ["化学发展史", "催化剂"])
    client.patch(f"/api/wrong-items/{wid}", json={"status": "confirmed"})
    assert db.q1("SELECT source FROM wrong_item_kps WHERE wrong_item_id=?", wid)["source"] == "ai"
    client.patch(f"/api/wrong-items/{wid}", json={"knowledge_points": ["化学发展史"]})
    assert [r["name"] for r in kpgraph.refs_of(wid)] == ["化学发展史"]


def test_backfill_dry_run_and_idempotent(base, capsys):
    db.insert("wrong_items", {"cycle_id": base["cyc"], "class_id": base["cid"], "subject": "数学", "knowledge_points": ["化学发展史", "催化剂"]})
    backfill_kps.main(False)
    assert not db.q("SELECT * FROM wrong_item_kps") and "试运行" in capsys.readouterr().out
    backfill_kps.main(True)
    backfill_kps.main(True)
    assert len(db.q("SELECT * FROM wrong_item_kps")) == 2


def test_structure_and_reanalyze_write_links(base, monkeypatch):
    """走真实接口与真实提示词解析，只把模型回复替换为固定 JSON。"""
    from app import routes_wrong

    seen = []

    class Eng(VLMBaseEngine):
        name = label = "stub"
        reply = '{"subject":"化学","stem_text":"题干","qtype":"选择题","knowledge_points":["化学发展史"],"cross_subject_kps":[{"subject":"化学","name":"催化剂"},{"subject":"炼金","name":"x"}]}'

        def _call(self, prompt, images):
            seen.append(prompt)
            return self.reply

    eng = Eng()
    monkeypatch.setattr(routes_wrong, "get_engine", lambda *a, **k: eng)
    d = FILES_DIR / "cuts"
    d.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (50, 50)).save(d / "g.png")
    db.execute("DELETE FROM question_cuts")
    db.insert("question_cuts", {"page_id": 0, "cycle_id": base["cyc"], "bbox": [0, 0, 1, 1], "crop_rel_path": "cuts/g.png", "is_selected_wrong": 1})
    w = client.post(f"/api/cycles/{base['cyc']}/structure-wrong", json={}).json()["items"][0]
    assert w["subject"] == "化学" and "cross_subject_kps" in seen[0]
    refs = kpgraph.refs_of(w["id"])
    assert [(r["name"], r["is_primary"]) for r in refs] == [("化学发展史", True)]
    eng.reply = '{"subject":"化学","stem_text":"题干","knowledge_points":["催化剂"]}'
    client.post(f"/api/wrong-items/{w['id']}/reanalyze", json={})
    assert [r["name"] for r in kpgraph.refs_of(w["id"])] == ["催化剂"]


def test_practice_only_lists_explained_links(base):
    wid = add(base, ["催化剂", "化学发展史", "侯氏制碱法"], qtype="选择题")
    book = db.insert("books", {"title": "主书", "subject": "数学", "page_count": 10})

    def bq(stem, kps):
        return db.insert("book_questions", {"book_id": book, "pdf_page": 1, "stem_text": stem, "knowledge_points": kps, "qtype": "选择题"})

    same, near, text = bq("甲", ["催化剂"]), bq("乙", ["催化剂的概念与用途"]), bq("侯氏制碱法中涉及的溶解度曲线", ["溶解度曲线"])
    bq("下列有关化学史的说法错误的是", ["溶解度曲线"])  # 只是题干文字像，不能算
    r = client.get(f"/api/wrong-items/{wid}/practice").json()
    assert [(i["id"], i["link"]["type"]) for i in r["items"]] == [(same, "same"), (near, "near"), (text, "text")]
    r = client.get(f"/api/wrong-items/{wid}/practice", params={"focus": "侯氏制碱法"}).json()
    assert r["items"][0]["id"] == text
    assert r["coverage"]["questions"] == 4




def test_teacher_edit_survives_ai(base, monkeypatch):
    """老师改过的题，重判后星云关联与 knowledge_points 必须一致地保留老师的版本。"""
    from app import routes_wrong

    class Eng(VLMBaseEngine):
        name = label = "stub"

        def _call(self, prompt, images):
            return '{"subject":"数学","stem_text":"新题干","knowledge_points":["一次函数的实际应用"]}'

    monkeypatch.setattr(routes_wrong, "get_engine", lambda *a, **k: Eng())
    wid = add(base, ["化学发展史", "催化剂"], crop_rel_path="cuts/g.png")
    client.put(f"/api/wrong-items/{wid}/kps", json={"course": "初中化学", "kps": [{"course": "初中化学", "kp_path": HIST}]})
    w = client.post(f"/api/wrong-items/{wid}/reanalyze", json={}).json()
    assert (w["stem_text"], w["subject"], w["knowledge_points"]) == ("新题干", "化学", ["化学发展史"])
    assert [r["name"] for r in kpgraph.refs_of(wid)] == ["化学发展史"]


def test_review_cross_keeps_raw_names_and_works_without_primary(base):
    math = {"subject": "数学", "name": "勾股定理"}
    a = add(base, ["浮力", "树里没有的写法甲乙丙"], known=True, subject="物理", cross=[math])
    cur = client.get(f"/api/wrong-items/{a}/kps").json()
    assert cur["unmatched"] == ["树里没有的写法甲乙丙"]
    assert client.put(f"/api/wrong-items/{a}/kps", json={"course": cur["course"], "kps": [k for k in cur["kps"] if k["is_primary"]]}).status_code == 200
    assert "树里没有的写法甲乙丙" in db.q1("SELECT * FROM wrong_items WHERE id=?", a)["knowledge_points"]
    # 本学科一个都对不上、只有跨学科待确认：仍算未归类，也能确认或去掉
    b = add(base, ["树里没有的写法甲乙丙"], known=True, subject="物理", cross=[math])
    assert [u["wrong_item_id"] for u in client.get("/api/knowledge-graph").json()["unmapped"]] == [b]
    assert client.put(f"/api/wrong-items/{b}/kps", json={"course": "初中物理", "kps": []}).status_code == 200
    assert kpgraph.refs_of(b) == []


def test_bad_types_and_reused_id(base):
    wid = add(base, ["催化剂", "化学发展史"])
    assert client.put(f"/api/wrong-items/{wid}/kps", json={"course": "初中化学", "kps": ["x"]}).status_code == 400
    assert client.get("/api/wrong-items", params={"ids": "9" * 30}).status_code == 400
    q = db.insert("book_questions", {"book_id": 1, "pdf_page": 1, "stem_text": "无关", "knowledge_points": ["溶解度"]})
    for created, want in (("2000-01-01T00:00:00+08:00", []), ("2999-01-01T00:00:00+08:00", ["picked"])):
        h = db.insert("handouts", {"title": "讲义", "created_at": created})
        db.insert("handout_items", {"handout_id": h, "wrong_item_id": wid, "origin": "manual_search", "book_question_id": q})
        assert [i["link"]["type"] for i in client.get(f"/api/wrong-items/{wid}/practice").json()["items"]] == want
