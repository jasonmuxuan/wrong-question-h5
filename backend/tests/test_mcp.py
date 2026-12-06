"""stdio MCP Server 端到端测试（通过真实子进程验证 JSON-RPC 2.0 握手与全量数据工具）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _seed_sample_data(data_dir: Path) -> dict:
    env = {**os.environ, "WQH_DATA_DIR": str(data_dir), "PYTHONPATH": str(BACKEND_DIR)}
    code = r"""
import json
from pathlib import Path
from PIL import Image
from app import db, matching
from app.config import FILES_DIR

db.init()
cid = db.insert("classes", {"name": "初二2班", "grade": "八年级", "subject": "物理", "created_at": db.now()})
sid = db.insert("students", {"name": "林小航", "class_id": cid, "created_at": db.now()})
cyid = db.insert("cycles", {"title": "第1周物理错题", "class_id": cid, "subject": "物理", "created_at": db.now()})

crop_dir = FILES_DIR / "cuts" / str(cyid)
crop_dir.mkdir(parents=True, exist_ok=True)
crop_file = crop_dir / "q1.png"
Image.new("RGB", (400, 260), (240, 245, 255)).save(crop_file)

wid = db.insert("wrong_items", {
    "cycle_id": cyid,
    "class_id": cid,
    "student_id": sid,
    "subject": "物理",
    "stem_text": "关于凸透镜成像规律，当物距大于二倍焦距时成什么像？",
    "qtype": "选择题",
    "options": ["A. 倒立缩小实像", "B. 倒立放大实像", "C. 正立放大虚像"],
    "knowledge_points": ["凸透镜成像规律"],
    "crop_rel_path": f"cuts/{cyid}/q1.png",
    "handwritten_summary": "学生误选了B",
    "correct_answer": "A",
    "error_tags": ["概念混淆"],
    "error_analysis": "把 u>2f 与 f<u<2f 成像规律记反。",
    "teach_tip": "画光路图记忆口诀：一倍焦距分虚实，二倍焦距分大小。",
    "status": "reviewed",
    "created_at": db.now(),
    "updated_at": db.now(),
})

bid = db.insert("books", {"title": "八年级物理培优精讲", "subject": "物理", "page_count": 100, "created_at": db.now()})
bq_crop = FILES_DIR / "crops" / str(bid)
bq_crop.mkdir(parents=True, exist_ok=True)
Image.new("RGB", (300, 200), (255, 250, 240)).save(bq_crop / "p12_q1.png")

bqid = db.insert("book_questions", {
    "book_id": bid,
    "pdf_page": 12,
    "label": "例2",
    "stem_text": "物体放在距离凸透镜 25cm 处，焦距为 10cm，光屏上成怎样的像？",
    "qtype": "选择题",
    "options": ["A. 倒立缩小实像", "B. 倒立放大实像"],
    "difficulty": 2,
    "knowledge_points": ["凸透镜成像规律"],
    "answer_text": "A",
    "analysis_text": "u=25cm > 2f=20cm，成倒立缩小的实像。",
    "crop_rel_path": f"crops/{bid}/p12_q1.png",
    "chapter": "第五章 透镜及其应用",
    "created_at": db.now(),
})
matching.index_question(bqid, "物体放在距离凸透镜 25cm 处，焦距为 10cm，光屏上成怎样的像？", ["凸透镜成像规律"], "第五章 透镜及其应用")

hid = db.insert("handouts", {
    "title": "第1周物理精讲讲义",
    "subtitle": "凸透镜专项",
    "cycle_id": cyid,
    "class_id": cid,
    "created_at": db.now(),
    "updated_at": db.now(),
})
db.insert("handout_items", {
    "handout_id": hid,
    "wrong_item_id": wid,
    "sort_key": 1,
    "origin": "book_match",
    "book_question_id": bqid,
    "match_score": 0.92,
    "match_reason": "知识点匹配",
    "candidates": [{"id": bqid, "score": 0.92}],
    "included": 1,
})
print(json.dumps({"wid": wid, "bid": bid, "bqid": bqid, "hid": hid}))
"""
    out = subprocess.check_output([sys.executable, "-c", code], env=env, text=True)
    return json.loads(out.strip().splitlines()[-1])


def _rpc(proc: subprocess.Popen, req_id: int | None, method: str, params: dict | None = None) -> dict | None:
    msg: dict = {"jsonrpc": "2.0", "method": method}
    if req_id is not None:
        msg["id"] = req_id
    if params is not None:
        msg["params"] = params
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
    proc.stdin.flush()
    if req_id is None:
        return None
    line = proc.stdout.readline().decode("utf-8")
    assert line, "MCP server EOF before responding"
    return json.loads(line)


def test_mcp_stdio_end_to_end(tmp_path: Path):
    data_dir = tmp_path / "wqh_data"
    ids = _seed_sample_data(data_dir)
    export_path = tmp_path / "out" / "handout.gddoc.md"

    env = {**os.environ, "PYTHONPATH": str(BACKEND_DIR)}
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.mcp_server", "--data-dir", str(data_dir)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        init_res = _rpc(proc, 1, "initialize", {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest"}})
        assert init_res["result"]["protocolVersion"] == "2025-03-26"
        assert init_res["result"]["serverInfo"]["name"] == "wrong-question-h5"
        _rpc(proc, None, "notifications/initialized", {})

        ping_res = _rpc(proc, 2, "ping", {})
        assert ping_res["result"] == {}

        tools_res = _rpc(proc, 3, "tools/list", {})
        names = {t["name"] for t in tools_res["result"]["tools"]}
        assert {
            "wqh_overview",
            "wqh_list_cycles",
            "wqh_list_wrong_items",
            "wqh_get_wrong_item",
            "wqh_list_books",
            "wqh_search_book_questions",
            "wqh_match_book_questions",
            "wqh_list_handouts",
            "wqh_get_handout",
            "wqh_export_handout",
            "wqh_get_question_image",
        }.issubset(names)

        ov = json.loads(_rpc(proc, 4, "tools/call", {"name": "wqh_overview", "arguments": {}})["result"]["content"][0]["text"])
        assert ov["counts"]["wrong_items"] == 1
        assert ov["counts"]["book_questions"] == 1
        assert ov["counts"]["handouts"] == 1

        wi = _rpc(
            proc,
            5,
            "tools/call",
            {"name": "wqh_get_wrong_item", "arguments": {"wrong_item_id": ids["wid"], "include_image": True}},
        )["result"]
        assert wi["isError"] is False
        assert len(wi["content"]) == 2
        assert wi["content"][1]["type"] == "image"
        assert wi["content"][1]["mimeType"] == "image/png"

        bq_search = json.loads(
            _rpc(proc, 6, "tools/call", {"name": "wqh_search_book_questions", "arguments": {"query": "凸透镜"}})["result"]["content"][0]["text"]
        )
        assert bq_search["total"] == 1

        matched = json.loads(
            _rpc(proc, 7, "tools/call", {"name": "wqh_match_book_questions", "arguments": {"wrong_item_id": ids["wid"]}})["result"]["content"][0]["text"]
        )
        assert len(matched["matches"]) == 1
        assert matched["matches"][0]["question"]["id"] == ids["bqid"]

        md_res = _rpc(
            proc,
            8,
            "tools/call",
            {"name": "wqh_export_handout", "arguments": {"handout_id": ids["hid"], "format": "markdown"}},
        )["result"]
        assert "第1周物理精讲讲义" in md_res["content"][0]["text"]

        saved_res = json.loads(
            _rpc(
                proc,
                9,
                "tools/call",
                {"name": "wqh_export_handout", "arguments": {"handout_id": ids["hid"], "format": "gddoc_md", "save_to": str(export_path)}},
            )["result"]["content"][0]["text"]
        )
        assert saved_res["ok"] is True and export_path.is_file()

        trav = _rpc(
            proc,
            10,
            "tools/call",
            {"name": "wqh_get_question_image", "arguments": {"rel_path": "../../etc/passwd"}},
        )["result"]
        assert trav["isError"] is True
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_mcp_streamable_http_and_info_endpoint():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    info = client.get("/api/mcp/info")
    assert info.status_code == 200
    body = info.json()
    assert body["http_url"].endswith("/mcp")
    assert len(body["tools"]) >= 11

    get_mcp = client.get("/mcp")
    assert get_mcp.status_code == 200 and get_mcp.json()["ok"] is True

    init = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "wrong-question-h5"

    notif = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif.status_code == 202

    tools = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert tools.status_code == 200
    assert any(t["name"] == "wqh_overview" for t in tools.json()["result"]["tools"])
