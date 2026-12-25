"""云端收集箱：拉取幂等、部分失败补拉、已删除/未知链接、吊销失败告警，以及家长端上传校验与限流。

云端服务用 httpx.MockTransport 在内存中模拟，不发任何真实网络请求。
"""
from __future__ import annotations

import io
import os
import tempfile

os.environ.setdefault("WQH_DATA_DIR", tempfile.mkdtemp(prefix="wqh_cloud_test_"))  # 绝不能指向真实数据

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import cloud_sync, db, routes_collect  # noqa: E402
from app.config import save_settings  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)

CLOUD = "https://cloud.test"
SECRET = "test-secret"
_RealClient = httpx.Client


def _png(color: str = "white") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 160), color).save(buf, format="PNG")
    return buf.getvalue()


class FakeCloud:
    """最小可用的云端收集箱同步接口。"""

    def __init__(self) -> None:
        self.subs: dict[int, dict] = {}
        self.files: dict[tuple[int, int], bytes] = {}
        self.acked: list[int] = []
        self.pushed: list[dict] = []
        self.revoked: list[str] = []
        self.downloads: list[tuple[int, int]] = []
        self.requests: list[str] = []
        self.revoke_status = 200
        self._next_sub = 100
        self._next_file = 1

    def add_submission(self, token: str, contents: list[bytes], **extra) -> tuple[int, list[int]]:
        sid = self._next_sub
        self._next_sub += 1
        fids = []
        for i, data in enumerate(contents):
            fid = self._next_file
            self._next_file += 1
            self.files[(sid, fid)] = data
            fids.append(fid)
        self.subs[sid] = {
            "id": sid,
            "token": token,
            "status": "pending",
            "files": [{"id": fid, "original_name": f"photo_{fid}.png"} for fid in fids],
            "student_name": "",
            "uploader_role": "parent",
            "uploader_name": "家长",
            "note": "",
            "direct_wrong": False,
            **extra,
        }
        return sid, fids

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(f"{request.method} {request.url.host}{path}")
        if request.headers.get("X-Sync-Secret") != SECRET:
            return httpx.Response(401, json={"detail": "bad secret"})
        if path == "/api/sync/ping":
            pending = sum(1 for s in self.subs.values() if s["status"] == "pending")
            return httpx.Response(200, json={"ok": True, "links_count": len(self.pushed), "pending_submissions": pending})
        if path == "/api/sync/links" and request.method == "POST":
            import json

            self.pushed.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})
        if path.startswith("/api/sync/links/") and path.endswith("/revoke"):
            self.revoked.append(path.split("/")[4])
            return httpx.Response(self.revoke_status, json={"ok": self.revoke_status < 400})
        if path == "/api/sync/submissions":
            after = int(request.url.params.get("after_id", 0))
            limit = int(request.url.params.get("limit", 50))
            pending = [s for s in sorted(self.subs.values(), key=lambda s: s["id"]) if s["status"] == "pending"]
            page = [s for s in pending if s["id"] > after][:limit]
            return httpx.Response(200, json={"items": page, "total_pending": len(pending)})
        if path.startswith("/api/sync/submissions/") and "/files/" in path:
            parts = path.split("/")
            sid, fid = int(parts[4]), int(parts[6])
            self.downloads.append((sid, fid))
            return httpx.Response(200, content=self.files[(sid, fid)])
        if path == "/api/sync/submissions/ack":
            import json

            ids = json.loads(request.content)["ids"]
            self.acked.extend(ids)
            for i in ids:
                self.subs[i]["status"] = "pulled"
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture()
def cloud(monkeypatch):
    fake = FakeCloud()
    transport = httpx.MockTransport(fake.handler)
    monkeypatch.setattr(httpx, "Client", lambda *a, **kw: _RealClient(*a, transport=transport, **kw))
    # main.py 导入时就启动了调度器；关掉自动拉取，避免后台线程与测试里的手动拉取抢同一批提交
    save_settings({"cloud_inbox": {"enabled": True, "base_url": CLOUD, "sync_secret": SECRET, "auto_pull": False}})
    routes_collect._h5_hits.clear()
    yield fake
    save_settings({"cloud_inbox": {"enabled": False, "base_url": "", "sync_secret": None, "auto_pull": True}})
    routes_collect._h5_hits.clear()


@pytest.fixture()
def cyc():
    for t in ("uploads", "pages", "question_cuts", "wrong_items", "collect_links", "deleted_cloud_tokens", "cycles", "students", "classes"):
        db.execute(f"DELETE FROM {t}")
    cid = client.post("/api/classes", json={"name": "七(2)"}).json()["id"]
    return client.post("/api/cycles", json={"class_id": cid}).json()


def _link(cyc: dict, **body) -> dict:
    r = client.post("/api/collect-links", json={"cycle_id": cyc["id"], **body})
    assert r.status_code == 200, r.text
    return r.json()


def _cloud_link(cyc: dict) -> dict:
    lk = _link(cyc, push_to_cloud=True)
    assert lk["is_cloud"] is True and lk["cloud_url"] == f"{CLOUD}/h5/{lk['token']}"
    return lk


def _pages(cyc: dict) -> list[dict]:
    return client.get(f"/api/cycles/{cyc['id']}/pages").json()


# ───────────── 拉取 ─────────────


def test_pull_ingests_and_is_idempotent(cloud, cyc):
    lk = _cloud_link(cyc)
    sid, fids = cloud.add_submission(lk["token"], [_png("white"), _png("yellow")], student_name="陈小宇")

    r = client.post("/api/cloud-inbox/pull", json={}).json()
    assert r["ok"] is True and r["pulled"] == 1 and r["pages"] == 2 and r["acked"] == 1
    assert cloud.acked == [sid]
    ext_ids = {u["external_id"] for u in db.q("SELECT external_id FROM uploads WHERE cycle_id=?", cyc["id"])}
    assert ext_ids == {f"cloud:{sid}:{fid}" for fid in fids}
    assert len(_pages(cyc)) == 2

    # 回执丢失：云端再次返回同一条提交，本机不重复入库、不重复下载，但会再次回执
    cloud.subs[sid]["status"] = "pending"
    downloads_before = len(cloud.downloads)
    r2 = client.post("/api/cloud-inbox/pull", json={}).json()
    assert r2["ok"] is True and r2["pulled"] == 0 and r2["pages"] == 0
    assert cloud.acked == [sid, sid]
    assert len(cloud.downloads) == downloads_before
    assert len(_pages(cyc)) == 2


def test_partial_failure_is_not_acked_and_retries_only_missing(cloud, cyc):
    lk = _cloud_link(cyc)
    sid, (good, bad) = cloud.add_submission(lk["token"], [_png("white"), b"not an image"])

    r = client.post("/api/cloud-inbox/pull", json={}).json()
    assert r["ok"] is False and r["acked"] == 0 and len(r["errors"]) == 1
    assert sid not in cloud.acked
    assert len(_pages(cyc)) == 1
    assert cloud_sync.get_status()["last_ok"] is False

    # 修好坏文件后重拉：只下载缺的那一个，补齐后回执
    cloud.files[(sid, bad)] = _png("blue")
    cloud.downloads.clear()
    r2 = client.post("/api/cloud-inbox/pull", json={}).json()
    assert r2["ok"] is True and cloud.acked == [sid]
    assert cloud.downloads == [(sid, bad)]
    assert len(_pages(cyc)) == 2


def test_submissions_of_locally_deleted_link_are_discarded(cloud, cyc):
    lk = _cloud_link(cyc)
    r = client.delete(f"/api/collect-links/{lk['id']}").json()
    assert r["ok"] is True and "warning" not in r
    assert cloud.revoked == [lk["token"]]
    assert db.q1("SELECT token FROM deleted_cloud_tokens WHERE token=?", lk["token"])

    sid, _ = cloud.add_submission(lk["token"], [_png()])
    res = client.post("/api/cloud-inbox/pull", json={}).json()
    assert res["ok"] is True and res["discarded"] == 1 and res["errors"] == []
    assert cloud.acked == [sid] and cloud.downloads == []
    assert cloud_sync.get_status()["last_ok"] is True

    # 下一轮不会再出现
    again = client.post("/api/cloud-inbox/pull", json={}).json()
    assert again["discarded"] == 0 and again["acked"] == 0


def test_deleting_cycle_remembers_cloud_tokens(cloud, cyc):
    lk = _cloud_link(cyc)
    r = client.delete(f"/api/cycles/{cyc['id']}").json()
    assert r["ok"] is True and "warnings" not in r
    assert cloud.revoked == [lk["token"]]
    assert db.q1("SELECT token FROM deleted_cloud_tokens WHERE token=?", lk["token"])


def test_unknown_token_is_skipped_not_failed(cloud, cyc):
    # 可能属于共用同一密钥的另一台电脑：不回执、不下载、不算失败
    sid, _ = cloud.add_submission("token-from-another-mac", [_png()])
    r = client.post("/api/cloud-inbox/pull", json={}).json()
    assert r["ok"] is True and r["skipped_unknown"] == 1 and r["errors"] == []
    assert cloud.acked == [] and cloud.downloads == []
    assert cloud.subs[sid]["status"] == "pending"
    assert cloud_sync.get_status()["last_ok"] is True


def test_locked_student_link_overrides_submitted_student(cloud, cyc):
    sid_a = client.post("/api/students", json={"class_id": cyc["class_id"], "name": "林悦"}).json()["id"]
    sid_b = client.post("/api/students", json={"class_id": cyc["class_id"], "name": "王若溪"}).json()["id"]
    lk = _link(cyc, student_id=sid_a, push_to_cloud=True)
    assert cloud.pushed[-1]["show_roster"] is False and cloud.pushed[-1]["roster"] == []

    cloud.add_submission(lk["token"], [_png()], student_name="王若溪", local_student_id=sid_b)
    assert client.post("/api/cloud-inbox/pull", json={}).json()["ok"] is True
    (page,) = _pages(cyc)
    assert page["student_id"] == sid_a


# ───────────── 吊销失败告警 ─────────────


def test_revoke_failure_is_reported_on_delete(cloud, cyc):
    lk = _cloud_link(cyc)
    cloud.revoke_status = 500
    r = client.delete(f"/api/collect-links/{lk['id']}").json()
    assert r["ok"] is True and "吊销失败" in r["warning"]
    # 本地仍记下 token，云端残留提交以后照样能被丢弃
    assert db.q1("SELECT token FROM deleted_cloud_tokens WHERE token=?", lk["token"])


def test_revoke_failure_is_reported_on_deactivate(cloud, cyc):
    lk = _cloud_link(cyc)
    save_settings({"cloud_inbox": {"sync_secret": "wrong-secret"}})
    r = client.patch(f"/api/collect-links/{lk['id']}", json={"active": False}).json()
    assert r["active"] is False and "401" in r["warning"]


def test_revoke_without_config_is_reported(cloud, cyc):
    lk = _cloud_link(cyc)
    save_settings({"cloud_inbox": {"base_url": ""}})
    r = client.delete(f"/api/collect-links/{lk['id']}").json()
    assert "未配置" in r["warning"]


# ───────────── 测试连通不泄露密钥 ─────────────


def test_connection_test_refuses_saved_secret_for_new_url(cloud):
    r = client.post("/api/cloud-inbox/test", json={"base_url": "https://evil.test"}).json()
    assert r["ok"] is False
    assert not any("evil.test" in q for q in cloud.requests)

    ok = client.post("/api/cloud-inbox/test", json={}).json()
    assert ok["ok"] is True


def test_settings_never_expose_sync_secret(cloud):
    s = client.get("/api/settings").json()
    assert SECRET not in str(s)
    assert s["cloud_inbox"]["sync_secret_set"] is True


# ───────────── 家长端上传 ─────────────


def _h5_upload(token: str, files: list[tuple[str, bytes]], **data):
    return client.post(
        f"/api/h5/{token}/uploads",
        files=[("files", (name, content, "image/png")) for name, content in files],
        data={"student_name": "陈小宇", "uploader_role": "parent", **data},
    )


def test_h5_upload_all_bad_files_returns_422(cloud, cyc):
    lk = _link(cyc)
    r = _h5_upload(lk["token"], [("a.png", b"garbage"), ("b.png", b"more garbage")])
    assert r.status_code == 422 and "无法识别" in r.json()["detail"]
    assert _pages(cyc) == []


def test_h5_upload_partial_failure_lists_bad_files(cloud, cyc):
    lk = _link(cyc)
    r = _h5_upload(lk["token"], [("good.png", _png()), ("bad.png", b"garbage")])
    body = r.json()
    assert r.status_code == 200 and body["ok"] is False and body["pages_count"] == 1
    assert [e["name"] for e in body["errors"]] == ["bad.png"]


def test_h5_upload_limits(cloud, cyc):
    lk = _link(cyc)
    too_many = [(f"{i}.png", _png()) for i in range(routes_collect._H5_MAX_FILES + 1)]
    assert _h5_upload(lk["token"], too_many).status_code == 400

    big = b"\0" * (routes_collect._H5_MAX_FILE_BYTES + 1)
    assert _h5_upload(lk["token"], [("big.png", big)]).status_code == 413

    assert _h5_upload(lk["token"], [("a.png", _png())], student_name="").status_code == 400


def test_h5_rejects_inactive_and_expired_links(cloud, cyc):
    lk = _link(cyc)
    client.patch(f"/api/collect-links/{lk['id']}", json={"active": False})
    assert client.get(f"/api/h5/{lk['token']}").status_code == 404

    lk2 = _link(cyc)
    db.update("collect_links", lk2["id"], {"expires_at": "2000-01-01T00:00:00+08:00"})
    assert client.get(f"/api/h5/{lk2['token']}").status_code == 410


def test_h5_info_rate_limit(cloud, cyc):
    lk = _link(cyc)
    for _ in range(routes_collect._H5_RATE_LIMIT):
        assert client.get(f"/api/h5/{lk['token']}").status_code == 200
    assert client.get(f"/api/h5/{lk['token']}").status_code == 429
