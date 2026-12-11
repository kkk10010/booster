#!/usr/bin/env python3
"""Booster 会员后端（零依赖，只用标准库）。

启动:
    ADMIN_TOKEN=改成你的密钥 python3 boosterd.py --port 8080
节点文件 nodes.json:
    {"links": ["vless://....", "vless://...."]}

接口:
    POST /api/register   {username, password}      -> {token, user}
    POST /api/login      {username, password}      -> {token, user}
    GET  /api/me         Authorization: Bearer X   -> {user}
    GET  /api/plans                                -> {plans:[...]}
    POST /api/redeem     {code}                    -> {user}
    GET  /api/sub        Authorization: Bearer X   -> {links:[...]}  (需有效会员)
    POST /api/admin/codes {count, days, admin}     -> {codes:[...]}
"""
import argparse
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.request
from urllib.parse import parse_qsl, urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("BOOSTER_DB", os.path.join(BASE, "booster.db"))
NODES_PATH = os.environ.get("BOOSTER_NODES", os.path.join(BASE, "nodes.json"))
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")
# 设置后注册必须填邀请码；留空表示不校验
INVITE_CODE = os.environ.get("INVITE_CODE", "").strip().upper()
REG_PER_IP_HOUR = int(os.environ.get("REG_PER_IP_HOUR", "5"))
USDT_TRON_ADDRESS = os.environ.get("USDT_TRON_ADDRESS", "").strip()
USDT_BSC_ADDRESS = os.environ.get("USDT_BSC_ADDRESS", "").strip()
USDT_TRON_CONTRACT = os.environ.get("USDT_TRON_CONTRACT", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t")
USDT_BSC_CONTRACT = os.environ.get("USDT_BSC_CONTRACT", "0x55d398326f99059fF775485246999027B3197955")
BSC_RPC = os.environ.get("BSC_RPC", "https://bsc-rpc.publicnode.com")
ORDER_TTL = int(os.environ.get("ORDER_TTL", "1800"))
_reg_hits = {}  # ip -> [timestamps]
PLANS = [
    {"id": "month", "name": "月卡", "days": 30, "price": 5},
    {"id": "quarter", "name": "季卡", "days": 92, "price": 12},
    {"id": "year", "name": "年卡", "days": 365, "price": 35},
]
# 到账金额允许的正负偏差（USDT），0.5 表示 4.5~5.5 都算月卡
TOLERANCE_MICRO = int(float(os.environ.get("USDT_TOLERANCE", "0.5")) * 1_000_000)

_lock = threading.Lock()


def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                salt TEXT NOT NULL,
                pass_hash TEXT NOT NULL,
                expire_at INTEGER NOT NULL DEFAULT 0,
                kick_at INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tokens (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                plan_id TEXT NOT NULL,
                amount INTEGER NOT NULL,
                days INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL,
                paid_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS payments (
                txid TEXT PRIMARY KEY,
                chain TEXT NOT NULL,
                order_id TEXT NOT NULL,
                value_micro INTEGER NOT NULL,
                seen_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS codes (
                code TEXT PRIMARY KEY,
                days INTEGER NOT NULL,
                used_by INTEGER,
                used_at INTEGER
            );
            """
        )


def migrate():
    with db() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()]
        if "trade_no" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN trade_no TEXT")
        ucols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "kick_at" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN kick_at INTEGER NOT NULL DEFAULT 0")
        if "uuid" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN uuid TEXT")
            for r in conn.execute("SELECT id FROM users").fetchall():
                conn.execute("UPDATE users SET uuid=? WHERE id=?", (str(uuid.uuid4()), r["id"]))
        if "pay_micro" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN pay_micro INTEGER")


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 120_000).hex()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def user_public(row) -> dict:
    now = int(time.time())
    kicked = bool(row["kick_at"]) if "kick_at" in row.keys() else False
    active = row["expire_at"] > now and not kicked
    return {
        "id": row["id"],
        "username": row["username"],
        "expireAt": row["expire_at"],
        "active": active,
        "daysLeft": max(0, (row["expire_at"] - now + 86399) // 86400) if active else 0,
        "kicked": kicked,
    }


def load_nodes_file():
    try:
        with open(NODES_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def build_link_for_user(user_uuid: str) -> list:
    """按模板给这个用户生成专属链接（UUID 是每个用户独立、可随时吊销的）。"""
    data = load_nodes_file()
    if data.get("links"):
        return data["links"]  # 兼容旧的静态写法
    out = []
    for srv in data.get("servers", []):
        from urllib.parse import quote
        name = quote(srv.get("name", "node"))
        out.append(
            "vless://{uuid}@{host}:{port}?path={path}&security={sec}"
            "&encryption=none&type={typ}#{name}".format(
                uuid=user_uuid,
                host=srv.get("host", ""),
                port=srv.get("port", 443),
                path=quote(srv.get("path", "/"), safe=""),
                sec=srv.get("security", ""),
                typ=srv.get("type", "ws"),
                name=name,
            )
        )
    return out


def _http_json(url, data=None, headers=None, timeout=20):
    req = urllib.request.Request(
        url, data=json.dumps(data).encode() if data is not None else None,
        headers=headers or {"Content-Type": "application/json", "User-Agent": "boosterd/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def tron_find_payment(amount_micro: int, since_ms: int, tol: int = 0):
    """查 TRC20 USDT 是否有金额完全匹配的入账，返回 txid。"""
    out = []
    if not USDT_TRON_ADDRESS:
        return out
    url = (f"https://api.trongrid.io/v1/accounts/{USDT_TRON_ADDRESS}"
           f"/transactions/trc20?only_to=true&limit=50&min_timestamp={since_ms}")
    try:
        data = _http_json(url)
    except Exception:
        return out
    for item in data.get("data", []):
        if (item.get("token_info", {}).get("address") != USDT_TRON_CONTRACT):
            continue
        try:
            value = int(item.get("value", "0"))
        except ValueError:
            continue
        if abs(value - amount_micro) <= tol:
            out.append((item.get("transaction_id", ""), value))
    return out


def bsc_lookback(created_at: int) -> int:
    """按订单年龄估算需要回看的区块数（BSC 约 0.75s 一块），上限 5000。"""
    age = max(0, int(time.time()) - int(created_at))
    return min(5000, max(1200, int(age / 0.75) + 300))


def bsc_find_payment(amount_micro: int, lookback_blocks: int = 1200, tol: int = 0):
    """查 BEP20 USDT 入账（eth_getLogs，Transfer 事件 topic2 = 收款地址）。"""
    out = []
    if not USDT_BSC_ADDRESS:
        return out
    try:
        latest = int(_http_json(BSC_RPC, {"jsonrpc": "2.0", "method": "eth_blockNumber",
                                          "params": [], "id": 1})["result"], 16)
    except Exception:
        return out
    topic_to = "0x" + "0" * 24 + USDT_BSC_ADDRESS.lower().replace("0x", "")
    payload = {
        "jsonrpc": "2.0", "id": 1, "method": "eth_getLogs",
        "params": [{
            "address": USDT_BSC_CONTRACT,
            "fromBlock": hex(max(0, latest - lookback_blocks)),
            "toBlock": "latest",
            "topics": ["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef", None, topic_to],
        }],
    }
    try:
        result = _http_json(BSC_RPC, payload).get("result", [])
    except Exception:
        return out
    for log in result:
        try:
            wei = int(log.get("data", "0x0"), 16)
        except ValueError:
            continue
        value_micro = wei // 10 ** 12  # BSC USDT 是 18 位小数
        if abs(value_micro - amount_micro) <= tol:
            out.append((log.get("transactionHash", ""), value_micro))
    return out


def grant(order_id: str, txid: str) -> dict:
    res = confirm_order(order_id, txid)
    if res.get("ok"):
        print(f"[paid] {order_id} tx={txid} days={res.get('days')}", flush=True)
    return res


def used_txids() -> set:
    with db() as conn:
        return {r["txid"] for r in conn.execute("SELECT txid FROM payments").fetchall()}


def record_payment(txid: str, chain: str, order_id: str, value_micro: int):
    with _lock, db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO payments (txid,chain,order_id,value_micro,seen_at) VALUES (?,?,?,?,?)",
            (txid, chain, order_id, value_micro, int(time.time())),
        )


def scan_pending_orders():
    now = int(time.time())
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE status='pending' AND created_at > ? ORDER BY created_at ASC LIMIT 20",
            (now - ORDER_TTL,),
        ).fetchall()
    if not rows:
        return
    seen = used_txids()
    for row in rows:
        with db() as conn:
            cur = conn.execute("SELECT status FROM orders WHERE id=?", (row["id"],)).fetchone()
        if not cur or cur["status"] == "paid":
            continue
        micro = row["pay_micro"] or row["amount"] * 1_000_000
        since = (row["created_at"] - 60) * 1000
        candidates = [("TRON", t, v) for t, v in tron_find_payment(micro, since, TOLERANCE_MICRO)]
        if not candidates:
            candidates = [("BSC", t, v) for t, v in bsc_find_payment(micro, bsc_lookback(row["created_at"]), TOLERANCE_MICRO)]
        for chain, txid, value in candidates:
            if not txid or txid in seen:
                continue
            record_payment(txid, chain, row["id"], value)
            seen.add(txid)
            grant(row["id"], txid)
            break


def scanner_loop():
    while True:
        try:
            scan_pending_orders()
        except Exception as exc:
            print("[scan] error:", exc, flush=True)
        time.sleep(20)


def confirm_order(order_id: str, online_trade_no: str = "") -> dict:
    """把订单标记为已付并顺延会员，幂等。"""
    now = int(time.time())
    with _lock, db() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "订单不存在"}
        if row["status"] == "paid":
            return {"ok": True, "already": True, "days": row["days"]}
        user = conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
        base = max(now, user["expire_at"])
        conn.execute("UPDATE users SET expire_at = ? WHERE id = ?",
                     (base + row["days"] * 86400, user["id"]))
        conn.execute(
            "UPDATE orders SET status='paid', paid_at=?, trade_no=? WHERE id=?",
            (now, online_trade_no, order_id),
        )
    return {"ok": True, "days": row["days"]}


class Handler(BaseHTTPRequestHandler):
    server_version = "BoosterD/1.0"

    def log_message(self, fmt, *args):
        pass

    # ---------- 工具 ----------
    def send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, code, text):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, code, html):
        body = html.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_form(self):
        import urllib.parse
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        return dict(urllib.parse.parse_qsl(raw.decode("utf-8", "ignore")))

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 64 * 1024:
            return {}
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return {}

    def bearer(self):
        auth = self.headers.get("Authorization", "")
        return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

    def current_user(self, conn):
        token = self.bearer()
        if not token:
            return None
        row = conn.execute(
            "SELECT u.* FROM tokens t JOIN users u ON u.id = t.user_id "
            "WHERE t.token_hash = ? AND t.expires_at > ?",
            (token_hash(token), int(time.time())),
        ).fetchone()
        return row

    # ---------- 路由 ----------
    def do_GET(self):
        path = urlparse(self.path).path
        with db() as conn:
            if path == "/api/plans":
                return self.send_json(200, {"plans": PLANS})
            if path == "/api/me":
                user = self.current_user(conn)
                if not user:
                    return self.send_json(401, {"error": "未登录或登录已过期"})
                return self.send_json(200, {"user": user_public(user)})
            if path == "/api/sub":
                user = self.current_user(conn)
                if not user:
                    return self.send_json(401, {"error": "未登录"})
                if user["kick_at"]:
                    return self.send_json(403, {"error": "已被管理员下线，请联系管理员"})
                if user["expire_at"] <= int(time.time()):
                    return self.send_json(403, {"error": "会员已到期，请先开通"})
                user_uuid = user["uuid"]
                if not user_uuid:
                    user_uuid = str(uuid.uuid4())
                    with _lock, db() as conn2:
                        conn2.execute("UPDATE users SET uuid=? WHERE id=?", (user_uuid, user["id"]))
                return self.send_json(200, {
                    "links": build_link_for_user(user_uuid),
                    "uuid": user_uuid,
                    "expireAt": user["expire_at"],
                })
            if path == "/api/orders":
                user = self.current_user(conn)
                if not user:
                    return self.send_json(401, {"error": "请先登录"})
                rows = conn.execute(
                    "SELECT id,plan_id,amount,days,status,created_at FROM orders "
                    "WHERE user_id = ? ORDER BY created_at DESC LIMIT 20",
                    (user["id"],),
                ).fetchall()
                return self.send_json(200, {"orders": [dict(r) for r in rows]})
            if path == "/admin":
                import urllib.parse
                qs = dict(urllib.parse.parse_qsl(urlparse(self.path).query))
                if not ADMIN_TOKEN or qs.get("token") != ADMIN_TOKEN:
                    return self.send_html(403, "<h3>token 不对</h3>")
                rows = conn.execute(
                    "SELECT id, username, expire_at, kick_at, uuid FROM users ORDER BY id DESC"
                ).fetchall()
                now2 = int(time.time())
                items = []
                for r in rows:
                    days = max(0, (r["expire_at"] - now2 + 86399) // 86400)
                    state = "已下线" if r["kick_at"] else ("有效" if r["expire_at"] > now2 else "已过期")
                    action = "unkick" if r["kick_at"] else "kick"
                    label = "恢复" if r["kick_at"] else "下线"
                    items.append(
                        f"<tr><td>{r['username']}</td><td>{days} 天</td><td>{state}</td>"
                        f"<td><form method='post' action='/admin/action'>"
                        f"<input type='hidden' name='token' value='{qs.get('token','')}'>"
                        f"<input type='hidden' name='user' value='{r['username']}'>"
                        f"<input type='hidden' name='do' value='{action}'>"
                        f"<button>{label}</button></form></td></tr>"
                    )
                html = ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                        "<style>body{background:#111;color:#eee;font-family:sans-serif;padding:16px}"
                        "table{width:100%;border-collapse:collapse}td,th{padding:8px;border-bottom:1px solid #333;font-size:14px}"
                        "button{background:#ff7a18;color:#fff;border:0;padding:6px 12px;border-radius:8px}</style>"
                        "<h3>会员管理</h3><table><tr><th>用户</th><th>剩余</th><th>状态</th><th>操作</th></tr>"
                        + "".join(items) + "</table>"
                        "<p style='color:#888;font-size:12px'>下线后该用户立即断开且节点被移除；恢复后原链接重新可用。</p>")
                return self.send_html(200, html)
            if path == "/api/node/users":
                if not ADMIN_TOKEN or self.headers.get("X-Admin") != ADMIN_TOKEN:
                    return self.send_json(403, {"error": "无权限"})
                rows = conn.execute(
                    "SELECT id, uuid, expire_at FROM users WHERE expire_at > ? AND kick_at = 0 AND uuid IS NOT NULL",
                    (int(time.time()),),
                ).fetchall()
                return self.send_json(200, {"users": [
                    {"id": r["id"], "uuid": r["uuid"], "expireAt": r["expire_at"]} for r in rows
                ]})
            if path in ("/", "/health"):
                return self.send_json(200, {"ok": True, "service": "boosterd"})
        return self.send_json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        ctype = (self.headers.get("Content-Type") or "").lower()
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if 0 < length <= 64 * 1024 else b""
        self._form = {}
        if "application/x-www-form-urlencoded" in ctype:
            data = {}
            self._form = dict(parse_qsl(raw.decode("utf-8", "ignore")))
        else:
            try:
                data = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                data = {}
        now = int(time.time())

        if path == "/admin/action":
            form = self._form
            if not ADMIN_TOKEN or form.get("token") != ADMIN_TOKEN:
                return self.send_text(403, "token 不对")
            target = form.get("user", "")
            with _lock, db() as conn:
                row = conn.execute("SELECT * FROM users WHERE username = ?", (target,)).fetchone()
                if row:
                    if form.get("do") == "kick":
                        conn.execute("UPDATE users SET kick_at = ? WHERE id = ?", (int(time.time()), row["id"]))
                    else:
                        conn.execute("UPDATE users SET kick_at = 0 WHERE id = ?", (row["id"],))
            self.send_response(303)
            self.send_header("Location", "/admin?token=" + form.get("token", ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/api/register":
            username = (data.get("username") or "").strip()
            password = data.get("password") or ""
            if len(username) < 3 or len(username) > 24:
                return self.send_json(400, {"error": "用户名需 3-24 位"})
            if len(password) < 6:
                return self.send_json(400, {"error": "密码至少 6 位"})
            ip = (self.headers.get("X-Real-IP") or self.client_address[0] or "").strip()
            now2 = int(time.time())
            with _lock:
                hits = [t for t in _reg_hits.get(ip, []) if now2 - t < 3600]
                if len(hits) >= REG_PER_IP_HOUR:
                    return self.send_json(429, {"error": "注册过于频繁，请稍后再试"})
                _reg_hits[ip] = hits + [now2]
            if INVITE_CODE:
                given = (data.get("invite") or "").strip().upper()
                if given != INVITE_CODE:
                    return self.send_json(403, {"error": "邀请码不正确"})
            salt = secrets.token_hex(16)
            with _lock, db() as conn:
                exists = conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone()
                if exists:
                    return self.send_json(409, {"error": "用户名已存在"})
                cur = conn.execute(
                    "INSERT INTO users (username, salt, pass_hash, created_at) VALUES (?,?,?,?)",
                    (username, salt, hash_password(password, salt), now),
                )
                user_id = cur.lastrowid
                token = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO tokens (token_hash, user_id, expires_at) VALUES (?,?,?)",
                    (token_hash(token), user_id, now + 30 * 86400),
                )
                row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return self.send_json(200, {"token": token, "user": user_public(row)})

        if path == "/api/login":
            username = (data.get("username") or "").strip()
            password = data.get("password") or ""
            with db() as conn:
                row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
                if not row or not hmac.compare_digest(
                    row["pass_hash"], hash_password(password, row["salt"])
                ):
                    return self.send_json(401, {"error": "用户名或密码错误"})
                token = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO tokens (token_hash, user_id, expires_at) VALUES (?,?,?)",
                    (token_hash(token), row["id"], now + 30 * 86400),
                )
            return self.send_json(200, {"token": token, "user": user_public(row)})

        if path == "/api/redeem":
            user = None
            with _lock, db() as conn:
                user = self.current_user(conn)
                if not user:
                    return self.send_json(401, {"error": "请先登录"})
                code = (data.get("code") or "").strip().upper()
                row = conn.execute("SELECT * FROM codes WHERE code = ?", (code,)).fetchone()
                if not row:
                    return self.send_json(404, {"error": "卡密不存在"})
                if row["used_by"]:
                    return self.send_json(409, {"error": "卡密已被使用"})
                base = max(now, user["expire_at"])
                new_expire = base + row["days"] * 86400
                conn.execute(
                    "UPDATE users SET expire_at = ? WHERE id = ?", (new_expire, user["id"])
                )
                conn.execute(
                    "UPDATE codes SET used_by = ?, used_at = ? WHERE code = ?",
                    (user["id"], now, code),
                )
                row2 = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
            return self.send_json(200, {"user": user_public(row2)})

        if path == "/api/pay/create":
            with db() as conn:
                user = self.current_user(conn)
                if not user:
                    return self.send_json(401, {"error": "请先登录"})
                plan_id = (data.get("plan") or "").strip()
                plan = next((p for p in PLANS if p["id"] == plan_id), None)
                if not plan:
                    return self.send_json(400, {"error": "方案不存在"})
                order_id = "BO" + secrets.token_hex(6).upper()
                pay_micro = plan["price"] * 1_000_000
                conn.execute(
                    "INSERT INTO orders (id,user_id,plan_id,amount,days,status,created_at,pay_micro) "
                    "VALUES (?,?,?,?,?, 'pending', ?, ?)",
                    (order_id, user["id"], plan["id"], plan["price"], plan["days"], now, pay_micro),
                )
            amount_text = "%d" % plan["price"]
            methods = []
            if USDT_TRON_ADDRESS:
                methods.append({
                    "chain": "TRON", "network": "TRC20 USDT",
                    "address": USDT_TRON_ADDRESS, "amount": amount_text,
                    "contract": USDT_TRON_CONTRACT,
                })
            if USDT_BSC_ADDRESS:
                methods.append({
                    "chain": "BSC", "network": "BEP20 USDT",
                    "address": USDT_BSC_ADDRESS, "amount": amount_text,
                    "contract": USDT_BSC_CONTRACT,
                })
            return self.send_json(200, {
                "order": {"id": order_id, "amount": plan["price"], "payAmount": amount_text,
                          "plan": plan["name"], "days": plan["days"], "status": "pending"},
                "methods": methods,
                "hint": "请转账 " + str(plan["price"]) + " USDT（±0.5 内都算，到账自动开通）",
                "ttl": ORDER_TTL,
            })

        if path == "/api/pay/query":
            order_id = (data.get("order") or "").strip().upper()
            with db() as conn:
                user = self.current_user(conn)
                if not user:
                    return self.send_json(401, {"error": "请先登录"})
                row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?",
                                   (order_id, user["id"])).fetchone()
                if not row:
                    return self.send_json(404, {"error": "订单不存在"})
                status = row["status"]
                micro = row["pay_micro"]
                created = row["created_at"]
            if status != "paid" and micro:
                seen = used_txids()
                found = None
                for t, v in tron_find_payment(micro, (created - 60) * 1000, TOLERANCE_MICRO):
                    if t and t not in seen:
                        found = ("TRON", t, v); break
                if not found:
                    for t, v in bsc_find_payment(micro, bsc_lookback(created), TOLERANCE_MICRO):
                        if t and t not in seen:
                            found = ("BSC", t, v); break
                if found:
                    record_payment(found[1], found[0], order_id, found[2])
                    grant(order_id, found[1])
                    status = "paid"
            return self.send_json(200, {"order": order_id, "status": status})

        if path == "/api/order":
            with db() as conn:
                user = self.current_user(conn)
                if not user:
                    return self.send_json(401, {"error": "请先登录"})
                plan_id = (data.get("plan") or "").strip()
                plan = next((p for p in PLANS if p["id"] == plan_id), None)
                if not plan:
                    return self.send_json(400, {"error": "方案不存在"})
                order_id = "BO" + secrets.token_hex(6).upper()
                conn.execute(
                    "INSERT INTO orders (id,user_id,plan_id,amount,days,status,created_at) "
                    "VALUES (?,?,?,?,?, 'pending', ?)",
                    (order_id, user["id"], plan["id"], plan["price"], plan["days"], now),
                )
            return self.send_json(200, {
                "order": {"id": order_id, "plan": plan, "amount": plan["price"], "status": "pending"},
                "payHint": "转账后联系管理员确认，订单号即备注",
            })

        if path == "/api/admin/order/confirm":
            if not ADMIN_TOKEN or data.get("admin") != ADMIN_TOKEN:
                return self.send_json(403, {"error": "无权限"})
            order_id = (data.get("order") or "").strip().upper()
            res = confirm_order(order_id)
            if not res.get("ok"):
                return self.send_json(404, {"error": res.get("error", "订单不存在")})
            if res.get("already"):
                return self.send_json(409, {"error": "订单已确认过"})
            return self.send_json(200, {"ok": True, "order": order_id, "days": res["days"]})

        if path == "/api/admin/kick":
            if not ADMIN_TOKEN or data.get("admin") != ADMIN_TOKEN:
                return self.send_json(403, {"error": "无权限"})
            target = (data.get("user") or "").strip()
            with _lock, db() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE username = ? OR CAST(id AS TEXT) = ?", (target, target)
                ).fetchone()
                if not row:
                    return self.send_json(404, {"error": "用户不存在"})
                conn.execute("UPDATE users SET kick_at = ? WHERE id = ?", (now, row["id"]))
                if data.get("expire"):
                    conn.execute("UPDATE users SET expire_at = 0 WHERE id = ?", (row["id"],))
            # 立即尝试从 Xray 剔除（不依赖 cron 的 2 分钟）
            try:
                scan_pending_orders()
            except Exception:
                pass
            return self.send_json(200, {"ok": True, "user": row["username"], "kicked": True})

        if path == "/api/admin/unkick":
            if not ADMIN_TOKEN or data.get("admin") != ADMIN_TOKEN:
                return self.send_json(403, {"error": "无权限"})
            target = (data.get("user") or "").strip()
            with _lock, db() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE username = ? OR CAST(id AS TEXT) = ?", (target, target)
                ).fetchone()
                if not row:
                    return self.send_json(404, {"error": "用户不存在"})
                conn.execute("UPDATE users SET kick_at = 0 WHERE id = ?", (row["id"],))
            return self.send_json(200, {"ok": True, "user": row["username"], "kicked": False})

        if path == "/api/admin/codes":
            if not ADMIN_TOKEN or data.get("admin") != ADMIN_TOKEN:
                return self.send_json(403, {"error": "无权限"})
            count = max(1, min(100, int(data.get("count") or 1)))
            days = max(1, min(3650, int(data.get("days") or 30)))
            codes = []
            with _lock, db() as conn:
                for _ in range(count):
                    code = "BST-" + "".join(
                        secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12)
                    )
                    conn.execute(
                        "INSERT INTO codes (code, days) VALUES (?,?)", (code, days)
                    )
                    codes.append(code)
            return self.send_json(200, {"codes": codes, "days": days})

        return self.send_json(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    init_db()
    migrate()
    if USDT_TRON_ADDRESS or USDT_BSC_ADDRESS:
        threading.Thread(target=scanner_loop, daemon=True).start()
        print(f"USDT 自动到账检测已启动 (TRON={USDT_TRON_ADDRESS or '-'} BSC={USDT_BSC_ADDRESS or '-'})", flush=True)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"boosterd listening on http://{args.host}:{args.port}, db={DB_PATH}")
    server.serve_forever()


if __name__ == "__main__":
    main()
