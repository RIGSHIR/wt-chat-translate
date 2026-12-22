# -*- coding: utf-8 -*-
"""
轰炸辅助：目标方位 + 弹道解算

两部分相互独立，缺哪部分就只显示另一部分：

1) 目标方位（来自 /map_obj.json）
   - point_of_interest / bombing_point 是点（x/y）
   - airfield 是区域（sx/sy/ex/ey），取四角中点
   - 按 color[] 过滤敌方（红多绿少）
   - 算出相对机头的偏角 + 角度条 + 距离

2) 弹道（来自 /state 的 H / Vy / TAS）
   - 若此刻投放的水平射程（前置距离）与滞空时间
   - 有目标时追加「到投放点还有几秒」

目标选了哪个不做猜测：默认优先 point_of_interest、否则 nearest 取最近；
index 模式按地图目标顺序对应游戏的「轰炸任务目标 N」。
手动切换（手机页按钮 / Ctrl+F10）会按距离依次循环全部候选，再回自动。
全真下看不到敌人时，第 2 部分照样工作。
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

COLOR_ALIGNED = "#7FD3A0"
COLOR_NEAR = "#F0C860"
COLOR_FAR = "#FF8A6B"
COLOR_IDLE = "#8A8A8A"
COLOR_HIT = "#9CFF9C"

# 目标类型中文名（手机页 / 日志用）
TYPE_CN = {"point_of_interest": "兴趣点", "airfield": "机场",
           "bombing_point": "战区"}


def clock_text(ang: float) -> str:
    """偏角（正=右）转钟面：12 点正前、3 点右 90、9 点左 90。半小时粒度。"""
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
    """读 map_obj 算目标方位；读 state 算弹道。"""

    def __init__(self, cfg: dict, on_update, on_log=print):
        super().__init__(daemon=True, name="bombsite")
        self.cfg = cfg
        self.on_update = on_update
        self.on_log = on_log
        self.stop_evt = threading.Event()
        self.enabled = threading.Event()
        if cfg.get("visible", False):
            self.enabled.set()
        self.interval = float(cfg.get("interval", 0.2))
        self.smooth = max(0, int(cfg.get("smoothing", 3)))
        self._buf: list[tuple[float, float]] = []

        self.types = list(cfg.get("target_types",
                                  ["point_of_interest", "airfield", "bombing_point"]))
        self.enemy_only = bool(cfg.get("enemy_only", True))
        self.mode = str(cfg.get("target_mode", "index")).lower()
        self.index = max(1, int(cfg.get("target_index", 1)))
        self.manual = 0          # 0 = 自动；>0 = 手动选中的候选序号（按距离，1 = 最近）
        self.manual_on = bool(cfg.get("manual_target", False))
        # 手动选择开关：关闭时完全沿用自动逻辑（兴趣点优先 / 最近）
        self._order: list[str] = []   # 最近一次样本按距离排好的候选类型
        self.count = 0
        self.bomb_kind = ballistics.resolve(str(cfg.get("bomb_kind", "FAB-500")))
        # 阻力校准系数：拆包 dragCx 直接算出的 k 偏乐观（终端速度 800-1200 m/s，
        # 真实炸弹 250-350），实测校准后需要放大。1.0 = 不做修正。
        self.k_scale = float(cfg.get("k_scale", 1.0))
        # 目标海拔：炸弹下落距离是「飞机海拔 − 目标海拔」。
        # 接口拿不到地形高度（radio_altitude 常为 0），只能手填。
        self.target_alt = float(cfg.get("target_alt_m", 0.0))
        self.min_speed = float(cfg.get("min_speed_kmh", 60))
        self.scale = 65536.0
        self._grid_ok = False
        self._sess = requests.Session()
        self._sess.trust_env = False

    # ── 目标切换 ──
    def cycle(self) -> int:
        n = max(1, self.count)
        self.index = self.index % n + 1
        return self.index

    def set_manual_on(self, on: bool) -> None:
        """手机页开关：开 = 允许手动选目标；关 = 回到自动逻辑并清掉手选。"""
        self.manual_on = bool(on)
        if not self.manual_on:
            self.manual = 0

    def step_target(self, delta: int):
        """手动加减目标：状态 0=自动，1..N=按距离排序的候选序号，加减均循环。

        候选是以本机为圆心、按距离排序的全部目标（兴趣点/机场/轰炸点都算）。
        delta > 0 向后（0→1→…→N→0），delta < 0 向前（0→N→…→1→0）。
        返回 (序号, 候选数, 类型中文名)；序号 0 表示自动。
        """
        n = self.count
        if not self.manual_on or n <= 0:
            if n <= 0:
                self.manual = 0
            return 0, n, ""
        step = 1 if delta >= 0 else -1
        nxt = (self.manual + step) % (n + 1)
        self.manual = nxt
        self._buf.clear()             # 换目标了，平滑缓冲不能拖旧方向
        if not nxt:
            return 0, n, ""
        order = self._order or []
        typ = order[(nxt - 1) % len(order)] if len(order) == n else ""
        return nxt, n, TYPE_CN.get(typ, typ)

    def next_target(self):
        """Ctrl+F10 用：等价于 +1。"""
        return self.step_target(1)

    def set_kind(self, name: str) -> None:
        self.bomb_kind = ballistics.resolve(name)

    # ── HTTP ──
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

    # ── 坐标与敌我 ──
    def _center(self, o: dict):
        """点对象用 x/y；区域对象（机场）用四角中点。"""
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
        """color[] 判敌我：红多绿少=敌。自己黄(250,200,30)不算。"""
        c = o.get("color[]")
        if isinstance(c, list) and len(c) >= 3:
            try:
                r, g = float(c[0]), float(c[1])
                return r > 180 and g < 120
            except Exception:              # noqa: BLE001
                pass
        s = str(o.get("color") or "").lower()
        return s in ("#fa0c00", "#ff0000")

    # ── 弹道 ──
    def _release(self, dist_m: float | None, st: dict) -> dict | None:
        """前置距离 / 滞空时间；有目标距离时再算倒计时。"""
        preset = ballistics.PRESETS.get(self.bomb_kind)
        if not preset or not st.get("valid"):
            return None
        h = st.get("H, m")
        vy = st.get("Vy, m/s")
        tas = st.get("TAS, km/h")
        if h is None or vy is None or tas is None:
            return None
        tas_ms = float(tas) / 3.6
        if tas_ms * 3.6 < self.min_speed:
            return None
        vy = float(vy)
        vh = math.sqrt(max(0.0, tas_ms * tas_ms - vy * vy))
        # 实际下落高度 = 飞机海拔 − 目标海拔
        h_eff = float(h) - self.target_alt
        if h_eff < 50.0:                    # 已在目标高度以下，无意义
            return None
        kk = preset["k"] * self.k_scale
        d = ballistics.simulate(h_eff, vy, vh, kk)
        out = {"range": d["range"], "t_fall": d["t"], "h": float(h),
               "h_eff": h_eff, "target_alt": self.target_alt,
               "vh": vh * 3.6, "kind": self.bomb_kind,
               "k": kk, "k_scale": self.k_scale,
               "t": None, "overshoot": False}
        if dist_m is not None:
            rc = ballistics.release_countdown(dist_m, h_eff, vy, vh, kk)
            out.update(t=rc["t"], overshoot=rc["overshoot"])
        return out

    def sample(self) -> dict | None:
        out: dict = {"target": None, "release": None}
        # 1) 飞行状态 → 弹道
        try:
            st = self._get("/state")
        except Exception:                  # noqa: BLE001
            st = {}
        if not self._grid_ok:
            self._sync_grid()

        # 2) 目标
        try:
            objs = self._get("/map_obj.json")
        except Exception:                  # noqa: BLE001
            objs = None
        me = None
        targets = []
        if isinstance(objs, list) and objs:
            for o in objs:
                if o.get("icon") == "Player" or o.get("self") is True:
                    me = o
            for t in self.types:
                for o in objs:
                    if o.get("type") != t:
                        continue
                    if self.enemy_only and not self._is_enemy(o):
                        continue
                    c = self._center(o)
                    if c is None:
                        continue
                    targets.append({"x": c[0], "y": c[1], "type": t})
        self.count = len(targets)

        if me is not None and targets:
            px, py = float(me["x"]), float(me["y"])
            dx = float(me.get("dx") or 0.0)
            dy = float(me.get("dy") or -1.0)
            if dx == 0.0 and dy == 0.0:
                dy = -1.0
            # 选择优先级：
            #   1) 手动指定（手机页按钮 / Ctrl+F10 循环）——按距离排序的全部候选
            #   2) 有 point_of_interest 就只用它（游戏标出的轰炸兴趣点就是任务点）
            #   3) 否则按 mode：nearest 取最近 / index 按地图顺序
            by_d = sorted(targets, key=lambda t: math.hypot(t["x"] - px, t["y"] - py))
            self._order = [t["type"] for t in by_d]
            pois = [t for t in targets if t["type"] == "point_of_interest"]
            if self.manual_on and self.manual and by_d:
                mi = (self.manual - 1) % len(by_d)
                pick, idx, how, cnt = by_d[mi], mi + 1, "manual", len(by_d)
            elif pois:
                pick = min(pois, key=lambda t: math.hypot(t["x"] - px, t["y"] - py))
                idx, how, cnt = None, "poi", len(pois)
            elif self.mode == "index":
                idx = min(self.index, len(targets)) - 1
                pick = targets[idx]
                idx, how, cnt = idx + 1, self.mode, len(targets)
            else:
                pick, idx, how, cnt = by_d[0], None, self.mode, len(targets)
            vx, vy_ = pick["x"] - px, pick["y"] - py
            dist = math.hypot(vx, vy_) * self.scale
            dot = dx * vx + dy * vy_
            cross = dx * vy_ - dy * vx
            raw = math.degrees(math.atan2(cross, dot))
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
            out["target"] = {"angle": ang, "dist": dist, "name": pick["type"],
                             "index": idx, "count": cnt,
                             "source": how}
            out["release"] = self._release(dist, st)
        else:
            self._buf.clear()
            self._order = []
            out["release"] = self._release(None, st)
        if out["target"] is None and out["release"] is None:
            return None
        return out

    def run(self) -> None:
        while not self.stop_evt.is_set():
            if not self.enabled.is_set():
                self.stop_evt.wait(0.5)
                continue
            try:
                self.on_update(self.sample())
            except Exception as e:         # noqa: BLE001
                self.on_log(f"[轰炸] {e}")
                self.on_update(None)
            self.stop_evt.wait(self.interval)

    def stop(self) -> None:
        self.stop_evt.set()


class BombsiteWindow:
    """两行小条：目标方位/角度条 + 弹道数据。"""

    def __init__(self, master, cfg: dict):
        self.cfg = cfg
        self.scale = ov._dpi_scale()
        self.tol = float(cfg.get("align_tolerance", 0.2))
        self.bar_range = float(cfg.get("bar_range", 5.0))
        self.w = int(cfg.get("width", 320) * self.scale)
        self.h = int(cfg.get("height", 74) * self.scale)
        x = int(cfg.get("x", 9) * self.scale)
        y = int(cfg.get("y", 470) * self.scale)
        fp = int(cfg.get("font_px", 17) * self.scale)
        sp = int(cfg.get("font_small", 11) * self.scale)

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
        r1 = int(20 * s)          # 第一行基线
        r2 = int(52 * s)          # 第二行基线
        self.cv.create_rectangle(0, 0, self.w, self.h, fill="#000000", outline="")

        if not d:
            self.cv.create_text(pad, self.h // 2, anchor="w", fill=COLOR_IDLE,
                                font=self._small, text="轰炸辅助：不在对局 / 速度过低")
            return

        tgt = d.get("target")
        rel = d.get("release")

        # ── 第一行：目标方位 ──
        if tgt:
            ang = tgt["angle"]
            aa = abs(ang)
            right = ang > 0
            dist = tgt["dist"]
            if aa <= self.tol:
                col, arrow, txt = COLOR_ALIGNED, "▲", "已对准"
            else:
                col = COLOR_NEAR if aa <= self.bar_range else COLOR_FAR
                arrow = "▶" if right else "◀"
                txt = f"{aa:.2f}°" if aa < 10 else f"{aa:.1f}°"
            lead = ""
            if tgt.get("source") == "manual" and tgt.get("index"):
                lead = f"[{tgt['index']}]"
            self.cv.create_text(pad, r1, anchor="w", fill=col, font=self._font,
                                text=f"{lead}{arrow} {txt}")
            # 编号下面：目标类型（战区 / 机场）
            typ_txt = TYPE_CN.get(str(tgt.get("name") or ""), "")
            if typ_txt:
                self.cv.create_text(pad, int(38 * s), anchor="w",
                                    fill=COLOR_IDLE, font=self._small,
                                    text=typ_txt)
            # 角度条
            cx = self.w // 2
            half = int(46 * s)
            self.cv.create_line(cx - half, r1, cx + half, r1,
                                fill="#3A3A3A", width=max(1, int(1 * s)))
            for t in (-1, 1):
                self.cv.create_line(cx + t * half, r1 - int(4 * s),
                                    cx + t * half, r1 + int(4 * s),
                                    fill="#3A3A3A", width=max(1, int(1 * s)))
            self.cv.create_line(cx, r1 - int(8 * s), cx, r1 + int(8 * s),
                                fill="#707070", width=max(1, int(2 * s)))
            ratio = ang / self.bar_range
            mx = cx + int(max(-1.0, min(1.0, ratio)) * half)
            if abs(ratio) > 1.0:
                t = int(5 * s)
                dd = 1 if ratio > 0 else -1
                self.cv.create_polygon(mx + dd * t, r1, mx - dd * t, r1 - t,
                                       mx - dd * t, r1 + t, fill=col, outline="")
            else:
                rr = int(3.5 * s)
                self.cv.create_oval(mx - rr, r1 - rr, mx + rr, r1 + rr,
                                    fill=col, outline="")
            dtxt = f"{dist / 1000:.1f} km" if dist >= 1000 else f"{dist:.0f} m"
            self.cv.create_text(self.w - pad, r1, anchor="e", fill="#EDEDED",
                                font=self._font, text=dtxt)
        else:
            self.cv.create_text(pad, r1, anchor="w", fill=COLOR_IDLE,
                                font=self._font,
                                text="无目标（全真下看不到敌人时正常）")

        # ── 第二行：弹道 ──
        if rel:
            rng = rel["range"]
            part = f"前置 {rng / 1000:.2f}km / {rel['t_fall']:.0f}s"
            if rel.get("t") is not None:
                tt = rel["t"]
                if rel.get("overshoot"):
                    part += " · 已过头"
                elif tt <= 0.5:
                    part += " · 投放！"
                else:
                    part += f" · 投弹 {tt:.1f}s"
            col = COLOR_HIT if "投放！" in part else COLOR_IDLE
            self.cv.create_text(pad, r2, anchor="w", fill=col,
                                font=self._small, text=part)
            # 右侧：飞行状态
            st = f"H{rel['h']:.0f} {rel['vh']:.0f}km/h {rel['kind']}"
            if rel.get("target_alt"):
                st += f" -{rel['target_alt']:.0f}m"
            self.cv.create_text(self.w - pad, r2, anchor="e", fill=COLOR_IDLE,
                                font=self._small, text=st)
        else:
            self.cv.create_text(pad, r2, anchor="w", fill=COLOR_IDLE,
                                font=self._small, text="弹道：等待有效高度/速度")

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
    """屏幕中心竖线 + 倒计时标尺（十等分刻度 + 滚动横条）。

    为什么不用一个大画布窗口：实测 layered 窗口一旦加 WS_EX_TRANSPARENT
    （鼠标穿透），色键（transparentcolor）就会失效，整个窗口变不透明黑块；
    而不加穿透又会挡住鼠标点击。两条路都走不通。

    所以改为**一组纯色小窗口**：每个窗口只用一个纯色背景 + 整体 alpha，
    这是 overlay 字幕层已验证可行的组合。竖线 1 个、刻度 10 个、
    横条 1 个，共 12 个，各自独立定位。
    """

    def __init__(self, master, cfg: dict, screen: tuple[int, int, int]):
        self._master = master
        self.cfg = cfg
        self.scale = ov._dpi_scale()
        self.sw, self.sh, self.sx = screen
        self._visible = bool(cfg.get("visible", False))
        self.color = str(cfg.get("line_color", "#7FD3A0"))
        self.alpha = float(cfg.get("line_alpha", 0.5))
        self.linew = max(2, int(cfg.get("line_width", 2) * self.scale))
        self.ticks = max(3, int(cfg.get("tick_count", 10)))
        self.tick_len = max(4, int(cfg.get("tick_len", 7) * self.scale))
        self.bar_len = max(8, int(cfg.get("bar_len", 22) * self.scale))
        self.bar_thick = max(2, int(cfg.get("bar_thick", 3) * self.scale))
        self.full = float(cfg.get("countdown_full", 10))
        self.bar_ok = str(cfg.get("bar_color", "#FFFFFF"))
        self.bar_warn = str(cfg.get("bar_color_warn", "#FFD24D"))
        self.bar_hot = str(cfg.get("bar_color_hot", "#FF4D4D"))
        self._t = None
        self._wins: list[tk.Toplevel] = []

        self.cx = self.sx + self.sw // 2
        self.cy = self.sh // 2

        # 竖线
        self.line = self._mk(self.linew, self.sh, self.cx - self.linew // 2, 0,
                             self.color)
        # 上半屏十等分刻度：中间实段 + 两侧细段合成一条
        for i in range(1, self.ticks + 1):
            y = int(self.cy - i * (self.cy / float(self.ticks)))
            half = self.tick_len if i % 5 else int(self.tick_len * 1.8)
            th = max(1, int(1 * self.scale))
            self._mk(half * 2, th, self.cx - half, y - th // 2, self.color)
        # 横条（最后创建，压在刻度之上）
        self.bar = self._mk(self.bar_len * 2, self.bar_thick,
                            self.cx - self.bar_len, -100, self.bar_ok)
        self._apply()

    # ── 单个纯色窗口 ──
    def _mk(self, w: int, h: int, x: int, y: int, color: str) -> tk.Toplevel:
        win = tk.Toplevel(self.root_master())
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=color)
        win.attributes("-alpha", self.alpha if self._visible else 0.0)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.update_idletasks()
        hwnd = ov._top_hwnd(win)
        try:
            ex = user32.GetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE)
            user32.SetWindowLongW(
                wt.HWND(hwnd), GWL_EXSTYLE,
                ex | WS_EX_TOOLWINDOW | WS_EX_LAYERED
                | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        except Exception:                  # noqa: BLE001
            pass
        self._wins.append(win)
        return win

    def root_master(self):
        return self._master

    # ── 倒计时横条 ──
    def update_countdown(self, t) -> None:
        self._t = t
        if not self._visible:
            return
        try:
            self.bar.after(0, lambda: self._move_bar(self._t))
        except Exception:                  # noqa: BLE001
            pass

    def _move_bar(self, t) -> None:
        try:
            tv = float(t)
        except Exception:                  # noqa: BLE001
            self.bar.geometry(f"{self.bar_len * 2}x{self.bar_thick}+"
                              f"{self.cx - self.bar_len}+{-100}")
            return
        if tv < -0.2 or tv > self.full:
            self.bar.geometry(f"{self.bar_len * 2}x{self.bar_thick}+"
                              f"{self.cx - self.bar_len}+{-100}")
            return
        frac = max(0.0, min(1.0, tv / self.full))
        y = int(self.cy - frac * self.cy) - self.bar_thick // 2
        col = self.bar_hot if tv <= 0.5 else (
            self.bar_warn if tv <= 3 else self.bar_ok)
        try:
            self.bar.configure(bg=col)
        except Exception:                  # noqa: BLE001
            pass
        self.bar.geometry(f"{self.bar_len * 2}x{self.bar_thick}+"
                          f"{self.cx - self.bar_len}+{y}")

    # ── 显隐 ──
    def _apply(self) -> None:
        a = self.alpha if self._visible else 0.0
        for w in self._wins:
            try:
                w.attributes("-alpha", a)
            except Exception:              # noqa: BLE001
                pass

    def set_visible(self, on: bool) -> None:
        self._visible = bool(on)
        try:
            self._wins[0].after(0, self._apply)
        except Exception:                  # noqa: BLE001
            pass
        if self._visible and self._t is not None:
            self.update_countdown(self._t)

    def destroy(self) -> None:
        for w in self._wins:
            try:
                w.destroy()
            except Exception:              # noqa: BLE001
                pass
