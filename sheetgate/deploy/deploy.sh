#!/usr/bin/env bash
# 表格授权下载系统（sheetgate）一键部署脚本
# 适用系统：Ubuntu 22.04 / 24.04（Debian 12 亦可），以 root 身份运行
# 用法：把整个 sheetgate 文件夹上传到服务器后执行
#       cd sheetgate/deploy && sudo bash deploy.sh
#
# 脚本会：
#   1. 安装 python3 / python3-venv / nginx
#   2. 把程序同步到 /opt/sheetgate（保留已有 data 数据）
#   3. 创建虚拟环境并安装依赖 openpyxl（走腾讯云 PyPI 镜像）
#   4. 注册并启动 systemd 服务 sheetgate（监听 127.0.0.1:8000，开机自启、崩溃自动重启）
#   5. 配置 Nginx 反向代理（80 端口 → 127.0.0.1:8000）
#   6. 自检并打印访问地址
set -euo pipefail

APP_DIR="/opt/sheetgate"
DATA_DIR="${APP_DIR}/data"
SERVICE_USER="sheetgate"
PORT="8000"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log() { echo -e "\033[1;32m[deploy]\033[0m $*"; }
die() { echo -e "\033[1;31m[deploy]\033[0m $*" >&2; exit 1; }

[ "$(id -u)" = "0" ] || die "请用 root 运行：sudo bash deploy.sh"
[ -f "${SRC_DIR}/app.py" ] || die "找不到 app.py，请确认在 sheetgate/deploy 目录下执行本脚本"

export DEBIAN_FRONTEND=noninteractive
log "1/6 安装系统依赖（python3 / venv / nginx / rsync）…"
apt-get update -y
apt-get install -y python3 python3-venv python3-pip nginx rsync ca-certificates curl

log "2/6 创建运行用户与程序目录 ${APP_DIR} …"
id -u "${SERVICE_USER}" >/dev/null 2>&1 || \
  useradd --system --home-dir "${APP_DIR}" --shell /usr/sbin/nologin "${SERVICE_USER}"
mkdir -p "${APP_DIR}" "${DATA_DIR}"
# 同步程序文件；data 目录不参与同步，服务器上的数据不会被覆盖
rsync -a --delete \
  --exclude 'data' --exclude 'tests' --exclude 'deploy' --exclude '__pycache__' \
  --exclude '.tmp*' --exclude '.e2e*' --exclude '.git' \
  "${SRC_DIR}/" "${APP_DIR}/"

log "3/6 安装 Python 依赖（openpyxl）…"
[ -x "${APP_DIR}/.venv/bin/python" ] || python3 -m venv "${APP_DIR}/.venv"
"${APP_DIR}/.venv/bin/pip" install --upgrade pip -i https://mirrors.cloud.tencent.com/pypi/simple >/dev/null 2>&1 || \
  "${APP_DIR}/.venv/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
"${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/requirements.txt" -i https://mirrors.cloud.tencent.com/pypi/simple || \
  "${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/requirements.txt"
chown -R "${SERVICE_USER}:${SERVICE_USER}" "${APP_DIR}"

log "4/6 写入并启动 systemd 服务 sheetgate.service …"
cat > /etc/systemd/system/sheetgate.service <<EOF
[Unit]
Description=SheetGate 表格授权下载系统
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
Environment=HOST=127.0.0.1
Environment=PORT=${PORT}
Environment=DATA_DIR=${DATA_DIR}
Environment=PYTHONUNBUFFERED=1
ExecStart=${APP_DIR}/.venv/bin/python app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable sheetgate >/dev/null 2>&1
systemctl restart sheetgate

log "5/6 配置 Nginx 反向代理（80 端口 → 127.0.0.1:${PORT}）…"
cat > /etc/nginx/sites-available/sheetgate <<'EOF'
server {
    listen 80;
    listen [::]:80;
    server_name _;

    # 上传/保存在线表格快照可能较大（程序上限约 53MB）
    client_max_body_size 64m;
    proxy_read_timeout 180s;
    proxy_send_timeout 180s;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
EOF
rm -f /etc/nginx/sites-enabled/default
ln -sf /etc/nginx/sites-available/sheetgate /etc/nginx/sites-enabled/sheetgate
nginx -t
systemctl enable nginx >/dev/null 2>&1
systemctl reload nginx || systemctl restart nginx

log "6/6 检查服务状态…"
sleep 2
if systemctl is-active --quiet sheetgate && curl -fsS http://127.0.0.1/api/health >/dev/null; then
  IP="$(curl -fsS --max-time 3 http://metadata.tencentyun.com/latest/meta-data/public-ipv4 2>/dev/null || true)"
  echo
  echo "=================================================================="
  echo " 部署完成！浏览器打开： http://${IP:-<服务器公网IP>}/"
  echo " 首次访问请立即完成「初始化系统」，创建管理员账号。"
  echo ""
  echo " 常用命令："
  echo "   查看日志： journalctl -u sheetgate -f"
  echo "   重启服务： systemctl restart sheetgate"
  echo "   数据备份： ${DATA_DIR}/app.db（复制该文件即可，建议定期备份）"
  echo "=================================================================="
else
  die "服务未正常启动，请查看： journalctl -u sheetgate -n 50 --no-pager"
fi
