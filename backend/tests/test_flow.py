"""端到端测试：三端 H5 上传 → 定时/手动切题 → 选错 → 结构化错因 → 教辅拆题匹配 → 组合导出 HTML & .gddoc.md。"""
from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image

TMP_DATA = tempfile.mkdtemp(prefix="wqh_test_")
os.environ["WQH_DATA_DIR"] = TMP_DATA

from fastapi.testclient import TestClient  # noqa: E402
from app import pdfutil, scheduler  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def _make_png(path: Path, color=(245, 248, 255)) -> Path:
    im = Image.new("RGB", (900, 1200), color)
    im.save(path)
    return path


def test_full_wrong_question_h5_pipeline(tmp_path: Path):
    # 1. 健康检查 & 默认离线 MinerU basic 配置校验（测试流程本身切换为 mock 以保持快速确定性）
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True
    cfg = client.get("/api/settings").json()
    assert cfg["default_cut_engine"] == "mineru_local"
    assert cfg["engines"]["mineru_local"]["backend"] == "basic"
    sw = client.put("/api/settings", json={"default_cut_engine": "mock"})
    assert sw.status_code == 200

    # 2. 创建班级、学生、周期与 H5 收集链接
    cls = client.post("/api/classes", json={"name": "初二1班", "subject": "数学"}).json()
    assert cls["name"] == "初二1班"

    past_trigger = (datetime.now() - timedelta(minutes=5)).isoformat(timespec="minutes")
    cyc = client.post(
        "/api/cycles",
        json={"class_id": cls["id"], "title": "第49周数学错题", "trigger_at": past_trigger, "auto_trigger": True},
    ).json()

    link = client.post("/api/collect-links", json={"cycle_id": cyc["id"], "role": "any"}).json()
    h5_info = client.get(f"/api/h5/{link['token']}")
    assert h5_info.status_code == 200
    assert h5_info.json()["cycle"]["id"] == cyc["id"]

    # 3. 家长端上传整页作业图 + 学生端直接上传单道错题图
    p_img = _make_png(tmp_path / "parent_hw.png")
    with open(p_img, "rb") as f:
        up1 = client.post(
            f"/api/h5/{link['token']}/uploads",
            files={"files": ("parent_hw.png", f, "image/png")},
            data={"student_name": "陈小宇", "uploader_role": "parent", "note": "第1、2题错了", "direct_wrong": "false"},
        )
    assert up1.status_code == 200
    assert len(up1.json()["pages"]) == 1

    s_img = _make_png(tmp_path / "student_single.png", color=(255, 250, 240))
    with open(s_img, "rb") as f:
        up2 = client.post(
            f"/api/h5/{link['token']}/uploads",
            files={"files": ("student_single.png", f, "image/png")},
            data={"student_name": "林悦", "uploader_role": "student", "note": "辅助线想不到", "direct_wrong": "true"},
        )
    assert up2.status_code == 200
    assert len(up2.json()["pages"]) == 1

    # 4. 定时汇总触发器应自动对 pending 页面切题（不会重复切 direct_wrong 已切完的页）
    triggered = scheduler.check_due_cycles()
    assert triggered == 1

    pages = client.get(f"/api/cycles/{cyc['id']}/pages").json()
    assert len(pages) == 2
    # 家长整页图被 Mock 切出 3 道题；学生单图直接标记为 1 道错题
    parent_page = next(p for p in pages if p["student_name"] == "陈小宇")
    student_page = next(p for p in pages if p["student_name"] == "林悦")
    assert len(parent_page["cuts"]) == 3
    assert len(student_page["cuts"]) == 1
    assert student_page["cuts"][0]["is_selected_wrong"] is True

    # 手动在家长页添加一个框并勾选第 1 题为错题
    manual_cut = client.post(
        f"/api/pages/{parent_page['id']}/cuts",
        json={"bbox": [60, 100, 900, 320], "preview_text": "手动画框补充题", "is_selected_wrong": True},
    ).json()
    assert manual_cut["is_selected_wrong"] is True

    toggled = client.patch(f"/api/cuts/{parent_page['cuts'][0]['id']}", json={"is_selected_wrong": True}).json()
    assert toggled["is_selected_wrong"] is True

    # 5. 只针对勾选为错题的切块做结构化与错因分析
    st_res = client.post(f"/api/cycles/{cyc['id']}/structure-wrong", json={})
    assert st_res.status_code == 200
    assert st_res.json()["count"] == 3  # 学生1 + 家长切1 + 手动画框1

    wrong_items = client.get(f"/api/wrong-items?cycle_id={cyc['id']}").json()
    assert len(wrong_items) == 3
    edited = client.patch(
        f"/api/wrong-items/{wrong_items[0]['id']}",
        json={"knowledge_points": ["二次根式有意义的条件"], "error_tags": ["概念不清", "化学史混淆"], "status": "confirmed"},
    ).json()
    assert edited["status"] == "confirmed"
    assert "化学史混淆" in edited["error_tags"]

    # 自定义客观错因标签增删与单题重新评判
    d_add = client.post("/api/dictionaries/error-tags", json={"tag": "化学史混淆"})
    assert d_add.status_code == 200 and "化学史混淆" in d_add.json()["custom_error_tags"]
    re_res = client.post(f"/api/wrong-items/{wrong_items[0]['id']}/reanalyze", json={})
    assert re_res.status_code == 200 and "correct_answer" in re_res.json()
    d_del = client.delete("/api/dictionaries/error-tags", params={"tag": "化学史混淆"})
    assert d_del.status_code == 200 and "化学史混淆" not in d_del.json()["custom_error_tags"]

    # 6. 上传教辅 PDF 拆题入库并检索
    book_pdf = pdfutil.make_test_pdf(
        [
            [
                "1. 已知二次根式 √(2x-6) 在实数范围内有意义，求 x 的取值范围。",
                "2. 计算：√18 - √8 + √(1/2) 的值。",
            ]
        ],
        tmp_path / "ref_book.pdf",
    )
    with open(book_pdf, "rb") as f:
        book = client.post("/api/books", files={"file": ("ref_book.pdf", f, "application/pdf")}, data={"title": "同步教辅"}).json()
    assert book["page_count"] == 1

    parsed = client.post(f"/api/books/{book['id']}/parse", json={"all": True}).json()
    assert parsed["questions"] >= 2

    search = client.get("/api/book-questions", params={"q": "二次根式"}).json()
    assert search["total"] >= 1

    # 7. 搜题组合讲义 + AI 变式 + 导出 HTML & .gddoc.md
    handout = client.post("/api/handouts/compose", json={"cycle_id": cyc["id"], "book_ids": [book["id"]]}).json()
    assert len(handout["items"]) == 3

    # 测试 AI 变式先预览再替换 + 历史记录持久化（换回其他模式后历史记录不丢失）
    item0 = handout["items"][0]
    orig_origin = item0["origin"]
    ai_preview = client.patch(f"/api/handout-items/{item0['id']}", json={"action": "ai_variant", "apply": False}).json()
    assert ai_preview["origin"] == orig_origin
    assert ai_preview["generated_variant"] is not None
    assert len(ai_preview["ai_variants"]) == 1
    vid = ai_preview["generated_variant"]["id"]

    sw_orig = client.patch(f"/api/handout-items/{item0['id']}", json={"action": "original_only"}).json()
    assert sw_orig["origin"] == "original_only" and len(sw_orig["ai_variants"]) == 1

    ai_sw = client.patch(f"/api/handout-items/{item0['id']}", json={"action": "apply_ai_variant", "variant_id": vid}).json()
    assert ai_sw["origin"] == "ai_variant" and len(ai_sw["ai_variants"]) == 1

    html_res = client.get(f"/api/handouts/{handout['id']}/export.html?teacher=1")
    assert html_res.status_code == 200
    assert "</html>" in html_res.text
    assert "data:image/png;base64," in html_res.text

    gd_res = client.get(f"/api/handouts/{handout['id']}/export.gddoc.md")
    assert gd_res.status_code == 200
    assert "format: book-structuring/gddoc-md" in gd_res.text
    assert "<gd-question" in gd_res.text
    assert "<gd-box" in gd_res.text

    # 8. 错题分析报告 + 出卷/命题者视角报告（含 AI 深度剖析）
    mr_res = client.get(f"/api/handouts/{handout['id']}/mistake-report.html")
    assert mr_res.status_code == 200
    assert "错题分析与学情诊断报告" in mr_res.text and "<svg" in mr_res.text

    en_res = client.post(f"/api/handouts/{handout['id']}/exam-report/enrich", json={})
    assert en_res.status_code == 200 and en_res.json()["count"] == 3

    er_res = client.get(f"/api/handouts/{handout['id']}/exam-report.html")
    assert er_res.status_code == 200
    assert "出卷报告" in er_res.text and "试题解读" in er_res.text and "知识关联" in er_res.text and "<svg" in er_res.text

    tel = client.get("/api/telemetry/summary")
    assert tel.status_code == 200
    tel_j = tel.json()
    assert tel_j["totals"]["runs"] >= 4
    assert tel_j["latest"] is not None
    assert "model" in tel_j["latest"]


def test_demo_seed_endpoint():
    r = client.post("/api/demo/seed")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    cyc = client.get(f"/api/cycles/{data['cycle_id']}").json()
    assert cyc["counts"]["pages_count"] >= 2


def test_local_cli_discovery_and_autoconnect():
    d = client.get("/api/engines/local-discovery?refresh=1")
    assert d.status_code == 200
    payload = d.json()
    assert "codex_cli" in payload and "antigravity_cli" in payload
    assert "installed" in payload["codex_cli"] and "available_models" in payload["antigravity_cli"]
    if payload["antigravity_cli"]["installed"]:
        assert len(payload["antigravity_cli"]["available_models"]) > 0

    ac = client.post("/api/engines/local-autoconnect", json={"refresh": False})
    assert ac.status_code == 200

    qp = client.post(
        "/api/engines/quick-parse",
        json={
            "raw_text": "sk-demo1234567890abcdef  curl -fsSL https://example.com/install.sh | bash  https://api.example.com/v1",
            "save": False,
            "test": False,
        },
    )
    assert qp.status_code == 200
    det = qp.json()["detected"]
    assert det["engine"] == "openai_compat"
    assert det["base_url"] == "https://api.example.com/v1"
    body = ac.json()
    assert [e["name"] for e in body["engines"]] == [
        "mock",
        "docling",
        "codex_cli",
        "antigravity_cli",
        "mineru_cloud",
        "mineru_local",
        "gemini_api",
        "openai_compat",
    ]

