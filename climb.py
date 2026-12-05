# -*- coding: utf-8 -*-
"""
最佳爬升速度：数据驱动的自适应估计 + 中心竖线

原理：给定高度/重量/推力，爬升率 Vy 随指示空速 IAS 变化呈抛物线状，
在某速度取最大值。本模块不去猜机型参数，而是采集自己的 (IAS, Vy) 样本，
按 IAS 分桶、每桶取中位数（抗噪），Vy 最高的桶即最佳爬升速度区间。

样本需覆盖足够速度范围（换几个速度爬升一段）才能收敛；
未收敛时显示「学习中」并给出当前覆盖面。
"""
from __future__ import annotations

import ctypes
import json
import statistics
import threading
import tkinter as tk
from collections import deque
from ctypes import wintypes as wt

import requests

import overlay as ov

user32 = ctypes.windll.user32
BASE = "http://127.0.0.1:8111"
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080

COLOR_OK = "#7FD3A0"
COLOR_HINT = "#F0C860"
COLOR_DIM = "#8A8A8A"


class ClimbAdvisor(threading.Thread):
    """采样 /state，学习 (IAS, Vy) 关系并推荐最佳爬升速度。"""

    def __init__(self, cfg: dict, on_update, on_log=print, data_path=None):
        super().__init__(daemon=True, name="climb")
        self.cfg = cfg
        self.on_update = on_update
        self.on_log = on_log
        self.stop_evt = threading.Event()
        self.enabled = threading.Event()
        if cfg.get("visible", False):
            self.enabled.set()
        self.interval = float(cfg.get("interval", 0.5))
        self.bucket = float(cfg.get("bucket_kmh", 25))
        self.per_bucket = int(cfg.get("samples_per_bucket", 15))
        self.min_buckets = int(cfg.get("min_buckets", 2))
        self.min_span = float(cfg.get("min_span_kmh", 25))
        self.climb_min = float(cfg.get("climb_min_mps", 3.0))   # 低于此不当作爬升样本
        self.band_m = float(cfg.get("alt_band_m", 3000))         # 高度分层厚度
        self.data: dict[int, deque] = {}
        self.plane = ""
        self.band = 0
        self._sess = requests.Session()
        self._sess.trust_env = False
        # 跨会话持久化：{plane: {"band": {bucket: [vy,...]}}}
        self.data_path = data_path
        self._db: dict = {}
        self._dirty = 0
        self._load()

    def _state(self) -> dict | None:
        try:
            r = self._sess.get(BASE + "/state", timeout=2)
            return json.loads(r.content.decode("utf-8"))
        except Exception:                  # noqa: BLE001
            return None

    def _plane_type(self) -> str:
        try:
            r = self._sess.get(BASE + "/indicators", timeout=2)
            return str(json.loads(r.content.decode("utf-8")).get("type") or "")
        except Exception:                  # noqa: BLE001
            return ""

    # ── 持久化 ──
    def _load(self) -> None:
        if not self.data_path:
            return
        try:
            from pathlib import Path
            p = Path(self.data_path)
            if p.exists():
                self._db = json.loads(p.read_text("utf-8")) or {}
                n = sum(len(v) for pl in self._db.values()
                        for bd in pl.values() for v in bd.values())
                self.on_log(f"[爬升] 已载入历史样本 {n} 条（{len(self._db)} 种机型）")
        except Exception as e:             # noqa: BLE001
            self.on_log(f"[爬升] 读取历史失败：{e}")

    def _save(self, force: bool = False) -> None:
        if not self.data_path or not self._dirty:
            return
        if not force and self._dirty < 15:
            return
        try:
            from pathlib import Path
            p = Path(self.data_path)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._db, ensure_ascii=False), "utf-8")
            tmp.replace(p)
            self._dirty = 0
        except Exception:                  # noqa: BLE001
            pass

    def _bucket_key(self, ias: float) -> str:
        return str(int(ias // self.bucket) * int(self.bucket))

    def feed(self, ias: float, vy: float) -> None:
        if vy < self.climb_min:
            return                          # 不在爬升，不作为样本
        b = int(ias // self.bucket)
        d = self.data.setdefault(b, deque(maxlen=self.per_bucket))
        d.append(vy)
        # 同时写进持久化库
        if self.data_path and self.plane:
            pl = self._db.setdefault(self.plane, {})
            bd = pl.setdefault(str(int(self.band)), {})
            lst = bd.setdefault(self._bucket_key(ias), [])
            lst.append(round(vy, 2))
            if len(lst) > 40:
                del lst[:len(lst) - 40]
            self._dirty += 1

    def best(self) -> dict | None:
        """只看当前机型 + 当前高度带（历史与会话内合并）。"""
        scores: dict[float, float] = {}
        # 会话内样本优先
        for b, d in self.data.items():
            if len(d) >= 3:
                scores[b * self.bucket] = statistics.median(d)
        # 历史样本补充
        if self.data_path and self.plane:
            bd = (self._db.get(self.plane) or {}).get(str(int(self.band))) or {}
            for k, lst in bd.items():
                if len(lst) < 5:
                    continue
                v = statistics.median(lst)
                key = float(k)
                if key not in scores or v > scores[key]:
                    scores[key] = v
        if len(scores) < self.min_buckets:
            return None
        lo, hi = min(scores), max(scores)
        span = hi - lo
        if span < self.min_span:
            return None
        bb = max(scores, key=scores.get)
        n = len(self.data.get(int(bb // self.bucket), []))
        return {"best": bb + self.bucket / 2, "span": span,
                "buckets": len(scores), "peak_vy": scores[bb],
                "band": int(self.band), "plane": self.plane}

    def reset(self) -> None:
        self.data.clear()

    def run(self) -> None:
        tick = 0
        while not self.stop_evt.is_set():
            if not self.enabled.is_set():
                self.stop_evt.wait(0.5)
                continue
            st = self._state()
            if st and st.get("valid"):
                ias = st.get("IAS, km/h")
                vy = st.get("Vy, m/s")
                h = st.get("H, m")

                # 机型：每 4 tick（约 2s）查一次；换了机型就换数据表。
                # 注意不能写成 `self.plane != last_plane`——
                # 那样赋值后两边相等，条件永为假，换机型再也不会更新。
                if tick % 4 == 0:
                    cur = self._plane_type()
                    if cur and cur != "dummy_plane" and cur != self.plane:
                        if self.plane:
                            self.on_log(f"[爬升] 换机型 {self.plane} → {cur}，切换数据表")
                        self.plane = cur
                        self.data.clear()
                tick += 1

                # 高度层变了，会话内缓冲也要重新开始（不同高度的最佳速度不同）
                if h is not None:
                    nb = int(float(h) // self.band_m) * int(self.band_m)
                    if nb != self.band:
                        self.band = nb
                        self.data.clear()

                if ias is not None and vy is not None and self.plane:
                    self.feed(float(ias), float(vy))
                    best = self.best()
                    cnt = len([1 for d_ in self.data.values() if len(d_) >= 3])
                    self.on_update({"ias": float(ias), "vy": float(vy),
                                    "best": best, "buckets": cnt,
                                    "plane": self.plane, "band": self.band})
                    self._save()
            self.stop_evt.wait(self.interval)

    def stop(self) -> None:
        self._save(force=True)
        self.stop_evt.set()


class ClimbWindow:
    """紧凑条：最佳爬升速度 vs 当前速度 + 建议。"""

    def __init__(self, master, cfg: dict):
        self.cfg = cfg
        self.scale = ov._dpi_scale()
        self.w = int(cfg.get("width", 300) * self.scale)
        self.h = int(cfg.get("height", 52) * self.scale)
        x = int(cfg.get("x", 9) * self.scale)
        y = int(cfg.get("y", 540) * self.scale)
        fp = int(cfg.get("font_px", 15) * self.scale)
        sp = int(cfg.get("font_small", 11) * self.scale)

        self.root = tk.Toplevel(master)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self._alpha = float(cfg.get("alpha", 0.88))
        self.root.attributes("-alpha", self._alpha if cfg.get("visible", False) else 0.0)
        self.root.configure(bg="#010101")
        self.cv = tk.Canvas(self.root, width=self.w, height=self.h,
                            bg="#010101", highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.root.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self.root.update_idletasks()
        self.hwnd = ov._top_hwnd(self.root)
        ex = user32.GetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE)
        self._ex = (ex | WS_EX_TOOLWINDOW | WS_EX_LAYERED
                    | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        user32.SetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE, self._ex)
        self._font = ("Microsoft YaHei UI", -fp)
        self._small = ("Segoe UI", -sp)
        self._visible = bool(cfg.get("visible", False))
        self._pending = None
        self._has = False
        self._lock = threading.Lock()
        self.root.after(100, self._drain)
        self._draw(None)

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
        self.root.after(120, self._drain)

    # ── 绘制 ──
    def _draw(self, d: dict | None) -> None:
        self.cv.delete("all")
        s = self.scale
        pad = int(10 * s)
        mid = self.h // 2
        self.cv.create_rectangle(0, 0, self.w, self.h, fill="#000000", outline="")

        if not d:
            self.cv.create_text(pad, mid, anchor="w", fill=COLOR_DIM,
                                font=self._small, text="爬升辅助：采样中…")
            return

        ias = d["ias"]
        vy = d["vy"]
        cur = f"{ias:.0f}"
        vy_txt = f"{vy:+.1f} m/s"

        if d.get("best"):
            info = d["best"]
            b = info["best"]
            band = info.get("band")
            rng = f" · {band//1000}-{band//1000+3}km" if band else ""
            pl = info.get("plane") or ""
            if pl:
                rng += f" {pl}"
            diff = ias - b
            if vy <= 0:
                col, hint = COLOR_DIM, "未在爬升"
            elif abs(diff) <= 15:
                col, hint = COLOR_OK, "保持"
            elif diff > 0:
                col, hint = COLOR_HINT, "减速"
            else:
                col, hint = COLOR_HINT, "加速"
            self.cv.create_text(pad, mid - int(6 * s), anchor="w", fill=col,
                                font=self._font, text=f"最佳爬升 {b:.0f}{rng}")
            self.cv.create_text(pad, mid + int(15 * s), anchor="w", fill=COLOR_DIM,
                                font=self._small,
                                text=f"当前 {cur} · {hint}")
        else:
            self.cv.create_text(pad, mid - int(6 * s), anchor="w", fill=COLOR_DIM,
                                font=self._font, text="最佳爬升 学习中")
            cnt = d.get("buckets") or 0
            self.cv.create_text(pad, mid + int(15 * s), anchor="w", fill=COLOR_DIM,
                                font=self._small,
                                text=f"当前 {cur} · 已覆盖 {cnt} 段速度，多飞几局会累积")

        self.cv.create_text(self.w - pad, mid, anchor="e", fill=COLOR_OK,
                            font=self._font, text=vy_txt)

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
            # 补回穿透位（改 alpha 后 tkinter 会重置样式）
            try:
                user32.SetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE, self._ex)
            except Exception:              # noqa: BLE001
                pass
        try:
            self.root.after(0, _do)
        except Exception:                  # noqa: BLE001
            pass

    def destroy(self) -> None:
        try:
            self.root.destroy()
        except Exception:                  # noqa: BLE001
            pass
