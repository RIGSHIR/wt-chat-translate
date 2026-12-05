# -*- coding: utf-8 -*-
"""
轰炸任务点方位指示器

数据来源（全部本地只读）：
  /map_obj.json   自己（icon=Player，含 x,y 位置与 dx,dy 朝向向量）+ 轰炸点坐标
  /map_info.json  grid_size 换算米（65536 单位 ≈ 65536 米）

归一化坐标为屏幕坐标系（y 向下），偏角 > 0 表示目标在右前方。
"""
from __future__ import annotations

import ctypes
import json
import math
import threading
import time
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

COLOR_ALIGNED = "#7FD3A0"
COLOR_NEAR = "#F0C860"
COLOR_FAR = "#FF8A6B"
COLOR_IDLE = "#8A8A8A"
COLOR_HIT = "#9CFF9C"


def clock_text(ang: float) -> str:
    """把相对机头的偏角（正值=右）转成钟面方向。

    12 点 = 正前，3 点 = 右 90°，6 点 = 正后，9 点 = 左 90°。
    保留半小时粒度（如「10 点半」），精确角度由数字给出。
    """
    h = (12.0 + ang / 30.0) % 12.0
    if h < 0.25 or h > 11.75:
        return "12 点"
    h2 = round(h * 2) / 2.0
    if h2 >= 12.0 or h2 < 0.5:
        return "12 点"
    hour = int(h2) or 12
    half = (h2 - int(h2)) > 0.01
    return f"{hour} 点{'半' if half else ''}"


class BombsiteTracker(threading.Thread):
    """轮询地图对象，算出最近轰炸点的距离与相对机头的偏角。"""

    def __init__(self, cfg: dict, on_update, on_log=print):
        super().__init__(daemon=True, name="bombsite")
        self.cfg = cfg
        self.on_update = on_update
        self.on_log = on_log
        self.stop_evt = threading.Event()
        self.interval = float(cfg.get("interval", 0.1))
        self.smooth = max(0, int(cfg.get("smoothing", 3)))   # 平滑窗口（次）
        self._buf: list[tuple[float, float]] = []
        self.enabled = threading.Event()
        # 未开启显示时不去拉数据（省 CPU）；手机页面开关会把两边同步
        if cfg.get("visible", True):
            self.enabled.set()
        self.types = list(cfg.get("target_types",
                                  ["airfield", "bombing_point", "point_of_interest"]))
        self.enemy_only = bool(cfg.get("enemy_only", True))
        self.bomb_kind = str(cfg.get("bomb_kind", "500kg"))
        self.mode = str(cfg.get("target_mode", "index")).lower()
        self.index = max(1, int(cfg.get("target_index", 1)))   # 1-based，对应游戏「目标N」
        self.count = 0                                          # 本次拉到的目标数
        self.scale = 65536.0
        self._sess = requests.Session()
        self._sess.trust_env = False
        self._grid_ok = False

    def cycle(self) -> int:
        """切到下一目标（Ctrl+F10 调用），返回新的下标。"""
        n = max(1, self.count)
        self.index = self.index % n + 1
        return self.index

    def _get(self, path):
        r = self._sess.get(BASE + path, timeout=2)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        return json.loads(r.content.decode("utf-8"))

    def _sync_grid(self) -> None:
        try:
            mi = self._get("/map_info.json")
            gs = mi.get("grid_size") or [65536.0, 65536.0]
            self.scale = float(gs[0]) or 65536.0
            self._grid_ok = True
        except Exception:                  # noqa: BLE001
            pass

    def _center(self, o: dict):
        """点对象用 x/y；区域对象（机场）用四角的中点。"""
        try:
            if "x" in o and "y" in o:
                return float(o["x"]), float(o["y"])
            if all(k in o for k in ("sx", "sy", "ex", "ey")):
                return ((float(o["sx"]) + float(o["ex"])) / 2.0,
                        (float(o["sy"]) + float(o["ey"])) / 2.0)
        except Exception:                  # noqa: BLE001
            pass
        return None

    @staticmethod
    def _is_enemy(o: dict) -> bool:
        """按颜色判敌我。用 color[] 数组更可靠：
        敌方红 (250,12,0)、友方蓝 (23,77,255)、自己黄 (250,200,30)。
        红分量高且绿分量低 → 敌。"""
        c = o.get("color[]")
        if isinstance(c, list) and len(c) >= 3:
            try:
                r, g = float(c[0]), float(c[1])
                return r > 180 and g < 120
            except Exception:              # noqa: BLE001
                pass
        s = str(o.get("color") or "").lower()
        return s in ("#fa0c00", "#ff0000")

    def sample(self) -> dict | None:
        """返回 {'dist': 米, 'angle': 度, 'name': 类型} 或 None"""
        try:
            objs = self._get("/map_obj.json")
        except Exception:                  # noqa: BLE001
            return None
        if not isinstance(objs, list):
            return None
        if not self._grid_ok:
            self._sync_grid()

        me = None
        targets = []
        for o in objs:
            if o.get("icon") == "Player" or o.get("self") is True:
                me = o
        # 按 target_types 的顺序收集（前面的类型优先）。
        # 机场是区域（sx/sy/ex/ey），轰炸点/兴趣点是点（x/y）——
        # 统一转成中心坐标，否则机场会被当成“无坐标”而漏掉。
        for t in self.types:
            for o in objs:
                if o.get("type") != t:
                    continue
                if self.enemy_only and not self._is_enemy(o):
                    continue
                c = self._center(o)
                if c is None:
                    continue
                targets.append({"x": c[0], "y": c[1], "type": t,
                                "color": o.get("color")})
        # Player 可能没带 type；再兜底找一次
        if me is None:
            for o in objs:
                if o.get("type") == "aircraft" and o.get("color", "").lower() == "#fac81e":
                    me = o
                    break
        if me is None or not targets:
            return None

        px, py = float(me["x"]), float(me["y"])
        dx = float(me.get("dx") or 0.0)
        dy = float(me.get("dy") or -1.0)
        if dx == 0.0 and dy == 0.0:
            dy = -1.0

        self.count = len(targets)
        # 选目标：index 模式按数组顺序（对应游戏「轰炸任务目标 N」）；
        # nearest 模式取距离最近的
        if self.mode == "nearest":
            pick = min(targets, key=lambda t:
                       math.hypot(float(t["x"]) - px, float(t["y"]) - py))
            idx = None
        else:
            idx = min(self.index, len(targets)) - 1
            pick = targets[idx]
            idx = idx + 1

        vx, vy = float(pick["x"]) - px, float(pick["y"]) - py
        dist = math.hypot(vx, vy) * self.scale
        dot = dx * vx + dy * vy
        cross = dx * vy - dy * vx
        raw = math.degrees(math.atan2(cross, dot))

        # 平滑：用单位向量求和避免 ±180° 环绕问题（不然 179 与 -179 会平均成 0）
        ang = raw
        if self.smooth > 1:
            self._buf.append((math.sin(math.radians(raw)),
                              math.cos(math.radians(raw))))
            if len(self._buf) > self.smooth:
                self._buf.pop(0)
            if len(self._buf) >= 2:
                s_ = sum(b[0] for b in self._buf)
                c_ = sum(b[1] for b in self._buf)
                if abs(s_) > 1e-9 or abs(c_) > 1e-9:
                    ang = math.degrees(math.atan2(s_, c_))

        out = {"dist": dist, "angle": ang, "angle_raw": raw,
               "name": pick.get("type", "?"),
               "index": idx, "count": len(targets)}
        out["release"] = self._release(dist)
        return out

    def _release(self, dist_m: float) -> dict | None:
        """用当前姿态算到投弹点的倒计时；缺数据或不支持弹种则返回 None。"""
        preset = ballistics.PRESETS.get(ballistics.resolve(self.bomb_kind))
        if not preset:
            return None
        try:
            st = self._get("/state")
        except Exception:                  # noqa: BLE001
            return None
        h = st.get("H, m")
        vy = st.get("Vy, m/s")
        tas = st.get("TAS, km/h")
        if h is None or vy is None or tas is None:
            return None
        tas_ms = float(tas) / 3.6
        vy = float(vy)
        if tas_ms < 20:                    # 太慢（滑行/刚起飞），不评估
            return None
        vh = math.sqrt(max(0.0, tas_ms * tas_ms - vy * vy))
        rc = ballistics.release_countdown(dist_m, float(h), vy, vh, preset["k"])
        rc["kind"] = self.bomb_kind
        return rc

    def run(self) -> None:
        while not self.stop_evt.is_set():
            if not self.enabled.is_set():
                # 已关闭：不拉数据、不耗 CPU
                self._buf.clear()
                self.stop_evt.wait(0.5)
                continue
            try:
                self.on_update(self.sample())
            except Exception as e:         # noqa: BLE001
                self.on_log(f"[轰炸点] {e}")
                self.on_update(None)
            self.stop_evt.wait(self.interval)

    def stop(self) -> None:
        self.stop_evt.set()


class BombsiteWindow:
    """紧凑的置顶指示条：箭头 + 偏角 + 距离。

    作为 overlay 的 Toplevel 子窗口，与其共用 mainloop（一个进程只有一次 mainloop，
    两个独立 Tk 实例各自跑 mainloop 会有线程隐患）。
    """

    def __init__(self, master, cfg: dict):
        self.cfg = cfg
        self.scale = ov._dpi_scale()
        self.tol = float(cfg.get("align_tolerance", 0.2))
        self.bar_range = float(cfg.get("bar_range", 5))   # 横条半量程（度）
        self.w = int(cfg.get("width", 300) * self.scale)
        self.h = int(cfg.get("height", 62) * self.scale)
        self.x = int(cfg.get("x", 9) * self.scale)
        self.y = int(cfg.get("y", 470) * self.scale)
        font_px = int(cfg.get("font_px", 17) * self.scale)
        small_px = int(cfg.get("font_small", 12) * self.scale)

        self.root = tk.Toplevel(master)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", float(cfg.get("alpha", 0.82)))
        self.root.configure(bg=ov.KEY if hasattr(ov, "KEY") else "#010101")

        self.cv = tk.Canvas(self.root, width=self.w, height=self.h,
                            bg="#010101", highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)

        self.root.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")
        self.root.update_idletasks()
        self.hwnd = ov._top_hwnd(self.root)
        self._ex = user32.GetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE)
        self._ex |= WS_EX_TOOLWINDOW
        self._ct = bool(cfg.get("click_through", True))
        if self._ct:
            self._ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        user32.SetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE, self._ex)

        self._font = ("Microsoft YaHei UI", -font_px)
        self._small = ("Segoe UI", -small_px)
        self._pending = None
        self._has_pending = False
        self._visible = bool(cfg.get("visible", True))
        self._lock = threading.Lock()
        self.root.after(100, self._drain)
        self._draw(None)
        if not self._visible:
            self.root.attributes("-alpha", 0.0)

    # ── 线程安全投递 ──
    def update(self, data: dict | None) -> None:
        with self._lock:
            self._pending = data
            self._has_pending = True

    def _drain(self) -> None:
        with self._lock:
            has = self._has_pending
            got = self._pending
            self._has_pending = False
        if has:
            self._draw(got)
        self.root.after(50, self._drain)      # 20Hz 检查，有新数据才重绘

    # ── 绘制 ──
    def _draw(self, d: dict | None) -> None:
        self.cv.delete("all")
        s = self.scale
        pad = int(10 * s)
        mid_y = self.h // 2

        # 背景条（不透明黑，色键只作用于未绘制区域）
        self.cv.create_rectangle(0, 0, self.w, self.h, fill="#000000", outline="")

        if not d:
            self.cv.create_text(pad, mid_y, anchor="w", fill=COLOR_IDLE,
                                font=self._small, text="无轰炸点 / 不在对局")
            return

        ang = d["angle"]
        dist = d["dist"]
        aa = abs(ang)
        right = ang > 0
        # index 模式下显示目标编号（对应游戏「轰炸任务目标 N」）
        tag = ""
        if d.get("index"):
            tag = f" · {d['index']}/{d.get('count', '?')}"

        if aa <= self.tol:
            color, arrow, txt = COLOR_ALIGNED, "▲", "已对准"
            side = "保持航向"
        else:
            color = COLOR_NEAR if aa <= self.bar_range else COLOR_FAR
            arrow = "▶" if right else "◀"
            # 小角度给两位小数，大角度一位
            txt = f"{aa:.2f}°" if aa < 10 else f"{aa:.1f}°"
            side = clock_text(ang)

        self.cv.create_text(pad, mid_y - int(7 * s), anchor="w", fill=color,
                            font=self._font, text=f"{arrow} {txt}")
        rel = d.get("release")
        extra = ""
        if rel and rel.get("t") is not None:
            tt = rel["t"]
            if rel.get("overshoot"):
                extra = f" · 已过头{rel.get('kind','')}"
            elif tt <= 0.5:
                extra = " · 投放！"
            elif tt < 90:
                extra = f" · 投弹 {tt:.1f}s"
        elif rel is None and d.get("index"):
            extra = ""
        self.cv.create_text(pad + int(1 * s), mid_y + int(17 * s), anchor="w",
                            fill=COLOR_HIT if extra.startswith(" · 投放") else COLOR_IDLE,
                            font=self._small, text=f"{side}{tag}{extra}")

        dtxt = f"{dist / 1000:.1f} km" if dist >= 1000 else f"{dist:.0f} m"
        self.cv.create_text(self.w - pad, mid_y, anchor="e", fill="#EDEDED",
                            font=self._font, text=dtxt)

        # 中间：角度条（±bar_range 满量程，默认 ±5°）
        cx = self.w // 2
        half = int(46 * s)
        self.cv.create_line(cx - half, mid_y, cx + half, mid_y,
                            fill="#3A3A3A", width=max(1, int(1 * s)))
        for t in (-1, 1):
            self.cv.create_line(cx + t * half, mid_y - int(4 * s),
                                cx + t * half, mid_y + int(4 * s),
                                fill="#3A3A3A", width=max(1, int(1 * s)))
        self.cv.create_line(cx, mid_y - int(8 * s), cx, mid_y + int(8 * s),
                            fill="#707070", width=max(1, int(2 * s)))
        ratio = ang / self.bar_range if self.bar_range else 0.0
        over = abs(ratio) > 1.0
        mx = cx + int(max(-1.0, min(1.0, ratio)) * half)
        if over:
            # 超出量程：画三角箭头贴边，表示“比 45° 更大”
            t = int(5 * s)
            d_ = 1 if ratio > 0 else -1
            self.cv.create_polygon(
                mx + d_ * t, mid_y, mx - d_ * t, mid_y - t,
                mx - d_ * t, mid_y + t, fill=color, outline="")
        else:
            r = int(3.5 * s)
            self.cv.create_oval(mx - r, mid_y - r, mx + r, mid_y + r,
                                fill=color, outline="")

    def destroy(self) -> None:
        try:
            self.root.destroy()
        except Exception:                  # noqa: BLE001
            pass

    # ── 显示控制（供手机页面开关调用，任意线程）──
    @property
    def visible(self) -> bool:
        return self._visible

    def set_visible(self, on: bool) -> None:
        self._visible = bool(on)
        a = float(self.cfg.get("alpha", 0.92))

        def _do():
            try:
                self.root.attributes("-alpha", a if self._visible else 0.0)
            except Exception:              # noqa: BLE001
                pass
            # tkinter 改 alpha 会重置窗口样式，必须补回穿透位，
            # 否则鼠标会点到这个小窗口上
            if self._ct:
                try:
                    user32.SetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE, self._ex)
                except Exception:          # noqa: BLE001
                    pass
        try:
            self.root.after(0, _do)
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
