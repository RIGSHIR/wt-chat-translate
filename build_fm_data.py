# -*- coding: utf-8 -*-
"""
机型质量数据库：从游戏本体拆包提取官方飞行模型数据，自动生成 fm_data.json。

总质量 = EmptyMass（FM 官方空重）
       + OilMass（滑油）
       + 挂载质量（默认武器预设：WeaponPreset 定义的武器 blk 路径 + bullets 数）
       + 当前燃油（运行时从 8111 /state 的 Mfuel 实时取，副油箱油已含其中）

数据链（全部来自本机游戏文件，非 wiki 估数）：
  aces.vromfs.bin
    gamedata/flightmodels/fm/<type>.blk        → Mass{EmptyMass, OilMass, MaxFuelMass0}
    gamedata/flightmodels/<type>.blk           → weapon_presets 首项 = 默认挂载；
                                                 WeaponPreset{name} → Weapon{blk, bullets}
    gamedata/flightmodels/weaponpresets/*.blk  → Weapon{slot, preset}（挂哪些预设）
    gamedata/weapons/**/*.blk                  → mass 或 payload{mass}（副油箱/吊舱）

用法：
  python build_fm_data.py --planes su_25tm f_16c_block_50
  python build_fm_data.py --all          # 全部机型（慢）

依赖：wt-unpack.exe（wt-custom-skin 自带）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

DEFAULT_UNPACK = Path.home() / "wt-custom-skin/tools/wt-unpack-v0.5.1-windows-x86_64/wt-unpack.exe"
DEFAULT_GAME = Path(r"E:\SteamLibrary\steamapps\common\War Thunder")

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
_NUM = r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"


def blk_num(text: str, key: str) -> float | None:
    m = re.search(rf"\b{re.escape(key)}:r=({_NUM})", text)
    return float(m.group(1)) if m else None


def blocks(text: str, name: str) -> list[str]:
    """提取 name{...} 块（支持嵌套花括号），返回块体列表。"""
    out = []
    for m in re.finditer(rf"\b{re.escape(name)}\{{", text):
        i = m.end()
        depth = 1
        while i < len(text) and depth:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        out.append(text[m.end():i - 1])
    return out


class FmBuilder:
    def __init__(self, unpack: Path, game: Path):
        self.unpack = unpack
        self.vromfs = game / "aces.vromfs.bin"
        self._cache: dict[str, str | None] = {}
        self._files: list[str] | None = None

    def cat(self, inner: str) -> str | None:
        key = inner.lower()
        if key in self._cache:
            return self._cache[key]
        text = None
        try:
            r = subprocess.run([str(self.unpack), "cat", f"{self.vromfs}:{inner}"],
                               capture_output=True, timeout=30,
                               creationflags=_NO_WINDOW)
            if r.returncode == 0:
                text = r.stdout.decode("utf-8", errors="replace")
        except Exception:                      # noqa: BLE001
            pass
        if text is None and self._files is not None:
            # blk 内引用大小写常与实际路径不一致（rocketGuns vs rocketguns）
            for f in self._files:
                if f.lower() == key:
                    return self.cat(f)
        self._cache[key] = text
        return text

    def files(self) -> list[str]:
        if self._files is None:
            r = subprocess.run([str(self.unpack), "list", str(self.vromfs)],
                               capture_output=True, timeout=120,
                               creationflags=_NO_WINDOW)
            out = r.stdout.decode("utf-8", errors="replace")
            self._files = [ln.split(None, 1)[1].strip() for ln in out.splitlines()
                           if re.match(r"^\s*\d+\s+\S", ln)]
        return self._files

    # ── 武器 blk 质量：mass:r 或 payload{mass:r}（吊舱/副油箱）──
    def weapon_blk_mass(self, path: str) -> float | None:
        t = self.cat(path)
        if not t:
            return None
        m = blk_num(t, "mass")
        if m is None:
            for p in blocks(t, "payload"):
                m = blk_num(p, "mass")
                if m is not None:
                    break
        return m

    # ── 主 blk：WeaponPreset{name} → [(武器blk路径, bullets)] ──
    def preset_defs(self, main: str) -> dict[str, list[tuple[str, int]]]:
        defs: dict[str, list[tuple[str, int]]] = {}
        for body in blocks(main, "WeaponPreset"):
            nm = re.search(r'name:t="([^"]+)"', body)
            if not nm:
                continue
            weapons = []
            for w in blocks(body, "Weapon"):
                bm = re.search(r'blk:t="([^"]+)"', w)
                if not bm:
                    continue
                bl = re.search(r"bullets:i=(\d+)", w)
                weapons.append((bm.group(1), int(bl.group(1)) if bl else 1))
            defs[nm.group(1)] = weapons
        return defs

    # ── 全部武器预设（供实时挂载识别）──
    def all_presets(self, plane: str) -> dict:
        """{预设名: {"payload_kg": x, "note": 明细}}，含全部官方预设。"""
        main = self.cat(f"gamedata/flightmodels/{plane}.blk")
        if not main:
            return {}
        defs = self.preset_defs(main)
        out: dict = {}
        # weapon_presets 列表里的 blk 文件名（新格式 preset{blk} / 旧格式裸 blk）
        files = re.findall(
            r'blk:t="gamedata/flightModels/weaponPresets/([^"]+)"',
            main, re.IGNORECASE)
        for pf in files:
            pt = self.cat(f"gamedata/flightmodels/weaponpresets/{pf}")
            if not pt:
                continue
            name = pf[:-4] if pf.endswith(".blk") else pf
            total, items, missing = 0.0, [], []
            for w in blocks(pt, "Weapon"):
                pm = re.search(r'preset:t="([^"]+)"', w)
                if not pm:
                    continue
                wn = pm.group(1)
                definition = defs.get(wn)
                if definition is None:
                    missing.append(wn)
                    continue
                got = 0.0
                for path, bullets in definition:
                    wm = self.weapon_blk_mass(path)
                    if wm is None:
                        missing.append(Path(path).stem)
                        continue
                    got += wm * bullets
                total += got
                if got > 0:
                    items.append(f"{wn} {got:.0f}kg")
            note = " + ".join(items)
            if missing:
                note += ("（未识别:" + ",".join(sorted(set(missing))[:4]) + "）")
            out[name] = {"payload_kg": round(total, 1), "note": note}
        return out

    # ── 单机 ──
    def build_one(self, plane: str) -> dict | None:
        fm = self.cat(f"gamedata/flightmodels/fm/{plane}.blk")
        if not fm:
            return None
        empty = blk_num(fm, "EmptyMass")
        if empty is None:
            return None
        out = {"empty_kg": empty,
               "oil_kg": blk_num(fm, "OilMass") or 0.0,
               "max_fuel_kg": blk_num(fm, "MaxFuelMass0") or 0.0,
               "takeoff_kg": blk_num(fm, "Takeoff"),
               "payload_kg": 0.0, "payload_note": ""}
        # 固定机炮：commonWeapons 的 preset 也是 WeaponPreset 定义（cannonGSh_30_2
        # 炮身 105kg + bullets 250 × 弹重 0.387kg），统一走 preset_defs
        main0 = self.cat(f"gamedata/flightmodels/{plane}.blk") or ""
        defs0 = self.preset_defs(main0)
        guns_kg = 0.0
        for cw in blocks(main0, "commonWeapons"):
            for w in blocks(cw, "Weapon"):
                pm = re.search(r'preset:t="([^"]+)"', w)
                if not pm:
                    continue
                for path, bullets in defs0.get(pm.group(1), []):
                    t = self.cat(path)
                    if not t:
                        continue
                    wm = blk_num(t, "mass") or 0.0
                    # 弹重：第一个 Bullet/bullet 块的 mass（模板弹）
                    ammo = 0.0
                    for bn in ("Bullet", "bullet"):
                        bs = blocks(t, bn)
                        if bs:
                            ammo = blk_num(bs[0], "mass") or 0.0
                            break
                    guns_kg += wm + ammo * bullets
        out["guns_kg"] = guns_kg
        main = self.cat(f"gamedata/flightmodels/{plane}.blk")
        if not main:
            return out
        # 默认挂载 = weapon_presets 列表第一项
        # 新格式 preset{blk:t=...}；旧格式（su_27 等）直接 blk:t=...
        wp = blocks(main, "weapon_presets")
        m = None
        if wp:
            m = re.search(r'blk:t="gamedata/flightModels/weaponPresets/([^"]+)"',
                          wp[0], re.IGNORECASE)
        if not m:
            m = re.search(r'blk:t="gamedata/flightModels/weaponPresets/([^"]+)"',
                          main, re.IGNORECASE)
        if not m:
            return out
        preset_file = m.group(1)
        pt = self.cat(f"gamedata/flightmodels/weaponpresets/{preset_file}")
        if not pt:
            return out
        defs = self.preset_defs(main)
        total, missing, items = 0.0, [], []
        for w in blocks(pt, "Weapon"):
            pm = re.search(r'preset:t="([^"]+)"', w)
            if not pm:
                continue
            name = pm.group(1)
            definition = defs.get(name)
            if definition is None:
                missing.append(name)
                continue
            got = 0.0
            for path, bullets in definition:
                wm = self.weapon_blk_mass(path)
                if wm is None:
                    missing.append(Path(path).stem)
                    continue
                got += wm * bullets
            total += got
            if got > 0:
                items.append(f"{name} {got:.0f}kg")
        out["payload_kg"] = total
        note = preset_file.replace(plane + "_", "").replace(".blk", "")
        if items:
            note += ": " + " + ".join(items)
        if missing:
            note += "（未识别:" + ",".join(sorted(set(missing))[:4]) + "）"
        out["payload_note"] = note
        return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--planes", nargs="*", default=["su_25tm"])
    ap.add_argument("--trees", default="",
                    help="逗号分隔科技树标记，如 su,cn；写入条目的 trees 字段")
    ap.add_argument("--presets", action="store_true",
                    help="同时收集全部武器预设质量（presets 字段，供实时挂载识别）")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--unpack", default=str(DEFAULT_UNPACK))
    ap.add_argument("--game", default=str(DEFAULT_GAME))
    ap.add_argument("--out", default=str(HERE / "fm_data.json"))
    args = ap.parse_args()

    unpack, game = Path(args.unpack), Path(args.game)
    if not unpack.exists():
        print(f"[错误] 找不到 wt-unpack：{unpack}")
        return 1
    if not (game / "aces.vromfs.bin").exists():
        print(f"[错误] 找不到游戏 aces.vromfs.bin：{game}")
        return 1

    b = FmBuilder(unpack, game)
    b.files()          # 预载文件表：blk 内引用大小写与实际路径不一致时兜底
    planes = args.planes
    if args.all:
        planes = sorted({Path(f).stem for f in b.files()
                         if f.lower().startswith("gamedata/flightmodels/fm/")
                         and f.endswith(".blk")})
        print(f"[全部] {len(planes)} 个机型")

    out_path = Path(args.out)
    db: dict = {}
    if out_path.exists():
        try:
            db = json.loads(out_path.read_text("utf-8"))
        except Exception:                      # noqa: BLE001
            db = {}
    ok = 0
    trees = [t.strip() for t in args.trees.split(",") if t.strip()]
    for p in planes:
        d = b.build_one(p)
        if d:
            old = db.get(p) or {}
            merged_trees = sorted(set(old.get("trees", [])) | set(trees))
            if merged_trees:
                d["trees"] = merged_trees
            elif "trees" in old:
                d["trees"] = old["trees"]
            if args.presets:
                d["presets"] = b.all_presets(p)
            elif "presets" in old:
                d["presets"] = old["presets"]
            db[p] = d
            ok += 1
            print(f"[OK] {p}: 空重 {d['empty_kg']:.0f} + 滑油 {d['oil_kg']:.0f}"
                  f" + 默认挂载 {d['payload_kg']:.0f} kg"
                  f"（{d['payload_note'] or '无挂载信息'}）", flush=True)
        else:
            print(f"[跳过] {p}: FM 不存在或无 EmptyMass", flush=True)
    out_path.write_text(json.dumps(db, ensure_ascii=False, indent=1), "utf-8")
    print(f"\n已写入 {out_path}（{ok}/{len(planes)} 成功，共 {len(db)} 机型）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
