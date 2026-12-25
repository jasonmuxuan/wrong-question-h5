"""云端收集箱同步客户端：推送采集链接、撤销链接、幂等拉取家长提交的照片与信息。"""
from __future__ import annotations

import logging
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import UploadFile

from . import db
from .config import load_settings
from .routes_collect import _ingest_files, h5_roster

_log = logging.getLogger("wrong-question-h5.cloud_sync")
_pull_lock = threading.Lock()
_last_pull_state: dict[str, Any] = {
    "last_pull_at": "",
    "last_ok": None,
    "last_message": "",
    "last_pulled_count": 0,
    "last_pages_count": 0,
    "last_pending_remote": 0,
}
_last_auto_pull_ts = 0.0


class CloudSyncError(RuntimeError):
    pass


def _resolve_conf(base_url: str | None = None, sync_secret: str | None = None) -> tuple[str, str]:
    ci = (load_settings().get("cloud_inbox") or {})
    url = (base_url if base_url is not None else ci.get("base_url") or "").strip().rstrip("/")
    sec = (sync_secret if sync_secret is not None else ci.get("sync_secret") or "").strip()
    if not url:
        raise CloudSyncError("未配置云端收集箱地址（base_url）")
    if not sec:
        raise CloudSyncError("未配置云端同步密钥（sync_secret）")
    return url, sec


def _headers(secret: str) -> dict[str, str]:
    return {"X-Sync-Secret": secret}


def ping_cloud(base_url: str | None = None, sync_secret: str | None = None) -> dict:
    url, sec = _resolve_conf(base_url, sync_secret)
    try:
        with httpx.Client(timeout=12.0) as client:
            r = client.get(f"{url}/api/sync/ping", headers=_headers(sec))
    except httpx.HTTPError as exc:
        raise CloudSyncError(f"无法连接云端收集箱：{exc}") from exc
    if r.status_code == 401 or r.status_code == 403:
        raise CloudSyncError("同步密钥错误（云端返回 401/403）")
    if r.status_code >= 400:
        raise CloudSyncError(f"云端返回异常 ({r.status_code})：{r.text[:200]}")
    return r.json()


def push_link_to_cloud(lk: dict, cyc: dict, cls: dict) -> dict:
    url, sec = _resolve_conf()
    show_roster = bool(lk.get("show_roster")) and not lk.get("student_id")
    payload = {
        "token": lk["token"],
        "label": lk.get("label") or "",
        "class_name": cls.get("name") or "",
        "cycle_title": cyc.get("title") or "",
        "subject": cyc.get("subject") or "",
        "start_date": cyc.get("start_date") or "",
        "end_date": cyc.get("end_date") or "",
        "trigger_at": cyc.get("trigger_at") or "",
        "role_lock": lk.get("role") or "any",
        "student_lock_name": lk.get("student_name") or "",
        "show_roster": show_roster,
        "roster": h5_roster(cls["id"]) if show_roster else [],
        "expires_at": lk.get("expires_at") or "",
        "active": bool(lk.get("active", 1)),
        "local_cycle_id": int(cyc["id"]),
        "local_student_id": int(lk["student_id"]) if lk.get("student_id") else None,
    }
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.post(f"{url}/api/sync/links", headers=_headers(sec), json=payload)
    except httpx.HTTPError as exc:
        raise CloudSyncError(f"推送链接失败：{exc}") from exc
    if r.status_code >= 400:
        raise CloudSyncError(f"云端拒绝推送 ({r.status_code})：{r.text[:200]}")
    data = r.json()
    # 云端链接始终使用云端收集箱自身地址，避免误复用旧的本地穿透 public_base_url
    return {**data, "url": f"{url}/h5/{lk['token']}"}


def revoke_cloud_link(token: str) -> None:
    """吊销云端链接；未配置、网络失败或云端返回错误时抛 CloudSyncError，交由调用方给出警告。"""
    url, sec = _resolve_conf()
    try:
        with httpx.Client(timeout=10.0) as client:
            r = client.post(f"{url}/api/sync/links/{token}/revoke", headers=_headers(sec))
    except httpx.HTTPError as exc:
        raise CloudSyncError(f"无法连接云端收集箱：{exc}") from exc
    if r.status_code in (401, 403):
        raise CloudSyncError("同步密钥错误（云端返回 401/403），链接未吊销")
    if r.status_code >= 400:
        raise CloudSyncError(f"云端吊销失败 ({r.status_code})：{r.text[:200]}")


def get_status() -> dict:
    ci = load_settings().get("cloud_inbox") or {}
    return {
        "enabled": bool(ci.get("enabled")),
        "configured": bool((ci.get("base_url") or "").strip() and (ci.get("sync_secret") or "").strip()),
        "base_url": (ci.get("base_url") or "").strip().rstrip("/"),
        "auto_pull": bool(ci.get("auto_pull", True)),
        "pull_interval_sec": int(ci.get("pull_interval_sec") or 120),
        **_last_pull_state,
    }


def pull_pending_submissions(limit: int = 50) -> dict:
    if not _pull_lock.acquire(blocking=False):
        return {"ok": True, "skipped": True, "message": "正在拉取中，请稍候", "pulled": 0, "pages": 0}
    try:
        url, sec = _resolve_conf()
        acked_ids: list[int] = []
        pulled_count = 0
        pages_count = 0
        discarded_count = 0
        unknown_count = 0
        errors: list[str] = []
        total_pending = 0
        ack_succeeded = True
        after_id = 0

        with httpx.Client(timeout=30.0) as client:
            for _ in range(10):  # 最多连续翻 10 批，防止问题提交造成队头阻塞
                r = client.get(
                    f"{url}/api/sync/submissions",
                    params={"status": "pending", "limit": limit, "after_id": after_id},
                    headers=_headers(sec),
                )
                if r.status_code == 401 or r.status_code == 403:
                    raise CloudSyncError("同步密钥错误（云端返回 401/403）")
                if r.status_code >= 400:
                    raise CloudSyncError(f"拉取提交列表失败 ({r.status_code})：{r.text[:200]}")
                data = r.json()
                subs = data.get("items") or []
                if after_id == 0:
                    tp = data.get("total_pending")
                    total_pending = int(tp) if tp is not None else len(subs)
                if not subs:
                    break
                after_id = int(subs[-1]["id"])

                for sub in subs:
                    sid = int(sub["id"])
                    token = str(sub.get("token") or "")
                    lk = db.q1("SELECT * FROM collect_links WHERE token=?", token) if token else None
                    cyc = db.q1("SELECT * FROM cycles WHERE id=?", int(lk["cycle_id"])) if lk else None
                    if not lk or not cyc:
                        if token and db.q1("SELECT token FROM deleted_cloud_tokens WHERE token=?", token):
                            # 本机已删除该链接/周期：重试也无法入库，回执让云端不再返回，避免每轮都报“待重试”
                            acked_ids.append(sid)
                            discarded_count += 1
                            _log.warning("discard cloud submission %s: link deleted locally (token=%s…)", sid, token[:8])
                        else:
                            # 本机不认识的链接（可能属于共用同一密钥的另一台电脑）：不回执、不算失败
                            unknown_count += 1
                        continue

                    file_metas = sub.get("files") or []
                    if not file_metas:
                        acked_ids.append(sid)
                        continue

                    # 按文件生成唯一幂等键：避免多图提交共用 external_id 导致 UNIQUE 冲突与静默丢图
                    pending_metas = []
                    for fm in file_metas:
                        fid = int(fm["id"])
                        f_ext_id = f"cloud:{sid}:{fid}"
                        if not db.q1("SELECT id FROM uploads WHERE external_id=?", f_ext_id):
                            pending_metas.append((fm, f_ext_id))

                    if not pending_metas:
                        acked_ids.append(sid)
                        continue

                    tmp_files: list[Path] = []
                    opened_streams = []
                    upload_objs: list[UploadFile] = []
                    file_ext_ids: list[str] = []
                    try:
                        for fm, f_ext_id in pending_metas:
                            fid = int(fm["id"])
                            fname = Path(str(fm.get("original_name") or f"cloud_{sid}_{fid}.jpg")).name
                            ext = Path(fname).suffix.lower() or ".jpg"
                            with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tf:
                                tpath = Path(tf.name)
                                tmp_files.append(tpath)
                                with client.stream(
                                    "GET",
                                    f"{url}/api/sync/submissions/{sid}/files/{fid}",
                                    headers=_headers(sec),
                                ) as fr:
                                    if fr.status_code >= 400:
                                        raise CloudSyncError(f"下载文件 #{fid} 失败 ({fr.status_code})")
                                    for chunk in fr.iter_bytes(chunk_size=1 << 18):
                                        tf.write(chunk)
                            fh = open(tpath, "rb")
                            opened_streams.append(fh)
                            upload_objs.append(UploadFile(file=fh, filename=fname))
                            file_ext_ids.append(f_ext_id)

                        # 严格校验学生归属：专属链接一律以本地 lk 为准；否则校验学生属于当前班级
                        if lk and lk.get("student_id"):
                            student_id = int(lk["student_id"])
                            student_name = str(lk.get("student_name") or "")[:40]
                        else:
                            cand_sid = sub.get("local_student_id")
                            student_id = None
                            student_name = str(sub.get("student_name") or "")[:40]
                            if cand_sid:
                                st = db.q1(
                                    "SELECT id, name FROM students WHERE id=? AND class_id=?",
                                    int(cand_sid),
                                    int(cyc["class_id"]),
                                )
                                if st:
                                    student_id = int(st["id"])
                                    student_name = st["name"]

                        effective_role = (
                            lk["role"]
                            if lk and lk.get("role") in ("parent", "student", "teacher")
                            else str(sub.get("uploader_role") or "parent")
                        )
                        res = _ingest_files(
                            cyc=cyc,
                            files=upload_objs,
                            student_id=student_id,
                            student_name=student_name,
                            uploader_role=effective_role,
                            uploader_name=str(sub.get("uploader_name") or student_name or "家长")[:40],
                            note=str(sub.get("note") or "")[:300],
                            direct_wrong=bool(sub.get("direct_wrong")),
                            file_external_ids=file_ext_ids,
                            auto_create_student=False,
                        )
                        if res.get("errors"):
                            errors.append(f"提交 #{sid} 有 {len(res['errors'])} 个文件入库失败")
                        else:
                            acked_ids.append(sid)
                            if not res.get("deduplicated"):
                                pulled_count += 1
                                pages_count += len(res.get("pages") or [])
                    except Exception as exc:  # noqa: BLE001
                        _log.exception("failed to pull cloud submission %s", sid)
                        errors.append(f"提交 #{sid} 拉取失败：{exc}")
                    finally:
                        for fh in opened_streams:
                            try:
                                fh.close()
                            except Exception:
                                pass
                        for tf_path in tmp_files:
                            tf_path.unlink(missing_ok=True)

                if len(subs) < limit:
                    break

            if acked_ids:
                ar = client.post(
                    f"{url}/api/sync/submissions/ack",
                    headers=_headers(sec),
                    json={"ids": acked_ids},
                )
                if ar.status_code >= 400:
                    ack_succeeded = False
                    errors.append(f"确认回执失败 ({ar.status_code})")

        remaining = max(0, total_pending - (len(acked_ids) if ack_succeeded else 0))
        msg = (
            f"已从云端拉取 {pulled_count} 条提交（新增 {pages_count} 页）"
            if pulled_count > 0
            else "云端暂无新的家长提交"
        )
        if discarded_count and ack_succeeded:
            msg += f"；已丢弃 {discarded_count} 条（对应的本地链接或周期已删除）"
        if unknown_count:
            msg += f"；{unknown_count} 条属于本机没有的链接，已跳过"
        if errors:
            msg += f"；{len(errors)} 条待重试"
        _last_pull_state.update(
            {
                "last_pull_at": db.now(),
                "last_ok": len(errors) == 0,
                "last_message": msg,
                "last_pulled_count": pulled_count,
                "last_pages_count": pages_count,
                "last_pending_remote": remaining,
            }
        )
        return {
            "ok": len(errors) == 0,
            "pulled": pulled_count,
            "pages": pages_count,
            "acked": len(acked_ids) if ack_succeeded else 0,
            "discarded": discarded_count if ack_succeeded else 0,
            "skipped_unknown": unknown_count,
            "remaining": remaining,
            "errors": errors,
            "message": msg,
        }
    except Exception as exc:  # noqa: BLE001
        _last_pull_state.update(
            {
                "last_pull_at": db.now(),
                "last_ok": False,
                "last_message": str(exc),
            }
        )
        raise CloudSyncError(str(exc)) from exc
    finally:
        _pull_lock.release()


def maybe_auto_pull() -> bool:
    global _last_auto_pull_ts
    ci = load_settings().get("cloud_inbox") or {}
    if not ci.get("enabled") or not ci.get("auto_pull", True):
        return False
    if not (ci.get("base_url") or "").strip() or not (ci.get("sync_secret") or "").strip():
        return False
    interval = max(30, int(ci.get("pull_interval_sec") or 120))
    now = time.monotonic()
    if now - _last_auto_pull_ts < interval:
        return False
    try:
        res = pull_pending_submissions()
        if not res.get("skipped"):
            _last_auto_pull_ts = time.monotonic()
        return bool(res.get("pulled", 0) > 0)
    except Exception as exc:  # noqa: BLE001
        _last_auto_pull_ts = time.monotonic()
        _log.warning("auto pull cloud inbox failed: %s", exc)
        return False
