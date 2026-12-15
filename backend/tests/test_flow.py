"""端到端测试：三端 H5 上传 → 定时/手动切题 → 选错 → 结构化错因 → 教辅拆题匹配 → 组合导出 HTML & .gddoc.md。"""
from __future__ import annotations

import os
import tempfile
import time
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
    for _ in range(100):
        job = client.get(f"/api/jobs?ref_type=cycle&ref_id={cyc['id']}").json()[0]
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "done"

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
        "tiku_agent",
        "codex_cli",
        "antigravity_cli",
        "mineru_cloud",
        "mineru_local",
        "gemini_api",
        "openai_compat",
    ]



def test_tiku_autoconnect_validation_and_recovery(monkeypatch):
    from app import routes_system
    from app.config import public_settings
    base = {"codex_cli": {"installed": False}, "antigravity_cli": {"installed": False},
            "tiku_agent": {"installed": True, "binary": "/usr/bin/pi", "note": "",
                           "detected_model": "test/vision",
                           "available_models": [{"id": "test/vision", "images": True},
                                                {"id": "test/text", "images": False}]}}
    import copy
    monkeypatch.setattr(routes_system, "discover_local_cli_engines", lambda **kw: copy.deepcopy(base))
    r = client.post("/api/engines/local-autoconnect", json={"set_default": "tiku_agent", "tiku_model": "test/vision"})
    assert r.status_code == 200
    assert r.json()["settings"]["default_cut_engine"] == "tiku_agent"
    assert r.json()["settings"]["default_parse_engine"] == "tiku_agent"
    for model in ("test/text", "missing/model"):
        r = client.post("/api/engines/local-autoconnect", json={"set_default": "tiku_agent", "tiku_model": model})
        assert r.status_code == 400
        assert public_settings()["engines"]["tiku_agent"]["model"] == "test/vision"
    client.put("/api/settings", json={"engines": {"tiku_agent": {"model": "removed/model"}}})
    r = client.post("/api/engines/local-autoconnect", json={})
    assert r.status_code == 200
    assert r.json()["settings"]["engines"]["tiku_agent"]["model"] == "removed/model"
    assert "不可用" in r.json()["discovery"]["tiku_agent"]["note"]
    r = client.post("/api/engines/local-autoconnect", json={"set_default": "codex_cli"})
    assert r.status_code == 200
    base["tiku_agent"]["available_models"] = []
    r = client.post("/api/engines/local-autoconnect", json={"set_default": "tiku_agent"})
    assert r.status_code == 400


def test_multibook_batch_parse_and_one_to_many_matching(tmp_path: Path):
    client.put("/api/settings", json={"default_cut_engine": "mock", "default_parse_engine": "mock"})

    # 1. 上传两本教辅并执行批量拆题（batch-parse）
    pdf_a = pdfutil.make_test_pdf(
        [["1. 已知二次根式 √(x-1) 有意义，求 x 的取值范围。", "2. 计算 √12 + √27 的结果。"]],
        tmp_path / "book_a.pdf",
    )
    pdf_b = pdfutil.make_test_pdf(
        [["1. 化学变化与物理变化的本质区别是是否有新物质生成。", "2. 二氧化碳能使澄清石灰水变浑浊。"]],
        tmp_path / "book_b.pdf",
    )
    with open(pdf_a, "rb") as fa:
        ba = client.post("/api/books", files={"file": ("book_a.pdf", fa, "application/pdf")}, data={"title": "数学主书", "subject": "数学"}).json()
    with open(pdf_b, "rb") as fb:
        bb = client.post("/api/books", files={"file": ("book_b.pdf", fb, "application/pdf")}, data={"title": "化学辅书", "subject": "化学"}).json()

    bp = client.post(
        "/api/books/batch-parse",
        json={"book_ids": [ba["id"], bb["id"]], "all": True, "engine": "mock", "async": False},
    )
    assert bp.status_code == 200
    bp_j = bp.json()
    assert bp_j["books"] == 2
    assert bp_j["pages"] == 2
    assert bp_j["questions"] >= 4

    # 联合检索两本教辅（book_ids 逗号筛选）
    multi_q = client.get("/api/book-questions", params={"book_ids": f"{ba['id']},{bb['id']}"}).json()
    assert multi_q["total"] >= 4
    only_b = client.get("/api/book-questions", params={"book_ids": str(bb["id"])}).json()
    assert only_b["total"] >= 2
    assert all(it["book_id"] == bb["id"] for it in only_b["items"])

    # 2. 创建作业周期，测试一对多教辅绑定 + 匹配机制（empty / priority / rematch）
    cls = client.post("/api/classes", json={"name": "初三2班", "subject": "数学"}).json()
    cyc = client.post("/api/cycles", json={"class_id": cls["id"], "title": "多教辅匹配测试周"}).json()
    bind = client.patch(f"/api/cycles/{cyc['id']}", json={"book_ids": [bb["id"], ba["id"]]}).json()
    assert bind["book_ids"] == [bb["id"], ba["id"]]

    from app import db as app_db

    w1_id = app_db.insert(
        "wrong_items",
        {
            "cycle_id": cyc["id"],
            "class_id": cls["id"],
            "subject": "数学",
            "stem_text": "已知二次根式 √(x-1) 在实数范围内有意义，求 x 的取值范围。",
            "qtype": "解答题",
            "knowledge_points": ["二次根式"],
            "status": "confirmed",
            "created_at": app_db.now(),
        },
    )
    w2_id = app_db.insert(
        "wrong_items",
        {
            "cycle_id": cyc["id"],
            "class_id": cls["id"],
            "subject": "数学",
            "stem_text": "计算 √12 + √27 的结果。",
            "qtype": "解答题",
            "knowledge_points": ["二次根式"],
            "status": "confirmed",
            "created_at": app_db.now(),
        },
    )

    # 显式传 book_ids: [] 时，不应匹配任何教辅，全部走原题重练
    h_empty = client.post(
        "/api/handouts/compose",
        json={"cycle_id": cyc["id"], "book_ids": [], "save_cycle_books": False},
    ).json()
    assert h_empty["book_ids"] == []
    assert all(it["origin"] == "original_only" for it in h_empty["items"])

    # 绑定多本教辅并按顺位优先匹配（priority）
    h_multi = client.post(
        "/api/handouts/compose",
        json={
            "cycle_id": cyc["id"],
            "book_ids": [ba["id"], bb["id"]],
            "match_strategy": "priority",
            "match_threshold": 0.15,
        },
    ).json()
    assert h_multi["book_ids"] == [ba["id"], bb["id"]]
    assert [b["id"] for b in h_multi["books"]] == [ba["id"], bb["id"]]
    assert h_multi["match_strategy"] == "priority"
    assert any(it["origin"] == "book_match" for it in h_multi["items"])

    # 手动锁定第1题为原题重练/AI变式后，重新匹配只重配未手动锁定项
    it0 = h_multi["items"][0]
    it1 = h_multi["items"][1]
    assert it0["wrong_item_id"] in (w1_id, w2_id)
    client.patch(f"/api/handout-items/{it0['id']}", json={"action": "ai_variant", "apply": True})
    rematched = client.post(
        f"/api/handouts/{h_multi['id']}/rematch",
        json={
            "book_ids": [bb["id"]],
            "match_strategy": "balanced",
            "match_threshold": 0.45,
            "preserve_manual": True,
        },
    ).json()
    assert rematched["book_ids"] == [bb["id"]]
    assert rematched["match_strategy"] == "balanced"
    rm_items = {x["id"]: x for x in rematched["items"]}
    assert rm_items[it0["id"]]["origin"] == "ai_variant"
    assert rm_items[it1["id"]]["book_question_id"] is None or rm_items[it1["id"]]["book_question"]["book_id"] == bb["id"]


def test_book_parse_batches_page_filter_and_qcards_range(tmp_path: Path):
    client.put("/api/settings", json={"default_cut_engine": "mock", "default_parse_engine": "mock"})
    pdf_multi = pdfutil.make_test_pdf(
        [
            ["1. 第1页第一题：二次根式基本概念。"],
            ["2. 第2页第二题：氧气实验室制取方法。"],
            ["3. 第3页第三题：二氧化碳检验反应方程式。"],
        ],
        tmp_path / "book_3p.pdf",
    )
    with open(pdf_multi, "rb") as f:
        bk = client.post("/api/books", files={"file": ("book_3p.pdf", f, "application/pdf")}, data={"title": "三页分批拆题书", "subject": "化学"}).json()

    p1 = client.post(f"/api/books/{bk['id']}/parse", json={"pages": "1", "engine": "mock"}).json()
    assert p1["pages"] == 1
    p23 = client.post(f"/api/books/{bk['id']}/parse", json={"pages": "2-3", "engine": "mock"}).json()
    assert p23["pages"] == 2

    batches_res = client.get(f"/api/books/{bk['id']}/parse-batches")
    assert batches_res.status_code == 200
    b_data = batches_res.json()
    specs = [b["pages_spec"] for b in b_data["batches"]]
    assert "1" in specs and "2-3" in specs
    assert len(b_data["parsed_pages"]) == 3

    q_p23 = client.get("/api/book-questions", params={"book_id": bk["id"], "pages": "2-3"}).json()
    assert q_p23["total"] >= 2
    assert all(it["pdf_page"] in (2, 3) for it in q_p23["items"])

    q_p1 = client.get("/api/book-questions", params={"book_id": bk["id"], "pages": "1"}).json()
    assert q_p1["total"] >= 1
    assert all(it["pdf_page"] == 1 for it in q_p1["items"])

    # 按指定页码范围导出 QCard（不同页码范围生成独立 source_key，不互相覆盖）
    qc_23 = client.post(
        "/api/qcards/lookup",
        json={"source_type": "book_questions", "book_id": bk["id"], "book_pages": [2, 3], "auto_create": True},
    )
    assert qc_23.status_code == 200
    j23 = qc_23.json()
    assert j23["source_key"] == f"book_questions:book:{bk['id']}:pages:2-3"
    assert j23["latest"]["count"] == q_p23["total"]

    qc_1 = client.post(
        "/api/qcards/lookup",
        json={"source_type": "book_questions", "book_id": bk["id"], "book_pages": [1], "auto_create": True},
    )
    assert qc_1.status_code == 200
    j1 = qc_1.json()
    assert j1["source_key"] == f"book_questions:book:{bk['id']}:pages:1"
    assert j1["latest"]["count"] == q_p1["total"]


def test_presets_share_token_local_ollama_and_env_defaults(monkeypatch):
    from app.config import load_settings

    # 1. 国内平台预设列表
    pr = client.get("/api/engines/presets")
    assert pr.status_code == 200
    preset_ids = {p["id"] for p in pr.json()["presets"]}
    assert {"zhipu", "siliconflow", "aliyun", "ollama", "mineru_cloud"}.issubset(preset_ids)

    # 2. 本地 Ollama 免 Key 地址校验通过
    qp_local = client.post(
        "/api/engines/quick-parse",
        json={"raw_text": "", "preset": "ollama", "save": True, "test": False, "set_default": False},
    )
    assert qp_local.status_code == 200
    det_local = qp_local.json()["detected"]
    assert det_local["base_url"] == "http://127.0.0.1:11434/v1"
    oa_eng = next(e for e in qp_local.json()["engines"] if e["name"] == "openai_compat")
    assert oa_eng["configured"] is True

    # 3. 预设 + 纯 Key 识别 & 分享口令导出/导入闭环
    qp_zhipu = client.post(
        "/api/engines/quick-parse",
        json={"raw_text": "1234567890abcdef1234567890abcdef.testsecret99", "preset": "zhipu", "save": True, "test": False},
    )
    assert qp_zhipu.status_code == 200
    assert qp_zhipu.json()["detected"]["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
    assert qp_zhipu.json()["detected"]["model"] == "glm-4v-flash"

    st_res = client.post("/api/engines/share-token", json={"engine": "openai_compat"})
    assert st_res.status_code == 200
    token_str = st_res.json()["token"]
    assert token_str.startswith("WQHCFG:")

    # 换回别的值再通过分享口令还原
    client.put("/api/settings", json={"engines": {"openai_compat": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "api_key": None}}})
    imp = client.post(
        "/api/engines/quick-parse",
        json={"raw_text": token_str, "save": True, "test": False, "set_default": True},
    )
    assert imp.status_code == 200
    assert imp.json()["detected"]["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
    assert imp.json()["settings"]["default_parse_engine"] == "openai_compat"

    # 4. 环境变量兜底（当 settings.json 未填 api_key 时自动生效）
    monkeypatch.setenv("WQH_OPENAI_API_KEY", "sk-env-demo-1234567890")
    monkeypatch.setenv("WQH_OPENAI_BASE_URL", "https://api.siliconflow.cn/v1")
    monkeypatch.setenv("WQH_OPENAI_MODEL", "Qwen/Qwen2.5-VL-72B-Instruct")
    client.put("/api/settings", json={"engines": {"openai_compat": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "api_key": None}}})
    loaded = load_settings()
    assert loaded["engines"]["openai_compat"]["api_key"] == "sk-env-demo-1234567890"
    assert loaded["engines"]["openai_compat"]["base_url"] == "https://api.siliconflow.cn/v1"
    assert loaded["engines"]["openai_compat"]["model"] == "Qwen/Qwen2.5-VL-72B-Instruct"
