#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wt-chat-translate 地址分发 · 云端注册表服务

云服务器上跑的小服务（python3 标准库，无依赖）。nginx 把 /wt/api/ 反代到本服务：

    GET  /list                     -> {"users": [{"nick","urls","ts"}, ...]}
    POST /token                    -> {"token": "...", "exp": 1797..., "ttl": 300}
                                      （请求头 X-WT-Key = 同目录 token 文件的长期凭证）
    POST /submit   {"nick","urls"} -> {"ok": true, "update_key": "..."}
                                      （请求头 X-WT-Token = 一次性 token；发长期 update_key）
    POST /update   {"nick","urls"} -> {"ok": true}
                                      （请求头 X-WT-Update-Key = /submit 发的长期凭证）
    POST /withdraw {"nick"}        -> {"ok": true}   （请求头 X-WT-Token = 一次性 token）

一次性 token：5 分钟有效，用一次即废（消费掉就删）——只用来限制「首次上传」。
上传成功后发一个长期有效的 update_key，之后的动态更新（改地址/续心跳）都用它，
不再消耗一次性 token。数据落盘 users/<nick>.json；超过 STALE 秒没心跳的会被清掉。

长期凭证有两类（都放在 X-WT-Key 里）：
  - 主凭证：同目录 token 文件（管理员自己用）
  - 个人 token：`registry.py issue <备注>` 签发，存在 keys.json；
    发给申请的人当 dispatch.api_key 用；`registry.py revoke <token>` 可随时撤销，
    撤销时连带删掉用这个 token 注册的 user（其 update_key 随之失效）。
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

BASE = os.path.dirname(os.path.abspath(__file__))
USER_DIR = os.path.join(BASE, "users")
TOKEN_FILE = os.path.join(BASE, "token")
KEYS_FILE = os.path.join(BASE, "keys.json")
HOST = "127.0.0.1"
PORT = 8123
STALE = 86400          # 一天没心跳就从磁盘清掉
MAX_USERS = 200
MAX_URLS = 8
TOKEN_TTL = 300        # 一次性上传 token 的有效期（秒）

_lock = threading.Lock()
_tokens = {}           # 一次性 token -> (过期时间戳, 领它时的 key_id)
_bad_chars = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_url_re = re.compile(r"^https?://[A-Za-z0-9.\-:\[\]]+/?$")


def _master_key():
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


# ── 个人签发 token：keys.json 里挂着的一律有效，随时可撤销 ──
def _load_keys():
    try:
        with open(KEYS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:                        # noqa: BLE001
        return {}


def _save_keys(keys):
    tmp = KEYS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(keys, f, ensure_ascii=False, indent=1)
    os.replace(tmp, KEYS_FILE)


def _key_id(k):
    """长期凭证 -> 标记 id；无效凭证返回空串。主凭证与签发的个人 token 都认。"""
    if not k:
        return ""
    m = _master_key()
    if m and k == m:
        return "master"
    if k in _load_keys():
        return "k-" + hashlib.sha256(k.encode()).hexdigest()[:10]
    return ""


def _issue_key(note):
    keys = _load_keys()
    tok = "wt_" + secrets.token_urlsafe(15)
    while tok in keys:
        tok = "wt_" + secrets.token_urlsafe(15)
    keys[tok] = {"note": str(note or "")[:60], "ts": int(time.time())}
    _save_keys(keys)
    return tok


def _revoke_key(tok):
    """撤销一个个人 token，并删掉用它注册的用户（它的 update_key 随之失效）。
    返回被删掉的 nick 列表；token 不存在返回 None。"""
    keys = _load_keys()
    if tok not in keys:
        return None
    kid = "k-" + hashlib.sha256(tok.encode()).hexdigest()[:10]
    keys.pop(tok)
    _save_keys(keys)
    removed = []
    try:
        for fn in os.listdir(USER_DIR):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(USER_DIR, fn), encoding="utf-8") as f:
                    u = json.load(f)
            except Exception:                # noqa: BLE001
                continue
            if u.get("key_id") == kid:
                try:
                    os.remove(os.path.join(USER_DIR, fn))
                except OSError:
                    pass
                removed.append(u.get("nick") or fn[:-5])
    except OSError:
        pass
    return removed


def _peek_token(tok):
    """校验一次性 token 是否有效；不管结果，都把它消费掉（一次即废）。
    返回 (是否有效, 领取它时用的 key_id)。"""
    now = time.time()
    item = _tokens.pop(tok, None)
    for k in [k for k, v in _tokens.items() if v[0] <= now]:
        _tokens.pop(k, None)
    if item is None:
        return False, ""
    return item[0] > now, item[1]


def _issue_token(key_id=""):
    now = time.time()
    for k in [k for k, v in _tokens.items() if v[0] <= now]:
        _tokens.pop(k, None)
    tok = secrets.token_urlsafe(18)
    _tokens[tok] = (now + TOKEN_TTL, key_id)
    return tok, int(now + TOKEN_TTL)


def _clean_nick(s):
    s = _bad_chars.sub("", str(s or "").strip())
    s = "".join(ch for ch in s if ch.isprintable()).strip(" .")
    return s[:24]


def _urls_ok(u):
    out = []
    if not isinstance(u, list):
        return out
    for x in u:
        if isinstance(x, str):
            x = x.strip()
            if 0 < len(x) <= 120 and _url_re.match(x):
                out.append(x)
        if len(out) >= MAX_URLS:
            break
    return out


def _list_users():
    users = []
    now = time.time()
    try:
        names = os.listdir(USER_DIR)
    except OSError:
        return users
    for fn in names:
        if not fn.endswith(".json"):
            continue
        p = os.path.join(USER_DIR, fn)
        try:
            with open(p, encoding="utf-8") as f:
                u = json.load(f)
            ts = float(u.get("ts") or 0)
            if now - ts > STALE:
                os.remove(p)
                continue
            users.append({"nick": u.get("nick", fn[:-5]), "urls": u.get("urls", []), "ts": int(ts)})
        except Exception:                        # noqa: BLE001
            continue
    users.sort(key=lambda x: x["ts"], reverse=True)
    return users


def _read_user(nick):
    try:
        with open(os.path.join(USER_DIR, nick + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:                        # noqa: BLE001
        return None


def _write_user(nick, urls, ukey="", key_id=None):
    os.makedirs(USER_DIR, exist_ok=True)
    old = _read_user(nick) or {}
    rec = {"nick": nick, "urls": urls, "ts": int(time.time()),
           "ukey": ukey or old.get("ukey", "")}
    kid = old.get("key_id", "") if key_id is None else key_id
    if kid:
        rec["key_id"] = kid
    p = os.path.join(USER_DIR, nick + ".json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    os.replace(tmp, p)


def _remove_user(nick):
    try:
        os.remove(os.path.join(USER_DIR, nick + ".json"))
    except OSError:
        pass


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):            # 静默，交给nginx日志
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _path(self):
        p = self.path.split("?", 1)[0].rstrip("/") or "/"
        return p

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(n, 8192)) if n > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))
        except Exception:                          # noqa: BLE001
            return None

    def do_OPTIONS(self):                          # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-WT-Key, X-WT-Token")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):                              # noqa: N802
        if self._path() == "/list":
            with _lock:
                self._send(200, {"users": _list_users()})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):                             # noqa: N802
        p = self._path()
        data = self._body()        # 先把请求体读干净（keep-alive 下不能留尾巴）

        # ── 领一次性 token：用长期凭证换（主凭证或签发的个人 token 都行）──
        if p == "/token":
            kid = _key_id(self.headers.get("X-WT-Key", "").strip())
            if not kid:
                return self._send(401, {"error": "bad key"})
            with _lock:
                tok, exp = _issue_token(kid)
            return self._send(200, {"token": tok, "exp": exp, "ttl": TOKEN_TTL})

        if p not in ("/submit", "/withdraw", "/update"):
            return self._send(404, {"error": "not found"})

        # ── 长期更新凭证：上传后的动态更新（改地址/续心跳）长期有效，不消耗一次性 token ──
        if p == "/update":
            if not isinstance(data, dict):
                return self._send(400, {"error": "bad json"})
            nick = _clean_nick(data.get("nick"))
            uk = self.headers.get("X-WT-Update-Key", "")
            if not nick or not uk:
                return self._send(401, {"error": "bad update key"})
            with _lock:
                cur = _read_user(nick)
                if not cur or not cur.get("ukey") or cur.get("ukey") != uk:
                    return self._send(401, {"error": "bad update key"})
                urls = _urls_ok(data.get("urls"))
                if not urls:
                    return self._send(400, {"error": "bad urls"})
                _write_user(nick, urls, ukey=uk)
            return self._send(200, {"ok": True})

        # ── 一次性 token：用一次就废（只限上传入口）──
        with _lock:
            ok_tok, kid = _peek_token(self.headers.get("X-WT-Token", ""))
        if not ok_tok:
            return self._send(401, {"error": "token invalid or expired"})

        if not isinstance(data, dict):
            return self._send(400, {"error": "bad json"})
        nick = _clean_nick(data.get("nick"))
        if not nick:
            return self._send(400, {"error": "bad nick"})
        with _lock:
            if p == "/withdraw":
                _remove_user(nick)
                return self._send(200, {"ok": True})
            urls = _urls_ok(data.get("urls"))
            if not urls:
                return self._send(400, {"error": "bad urls"})
            if len(_list_users()) > MAX_USERS and not os.path.exists(
                    os.path.join(USER_DIR, nick + ".json")):
                return self._send(429, {"error": "too many users"})
            ukey = secrets.token_urlsafe(24)
            _write_user(nick, urls, ukey=ukey, key_id=kid)
        self._send(200, {"ok": True, "update_key": ukey})


def _cli(argv):
    """命令行管理：签发 / 查看 / 撤销 个人 token。"""
    cmd = argv[0] if argv else ""
    if cmd == "issue":
        note = " ".join(argv[1:]).strip()
        tok = _issue_key(note)
        print("已签发个人 token（备注：%s）" % (note or "-"))
        print(tok)
        print("让对方填进 config.local.yaml 的 dispatch.api_key")
        return 0
    if cmd == "list":
        keys = _load_keys()
        if not keys:
            print("（没有签发的个人 token）")
        for tok, meta in keys.items():
            print("%s  %-16s  %s" % (
                tok, meta.get("note", ""),
                time.strftime("%Y-%m-%d %H:%M", time.localtime(meta.get("ts", 0)))))
        return 0
    if cmd == "revoke":
        if len(argv) < 2:
            print("用法: registry.py revoke <token>")
            return 1
        removed = _revoke_key(argv[1].strip())
        if removed is None:
            print("没找到这个 token")
            return 1
        print("已撤销 %s" % argv[1].strip())
        if removed:
            print("同时删除了用它注册的用户: " + ", ".join(removed))
        return 0
    print("用法:\n  registry.py issue <备注>     签发一个个人 token\n"
          "  registry.py list             列出已签发的 token\n"
          "  registry.py revoke <token>   撤销并清掉用它注册的用户\n"
          "  registry.py                  启动服务")
    return 0 if not cmd else 1


def main():
    os.makedirs(USER_DIR, exist_ok=True)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print("wt-registry on %s:%d" % (HOST, PORT), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        sys.exit(_cli(sys.argv[1:]))
    main()
