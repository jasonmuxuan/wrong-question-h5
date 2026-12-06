"""命令行启动入口：`python -m app [--lan] [--port 8770]`。"""
from __future__ import annotations

import argparse
import os

import uvicorn

from . import config


def main() -> None:
    p = argparse.ArgumentParser(description="错题周集与举一反三排版工作台")
    p.add_argument("--lan", action="store_true", help="允许局域网/公网反向代理访问 (0.0.0.0)")
    p.add_argument("--port", type=int, default=config.PORT)
    args = p.parse_args()
    if args.lan:
        os.environ["WQH_LAN"] = "1"
        config.LAN_ENABLED = True
    config.PORT = args.port
    host = "0.0.0.0" if (args.lan or config.LAN_ENABLED) else "127.0.0.1"
    uvicorn.run("app.main:app", host=host, port=args.port)


if __name__ == "__main__":
    main()
