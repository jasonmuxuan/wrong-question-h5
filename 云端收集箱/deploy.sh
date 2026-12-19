#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v docker >/dev/null 2>&1; then
  echo "未检测到 Docker，请先安装 Docker 和 Docker Compose。"
  exit 1
fi

if [ ! -f .env ]; then
  if [ -z "${DOMAIN:-}" ]; then
    read -rp "请输入已解析到本服务器的域名（如 cuoti.example.com）： " DOMAIN
  fi
  if [ -z "$DOMAIN" ]; then
    echo "域名不能为空。"
    exit 1
  fi
  SECRET="$(python3 - <<'PY' 2>/dev/null || openssl rand -hex 24
import secrets
print(secrets.token_urlsafe(32))
PY
)"
  cat > .env <<EOF
DOMAIN=${DOMAIN}
SYNC_SECRET=${SECRET}
MAX_FILE_MB=15
MAX_FILES_PER_UPLOAD=12
RATE_LIMIT_PER_MIN=30
RETAIN_PULLED_DAYS=7
EOF
  chmod 600 .env
  echo "已生成 .env 文件（请妥善保存以下同步密钥，填入本地错题星航「引擎定时 -> 云端家长收集箱」）："
  echo "  云端地址：https://${DOMAIN}"
  echo "  同步密钥：${SECRET}"
fi

docker compose up -d --build
echo ""
echo "部署完成！健康检查："
docker compose ps
