#!/usr/bin/env bash
# 给已部署的 sheetgate 绑定域名并开启 HTTPS（Let's Encrypt 免费证书，自动续期）
# 用法：sudo bash setup-https.sh 你的域名 [邮箱]
# 例：  sudo bash setup-https.sh sheet.example.com me@example.com
# 前提：域名已解析 A 记录到本服务器公网 IP；中国大陆地域服务器需先完成 ICP 备案
set -euo pipefail

DOMAIN="${1:-}"
EMAIL="${2:-}"
[ -n "${DOMAIN}" ] || { echo "用法: sudo bash setup-https.sh 你的域名 [邮箱]"; exit 1; }
[ "$(id -u)" = "0" ] || { echo "请用 root 运行：sudo bash setup-https.sh 你的域名 [邮箱]"; exit 1; }

export DEBIAN_FRONTEND=noninteractive
echo "[https] 安装 certbot …"
apt-get update -y
apt-get install -y certbot python3-certbot-nginx

CONF=/etc/nginx/sites-available/sheetgate
[ -f "${CONF}" ] || { echo "未找到 ${CONF}，请先运行 deploy.sh 完成部署"; exit 1; }

echo "[https] 将 Nginx 站点 server_name 设为 ${DOMAIN} …"
sed -i -E "s/^([[:space:]]*)server_name .*;/\1server_name ${DOMAIN};/" "${CONF}"
nginx -t && systemctl reload nginx

echo "[https] 申请证书并自动改写 Nginx 配置（开启 443 + 跳转 HTTPS）…"
if [ -n "${EMAIL}" ]; then
  certbot --nginx -d "${DOMAIN}" --non-interactive --agree-tos -m "${EMAIL}" --redirect
else
  certbot --nginx -d "${DOMAIN}" --non-interactive --agree-tos --register-unsafely-without-email --redirect
fi

echo
echo "=================================================================="
echo " HTTPS 已启用： https://${DOMAIN}/"
echo " 证书会自动续期（systemd timer: certbot.timer）。"
echo " 现在也可以用 https://${DOMAIN}/ 访问，会话 Cookie 会自动带 Secure。"
echo "=================================================================="
