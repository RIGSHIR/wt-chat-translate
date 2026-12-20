# -*- coding: utf-8 -*-
"""
网址分发器：把本地发送页的局域网地址上传到云服务器，
手机访问云端页面拿到地址后，实际通信仍走局域网。

两种上传方式（dispatch.mode）：
  - http  多人模式：POST 到注册表 API（cloud/registry.py + nginx /wt/api/），
          每人一个 nick，云端页面列出所有人；只需要 api_base + submit_token，
          不用给云服务器 SSH 密钥（推荐）
  - scp   单人模式：把 url.json / index.html 传到 nginx 静态目录

云端页面 dispatch_page.html 读 /wt/api/list 展示所有人的地址
（每人可以选择上传或不上传——就是自己这边 dispatch.enabled 开不开）。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

# pythonw 无控制台；控制台子进程（scp/ssh）默认会新建可见黑窗，必须压掉
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

HERE = Path(__file__).resolve().parent


class Dispatcher(threading.Thread):
    def __init__(self, cfg: dict, url_provider, on_log=print):
        super().__init__(daemon=True, name="dispatcher")
        self.cfg = cfg
        self.url_provider = url_provider      # 返回当前局域网发送页 URL
        self.on_log = on_log
        self.stop_evt = threading.Event()
        self.interval = float(cfg.get("interval", 30))
        self.last_urls: list[str] = []
        self.ok = False
        # mode: 显式写了就用写的，否则有 api_base 就当 http
        self.mode = str(cfg.get("mode") or
                        ("http" if cfg.get("api_base") else "scp")).lower()
        self.nick = str(cfg.get("nick") or "").strip() or socket.gethostname() or "player"

    # ── 取地址（允许字符串或列表；每次调用都会重新枚举网卡）──
    def _provider_urls(self) -> list[str]:
        try:
            u = self.url_provider()
        except Exception as e:                # noqa: BLE001
            self.on_log(f"[分发] 取地址失败: {e}")
            return []
        if isinstance(u, str):
            return [u] if u else []
        return [x for x in (u or []) if x]

    # ── 上传 ──
    def _scp(self, local: Path, remote_name: str) -> bool:
        host = self.cfg.get("host", "")
        user = self.cfg.get("user", "")
        port = str(self.cfg.get("port", 22))
        rdir = self.cfg.get("remote_dir", "").rstrip("/")
        if not (host and user and rdir):
            return False
        target = f"{user}@{host}:{rdir}/{remote_name}"
        cmd = ["scp", "-P", port, "-o", "BatchMode=yes",
               "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new"]
        key = self.cfg.get("key_path", "")
        if key:
            cmd += ["-i", str(Path(key).expanduser())]
        cmd += [str(local), target]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30,
                               creationflags=_NO_WINDOW)
            if r.returncode != 0:
                self.on_log(f"[分发] scp 失败: {(r.stderr or '').strip()[:160]}")
                return False
            return True
        except Exception as e:                # noqa: BLE001
            self.on_log(f"[分发] scp 异常: {e}")
            return False

    def _http_post(self, url: str, payload: dict, headers: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        for k, v in headers.items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except Exception as e:                # noqa: BLE001
            self.on_log(f"[分发] 上传失败: {e}")
            return None

    def _publish_http(self, urls: list[str]) -> bool:
        """多人模式：每次上传前先领一个一次性 token（5 分钟有效，用一次即废）。"""
        api = str(self.cfg.get("api_base", "")).rstrip("/")
        if not api:
            return False
        key = str(self.cfg.get("api_key") or self.cfg.get("submit_token") or "")
        if not key:
            return False
        # 1) 用长期凭证换一次性 token
        j = self._http_post(api + "/token", {}, {"X-WT-Key": key})
        tok = (j or {}).get("token")
        if not tok:
            return False
        # 2) 用这个 token 提交，提交即作废
        r = self._http_post(api + "/submit", {"nick": self.nick, "urls": urls},
                            {"X-WT-Token": tok})
        return bool(r and r.get("ok"))

    def _publish_scp(self, urls: list[str]) -> bool:
        """单人模式：scp url.json 到静态目录（老路子）。"""
        payload = {"url": urls[0], "urls": urls, "ts": int(time.time())}
        tmp = HERE / "_dispatch_url.json"
        tmp.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
        ok = self._scp(tmp, "url.json")
        # 分发页本身也顺带同步（内容不变时 scp 开销极小）
        page = HERE / "dispatch_page.html"
        if page.exists():
            self._scp(page, "index.html")
        try:
            tmp.unlink()
        except Exception:                     # noqa: BLE001
            pass
        return ok

    def _publish_once(self) -> bool:
        urls = self._provider_urls()
        if not urls:
            return False
        ok = (self._publish_http(urls) if self.mode == "http"
              else self._publish_scp(urls))
        if ok and urls != self.last_urls:
            self.on_log(f"[分发] 地址已更新: {urls[0]}" +
                        (f"（另有 {len(urls) - 1} 个备选）" if len(urls) > 1 else ""))
        self.last_urls = urls
        self.ok = ok
        return ok

    def run(self) -> None:
        # 启动即发一次，之后按间隔
        self._publish_once()
        while not self.stop_evt.is_set():
            self.stop_evt.wait(self.interval)
            if self.stop_evt.is_set():
                break
            try:
                self._publish_once()   # 心跳：刷新 ts，顺带发现地址变化
            except Exception as e:     # noqa: BLE001
                self.on_log(f"[分发] 异常: {e}")

    def stop(self) -> None:
        self.stop_evt.set()