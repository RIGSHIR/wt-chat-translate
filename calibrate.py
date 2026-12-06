# -*- coding: utf-8 -*-
"""按实测滞空时间反推校准系数 k_scale

用法：python calibrate.py <弹种> <投弹高度m> <空速km/h> <实测滞空秒>
例：  python calibrate.py MK84 9000 500 46
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ballistics as B
import bomb_data as bd


def solve(kind: str, h: float, tas: float, t_obs: float) -> tuple[float, dict]:
    b = bd.BY_NAME.get(kind)
    if not b:
        cand = [x for x in bd.BOMBS if x["name"].startswith(kind)]
        if not cand:
            raise SystemExit(f"未知弹种 {kind}，可选：{[x['name'] for x in bd.BOMBS]}")
        b = cand[0]
    k0 = b["k"]
    vh = tas / 3.6
    lo, hi = k0 * 0.05, k0 * 50
    for _ in range(80):
        mid = (lo + hi) / 2
        if B.simulate(h, 0, vh, mid)["t"] < t_obs:
            lo = mid
        else:
            hi = mid
    k = (lo + hi) / 2
    return k / k0, {"k": k, "k0": k0, "name": b["name"]}


def main() -> None:
    if len(sys.argv) < 5:
        print(__doc__)
        print("\n未给定参数时，先看参考表：")
        print(f"{'弹种':<12}{'k':>11}{'终端m/s':>9}")
        for b in bd.BOMBS:
            vt = (9.80665 / b["k"]) ** 0.5
            print(f"{b['name']:<12}{b['k']:>11.2e}{vt:>9.0f}")
        return
    kind = sys.argv[1]
    h = float(sys.argv[2])
    tas = float(sys.argv[3])
    t_obs = float(sys.argv[4])
    scale, info = solve(kind, h, tas, t_obs)
    vh = tas / 3.6
    cur = B.simulate(h, 0, vh, info["k0"])
    tgt = B.simulate(h, 0, vh, info["k"])
    print(f"弹种 {info['name']}  高度 {h:.0f}m  空速 {tas:.0f}km/h")
    print(f"  当前 k={info['k0']:.3e} → 滞空 {cur['t']:.2f}s  射程 {cur['range']:.0f}m")
    print(f"  实测滞空 {t_obs:.2f}s")
    print(f"  → 需要的 k={info['k']:.3e}  （{cur['t']:.2f}s → {tgt['t']:.2f}s）")
    print(f"\n把 config.yaml 里改成：  k_scale: {scale:.2f}")
    print(f"  校准后：滞空 {tgt['t']:.2f}s  射程 {tgt['range']:.0f}m"
          f"（原 {cur['range']:.0f}m，差 {tgt['range']-cur['range']:+.0f}m）")
    print(f"  对应终端速度 {((9.80665/info['k'])**0.5):.0f} m/s"
          f"（真实炸弹常见 250-350）")


if __name__ == "__main__":
    main()
