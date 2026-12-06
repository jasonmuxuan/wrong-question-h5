"""QCard v1.4.6 (.qcards JSONL / .json / .zip) 转换与校验端到端测试。"""
from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

from PIL import Image

TMP_DATA = tempfile.mkdtemp(prefix="wqh_qcard_test_")
os.environ["WQH_DATA_DIR"] = TMP_DATA

from fastapi.testclient import TestClient  # noqa: E402
from app import db, matching  # noqa: E402
from app.config import FILES_DIR  # noqa: E402
from app.main import app  # noqa: E402
from app.mcp_server import handle_request  # noqa: E402

VALIDATOR = Path("/Users/xuanhuijing/.agents/skills/question-card-extractor-chat/scripts/validate-qcards.mjs")


def _seed_qcard_fixtures() -> dict:
    db.init()
    cid = db.insert("classes", {"name": "九年级1班", "grade": "九年级", "subject": "数学", "created_at": db.now()})
    cyid = db.insert("cycles", {"title": "第8周二次函数错题", "class_id": cid, "subject": "数学", "created_at": db.now()})

    fig_dir = FILES_DIR / "cuts" / str(cyid)
    fig_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (240, 160), (245, 250, 255)).save(fig_dir / "fig_1.png")

    wid = db.insert(
        "wrong_items",
        {
            "cycle_id": cyid,
            "class_id": cid,
            "subject": "数学",
            "stem_text": "已知二次函数 $y=x^2-2x+1$，当 $x=2$ 时 $y$ 的值为（　　）",
            "qtype": "选择题",
            "options": ["A. $0$", "B. $1$", "C. $2$", "D. $3$"],
            "knowledge_points": ["二次函数的图象与性质"],
            "figure_rel_path": f"cuts/{cyid}/fig_1.png",
            "correct_answer": "B",
            "error_tags": ["计算失误"],
            "error_analysis": "代入计算符号出错。",
            "teach_tip": "先配方成 $(x-1)^2$。",
            "created_at": db.now(),
            "updated_at": db.now(),
        },
    )

    bid = db.insert("books", {"title": "九年级数学精练", "subject": "数学", "grade": "九年级", "page_count": 50, "created_at": db.now()})
    bdir = FILES_DIR / "crops" / str(bid)
    bdir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (220, 140), (255, 250, 240)).save(bdir / "p3_q1_fig.png")

    bqid = db.insert(
        "book_questions",
        {
            "book_id": bid,
            "pdf_page": 3,
            "label": "变式1",
            "stem_text": "若抛物线 $y=(x-1)^2+2$ 的顶点坐标为________。",
            "qtype": "填空题",
            "options": [],
            "difficulty": 2,
            "knowledge_points": ["二次函数的图象与性质"],
            "answer_text": "(1, 2)",
            "analysis_text": "顶点式 $y=a(x-h)^2+k$ 顶点为 $(h,k)$。",
            "figure_rel_path": f"crops/{bid}/p3_q1_fig.png",
            "chapter": "第二十二章 二次函数",
            "created_at": db.now(),
        },
    )
    matching.index_question(bqid, "抛物线顶点坐标", ["二次函数的图象与性质"], "第二十二章 二次函数")

    hid = db.insert(
        "handouts",
        {
            "title": "第8周二次函数举一反三",
            "cycle_id": cyid,
            "class_id": cid,
            "created_at": db.now(),
            "updated_at": db.now(),
        },
    )
    hiid = db.insert(
        "handout_items",
        {
            "handout_id": hid,
            "wrong_item_id": wid,
            "sort_key": 1,
            "origin": "book_match",
            "book_question_id": bqid,
            "included": 1,
        },
    )
    aid = db.insert(
        "ai_variant_history",
        {
            "wrong_item_id": wid,
            "handout_item_id": hiid,
            "stem_text": "抛物线 $y=x^2-4x+4$ 与 $y$ 轴交点为________。",
            "options": [],
            "answer_text": "(0, 4)",
            "analysis_text": "令 $x=0$ 得 $y=4$。",
            "engine": "mock",
            "model_name": "mock",
            "created_at": db.now(),
        },
    )
    return {"cyid": cyid, "wid": wid, "bid": bid, "bqid": bqid, "hid": hid, "aid": aid}


def test_qcards_api_and_validator(tmp_path: Path):
    ids = _seed_qcard_fixtures()
    client = TestClient(app)

    c_res = client.get("/api/qcards/courses")
    assert c_res.status_code == 200 and len(c_res.json()["courses"]) == 24

    for payload in [
        {"source_type": "wrong_items", "wrong_item_ids": [ids["wid"]]},
        {"source_type": "book_questions", "book_question_ids": [ids["bqid"]]},
        {"source_type": "handout", "handout_id": ids["hid"], "handout_scope": "wrong_and_variants"},
        {"source_type": "ai_variants", "ai_variant_ids": [ids["aid"]]},
    ]:
        r = client.post("/api/qcards/convert", json={**payload, "include_images": True})
        assert r.status_code == 200
        d = r.json()
        assert d["course_name"] == "初中数学"
        assert d["count"] >= 1
        assert "<span data-latex=" in d["qcards_text"]

        if VALIDATOR.is_file():
            qfile = tmp_path / f"{d['filename_base']}.qcards"
            qfile.write_text(d["qcards_text"], encoding="utf-8")
            proc = subprocess.run(["node", str(VALIDATOR), str(qfile)], capture_output=True, text=True)
            assert proc.returncode == 0, f"Validator failed: {proc.stdout}\n{proc.stderr}"

    # 校验 zip 下载包含 .qcards、.json 与 media/
    zres = client.post(
        "/api/qcards/download",
        json={"format": "zip", "source_type": "handout", "handout_id": ids["hid"], "handout_scope": "wrong_and_variants"},
    )
    assert zres.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zres.content)) as zf:
        names = zf.namelist()
        assert any(n.endswith(".qcards") for n in names)
        assert any(n.endswith(".json") for n in names)
        assert any("/media/" in n for n in names)

    # 校验错题转换绝不把错因放入 explanation，且知识点匹配为规范树名称
    w_conv = client.post("/api/qcards/convert", json={"source_type": "wrong_items", "wrong_item_ids": [ids["wid"]]})
    w_q = w_conv.json()["json_payload"]["questions"][0]
    assert "代入计算符号出错" not in w_q["explanation"]
    assert "计算失误" not in w_q["explanation"]
    assert len(w_q["knowledgePoints"]) >= 1

    # 校验 AI 重新生成答案与解析 + 知识点匹配 (/api/qcards/enrich) 且自动存入历史记录（含 .qcards 与 .json）
    enr = client.post(
        "/api/qcards/enrich",
        json={"source_type": "handout", "handout_id": ids["hid"], "handout_scope": "wrong_and_variants", "engine": "mock", "force": True},
    )
    assert enr.status_code == 200
    enr_data = enr.json()
    assert enr_data["enriched_count"] >= 2
    assert enr_data["has_ai_enrich"] is True
    assert enr_data["id"] >= 1
    for q in enr_data["json_payload"]["questions"]:
        assert q["answer"]
        assert q["explanation"]
        assert "代入计算符号出错" not in q["explanation"]
        assert len(q["knowledgePoints"]) >= 1

    # 校验 lookup 命中已有历史记录（不重复转换），且支持按历史 ID 直接下载 .qcards / .json / .zip
    lu1 = client.post(
        "/api/qcards/lookup",
        json={"source_type": "handout", "handout_id": ids["hid"], "handout_scope": "wrong_and_variants"},
    )
    assert lu1.status_code == 200
    lu1_data = lu1.json()
    assert lu1_data["created_now"] is False
    assert lu1_data["latest"]["id"] == enr_data["id"]

    dl_q = client.get(f"/api/qcards/history/{enr_data['id']}/download?format=qcards")
    dl_j = client.get(f"/api/qcards/history/{enr_data['id']}/download?format=json")
    assert dl_q.status_code == 200 and dl_j.status_code == 200
    assert json.loads(dl_j.text)["questions"][0]["explanation"]

    # 首次 lookup 新范围（book_id）会创建一次并存历史，第二次 lookup 直接命中历史不重复转换
    lu_book1 = client.post("/api/qcards/lookup", json={"source_type": "book_questions", "book_id": ids["bid"]})
    assert lu_book1.status_code == 200 and lu_book1.json()["created_now"] is True
    lu_book2 = client.post("/api/qcards/lookup", json={"source_type": "book_questions", "book_id": ids["bid"]})
    assert lu_book2.status_code == 200 and lu_book2.json()["created_now"] is False
    assert lu_book2.json()["latest"]["id"] == lu_book1.json()["latest"]["id"]

    # 校验填空题生成了 span.fill 与单行 rich text options
    bq_conv = client.post("/api/qcards/convert", json={"source_type": "book_questions", "book_question_ids": [ids["bqid"]]})
    bq_q = bq_conv.json()["json_payload"]["questions"][0]
    assert bq_q["questionCategory"] == "fill"
    assert 'class="fill fill-underline"' in bq_q["stem"]

    # 校验 MCP 工具 wqh_export_qcards 落盘
    save_dir = tmp_path / "QuestionCard-Skill" / "第8周二次函数举一反三"
    mcp_res = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "wqh_export_qcards",
                "arguments": {"source_type": "handout", "handout_id": ids["hid"], "save_dir": str(save_dir)},
            },
        }
    )
    assert mcp_res["result"]["isError"] is False
    saved_meta = json.loads(mcp_res["result"]["content"][0]["text"])
    assert saved_meta["media_count"] == 2
    assert Path(saved_meta["qcards_path"]).is_file()
    assert Path(saved_meta["json_path"]).is_file()
