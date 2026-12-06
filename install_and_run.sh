#!/usr/bin/env bash
set -euo pipefail

# 错题星航工作台（wrong-question-h5）macOS 一键安装、更新、接入 WorkBuddy MCP 并启动脚本
# 用法：curl -fsSL https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.sh | bash

REPO_URL="${WQH_REPO_URL:-https://github.com/jasonmuxuan/wrong-question-h5.git}"
INSTALL_DIR="${WQH_INSTALL_DIR:-$HOME/wrong-question-h5}"
PORT="${WQH_PORT:-8770}"
WITH_MINERU="${WQH_WITH_MINERU:-0}"

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

echo "==> [1/4] 检查 uv 运行时..."
if ! command -v uv >/dev/null 2>&1; then
  echo "    未检测到 uv，正在自动安装..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

echo "==> [2/4] 拉取或更新项目到 $INSTALL_DIR ..."
if [ -d "$INSTALL_DIR/.git" ]; then
  git -C "$INSTALL_DIR" pull --ff-only || true
else
  git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
fi

echo "==> [3/4] 准备 Python 3.12 虚拟环境与依赖..."
cd "$INSTALL_DIR/backend"
uv python install 3.12
uv sync --no-dev
if [ "$WITH_MINERU" = "1" ] && [ "$(uname -m)" = "arm64" ]; then
  echo "    正在追加安装离线 MinerU（Apple Silicon）..."
  uv pip install "mineru>=4.3.0"
fi

echo "==> [4/4] 自动接入 WorkBuddy MCP 并启动服务 (http://127.0.0.1:${PORT})..."
PY_BIN="$INSTALL_DIR/backend/.venv/bin/python"
BACKEND_DIR="$INSTALL_DIR/backend"
DATA_DIR="${WQH_DATA_DIR:-$INSTALL_DIR/data}"
mkdir -p "$DATA_DIR"

if [ -d "$HOME/.workbuddy" ] || [ -d "/Applications/WorkBuddy.app" ]; then
  mkdir -p "$HOME/.workbuddy"
  "$PY_BIN" - "$HOME/.workbuddy/mcp.json" "$PY_BIN" "$BACKEND_DIR" "$DATA_DIR" <<'PYEOF'
import json, sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
py_bin, backend_dir, data_dir = sys.argv[2], sys.argv[3], sys.argv[4]
data = {"mcpServers": {}}
if cfg_path.exists():
    try:
        loaded = json.loads(cfg_path.read_text("utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except Exception:
        pass
data.setdefault("mcpServers", {})
data["mcpServers"]["wrong-question-h5"] = {
    "command": py_bin,
    "args": ["-m", "app.mcp_server"],
    "env": {
        "PYTHONPATH": backend_dir,
        "WQH_DATA_DIR": data_dir,
    },
}
cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"    已写入 WorkBuddy MCP 配置: {cfg_path}")
PYEOF
fi

OLD_PIDS=$(lsof -sTCP:LISTEN -ti :"$PORT" 2>/dev/null || true)
if [ -n "$OLD_PIDS" ]; then
  kill $OLD_PIDS 2>/dev/null || true
  sleep 1
fi

(sleep 1.8 && open "http://127.0.0.1:${PORT}/handouts") &
exec "$PY_BIN" -m app --lan --port "$PORT"
