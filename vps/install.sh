#!/usr/bin/env bash
# 在 VPS 上一键部署：会员后端 + 节点同步（每 2 分钟把过期用户的 UUID 从 Xray 剔除）
# 用法: sudo ADMIN_TOKEN=你的密钥 XRAY_CONFIG=/usr/local/etc/xray/config.json INBOUND_TAG=vless-in bash install.sh
set -euo pipefail

ADMIN_TOKEN="${ADMIN_TOKEN:?需要 ADMIN_TOKEN}"
XRAY_CONFIG="${XRAY_CONFIG:-/usr/local/etc/xray/config.json}"
INBOUND_TAG="${INBOUND_TAG:-vless-in}"
DIR=/opt/booster
PORT="${PORT:-8080}"

command -v python3 >/dev/null || { echo "缺 python3"; exit 1; }
[ -f "$XRAY_CONFIG" ] || { echo "找不到 Xray 配置: $XRAY_CONFIG（用 XRAY_CONFIG= 指定）"; exit 1; }

echo "== 1. 建目录 =="
mkdir -p "$DIR"
cp boosterd.py sync_nodes.py nodes.json "$DIR/"
cd "$DIR"

echo "== 2. systemd: boosterd =="
cat > /etc/systemd/system/boosterd.service <<UNIT
[Unit]
Description=Booster membership backend
After=network.target

[Service]
WorkingDirectory=$DIR
Environment=ADMIN_TOKEN=$ADMIN_TOKEN
Environment=BOOSTER_DB=$DIR/booster.db
Environment=BOOSTER_NODES=$DIR/nodes.json
Environment=ALIPAY_GATEWAY=
ExecStart=/usr/bin/python3 $DIR/boosterd.py --port $PORT
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now boosterd
sleep 1
curl -s "http://127.0.0.1:$PORT/health" || { echo "后端没起来，看 journalctl -u boosterd"; exit 1; }
echo

echo "== 3. cron: 每 2 分钟同步节点 =="
cat > /etc/cron.d/booster-sync <<CRON
*/2 * * * * root ADMIN_TOKEN=$ADMIN_TOKEN BOOSTER_API=http://127.0.0.1:$PORT XRAY_CONFIG=$XRAY_CONFIG INBOUND_TAG=$INBOUND_TAG /usr/bin/python3 $DIR/sync_nodes.py >> /var/log/booster-sync.log 2>&1
CRON
chmod 644 /etc/cron.d/booster-sync

echo "== 4. 立即同步一次 =="
ADMIN_TOKEN="$ADMIN_TOKEN" BOOSTER_API="http://127.0.0.1:$PORT" \
  XRAY_CONFIG="$XRAY_CONFIG" INBOUND_TAG="$INBOUND_TAG" python3 "$DIR/sync_nodes.py"

echo "== 完成 =="
echo "后端: http://$(curl -s ifconfig.me 2>/dev/null || echo 你的IP):$PORT"
echo "管理密钥: $ADMIN_TOKEN"
echo "记住把客户端构建参数 api_base 指到这个地址"
