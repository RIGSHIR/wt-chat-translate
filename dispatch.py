# -*- coding: utf-8 -*-
"""
网址分发器：把本地发送页的局域网地址上传到云服务器，
手机访问云端静态页拿到地址后，实际通信仍走局域网。

云端只需要一个能托管静态文件的空间（nginx / apache / 对象存储静态网站均可）：
  - index.html  分发页（本目录 dispatch_page.html，上传一次即可）
  - url.json    电脑端周期性上传的地址快照

传输默认走 OpenSSH scp（Windows 自带），不需要在云服务器上跑任何服务进程。
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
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

    def _publish_once(self) -> bool:
        urls = self._provider_urls()
        if not urls:
            return False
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