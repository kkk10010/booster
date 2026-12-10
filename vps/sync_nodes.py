#!/usr/bin/env python3
"""在 VPS 上跑：把「有效会员」的 UUID 同步进 Xray 的 VLESS 配置，过期即剔除。

用法（放到 VPS 上，cron 每 2 分钟一次）：
    ADMIN_TOKEN=xxx BOOSTER_API=http://127.0.0.1:8080 \
    XRAY_CONFIG=/usr/local/etc/xray/config.json \
    INBOUND_TAG=vless-in \
    python3 sync_nodes.py

依赖：python3 标准库。Xray 用 systemctl restart xray 让配置生效（可用 RELOAD_CMD 覆盖）。
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

API = os.environ.get("BOOSTER_API", "http://127.0.0.1:8080")
ADMIN = os.environ.get("ADMIN_TOKEN", "")
CONFIG = os.environ.get("XRAY_CONFIG", "/usr/local/etc/xray/config.json")
TAG = os.environ.get("INBOUND_TAG", "vless-in")
RELOAD = os.environ.get("RELOAD_CMD", "systemctl restart xray")
STATE = os.environ.get("STATE_FILE", "/var/lib/booster-nodes.state")


def fetch_users():
    req = urllib.request.Request(API.rstrip("/") + "/api/node/users",
                                 headers={"X-Admin": ADMIN, "User-Agent": "booster-sync/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode()).get("users", [])


def load_config():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def wanted_clients(users):
    return sorted(
        [{"id": u["uuid"], "email": "u%d" % u["id"], "flow": ""} for u in users],
        key=lambda c: c["email"],
    )


def main():
    users = fetch_users()
    cfg = load_config()
    inbound = next((i for i in cfg.get("inbounds", []) if i.get("tag") == TAG), None)
    if inbound is None:
        print(f"找不到 inbound tag={TAG}，可用 tag: "
              f"{[i.get('tag') for i in cfg.get('inbounds', [])]}", file=sys.stderr)
        return 2

    clients = wanted_clients(users)
    current = sorted(inbound.get("settings", {}).get("clients", []), key=lambda c: c.get("email", ""))
    if [c.get("id") for c in current] == [c["id"] for c in clients]:
        print("无变化，跳过")
        return 0

    inbound.setdefault("settings", {})["clients"] = clients
    shutil.copy2(CONFIG, CONFIG + ".bak")
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG)
    print(f"已更新 {len(clients)} 个客户端")
    if RELOAD:
        subprocess.run(RELOAD, shell=True, check=False)
    with open(STATE, "w") as f:
        f.write(str(int(time.time())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
