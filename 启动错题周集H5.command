#!/bin/bash
cd "$(dirname "$0")/backend" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.gemini/antigravity-cli/bin:$HOME/.codex/bin:$PATH"

# 若 8770 端口已有旧服务端实例，先安全停止再重启，保证前后端代码最新
OLD_PIDS=$(lsof -sTCP:LISTEN -ti :8770 2>/dev/null)
if [ -n "$OLD_PIDS" ]; then
  echo "检测到旧服务进程 ($OLD_PIDS)，正在重启..."
  kill $OLD_PIDS 2>/dev/null || true
  sleep 1
fi

echo "正在启动【错题周集 H5 · 切题选错与举一反三工作台】(http://127.0.0.1:8770)..."
(sleep 1.5 && open "http://127.0.0.1:8770") &
.venv/bin/python -m app --lan --port 8770
