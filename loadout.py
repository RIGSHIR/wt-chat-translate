# -*- coding: utf-8 -*-
"""
实时挂载识别：游戏存档（machine.blk / global.blk）+ 官方预设质量表。

8111 不提供挂载信息（WTRTI 作者原话确认）。可行数据源：
  Documents\\My Games\\WarThunder\\Saves\\last\\production\\machine.blk
    USEROPT_AIRCRAFT:t="su_27"            ← 当前选机
    USEROPT_WEAPONS:t="su_27_r73_default" ← 当前挂载预设名
  global.blk 的 <机型>{USEROPT_WEAPONS...} ← 每机记忆（custom0=自定义，
    自定义槽位存服务器拿不到，退回默认预设并标注）

存档在游戏回机库/改设置时落盘，非逐秒实时；但对局中挂载不变，
出生前读一次即准确。telemetry 每 2s 检查 mtime，变了才重读。

预设名 → 质量：fm_data.json 的 presets 字段（build_fm_data.py --presets）。
"""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

SAVES = (Path.home() / "Documents" / "My Games" / "WarThunder"
         / "Saves" / "last" / "production")
DEFAULT_UNPACK = (Path.home()
                  / "wt-custom-skin/tools/wt-unpack-v0.5.1-windows-x86_64/wt-unpack.exe")
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


class LoadoutWatcher:
    """跟踪存档变化，解析当前机型 + 挂载预设。线程安全由调用方保证。"""

    def __init__(self, unpack: Path | None = None, on_log=print):
        self.unpack = Path(unpack) if unpack else DEFAULT_UNPACK
        self.on_log = on_log
        self._mtime = 0.0
        self._last_check = 0.0
        self.plane = ""
        self.preset = ""
        self.custom = False          # custom0 等自定义预设（槽位不可知）
        self.available = self.unpack.exists() and SAVES.exists()

    def _cat(self, path: Path) -> str | None:
        try:
            r = subprocess.run([str(self.unpack), "cat", str(path)],
                               capture_output=True, timeout=15,
                               creationflags=_NO_WINDOW)
            if r.returncode == 0:
                return r.stdout.decode("utf-8", errors="replace")
        except Exception:              # noqa: BLE001
            pass
        return None

    def tick(self) -> bool:
        """≥2s 调一次。返回 True 表示数据有更新。"""
        if not self.available:
            return False
        now = time.monotonic()
        if now - self._last_check < 2.0:
            return False
        self._last_check = now
        f = SAVES / "machine.blk"
        try:
            mt = f.stat().st_mtime
        except OSError:
            return False
        if mt == self._mtime:
            return False
        self._mtime = mt
        txt = self._cat(f)
        if not txt:
            return False
        pm = re.search(r'USEROPT_AIRCRAFT:t="([^"]+)"', txt)
        wm = re.search(r'USEROPT_WEAPONS:t="([^"]+)"', txt)
        plane = pm.group(1) if pm else ""
        preset = wm.group(1) if wm else ""
        if not plane:
            return False
        changed = (plane != self.plane or preset != self.preset)
        self.plane, self.preset = plane, preset
        self.custom = bool(re.match(r"custom\d*$", preset))
        if changed:
            self.on_log(f"[挂载] {plane} ← {preset or '（未记录）'}"
                        + ("（自定义，槽位不可读）" if self.custom else ""))
        return changed

    def resolve(self, fm_entry: dict) -> dict | None:
        """结合 fm_data 条目解析当前挂载质量。

        返回 {"preset", "payload_kg", "note", "exact"}；
        exact=False 表示回退（自定义/未收录预设 → 默认挂载）。
        """
        presets = fm_entry.get("presets") or {}
        if self.preset and not self.custom and self.preset in presets:
            p = presets[self.preset]
            return {"preset": self.preset, "payload_kg": p["payload_kg"],
                    "note": p.get("note", ""), "exact": True}
        # 回退：默认挂载（拆包首项）
        return {"preset": self.preset or "default",
                "payload_kg": float(fm_entry.get("payload_kg") or 0.0),
                "note": fm_entry.get("payload_note", ""),
                "exact": False}
