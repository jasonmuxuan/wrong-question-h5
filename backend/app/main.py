"""FastAPI 应用入口、SPA 静态挂载与生命周期初始化。"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from . import db, jobs, scheduler, workqueue
from .config import FRONTEND_DIST, VERSION
from .routes_books import router as books_router
from .routes_cloud import router as cloud_router
from .routes_collect import router as collect_router
from .routes_graph import router as graph_router
from .routes_handouts import router as handouts_router
from .routes_mcp import router as mcp_router
from .routes_qcards import router as qcards_router
from .routes_queue import router as queue_router
from .routes_students import router as students_router
from .routes_system import router as system_router
from .routes_wrong import router as wrong_router

db.init()
workqueue.recover()
jobs.resume_on_startup()
scheduler.start_scheduler()

app = FastAPI(title="错题周集与举一反三排版工作台", version=VERSION)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)
for r in (system_router, collect_router, cloud_router, students_router, queue_router, wrong_router, graph_router, books_router, handouts_router, qcards_router, mcp_router):
    app.include_router(r)


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "接口不存在")
    if not FRONTEND_DIST.exists():
        return {
            "message": "后端已启动（错题周集与举一反三工作台）。前端请先构建或运行 npm run dev。",
            "docs": "/docs",
        }
    f = (FRONTEND_DIST / path).resolve()
    if path and f.is_file() and f.is_relative_to(FRONTEND_DIST.resolve()):
        return FileResponse(f)
    return FileResponse(FRONTEND_DIST / "index.html")
