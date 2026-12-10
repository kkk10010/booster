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
ALIPAY_APP_ID = os.environ.get("ALIPAY_APP_ID", "").strip()
ALIPAY_PRIVATE_KEY = os.environ.get("ALIPAY_PRIVATE_KEY", "").strip()
ALIPAY_PUBLIC_KEY = os.environ.get("ALIPAY_PUBLIC_KEY", "").strip()
ALIPAY_NOTIFY_URL = os.environ.get("ALIPAY_NOTIFY_URL", "").strip()
ALIPAY_GATEWAY = os.environ.get("ALIPAY_GATEWAY", "https://openapi.alipay.com/gateway.do").strip()
ALIPAY_MOCK = os.environ.get("ALIPAY_MOCK", "") == "1"
# 未配置支付宝时，下单走「手动确认」模式
ALIPAY_READY = bool(ALIPAY_APP_ID and ALIPAY_PRIVATE_KEY and ALIPAY_PUBLIC_KEY)
_reg_hits = {}  # ip -> [timestamps]
PLANS = [
    {"id": "month", "name": "月卡", "days": 30, "price": 15},
    {"id": "quarter", "name": "季卡", "days": 92, "price": 39},
    {"id": "year", "name": "年卡", "days": 365, "price": 128},
]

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


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 120_000).hex()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def user_public(row) -> dict:
    now = int(time.time())
    active = row["expire_at"] > now
    return {
        "id": row["id"],
        "username": row["username"],
        "expireAt": row["expire_at"],
        "active": active,
        "daysLeft": max(0, (row["expire_at"] - now + 86399) // 86400) if active else 0,
    }


def load_links():
    try:
        with open(NODES_PATH, encoding="utf-8") as f:
            return json.load(f).get("links", [])
    except FileNotFoundError:
        return []


def _pem(raw: str) -> bytes:
    if "BEGIN" in raw:
        return raw.replace("\\n", "\n").encode()
    body = "\n".join(raw[i:i + 64] for i in range(0, len(raw), 64))
    return f"-----BEGIN PUBLIC KEY-----\n{body}\n-----END PUBLIC KEY-----\n".encode()


def _canonical(params: dict) -> str:
    items = [(k, v) for k, v in params.items() if k not in ("sign", "sign_type") and v not in (None, "")]
    return "&".join(f"{k}={v}" for k, v in sorted(items))


def alipay_sign(params: dict) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    import base64
    content = "&".join(
        f"{k}={v}" for k, v in sorted(params.items()) if k != "sign" and v not in (None, "")
    )
    key = serialization.load_pem_private_key(_pem(ALIPAY_PRIVATE_KEY), password=None)
    sig = key.sign(content.encode(), padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(sig).decode()


def alipay_verify(params: dict) -> bool:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    import base64
    sign = params.get("sign", "")
    if not sign:
        return False
    try:
        key = serialization.load_pem_public_key(_pem(ALIPAY_PUBLIC_KEY))
        key.verify(
            base64.b64decode(sign),
            _canonical(params).encode(),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return True
    except Exception:
        return False


def alipay_call(method: str, biz: dict) -> dict:
    """调用支付宝网关（当前只用于预下单/查单）。"""
    import urllib.parse
    params = {
        "app_id": ALIPAY_APP_ID,
        "method": method,
        "format": "JSON",
        "charset": "utf-8",
        "sign_type": "RSA2",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "version": "1.0",
        "biz_content": json.dumps(biz, ensure_ascii=False, separators=(",", ":")),
    }
    if ALIPAY_NOTIFY_URL:
        params["notify_url"] = ALIPAY_NOTIFY_URL
    params["sign"] = alipay_sign(params)
    body = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(
        ALIPAY_GATEWAY, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())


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
                if user["expire_at"] <= int(time.time()):
                    return self.send_json(403, {"error": "会员已到期，请先开通"})
                return self.send_json(200, {"links": load_links()})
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
                conn.execute(
                    "INSERT INTO orders (id,user_id,plan_id,amount,days,status,created_at) "
                    "VALUES (?,?,?,?,?, 'pending', ?)",
                    (order_id, user["id"], plan["id"], plan["price"], plan["days"], now),
                )
            result = {
                "order": {"id": order_id, "plan": plan, "amount": plan["price"]},
                "mode": "manual",
                "hint": "请扫描管理员收款码转账，备注订单号 " + order_id,
            }
            if ALIPAY_READY:
                try:
                    resp = alipay_call("alipay.trade.precreate", {
                        "out_trade_no": order_id,
                        "total_amount": "%.2f" % plan["price"],
                        "subject": "極速加速器 " + plan["name"],
                    })
                    block = resp.get("alipay_trade_precreate_response", {})
                    if block.get("code") == "10000" and block.get("qr_code"):
                        result.update(mode="alipay", qr=block["qr_code"],
                                      hint="用支付宝扫码支付，到账自动开通")
                    else:
                        result["payError"] = block.get("sub_msg") or block.get("msg") or "支付宝下单失败"
                except Exception as exc:
                    result["payError"] = str(exc)[:160]
            return self.send_json(200, result)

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
            if status != "paid" and ALIPAY_READY:
                try:
                    resp = alipay_call("alipay.trade.query", {"out_trade_no": order_id})
                    block = resp.get("alipay_trade_query_response", {})
                    if block.get("trade_status") in ("TRADE_SUCCESS", "TRADE_FINISHED"):
                        confirm_order(order_id, block.get("trade_no", ""))
                        status = "paid"
                except Exception:
                    pass
            return self.send_json(200, {"order": order_id, "status": status})

        if path == "/api/pay/alipay/notify":
            form = self._form
            if not alipay_verify(form):
                return self.send_text(400, "invalid sign")
            if ALIPAY_APP_ID and form.get("app_id") != ALIPAY_APP_ID:
                return self.send_text(400, "app_id mismatch")
            if form.get("trade_status") not in ("TRADE_SUCCESS", "TRADE_FINISHED"):
                return self.send_text(200, "success")
            res = confirm_order((form.get("out_trade_no") or "").upper(), form.get("trade_no", ""))
            return self.send_text(200, "success" if res.get("ok") else "fail")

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
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"boosterd listening on http://{args.host}:{args.port}, db={DB_PATH}")
    server.serve_forever()


if __name__ == "__main__":
    main()
