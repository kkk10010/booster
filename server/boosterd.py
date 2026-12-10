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
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("BOOSTER_DB", os.path.join(BASE, "booster.db"))
NODES_PATH = os.environ.get("BOOSTER_NODES", os.path.join(BASE, "nodes.json"))
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")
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
            CREATE TABLE IF NOT EXISTS codes (
                code TEXT PRIMARY KEY,
                days INTEGER NOT NULL,
                used_by INTEGER,
                used_at INTEGER
            );
            """
        )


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
            if path in ("/", "/health"):
                return self.send_json(200, {"ok": True, "service": "boosterd"})
        return self.send_json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        data = self.read_json()
        now = int(time.time())

        if path == "/api/register":
            username = (data.get("username") or "").strip()
            password = data.get("password") or ""
            if len(username) < 3 or len(username) > 24:
                return self.send_json(400, {"error": "用户名需 3-24 位"})
            if len(password) < 6:
                return self.send_json(400, {"error": "密码至少 6 位"})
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
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"boosterd listening on http://{args.host}:{args.port}, db={DB_PATH}")
    server.serve_forever()


if __name__ == "__main__":
    main()
