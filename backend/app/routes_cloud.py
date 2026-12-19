"""云端收集箱管理与同步路由。"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException

from . import cloud_sync, db
from .config import load_settings
from .routes_collect import _is_link_expired, _link_out

router = APIRouter(prefix="/api/cloud-inbox")


@router.get("/status")
def cloud_status():
    return cloud_sync.get_status()


@router.post("/test")
def cloud_test(body: dict = Body(default={})):
    try:
        raw_url = (body.get("base_url") or "").strip().rstrip("/")
        raw_secret = body.get("sync_secret")
        if raw_secret == "":
            raw_secret = None
        saved_url = ((load_settings().get("cloud_inbox") or {}).get("base_url") or "").strip().rstrip("/")
        if raw_url and not (raw_url.lower().startswith("http://") or raw_url.lower().startswith("https://")):
            return {"ok": False, "message": "云端地址必须以 http:// 或 https:// 开头"}
        # 防 SSRF / 密钥泄露：测试地址与已保存地址不一致时，禁止回退携带已保存的真实 sync_secret
        if raw_url and raw_url != saved_url and not raw_secret:
            return {"ok": False, "message": "已修改云端地址，请同时输入该地址对应的同步密钥后再测试"}
        info = cloud_sync.ping_cloud(base_url=raw_url or None, sync_secret=raw_secret)
        tname = f"（{info.get('teacher_name')}）" if info.get("teacher_name") else ""
        return {
            "ok": True,
            "message": f"连接成功{tname}！已注册 {info.get('links_count', 0)} 条链接，待拉取 {info.get('pending_submissions', 0)} 条提交",
            "info": info,
        }
    except cloud_sync.CloudSyncError as exc:
        return {"ok": False, "message": str(exc)}


@router.post("/apply-code")
def cloud_apply_code(body: dict = Body(default={})):
    """解析管理员发放的一键接入码（WQHINBOX:...），自动保存并测试连通。"""
    import base64
    import json

    from .config import public_settings, save_settings

    raw = str(body.get("code") or "").strip()
    if not raw.startswith("WQHINBOX:"):
        raise HTTPException(400, "接入码格式错误，请粘贴以 WQHINBOX: 开头的完整口令")
    b64 = raw[len("WQHINBOX:") :].strip()
    try:
        payload = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
        base_url = str(payload.get("u") or "").strip().rstrip("/")
        secret = str(payload.get("s") or "").strip()
    except Exception as exc:
        raise HTTPException(400, "接入码解析失败，请确认粘贴完整") from exc
    if not (base_url.lower().startswith("http://") or base_url.lower().startswith("https://")) or not secret:
        raise HTTPException(400, "接入码内容不完整或协议非法")
    try:
        info = cloud_sync.ping_cloud(base_url=base_url, sync_secret=secret)
    except cloud_sync.CloudSyncError as exc:
        raise HTTPException(502, f"接入失败：{exc}") from exc
    saved = save_settings(
        {
            "cloud_inbox": {
                "enabled": True,
                "base_url": base_url,
                "sync_secret": secret,
                "auto_pull": True,
            }
        }
    )
    tname = str(info.get("teacher_name") or payload.get("n") or "")
    return {
        "ok": True,
        "teacher_name": tname,
        "message": f"接入成功{f'（{tname}）' if tname else ''}！现在可直接生成云端 HTTPS 家长链接。",
        "settings": public_settings(saved),
        "info": info,
    }


@router.post("/register-invite")
def cloud_register_invite(body: dict = Body(default={})):
    """老师输入「姓名 + 邀请码」自助开通独立云端账号并自动绑定到本机。"""
    import httpx

    from .config import public_settings, save_settings

    name = str(body.get("name") or "").strip()[:40]
    invite_code = str(body.get("invite_code") or "").strip().upper()
    phone = str(body.get("phone") or "").strip()[:20]
    default_url = ((load_settings().get("cloud_inbox") or {}).get("base_url") or "").strip().rstrip("/") or "https://cuoti.opopai.com"
    base_url = str(body.get("base_url") or "").strip().rstrip("/") or default_url

    if not name:
        raise HTTPException(400, "请输入老师姓名")
    if not invite_code:
        raise HTTPException(400, "请输入邀请码")
    if not (base_url.lower().startswith("http://") or base_url.lower().startswith("https://")):
        raise HTTPException(400, "云端地址必须以 http:// 或 https:// 开头")

    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.post(
                f"{base_url}/api/auth/redeem-invite",
                json={"name": name, "invite_code": invite_code, "phone": phone},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"无法连接云端收集箱：{exc}") from exc

    if r.status_code >= 400:
        try:
            detail = r.json().get("detail") or r.text[:160]
        except Exception:
            detail = r.text[:160]
        raise HTTPException(r.status_code if r.status_code in (400, 404, 409, 410, 429) else 502, str(detail))

    data = r.json()
    secret = str(data.get("sync_secret") or "").strip()
    if not secret:
        raise HTTPException(502, "云端未返回有效密钥")

    saved = save_settings(
        {
            "cloud_inbox": {
                "enabled": True,
                "base_url": base_url,
                "sync_secret": secret,
                "auto_pull": True,
            }
        }
    )
    tname = str(data.get("teacher_name") or name)
    return {
        "ok": True,
        "teacher_id": data.get("teacher_id"),
        "teacher_name": tname,
        "message": f"开通成功（{tname}）！现在可直接生成云端 HTTPS 家长链接。",
        "settings": public_settings(saved),
    }


@router.post("/pull")
def cloud_pull(body: dict = Body(default={})):
    limit = max(1, min(100, int(body.get("limit") or 50)))
    try:
        return cloud_sync.pull_pending_submissions(limit=limit)
    except cloud_sync.CloudSyncError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/links/{lid}/push")
def cloud_push_link(lid: int):
    lk = db.q1("SELECT * FROM collect_links WHERE id=?", lid)
    if not lk:
        raise HTTPException(404, "采集链接不存在")
    if _is_link_expired(lk.get("expires_at")):
        raise HTTPException(410, "该链接已过期，请新建有效链接后再推送云端")
    cyc = db.q1("SELECT * FROM cycles WHERE id=?", lk["cycle_id"])
    cls = db.q1("SELECT * FROM classes WHERE id=?", lk["class_id"])
    if not cyc or not cls:
        raise HTTPException(400, "链接关联的班级或周期不存在")
    try:
        pushed = cloud_sync.push_link_to_cloud(lk, cyc, cls)
    except cloud_sync.CloudSyncError as exc:
        raise HTTPException(502, str(exc)) from exc
    db.update("collect_links", lid, {"is_cloud": 1, "cloud_url": pushed["url"], "active": 1})
    return _link_out(db.q1("SELECT * FROM collect_links WHERE id=?", lid))

