#!/usr/bin/env python3
"""错题星航云端收集箱 · 多租户教师密钥管理 CLI（仅限管理员在服务器本机执行，不暴露 Web 管理接口）。

用法示例：
  python3 manage_teachers.py list
  python3 manage_teachers.py add "张老师" --base-url https://cuoti.opopai.com
  python3 manage_teachers.py rotate t_xxxxxxxx --base-url https://cuoti.opopai.com
  python3 manage_teachers.py disable t_xxxxxxxx
  python3 manage_teachers.py enable t_xxxxxxxx
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data")).resolve()
DB_PATH = DATA_DIR / "inbox.db"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _mask(raw: str) -> str:
    return f"{raw[:4]}…{raw[-3:]}" if len(raw) > 8 else "••••"


def _share_code(base_url: str, secret: str, name: str) -> str:
    payload = {"u": base_url.rstrip("/"), "s": secret, "n": name}
    raw = base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
    return f"WQHINBOX:{raw}"


def _conn() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise SystemExit(f"数据库不存在：{DB_PATH}（请先启动一次 app.py 初始化数据库）")
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    return c


def cmd_list(_args: argparse.Namespace) -> None:
    c = _conn()
    cols = {r["name"] for r in c.execute("PRAGMA table_info(teachers)").fetchall()}
    inv_col = "t.invite_code" if "invite_code" in cols else "'' AS invite_code"
    rows = c.execute(
        f"""SELECT t.*, {inv_col},
                  (SELECT COUNT(*) FROM links l WHERE l.teacher_id=t.id AND l.active=1) AS active_links,
                  (SELECT COUNT(*) FROM submissions s WHERE s.teacher_id=t.id AND s.status='pending') AS pending_cnt,
                  (SELECT COUNT(*) FROM submissions s WHERE s.teacher_id=t.id AND s.status='pulled') AS pulled_cnt
           FROM teachers t ORDER BY t.created_at ASC"""
    ).fetchall()
    if not rows:
        print("暂无教师账号。")
        return
    print(f"{'ID':<12} {'名称':<10} {'状态':<5} {'密钥':<10} {'链接':<5} {'待拉':<5} {'已拉':<5} {'邀请码':<14} {'最近活跃'}")
    print("-" * 96)
    for r in rows:
        st = "启用" if r["active"] else "停用"
        print(
            f"{r['id']:<12} {r['name']:<10} {st:<5} {r['secret_prefix']:<10} "
            f"{r['active_links']:<5} {r['pending_cnt']:<5} {r['pulled_cnt']:<5} {(r['invite_code'] or '-'):<14} {r['last_seen_at'] or '-'}"
        )


def _gen_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    p1 = "".join(secrets.choice(alphabet) for _ in range(4))
    p2 = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"WQH-{p1}-{p2}"


def cmd_invites(_args: argparse.Namespace) -> None:
    c = _conn()
    rows = c.execute("SELECT * FROM invite_codes ORDER BY created_at DESC").fetchall()
    if not rows:
        print("暂无邀请码。")
        return
    print(f"{'邀请码':<16} {'状态':<5} {'已用/上限':<10} {'备注':<16} {'过期时间'}")
    print("-" * 76)
    for r in rows:
        st = "启用" if r["active"] else "停用"
        print(f"{r['code']:<16} {st:<5} {r['used_count']}/{r['max_uses']:<7} {(r['label'] or '-'):<16} {r['expires_at'] or '永久'}")


def cmd_gen_invite(args: argparse.Namespace) -> None:
    c = _conn()
    exp = ""
    if args.days and args.days > 0:
        exp = (datetime.now().astimezone() + timedelta(days=args.days)).isoformat(timespec="seconds")
    created = []
    for i in range(max(1, args.count)):
        code = (args.code.strip().upper() if (args.code and i == 0) else _gen_code())
        c.execute(
            """INSERT INTO invite_codes(code, label, max_uses, used_count, max_links, max_pending, active, expires_at, created_at)
               VALUES (?,?,?,0,?,?,1,?,?)""",
            (code, args.label.strip()[:40], max(1, args.max_uses), args.max_links, args.max_pending, exp, _now()),
        )
        created.append(code)
    c.commit()
    print(f"已生成 {len(created)} 个邀请码（每码可用 {args.max_uses} 次，有效期：{exp or '永久'}）：")
    for code in created:
        print(f"  {code}")


def cmd_revoke_invite(args: argparse.Namespace) -> None:
    c = _conn()
    code = args.code.strip().upper()
    cur = c.execute("UPDATE invite_codes SET active=0 WHERE code=?", (code,))
    c.commit()
    if cur.rowcount == 0:
        raise SystemExit(f"未找到邀请码：{code}")
    print(f"已停用邀请码：{code}")


def cmd_add(args: argparse.Namespace) -> None:
    c = _conn()
    tid = f"t_{secrets.token_hex(4)}"
    raw_secret = secrets.token_urlsafe(32)
    c.execute(
        """INSERT INTO teachers(id, name, secret_hash, secret_prefix, active, max_links, max_pending, created_at)
           VALUES (?,?,?,?,1,?,?,?)""",
        (tid, args.name.strip()[:40], _hash(raw_secret), _mask(raw_secret), args.max_links, args.max_pending, _now()),
    )
    c.commit()
    print(f"已创建教师账号：{args.name}（ID: {tid}）")
    print(f"独立密钥（仅显示一次）：{raw_secret}")
    if args.base_url:
        print("")
        print("发给对方粘贴到「引擎定时 → 云端家长收集箱」的一键接入码：")
        print(_share_code(args.base_url, raw_secret, args.name.strip()[:40]))


def cmd_rotate(args: argparse.Namespace) -> None:
    c = _conn()
    row = c.execute("SELECT id, name FROM teachers WHERE id=?", (args.teacher_id,)).fetchone()
    if not row:
        raise SystemExit(f"未找到教师 ID：{args.teacher_id}")
    raw_secret = secrets.token_urlsafe(32)
    c.execute(
        "UPDATE teachers SET secret_hash=?, secret_prefix=? WHERE id=?",
        (_hash(raw_secret), _mask(raw_secret), args.teacher_id),
    )
    c.commit()
    print(f"已轮换密钥：{row['name']}（ID: {row['id']}）——旧密钥已立即失效")
    print(f"新密钥（仅显示一次）：{raw_secret}")
    if args.base_url:
        print("")
        print("新的一键接入码：")
        print(_share_code(args.base_url, raw_secret, row["name"]))


def cmd_set_active(teacher_id: str, active: int) -> None:
    c = _conn()
    cur = c.execute("UPDATE teachers SET active=? WHERE id=?", (active, teacher_id))
    c.commit()
    if cur.rowcount == 0:
        raise SystemExit(f"未找到教师 ID：{teacher_id}")
    print(f"已{'启用' if active else '停用'}教师账号：{teacher_id}")


def main() -> None:
    p = argparse.ArgumentParser(description="错题星航云端收集箱多租户管理")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_list = sub.add_parser("list", help="列出全部教师账号与用量")
    sp_list.set_defaults(func=cmd_list)

    sp_add = sub.add_parser("add", help="新增一名教师并生成独立密钥/接入码")
    sp_add.add_argument("name", help="教师备注名（如 张老师）")
    sp_add.add_argument("--base-url", default=os.environ.get("PUBLIC_BASE_URL", "https://cuoti.opopai.com"))
    sp_add.add_argument("--max-links", type=int, default=200)
    sp_add.add_argument("--max-pending", type=int, default=500)
    sp_add.set_defaults(func=cmd_add)

    sp_rot = sub.add_parser("rotate", help="轮换某老师密钥")
    sp_rot.add_argument("teacher_id", help="教师 ID")
    sp_rot.add_argument("--base-url", default=os.environ.get("PUBLIC_BASE_URL", "https://cuoti.opopai.com"))
    sp_rot.set_defaults(func=cmd_rotate)

    sp_dis = sub.add_parser("disable", help="停用某老师（立即可阻断其拉取与新提交）")
    sp_dis.add_argument("teacher_id")
    sp_dis.set_defaults(func=lambda a: cmd_set_active(a.teacher_id, 0))

    sp_en = sub.add_parser("enable", help="重新启用某老师")
    sp_en.add_argument("teacher_id")
    sp_en.set_defaults(func=lambda a: cmd_set_active(a.teacher_id, 1))

    sp_inv = sub.add_parser("invites", help="列出全部邀请码与使用进度")
    sp_inv.set_defaults(func=cmd_invites)

    sp_gen = sub.add_parser("gen-invite", help="生成邀请码（支持一次性/多人通用/批量）")
    sp_gen.add_argument("label", nargs="?", default="", help="用途备注（如 合作老师试用）")
    sp_gen.add_argument("--code", default="", help="自定义邀请码（仅单个生效）")
    sp_gen.add_argument("--count", type=int, default=1, help="批量生成个数")
    sp_gen.add_argument("--max-uses", type=int, default=1, help="每个邀请码最多可开通人数")
    sp_gen.add_argument("--days", type=int, default=30, help="有效天数（0 为永久）")
    sp_gen.add_argument("--max-links", type=int, default=200)
    sp_gen.add_argument("--max-pending", type=int, default=500)
    sp_gen.set_defaults(func=cmd_gen_invite)

    sp_rev = sub.add_parser("revoke-invite", help="停用/作废某个邀请码")
    sp_rev.add_argument("code")
    sp_rev.set_defaults(func=cmd_revoke_invite)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
