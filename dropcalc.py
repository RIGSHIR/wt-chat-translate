# -*- coding: utf-8 -*-
"""
纯弹道解算：不做目标定位

全真模式下看不见敌方机场/基地也照样能用——只回答两个问题：
  「现在投弹，炸弹会落在机头前方多远？」「多久落地？」
自己目视或用地图确认目标距离，对上就投。

输入全部来自本机接口：
  /state   H, m（高度）、Vy, m/s（竖直速度）、TAS, km/h（空速）
不谈目标坐标，也就不受全真模式隐藏敌方信息的影响。
"""
from __future__ import annotations

import ctypes
import json
import math
import threading
import tkinter as tk
from ctypes import wintypes as wt

import requests

import ballistics
import overlay as ov

user32 = ctypes.windll.user32
BASE = "http://127.0.0.1:8111"
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080

COLOR_OK = "#7FD3A0"
COLOR_WARN = "#F0C860"
COLOR_BAD = "#FF8A6B"
COLOR_IDLE = "#8A8A8A"
COLOR_HIT = "#9CFF9C"


class DropTracker(threading.Thread):
    """只读 /state，算投放后射程与滞空时间。"""

    def __init__(self, cfg: dict, on_update, on_log=print):
        super().__init__(daemon=True, name="drop")
        self.cfg = cfg
        self.on_update = on_update
        self.on_log = on_log
        self.stop_evt = threading.Event()
        self.enabled = threading.Event()
        if cfg.get("visible", False):
            self.enabled.set()
        self.interval = float(cfg.get("interval", 0.2))
        self.bomb_kind = str(cfg.get("bomb_kind", "FAB-500"))
        self.min_speed = float(cfg.get("min_speed_kmh", 60))
        self._sess = requests.Session()
        self._sess.trust_env = False

    def set_kind(self, name: str) -> None:
        self.bomb_kind = ballistics.resolve(name)

    def sample(self) -> dict | None:
        try:
            r = self._sess.get(BASE + "/state", timeout=2)
            st = json.loads(r.content.decode("utf-8"))
        except Exception:                  # noqa: BLE001
            return None
        if not st.get("valid"):
            return None
        h = st.get("H, m")
        vy = st.get("Vy, m/s")
        tas = st.get("TAS, km/h")
        ias = st.get("IAS, km/h")
        if h is None or vy is None or tas is None:
            return None
        tas_ms = float(tas) / 3.6
        vy = float(vy)
        if tas_ms * 3.6 < self.min_speed:
            return None                     # 滑行/起飞阶段不评估
        vh = math.sqrt(max(0.0, tas_ms * tas_ms - vy * vy))
        kind = ballistics.resolve(self.bomb_kind)
        preset = ballistics.PRESETS.get(kind)
        if not preset:
            return None
        d = ballistics.simulate(float(h), vy, vh, preset["k"])
        vac_t, vac_r = ballistics.range_vacuum(float(h), vy, vh)
        return {
            "h": float(h), "vy": vy, "tas": float(tas), "ias": float(ias or 0),
            "vh": vh * 3.6,
            "range": d["range"], "t_fall": d["t"],
            "vac_range": vac_r, "vac_t": vac_t,
            "kind": kind, "k": preset["k"],
        }

    def run(self) -> None:
        while not self.stop_evt.is_set():
            if not self.enabled.is_set():
                self.stop_evt.wait(0.5)
                continue
            try:
                self.on_update(self.sample())
            except Exception as e:         # noqa: BLE001
                self.on_log(f"[弹道] {e}")
                self.on_update(None)
            self.stop_evt.wait(self.interval)

    def stop(self) -> None:
        self.stop_evt.set()


class DropWindow:
    """两行小条：前置距离 / 滞空时间 + 当前飞行状态。"""

    def __init__(self, master, cfg: dict):
        self.cfg = cfg
        self.scale = ov._dpi_scale()
        self.w = int(cfg.get("width", 300) * self.scale)
        self.h = int(cfg.get("height", 58) * self.scale)
        x = int(cfg.get("x", 9) * self.scale)
        y = int(cfg.get("y", 470) * self.scale)
        fp = int(cfg.get("font_px", 17) * self.scale)
        sp = int(cfg.get("font_small", 12) * self.scale)

        self.root = tk.Toplevel(master)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self._alpha = float(cfg.get("alpha", 0.9))
        self._visible = bool(cfg.get("visible", False))
        self.root.attributes("-alpha", self._alpha if self._visible else 0.0)
        self.root.configure(bg="#010101")

        self.cv = tk.Canvas(self.root, width=self.w, height=self.h,
                            bg="#010101", highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.root.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self.root.update_idletasks()
        self.hwnd = ov._top_hwnd(self.root)
        self._ex = user32.GetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE)
        self._ct = bool(cfg.get("click_through", True))
        self._apply_style()

        self._font = ("Microsoft YaHei UI", -fp)
        self._small = ("Segoe UI", -sp)
        self._pending = None
        self._has = False
        self._lock = threading.Lock()
        self.root.after(60, self._drain)
        self._draw(None)

    def _apply_style(self) -> None:
        ex = self._ex | WS_EX_TOOLWINDOW
        if self._ct:
            ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        user32.SetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE, ex)
        self._ex = ex

    # ── 线程安全投递 ──
    def update(self, d: dict | None) -> None:
        with self._lock:
            self._pending = d
            self._has = True

    def _drain(self) -> None:
        with self._lock:
            has, got = self._has, self._pending
            self._has = False
        if has:
            self._draw(got)
        self.root.after(60, self._drain)

    # ── 绘制 ──
    def _draw(self, d: dict | None) -> None:
        self.cv.delete("all")
        s = self.scale
        pad = int(10 * s)
        mid = self.h // 2
        self.cv.create_rectangle(0, 0, self.w, self.h, fill="#000000", outline="")

        if not d:
            self.cv.create_text(pad, mid, anchor="w", fill=COLOR_IDLE,
                                font=self._small, text="弹道：不在对局 / 速度过低")
            return

        rng = d["range"]
        t = d["t_fall"]
        # 前置距离（km 或 m）
        rtxt = f"{rng / 1000:.2f} km" if rng >= 1000 else f"{rng:.0f} m"
        # 按距离着色：越近越实用
        col = COLOR_OK if rng >= 800 else COLOR_WARN
        self.cv.create_text(pad, mid - int(7 * s), anchor="w", fill=col,
                            font=self._font, text=f"前置 {rtxt}")
        self.cv.create_text(self.w - pad, mid - int(7 * s), anchor="e",
                            fill=COLOR_HIT, font=self._font,
                            text=f"落地 {t:.1f}s")
        # 第二行：当前状态，便于核对输入是否合理
        sub = (f"H{d['h']:.0f}m · 地速{d['vh']:.0f} · {d['kind']}")
        self.cv.create_text(pad, mid + int(16 * s), anchor="w",
                            fill=COLOR_IDLE, font=self._small, text=sub)

    # ── 显隐 ──
    @property
    def visible(self) -> bool:
        return self._visible

    def set_visible(self, on: bool) -> None:
        self._visible = bool(on)

        def _do():
            try:
                self.root.attributes("-alpha", self._alpha if self._visible else 0.0)
            except Exception:              # noqa: BLE001
                pass
            self._apply_style()
        try:
            self.root.after(0, _do)
        except Exception:                  # noqa: BLE001
            pass

    def destroy(self) -> None:
        try:
            self.root.destroy()
        except Exception:                  # noqa: BLE001
            pass


class CenterLine:
    """贯穿屏幕中心的淡绿色竖线：保持航向/对正的视觉基准。

    与轰炸点指示器同步显隐（同一开关），3px 宽、全屏高、鼠标穿透。
    """

    def __init__(self, master, cfg: dict, screen: tuple[int, int, int]):
        self.cfg = cfg
        self.scale = ov._dpi_scale()
        self.sw, self.sh, self.sx = screen
        self._visible = bool(cfg.get("visible", False))
        self.color = str(cfg.get("line_color", "#7FD3A0"))
        self.alpha = float(cfg.get("line_alpha", 0.45))
        self.wpx = max(2, int(cfg.get("line_width", 2) * self.scale))

        self.root = tk.Toplevel(master)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=self.color)
        # 先设 alpha（tkinter 会重写一次窗口样式），再补 TRANSPARENT，
        # 否则设完样式再改 alpha 会把 TRANSPARENT 清掉，导致鼠标点到竖线。
        self.root.attributes("-alpha", self.alpha if self._visible else 0.0)
        x = self.sx + (self.sw - self.wpx) // 2
        self.root.geometry(f"{self.wpx}x{self.sh}+{x}+0")
        self.root.update_idletasks()
        self.hwnd = ov._top_hwnd(self.root)
        self._click_through()
        self._apply()

    def _click_through(self) -> None:
        """给顶层和所有子窗口都加 TRANSPARENT，确保鼠标完全穿透。"""
        for h in (self.hwnd, self.root.winfo_id()):
            try:
                ex = user32.GetWindowLongW(wt.HWND(h), GWL_EXSTYLE)
                user32.SetWindowLongW(
                    wt.HWND(h), GWL_EXSTYLE,
                    ex | WS_EX_TOOLWINDOW | WS_EX_LAYERED
                    | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
            except Exception:              # noqa: BLE001
                pass

    def _apply(self) -> None:
        try:
            self.root.attributes("-alpha", self.alpha if self._visible else 0.0)
        except Exception:                  # noqa: BLE001
            pass
        # tkinter 改 alpha 后可能重置样式，这里立即补回
        self._click_through()

    def set_visible(self, on: bool) -> None:
        self._visible = bool(on)
        try:
            self.root.after(0, self._apply)
        except Exception:                  # noqa: BLE001
            pass

    def destroy(self) -> None:
        try:
            self.root.destroy()
        except Exception:                  # noqa: BLE001
            pass
