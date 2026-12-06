# -*- coding: utf-8 -*-
"""炸弹弹道参数（中/苏两系 + 燃烧弹）

来源：gszabi99/War-Thunder-Datamine
      aces.vromfs.bin_u/gamedata/weapons/bombguns/*.blkx

k = ½·dragCx·A/m ，A = π(caliber/2)² 。
注意：由 dragCx 反推的终端速度高于真实炸弹（250-350 m/s），
说明游戏内部阻力公式另有一层系数；绝对值偏乐观、相对比例可用。
"""

BOMBS = [
    {"file": 'su_fab50.blkx', "name": 'FAB-50', "nation": '苏', "incendiary": False, "mass": 49.76, "caliber": 0.24, "length": 0.95, "drag_cx": 0.02, "explosive": 26.35, "k": 9.091426e-06},
    {"file": 'su_fab100.blkx', "name": 'FAB-100', "nation": '苏', "incendiary": False, "mass": 103.5, "caliber": 0.28, "length": 1.05, "drag_cx": 0.04, "explosive": 36.02, "k": 1.189859e-05},
    {"file": 'su_fab250.blkx', "name": 'FAB-250', "nation": '苏', "incendiary": False, "mass": 252.2, "caliber": 0.318, "length": 2.163, "drag_cx": 0.07, "explosive": 122.25, "k": 1.102217e-05},
    {"file": 'su_fab500.blkx', "name": 'FAB-500', "nation": '苏', "incendiary": False, "mass": 508.3, "caliber": 0.45, "length": 2.4, "drag_cx": 0.097, "explosive": 325.0, "k": 1.517527e-05},
    {"file": 'su_fab1000.blkx', "name": 'FAB-1000', "nation": '苏', "incendiary": False, "mass": 1080.0, "caliber": 0.502, "length": 3.536, "drag_cx": 0.134, "explosive": 485.0, "k": 1.227859e-05},
    {"file": 'su_zab50fp.blkx', "name": 'ZAB-50 燃', "nation": '苏', "incendiary": True, "mass": 49.76, "caliber": 0.219, "length": 0.936, "drag_cx": 0.02, "explosive": 26.35, "k": 7.570032e-06},
    {"file": 'su_zb_360.blkx', "name": 'ZB-360 燃', "nation": '苏', "incendiary": True, "mass": 342.0, "caliber": 0.4, "length": 2.628, "drag_cx": 0.07, "explosive": 213.0, "k": 1.286032e-05},
    {"file": 'su_zb_500.blkx', "name": 'ZB-500 燃', "nation": '苏', "incendiary": True, "mass": 374.0, "caliber": 0.5, "length": 2.86, "drag_cx": 0.07, "explosive": 250.0, "k": 1.837496e-05},
    {"file": 'cn_gp_100_2.blkx', "name": 'GP-100', "nation": '中', "incendiary": False, "mass": 140.0, "caliber": 0.273, "length": 1.033, "drag_cx": 0.04, "explosive": 39.8, "k": 8.362134e-06},
    {"file": 'cn_gp_250_2.blkx', "name": 'GP-250', "nation": '中', "incendiary": False, "mass": 236.0, "caliber": 0.41, "length": 1.5, "drag_cx": 0.097, "explosive": 97.0, "k": 2.713234e-05},
    {"file": 'cn_gp_500_2.blkx', "name": 'GP-500', "nation": '中', "incendiary": False, "mass": 473.0, "caliber": 0.45, "length": 2.4, "drag_cx": 0.097, "explosive": 201.0, "k": 1.630780e-05},
    {"file": 'cn_gp_1500_2.blkx', "name": 'GP-1500', "nation": '中', "incendiary": False, "mass": 1447.0, "caliber": 0.63, "length": 2.768, "drag_cx": 0.134, "explosive": 658.0, "k": 1.443369e-05},
    {"file": 'cn_gp_3000_2.blkx', "name": 'GP-3000', "nation": '中', "incendiary": False, "mass": 2840.0, "caliber": 0.82, "length": 3.4, "drag_cx": 0.134, "explosive": 1350.0, "k": 1.245874e-05},
    {"file": 'cn_gp_250_2_incendiary.blkx', "name": 'GP-250 燃', "nation": '中', "incendiary": True, "mass": 135.0, "caliber": 0.325, "length": 1.5, "drag_cx": 0.07, "explosive": 60.0, "k": 2.150755e-05},
    # 美制 Mk 84（2000 lb），中系 F-16A 等机型挂载
    # 细长弹体（长约 3.85m、口径仅 0.457m），dragCx 很低，是这批里 k 最小的
    {"file": 'us_2000lb_mk_84_ldgp.blkx', "name": 'MK84', "nation": '美', "incendiary": False, "mass": 893.6, "caliber": 0.457, "length": 3.848, "drag_cx": 0.0793, "explosive": 428.6, "k": 7.278172e-06},
]

BY_NAME = {b["name"]: b for b in BOMBS}
