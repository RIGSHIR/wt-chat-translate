# -*- coding: utf-8 -*-
"""
无制导炸弹弹道：速度矢量 + 重力 + 二次阻力

投放姿态不单独建模——炸弹继承飞机在脱离瞬间的速度矢量：
    竖直分量 Vy（/state 的 Vy, m/s，实测地速）
    水平速度 Vh = √(TAS² − Vy²)
    水平方向 compass（/indicators，从北顺时针）
所以水平轰炸 / 俯冲 / 上仰只是初值不同，同一套积分器即可。

阻力模型：F = ½·ρ(h)·Cd·A·v²，方向与速度相反；ρ 随高度按指数衰减。
弹道系数 k = ½·Cd·A/m，只与弹体有关，与投放姿态无关。
"""
from __future__ import annotations

import math

G = 9.80665
RHO0 = 1.225          # 海平面空气密度 kg/m³
SCALE_H = 8500.0      # 大气标高 m


def rho(h: float) -> float:
    """ISA 近似：密度随高度指数衰减（h 可为负）。"""
    return RHO0 * math.exp(-max(h, -500.0) / SCALE_H)


from bomb_data import BOMBS, BY_NAME   # noqa: E402

# 弹道参数全部来自拆包：k = ½·dragCx·A/m，A = π(caliber/2)²
# 注意：反推的终端速度 600-1200 m/s 高于真实炸弹（250-350），
# 说明游戏内部阻力公式另有一层系数；绝对值偏乐观，相对比例可用。
PRESETS = {b["name"]: {"k": b["k"], "mass": b["mass"],
                       "note": f'{b["nation"]}系 {b["mass"]:.0f}kg'} for b in BOMBS}

# 旧配置兼容：按吨位挑对应弹种
ALIASES = {
    "100kg": "FAB-100", "250kg": "FAB-250",
    "500kg": "FAB-500", "1000kg": "FAB-1000",
    # 旧版燃烧弹写法
    "ZAB-50": "ZAB-50 燃", "ZB-360": "ZB-360 燃",
    "ZB-500": "ZB-500 燃", "GP-250 燃": "GP-250 燃",
}


def resolve(name: str) -> str:
    """把配置里的弹种名规整成 PRESETS 的键。"""
    if name in PRESETS:
        return name
    return ALIASES.get(name, "FAB-500")


def fall_time_vacuum(h: float, vy0: float) -> float:
    """真空中落到地面所需时间（vy0 向上为正）。"""
    disc = vy0 * vy0 + 2.0 * G * max(h, 0.0)
    return (vy0 + math.sqrt(disc)) / G


def range_vacuum(h: float, vy0: float, vh0: float) -> tuple[float, float]:
    """真空：返回 (落地时间, 水平射程)。"""
    t = fall_time_vacuum(h, vy0)
    return t, vh0 * t


def simulate(h: float, vy0: float, vh0: float, k: float,
             dt: float = 0.01, tmax: float = 400.0) -> dict:
    """带二次阻力的数值积分。

    k = ½·Cd·A/m（1/m），加速度 a = g⃗ − k·ρ·|v|·v⃗
    """
    x, y, vx, vy = 0.0, float(h), float(vh0), float(vy0)
    t = 0.0
    while y > 0.0 and t < tmax:
        v = math.hypot(vx, vy)
        r = rho(y)
        ax = -k * r * v * vx
        ay = -G - k * r * v * vy
        vx += ax * dt
        vy += ay * dt
        x += vx * dt
        y += vy * dt
        t += dt
    v_imp = math.hypot(vx, vy)
    return {"t": t, "range": x, "v_impact": v_imp, "vx_end": vx, "vy_end": vy}


def compare(h: float, vy0: float, vh0: float, preset: str = "500kg") -> dict:
    """真空 vs 带阻力，便于看差异。"""
    k = PRESETS[resolve(preset)]["k"]
    tv, xv = range_vacuum(h, vy0, vh0)
    d = simulate(h, vy0, vh0, k)
    return {
        "preset": preset,
        "h": h, "vy0": vy0, "vh0": vh0,
        "vacuum": {"t": tv, "range": xv},
        "drag": {"t": d["t"], "range": d["range"],
                 "v_impact": d["v_impact"], "vx_end": d["vx_end"]},
        "dt": d["t"] - tv,
        "dx": d["range"] - xv,
        "dt_pct": (d["t"] - tv) / tv * 100 if tv else 0.0,
        "dx_pct": (d["range"] - xv) / xv * 100 if xv else 0.0,
    }


def release_countdown(dist_m: float, h: float, vy0: float, vh0: float,
                      k: float, use_drag: bool = True) -> dict:
    """到投弹点的倒计时。

    dist_m 是到目标的当前水平距离。若要此刻投放，炸弹水平前进 range，
    所以还需飞 (dist_m - range) 才到投放点；除以水平速度即剩余秒数。
    dist_m < range 表示已过头（应立刻投或放弃）。

    返回 {'t': 剩余秒数(<=0 表示该投了), 'range': 若投的水平前进,
          't_fall': 炸弹滞空时间, 'overshoot': 是否已过头}
    """
    if vh0 <= 1.0:
        return {"t": None, "range": 0.0, "t_fall": 0.0, "overshoot": False}
    if use_drag:
        d = simulate(h, vy0, vh0, k)
        t_fall, rng = d["t"], d["range"]
    else:
        t_fall, rng = range_vacuum(h, vy0, vh0)
    remain = dist_m - rng
    return {
        "t": remain / vh0,
        "range": rng,
        "t_fall": t_fall,
        "overshoot": remain < 0,
    }


if __name__ == "__main__":
    print(f"{'场景':<28}{'真空t':>8}{'阻力t':>8}{'Δt%':>8}"
          f"{'真空射程':>10}{'阻力射程':>10}{'Δx%':>8}")
    print("-" * 82)
    cases = [
        ("305m 水平 500km/h", 305, 0, 139),
        ("1000m 水平 500km/h", 1000, 0, 139),
        ("3000m 水平 500km/h", 3000, 0, 139),
        ("3000m 水平 700km/h", 3000, 0, 194),
        ("5000m 水平 800km/h", 5000, 0, 222),
        ("3000m 俯冲 -30° 700km/h", 3000, -97, 168),
        ("1000m 上仰 +25° 600km/h", 1000, 70, 151),
    ]
    for name, h, vy, vh in cases:
        r = compare(h, vy, vh, "FAB-500")
        print(f"{name:<28}{r['vacuum']['t']:>8.1f}{r['drag']['t']:>8.1f}"
              f"{r['dt_pct']:>7.0f}%{r['vacuum']['range']:>10.0f}"
              f"{r['drag']['range']:>10.0f}{r['dx_pct']:>7.0f}%")

    print("\n=== 不同弹重（3000m 水平 500km/h，看阻力敏感度）===")
    for p in list(PRESETS)[:8]:
        r = compare(3000, 0, 139, p)
        print(f"  {p:<8} t={r['drag']['t']:6.1f}s (+{r['dt_pct']:4.0f}%)  "
              f"射程={r['drag']['range']:6.0f}m ({r['dx_pct']:+4.0f}%)  "
              f"落地速度={r['drag']['v_impact']:5.0f} m/s")



    print()
    print("=== 投弹倒计时示例（500kg，3000m 高空接近）===")
    k = PRESETS["FAB-500"]["k"]
    h, vy, vh = 3000, 0, 139
    for dist in (8000, 5000, 4000, 3500, 3200, 3100, 3000):
        r = release_countdown(dist, h, vy, vh, k)
        t_ = r["t"]
        if r["overshoot"]:
            note = "已过头"
        elif t_ is not None and t_ <= 0:
            note = "投放！"
        else:
            note = f"{t_:.1f}s"
        print(f"  距离 {dist:>5}m -> 若投飞行 {r['range']:>5.0f}m · {note}")
