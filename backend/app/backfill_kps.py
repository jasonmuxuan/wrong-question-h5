"""为已有错题补建知识星云关联。

默认只试运行并打印清单；加 --apply 才会先备份数据库再写入。重复执行不会产生重复数据。
    python -m app.backfill_kps [--apply]
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime

from . import db, kpgraph
from .config import DB_PATH


def plan() -> list[dict]:
    out = []
    ready = db.q1("SELECT 1 x FROM sqlite_master WHERE name='wrong_item_kps'")
    done = {r["wrong_item_id"] for r in db.q("SELECT DISTINCT wrong_item_id FROM wrong_item_kps")} if ready else set()
    for w in db.q("SELECT * FROM wrong_items ORDER BY id"):
        kps = [str(k) for k in (w.get("knowledge_points") or [])]
        course = kpgraph.detect_course(kpgraph._stage(w), kps, w.get("subject") or "")
        refs = kpgraph.locate_all(course, kps) if course else []
        out.append({"id": w["id"], "from": w.get("subject"), "course": course, "kps": kps, "refs": refs, "skip": w["id"] in done})
    return out


def main(apply: bool) -> None:
    rows = plan()
    for r in rows:
        state = "已有关联，跳过" if r["skip"] else (f"{len(r['refs'])}/{len(r['kps'])} 个知识点" if r["refs"] else "对不上知识点树，待人工处理")
        print(f"错题 {r['id']}：{r['from']} → {r['course']}，{state}")
    todo = [r for r in rows if r["refs"] and not r["skip"]]
    print(f"合计 {len(rows)} 道，将写入 {len(todo)} 道、{sum(len(r['refs']) for r in todo)} 条，跨学科 0 条")
    if not apply:
        print("这是试运行，没有改动数据。确认后加 --apply 写入。")
        return
    if todo:
        bak = DB_PATH.with_name(f"app.db.bak-{datetime.now():%Y%m%d-%H%M%S}")
        with sqlite3.connect(bak) as dst:
            db.conn().backup(dst)
        print(f"已备份到 {bak}")
        db.init()
        for r in todo:
            kpgraph.sync_item(r["id"], source="backfill")
        print(f"已写入，当前共 {db.q1('SELECT COUNT(*) n FROM wrong_item_kps')['n']} 条关联")


if __name__ == "__main__":
    main("--apply" in sys.argv[1:])
