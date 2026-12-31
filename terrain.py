# -*- coding: utf-8 -*-
"""
地图地形高度：战区/机场海拔自动查询（8111 不给目标高度，从游戏地形拆包补齐）。

原理：
  1. 8111 /map_obj.json 的战区/机场是归一化地图坐标（0..1）
  2. 游戏回放文件头含当前关卡名（levels/<name>.bin）——自动识别地图
  3. wt-unpack level --heightmap 把地形导出为 16-bit 灰度 PNG + 摆放 JSON
  4. 归一化坐标 × map_info 网格 → 世界米坐标 → 高度图采样 → 海拔

产物 terrain/<level>.png + .json（首次遇到新地图约 5-20 秒，之后毫秒级）。
用途：手机飞行参数页显示战区海拔；dropcalc 的 target_alt_m 可自动填充。

用法：
  python terrain.py                      # 自动识别当前地图并导出
  python terrain.py --level air_israel   # 指定地图
  python terrain.py --probe              # 导出后打印当前所有战区/机场海拔
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
TERRAIN_DIR = HERE / "terrain"
BASE = "http://127.0.0.1:8111"

DEFAULT_UNPACK = Path.home() / "wt-custom-skin/tools/wt-unpack-v0.5.1-windows-x86_64/wt-unpack.exe"
DEFAULT_GAME = Path(r"E:\SteamLibrary\steamapps\common\War Thunder")

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

_sess = requests.Session()
_sess.trust_env = False


def current_level(game: Path) -> str | None:
    """从最新回放文件头读关卡名（回放头是明文 blk 文本，levels/xxx.bin）。

    自动保存的回放在对局开始时写头，所以最新文件的 level 即当前地图。
    注意 mtime 不可靠（头写完后文件句柄长期不刷盘），用文件名里的时间戳，
    只认最近 2 小时内开始的回放；更老的大概率不是当前局。
    """
    rp = game / "Replays"
    if not rp.exists():
        return None
    files = sorted(rp.glob("*.wrpl"), key=lambda p: p.name, reverse=True)
    for f in files[:3]:
        m = re.match(r"#(\d{4})\.(\d{2})\.(\d{2}) (\d{2})\.(\d{2})\.(\d{2})", f.name)
        if m:
            try:
                ts = time.mktime(tuple(int(x) for x in m.groups())
                                 + (0, 0, -1))
                if time.time() - ts > 7200:
                    break
            except Exception:                  # noqa: BLE001
                pass
        try:
            head = f.open("rb").read(4096)
            m = re.search(rb"levels/([a-z_0-9]+)\.bin", head)
            if m:
                return m.group(1).decode("ascii")
        except Exception:                      # noqa: BLE001
            continue
    return None


class Terrain:
    """一张地图的高度图。懒加载 + 双线性采样。线程安全（只读）。"""

    def __init__(self, level: str):
        self.level = level
        self.png = TERRAIN_DIR / f"{level}.png"
        self.meta_path = TERRAIN_DIR / f"{level}.json"
        self._arr = None
        self._meta: dict = {}
        self._lock = threading.Lock()

    def ready(self) -> bool:
        return self.png.exists() and self.meta_path.exists()

    def export(self, unpack: Path, game: Path, on_log=print) -> bool:
        lvl = game / "levels" / f"{self.level}.bin"
        if not lvl.exists():
            on_log(f"[地形] 找不到关卡 {lvl}")
            return False
        TERRAIN_DIR.mkdir(exist_ok=True)
        cmd = [str(unpack), "level", str(lvl),
               "--heightmap", str(self.png), "--terrain", "landmesh"]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=180,
                               creationflags=_NO_WINDOW)
            if r.returncode != 0 or not self.ready():
                # landmesh 不存在时退回 auto（HM2 高度图）
                cmd[-2:] = ["--terrain", "auto"]
                r = subprocess.run(cmd, capture_output=True, timeout=180,
                                   creationflags=_NO_WINDOW)
            if not self.ready():
                on_log(f"[地形] 导出失败：{(r.stderr or b'').decode(errors='replace')[:160]}")
                return False
            on_log(f"[地形] {self.level} 高度图已导出")
            return True
        except Exception as e:                 # noqa: BLE001
            on_log(f"[地形] 导出异常：{e}")
            return False

    def _load(self):
        with self._lock:
            if self._arr is not None:
                return True
            if not self.ready():
                return False
            try:
                import numpy as np
                from PIL import Image
                self._meta = json.loads(self.meta_path.read_text("utf-8"))
                img = Image.open(self.png)
                self._arr = np.asarray(img, dtype=np.float64)
                if self._arr.ndim == 3:
                    self._arr = self._arr[:, :, 0]
                # 8-bit 图（HM2）值域 255；16-bit 值域 65535
                self._vmax = 65535.0 if self._arr.max() > 255 else 255.0
                return True
            except Exception:                  # noqa: BLE001
                return False

    def height_at(self, wx: float, wz: float) -> float | None:
        """世界米坐标（X 东，Z 北）→ 海拔米。双线性插值。"""
        if not self._load():
            return None
        m = self._meta
        cs = float(m["cell_size"])
        fx = (wx - float(m["origin_x"])) / cs
        fy = (wz - float(m["origin_z"])) / cs
        h, w = self._arr.shape
        if not (0 <= fx < w - 1 and 0 <= fy < h - 1):
            return None
        x0, y0 = int(fx), int(fy)
        dx, dy = fx - x0, fy - y0
        a = self._arr
        v = (a[y0, x0] * (1 - dx) * (1 - dy) + a[y0, x0 + 1] * dx * (1 - dy)
             + a[y0 + 1, x0] * (1 - dx) * dy + a[y0 + 1, x0 + 1] * dx * dy)
        hmin, hmax = float(m["height_min"]), float(m["height_max"])
        return hmin + (hmax - hmin) * v / self._vmax


class TerrainService:
    """自动识别地图 + 后台导出 + 战区海拔查询。telemetry 每 2s 调一次 tick。"""

    def __init__(self, cfg: dict | None = None, on_log=print):
        cfg = cfg or {}
        self.unpack = Path(cfg.get("unpack_exe") or DEFAULT_UNPACK)
        self.game = Path(cfg.get("game_dir") or DEFAULT_GAME)
        self.on_log = on_log
        self.terrain: Terrain | None = None
        self.level = ""
        self._exporting = False
        self._last_check = 0.0
        self._cache: dict = {}                 # (level, rx, ry) -> alt

    def tick(self) -> None:
        """低频调用（≥2s）：识别地图变化，必要时后台导出。"""
        now = time.monotonic()
        if now - self._last_check < 2.0 or self._exporting:
            return
        self._last_check = now
        if not self.unpack.exists():
            return
        lvl = current_level(self.game)
        if not lvl or lvl == self.level:
            return
        self.level = lvl
        self._cache.clear()
        t = Terrain(lvl)
        self.terrain = t
        if t.ready():
            self.on_log(f"[地形] 当前地图 {lvl}（高度图已就绪）")
            return
        self._exporting = True

        def _work():
            try:
                t.export(self.unpack, self.game, self.on_log)
            finally:
                self._exporting = False
        threading.Thread(target=_work, daemon=True, name="terrain-export").start()

    def target_alt(self, rx: float, ry: float, kind: str = "") -> float | None:
        """归一化地图坐标（map_obj 的 x/y，0..1）→ 海拔米。

        map_obj 的 y 轴向下（北→南），世界 Z 向北：
        wx = (rx - 0.5) * grid_x;  wz = (0.5 - ry) * grid_y
        水面钳制：死海（israel 图）战区浮在水面，海拔按 0 算；
        机场不钳制（跑道可能真修在负海拔陆地）。
        """
        t = self.terrain
        if t is None or not t.ready():
            return None
        key = (t.level, round(rx, 4), round(ry, 4))
        if key in self._cache:
            alt = self._cache[key]
        else:
            try:
                mi = json.loads(_sess.get(BASE + "/map_info.json",
                                          timeout=0.5).content.decode("utf-8"))
                gs = mi.get("grid_size") or [65536.0, 65536.0]
            except Exception:                  # noqa: BLE001
                gs = [65536.0, 65536.0]
            wx = (rx - 0.5) * float(gs[0])
            wz = (0.5 - ry) * float(gs[1])
            alt = t.height_at(wx, wz)
            if alt is not None:
                self._cache[key] = alt
        if (alt is not None and alt < 0 and "israel" in t.level
                and kind in ("bombing_point", "point_of_interest")):
            return 0.0
        return alt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", default="")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--unpack", default=str(DEFAULT_UNPACK))
    ap.add_argument("--game", default=str(DEFAULT_GAME))
    args = ap.parse_args()
    game, unpack = Path(args.game), Path(args.unpack)
    lvl = args.level or current_level(game)
    if not lvl:
        print("未识别到当前地图（需要 30 分钟内的回放文件）；用 --level 指定")
        return 1
    print(f"地图：{lvl}")
    t = Terrain(lvl)
    if not t.ready():
        if not t.export(unpack, game):
            return 1
    if args.probe:
        objs = json.loads(_sess.get(BASE + "/map_obj.json",
                                    timeout=2).content.decode("utf-8"))
        mi = json.loads(_sess.get(BASE + "/map_info.json",
                                  timeout=2).content.decode("utf-8"))
        gs = mi.get("grid_size") or [65536.0, 65536.0]
        for o in objs:
            typ = o.get("type")
            if typ not in ("bombing_point", "airfield", "point_of_interest"):
                continue
            if "x" in o:
                rx, ry = float(o["x"]), float(o["y"])
            elif "sx" in o:
                rx = (float(o["sx"]) + float(o["ex"])) / 2
                ry = (float(o["sy"]) + float(o["ey"])) / 2
            else:
                continue
            wx, wz = (rx - 0.5) * gs[0], (0.5 - ry) * gs[1]
            alt = t.height_at(wx, wz)
            enemy = str(o.get("color", "")).lower().startswith("#fa")
            print(f"  {typ:<18} {'敌' if enemy else '友'} "
                  f"({rx:.3f},{ry:.3f}) 世界({wx:.0f},{wz:.0f}) "
                  f"海拔 {alt:.0f} m" if alt is not None else
                  f"  {typ} ({rx:.3f},{ry:.3f}) 超出高度图范围")
    return 0


if __name__ == "__main__":
    sys.exit(main())
