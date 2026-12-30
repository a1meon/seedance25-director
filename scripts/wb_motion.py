# -*- coding: utf-8 -*-
"""
wb_motion.py —— 白模人偶的动作（只用 numpy，不依赖 Blender）

整条时间线先算完再渲染，所以每一帧都知道前后会发生什么：
1. 关键姿势之间用保形三次曲线连起来：要停住的地方平缓停住，不停的地方带着速度穿过去，不会一顿一顿。
2. 位移先起步、再匀速、再收步，拐弯走弧线；坐下起身时，身体和位移同时发生。
3. 脚踩在地上就不动，身体走远了才迈下一步（落点按身体将要到的位置算），腿由脚反推；所以不打滑、不飘。
4. 骨盆、肩、手臂跟着步子走；头先转、身体后转；快动作打到位后有一点余势。
"""
import math
import random
import zlib

import numpy as np

R = math.radians


def clamp01(u):
    return max(0.0, min(1.0, u))


def lerp(a, b, u):
    return a + (b - a) * u


def smooth(u):
    u = clamp01(u)
    return u * u * (3 - 2 * u)


def sine_io(u):
    return 0.5 - 0.5 * math.cos(math.pi * clamp01(u))


def ease_out(u):
    u = clamp01(u)
    return 1 - (1 - u) ** 2.2


def ease_in(u):
    return clamp01(u) ** 2.0


def snap(u, c=1.25):
    """快速到位并轻微过冲（约 5%），给打击动作一点“甩”的劲"""
    u = clamp01(u) - 1
    return 1 + (c + 1) * u ** 3 + c * u ** 2


EASE = {"linear": clamp01, "inout": sine_io, "smooth": smooth, "out": ease_out, "in": ease_in, "snap": snap}


def ang_lerp(a, b, u):
    d = (b - a + 180) % 360 - 180
    return a + d * u


def angdiff(a, b):
    return (a - b + 180) % 360 - 180


class Noise:
    """平滑的伪随机（几个不可通约频率的正弦相加），每个角色 / 机位一个种子"""

    def __init__(self, seed):
        rnd = random.Random(seed)
        self.ph = [[rnd.uniform(0, 6.283) for _ in range(3)] for _ in range(16)]
        self.rnd = rnd

    def __call__(self, t, ch=0, f=1.0):
        p = self.ph[ch % 16]
        return (0.55 * math.sin(2 * math.pi * 0.31 * f * t + p[0]) +
                0.30 * math.sin(2 * math.pi * 0.73 * f * t + p[1]) +
                0.15 * math.sin(2 * math.pi * 1.61 * f * t + p[2]))


# ----------------------------------------------------------------------------
# 姿势库（单位：度）
#   spine/head: [前俯, 侧倾(向自己左为正), 左转]
#   *_sh 肩:   [前举, 外展, 水平外摆, 内旋]     *_el 肘: 弯曲
#   *_hip 髋:  [前抬, 外展, 水平外摆, 内旋]     *_kn 膝: 弯曲
#   pitch: 整个身体绕脚前倾(+)/后仰(-)，±90 即倒地；seat: 坐面高度(米)，人坐在它上面；
#   air: 腾空高度(米)；root_z: 整体抬高(米，例如躺在桌面上)
# ----------------------------------------------------------------------------
BASE = dict(spine=[1, 0, 0], head=[0, 0, 0],
            l_sh=[0, 7, 0, 2], r_sh=[0, 5, 0, 4], l_el=10, r_el=14,
            l_hip=[0, 1, 0, 0], r_hip=[0, 1, 0, 0], l_kn=2, r_kn=3,
            pitch=0, seat=None, air=0, root_z=0)


def P(base=None, **kw):
    d = {k: (list(v) if isinstance(v, list) else v) for k, v in (base or BASE).items()}
    for k, v in kw.items():
        d[k] = list(v) if isinstance(v, list) else v
    return d


_SIT = P(l_hip=[88, 5, 0, 0], r_hip=[86, 4, 0, 0], l_kn=86, r_kn=90, seat=0.45,
         l_sh=[18, 7, 0, 20], r_sh=[16, 6, 0, 22], l_el=70, r_el=74)
_GUARD = P(spine=[10, 0, -18], head=[-4, 0, 6], l_hip=[24, 8, 0, 0], l_kn=30, r_hip=[-16, 8, 0, 0], r_kn=34,
           l_sh=[55, 12, 0, 30], l_el=98, r_sh=[38, 12, 0, 40], r_el=118)
_SWORD = P(_GUARD, r_sh=[50, 6, 0, 20], r_el=60, l_sh=[25, 16, 0, 20], l_el=70)
_LUNGE = dict(l_hip=[-32, 6, 0, 0], l_kn=10, r_hip=[56, 6, 0, 0], r_kn=60)
_GRIP2 = dict(l_sh=[72, 2, -14, 8], r_sh=[72, 2, -14, 8], l_el=55, r_el=55)   # 双手往前抓住对方

POSES = {
    # ---------- 文戏 ----------
    "stand": P(),
    "stand_tense": P(spine=[-1, 0, 0], l_sh=[2, 4, 0, 4], r_sh=[2, 4, 0, 4], l_el=20, r_el=22),
    "arms_crossed": P(l_sh=[22, 8, 0, 75], r_sh=[22, 8, 0, 75], l_el=105, r_el=105),
    "hands_on_hips": P(l_sh=[-12, 38, 0, -25], r_sh=[-12, 38, 0, -25], l_el=85, r_el=85),
    "hands_behind": P(l_sh=[-25, 8, 0, 40], r_sh=[-25, 8, 0, 40], l_el=45, r_el=45),
    "head_down": P(spine=[8, 0, 0], head=[28, 0, 0]),
    "look_up": P(head=[-22, 0, 0]),
    "lean_in": P(spine=[18, 0, 0], head=[-8, 0, 0]),
    "lean_back": P(spine=[-10, 0, 0]),
    "turn_away": P(spine=[0, 0, 30], head=[8, 0, 35]),
    "sit": _SIT,
    "sit_lean_in": P(_SIT, spine=[26, 0, 0], head=[-12, 0, 0], l_sh=[40, 8, 0, 15], r_sh=[38, 8, 0, 15],
                     l_el=85, r_el=88),
    "sit_back": P(_SIT, spine=[-14, 0, 0], l_sh=[5, 12, 0, 0], r_sh=[5, 12, 0, 0], l_el=35, r_el=35),
    "sit_slump": P(_SIT, spine=[20, 0, 0], head=[30, 0, 0], l_sh=[10, 4, 0, 10], r_sh=[10, 4, 0, 10]),
    "kneel": P(l_kn=98, r_kn=98),
    "kneel_one": P(l_hip=[85, 4, 0, 0], l_kn=90, r_kn=98, spine=[8, 0, 0], head=[-6, 0, 0]),
    "kneel_collapse": P(l_kn=100, r_kn=100, spine=[28, 0, 0], head=[30, 0, 0]),
    "crouch": P(l_hip=[112, 10, 0, 0], r_hip=[112, 10, 0, 0], l_kn=135, r_kn=135, spine=[32, 0, 0],
                l_sh=[50, 6, 0, 0], r_sh=[50, 6, 0, 0], l_el=40, r_el=40),
    "reach_out": P(r_sh=[70, 5, 0, 0], r_el=15, spine=[6, 0, 8]),
    "point": P(r_sh=[86, 0, 0, 0], r_el=4),
    "hold_item": P(r_sh=[26, 5, 0, 30], r_el=100, head=[14, 0, 0]),
    "give": P(r_sh=[62, 4, 0, 10], r_el=30, spine=[8, 0, 0]),
    "hand_to_face": P(r_sh=[68, 41, -72, -53], r_el=118, head=[12, 0, 0]),
    "cover_face": P(l_sh=[62, 5, -72, -28], r_sh=[60, 6, -62, -20], l_el=123, r_el=122, head=[22, 0, 0],
                    spine=[10, 0, 0]),
    "hug": P(l_sh=[75, 0, -30, 0], r_sh=[75, 0, -30, 0], l_el=55, r_el=55, spine=[6, 0, 0]),
    "bow": P(spine=[48, 0, 0], head=[14, 0, 0]),
    "lean_on_table": P(spine=[26, 0, 0], l_sh=[42, 12, 0, 0], r_sh=[42, 12, 0, 0], l_el=6, r_el=6),
    "drink": P(r_sh=[70, 25, -15, 1], r_el=126, head=[-10, 0, 0]),
    "slap_windup": P(r_sh=[35, 60, 40, 0], r_el=70, spine=[0, 0, -20]),
    "slap": P(r_sh=[62, 10, -50, 0], r_el=28, spine=[4, 0, 28]),
    "push": P(l_sh=[86, 0, 0, 0], r_sh=[86, 0, 0, 0], l_el=8, r_el=8, spine=[14, 0, 0],
              l_hip=[20, 0, 0, 0], l_kn=20, r_hip=[-18, 0, 0, 0]),
    "grab_collar": P(r_sh=[76, 0, -10, 0], r_el=42, spine=[10, 0, 12]),
    "flinch": P(spine=[-14, 0, 0], head=[-6, 8, 20], l_sh=[40, 15, 0, 30], r_sh=[40, 15, 0, 30],
                l_el=110, r_el=110),
    "lie_back": P(pitch=-90, root_z=0.11, l_sh=[0, 18, 0, 0], r_sh=[0, 18, 0, 0]),
    "lie_front": P(pitch=90, root_z=0.11, l_sh=[150, 20, 0, 0], r_sh=[150, 20, 0, 0], l_el=60, r_el=60),
    # ---------- 武戏：架势与徒手 ----------
    "guard": _GUARD,
    "jab": P(_GUARD, l_sh=[88, 0, 0, 0], l_el=4, spine=[12, 0, -32]),
    "cross": P(_GUARD, r_sh=[88, 0, -8, 0], r_el=4, spine=[14, 0, 34], r_hip=[-22, 8, 0, 0], r_kn=20),
    "hook": P(_GUARD, r_sh=[80, 10, -45, 0], r_el=85, spine=[10, 0, 46]),
    "uppercut": P(_GUARD, r_sh=[62, 0, -10, 0], r_el=112, spine=[-6, 0, 20], l_kn=40, r_kn=40),
    "elbow": P(_GUARD, r_sh=[85, 10, -35, 0], r_el=140, spine=[10, 0, 40]),
    "haymaker_windup": P(_GUARD, r_sh=[25, 70, 55, 0], r_el=100, spine=[2, 0, -38], l_sh=[50, 10, 0, 20],
                         l_el=90),
    "haymaker": P(_GUARD, r_sh=[80, 15, -48, 0], r_el=28, spine=[16, 0, 48], head=[6, 0, -10]),
    "punch_down": P(spine=[38, 0, 18], head=[10, 0, 0], r_sh=[70, 8, -10, 0], r_el=10, l_sh=[40, 10, 0, 20],
                    l_el=60),
    "front_kick": P(_GUARD, r_hip=[96, 0, 0, 0], r_kn=8, l_hip=[0, 4, 0, 0], l_kn=14, spine=[-14, 0, 0]),
    "knee_strike": P(_GUARD, r_hip=[100, 0, 0, 0], r_kn=120, l_hip=[0, 4, 0, 0], l_kn=10, spine=[16, 0, 0],
                     **_GRIP2),
    "roundhouse": P(_GUARD, r_hip=[70, 55, 0, 0], r_kn=12, l_hip=[0, 6, 0, 0], l_kn=10, spine=[0, 22, 38]),
    "side_kick": P(_GUARD, r_hip=[18, 86, 0, 0], r_kn=4, l_hip=[0, 4, 0, 0], l_kn=10, spine=[0, 32, 0]),
    "low_sweep": P(l_hip=[112, 8, 0, 0], l_kn=135, r_hip=[62, 68, 0, 0], r_kn=4, spine=[30, 0, 0],
                   l_sh=[60, 20, 0, 0], l_el=20, r_sh=[20, 40, 0, 0]),
    "block_high": P(_GUARD, l_sh=[120, 20, 0, 20], l_el=92),
    "block_mid": P(_GUARD, l_sh=[62, 0, -20, 40], l_el=100),
    "guard_cover": P(spine=[26, 0, 0], head=[22, 0, 0], l_sh=[100, 18, -28, 60], r_sh=[100, 18, -28, 60],
                     l_el=140, r_el=140, l_hip=[20, 6, 0, 0], r_hip=[6, 6, 0, 0], l_kn=28, r_kn=24),
    "dodge_back": P(_GUARD, spine=[-30, 0, 0], head=[-8, 0, 0], l_kn=22, r_kn=40),
    "duck": P(_GUARD, l_hip=[62, 10, 0, 0], r_hip=[62, 10, 0, 0], l_kn=82, r_kn=82, spine=[40, 0, 0]),
    # 扭打、抓扯
    "clinch": P(spine=[16, 0, 0], head=[-4, 0, 0], l_hip=[18, 5, 0, 0], l_kn=22, r_hip=[-12, 5, 0, 0], r_kn=18,
                l_sh=[68, 0, -10, 10], r_sh=[68, 0, -10, 10], l_el=62, r_el=62),
    "grab_two": P(spine=[12, 0, 0], head=[-6, 0, 0], l_hip=[16, 5, 0, 0], l_kn=18, r_hip=[-14, 5, 0, 0],
                  r_kn=16, **_GRIP2),
    "tackle": P(spine=[46, 0, 8], head=[-26, 0, 0], l_sh=[78, 10, -30, 0], r_sh=[78, 10, -30, 0], l_el=82,
                r_el=82, l_hip=[56, 5, 0, 0], l_kn=70, r_hip=[-26, 5, 0, 0], r_kn=28),
    "headbutt": P(spine=[26, 0, 0], head=[30, 0, 0], l_hip=[20, 5, 0, 0], l_kn=22, r_hip=[-10, 5, 0, 0],
                  r_kn=14, l_sh=[70, 0, -10, 0], r_sh=[70, 0, -10, 0], l_el=50, r_el=50),
    "wrist_struggle": P(spine=[8, 0, 0], head=[-6, 0, 0], r_sh=[100, 10, -10, 0], r_el=50,
                        l_sh=[95, 10, -25, 0], l_el=55, l_hip=[22, 6, 0, 0], l_kn=26, r_hip=[-18, 6, 0, 0],
                        r_kn=22),
    "shove": P(spine=[22, 0, 0], l_sh=[84, 0, -6, 0], r_sh=[84, 0, -6, 0], l_el=12, r_el=12,
               l_hip=[30, 4, 0, 0], l_kn=30, r_hip=[-24, 4, 0, 0], r_kn=8),
    # 受击、失衡、倒地
    "hit_head": P(spine=[-18, 6, 25], head=[-25, 10, 30], l_sh=[10, 30, 0, 0], r_sh=[25, 35, 0, 0],
                  l_el=40, r_el=50, l_kn=18, r_kn=24),
    "hit_body": P(spine=[42, 0, 0], head=[22, 0, 0], l_sh=[30, 8, 0, 55], r_sh=[30, 8, 0, 55], l_el=95,
                  r_el=95, l_kn=28, r_kn=28),
    "stagger": P(spine=[-10, 10, 0], head=[6, 0, 0], l_sh=[10, 28, 0, 0], r_sh=[-10, 22, 0, 0], l_kn=26,
                 r_kn=14, r_hip=[-14, 6, 0, 0]),
    "stumble_back": P(spine=[-18, 8, 0], head=[10, 0, 0], l_sh=[30, 45, 0, 0], r_sh=[10, 50, 0, 0], l_el=40,
                      r_el=30, r_hip=[-20, 5, 0, 0], r_kn=15, l_hip=[10, 5, 0, 0], l_kn=30),
    "crash_back": P(spine=[-12, 0, 0], head=[-18, 0, 0], l_sh=[15, 35, 0, 0], r_sh=[15, 35, 0, 0], l_el=30,
                    r_el=30, l_kn=22, r_kn=20),
    "fall_sit": P(seat=0.0, spine=[-16, 0, 0], head=[8, 0, 0], l_hip=[108, 8, 0, 0], l_kn=50,
                  r_hip=[86, 6, 0, 0], r_kn=4, l_sh=[-42, 18, 0, 0], r_sh=[-42, 18, 0, 0], l_el=6, r_el=6),
    "lie_cover": P(pitch=-90, root_z=0.11, head=[-10, 0, 0], l_sh=[150, 10, -20, 60], r_sh=[150, 10, -20, 60],
                   l_el=130, r_el=130, l_hip=[40, 6, 0, 0], l_kn=70, r_hip=[30, 6, 0, 0], r_kn=60),
    "lie_kick": P(pitch=-90, root_z=0.11, head=[-30, 0, 0], r_hip=[85, 0, 0, 0], r_kn=5, l_hip=[45, 6, 0, 0],
                  l_kn=80, l_sh=[0, 40, 0, 0], r_sh=[0, 40, 0, 0], l_el=10, r_el=10),
    "get_up": P(l_hip=[85, 4, 0, 0], l_kn=90, r_kn=98, spine=[32, 0, 0], r_sh=[30, 20, 0, 0], r_el=5),
    "jump_tuck": P(air=0.6, l_hip=[72, 6, 0, 0], r_hip=[72, 6, 0, 0], l_kn=105, r_kn=105,
                   l_sh=[40, 30, 0, 0], r_sh=[40, 30, 0, 0]),
    "flying_kick": P(air=0.75, r_hip=[92, 0, 0, 0], r_kn=5, l_hip=[42, 6, 0, 0], l_kn=120, spine=[-8, 0, 0],
                     l_sh=[50, 20, 0, 20], l_el=90, r_sh=[-20, 30, 0, 0]),
    "land": P(l_hip=[72, 10, 0, 0], r_hip=[72, 10, 0, 0], l_kn=95, r_kn=95, spine=[30, 0, 0],
              r_sh=[40, 15, 0, 0], r_el=10, l_sh=[-10, 30, 0, 0]),
    # ---------- 武戏：兵器（右手持）----------
    "sword_ready": _SWORD,
    "sword_raise": P(_SWORD, r_sh=[165, 10, 0, 0], r_el=30, spine=[-4, 0, 0]),
    "slash_down": P(_SWORD, r_sh=[42, 0, -15, 0], r_el=10, spine=[24, 0, 20], **_LUNGE),
    "slash_h_windup": P(_SWORD, r_sh=[85, 0, 70, 0], r_el=22, spine=[4, 0, -32]),
    "slash_h": P(_SWORD, r_sh=[85, 0, -60, 0], r_el=15, spine=[10, 0, 42]),
    "slash_up": P(_SWORD, r_sh=[140, 20, -20, 0], r_el=12, spine=[-8, 0, 30]),
    "thrust": P(_SWORD, r_sh=[90, 0, -5, 0], r_el=0, spine=[16, 0, 30], **_LUNGE),
    "sword_block": P(_SWORD, r_sh=[112, 10, -30, 30], r_el=82, spine=[-6, 0, 0]),
    "sword_low": P(r_sh=[-18, 12, 0, -20], r_el=20),
    "blade_press": P(spine=[18, 0, 10], r_sh=[85, 5, -10, 0], r_el=40, l_sh=[75, 5, -35, 0], l_el=60, **_LUNGE),
    "blade_resist": P(spine=[-14, 0, 0], head=[-10, 0, 0], r_sh=[95, 10, -20, 20], r_el=100,
                      l_sh=[85, 15, -35, 20], l_el=100, l_hip=[18, 6, 0, 0], l_kn=25, r_hip=[-14, 6, 0, 0],
                      r_kn=35),
    "stuck_pull": P(spine=[-10, 0, 0], r_sh=[55, 5, -5, 0], r_el=15, l_sh=[50, 5, -20, 0], l_el=20,
                    l_hip=[25, 5, 0, 0], l_kn=30, r_hip=[-15, 5, 0, 0], r_kn=10),
    "pommel_strike": P(_SWORD, r_sh=[92, 0, -25, 0], r_el=70, spine=[12, 0, 30]),
    "blade_point": P(spine=[6, 0, 0], head=[16, 0, 0], r_sh=[58, 0, -5, 0], r_el=5, l_sh=[8, 14, 0, 0],
                     l_el=20, l_hip=[14, 6, 0, 0], l_kn=14, r_hip=[-10, 6, 0, 0], r_kn=8),
}
POSES["pinned_back"] = P(spine=[-80, 0, 0], head=[-10, 0, 0], l_hip=[20, 6, 0, 0], r_hip=[16, 6, 0, 0], l_kn=22,
                         r_kn=18, l_sh=[40, 40, 0, 0], r_sh=[40, 40, 0, 0], l_el=30, r_el=30)   # 被压在桌面上
POSES["pinned_cover"] = P(POSES["pinned_back"], l_sh=[130, 15, -30, 50], r_sh=[120, 15, -25, 40], l_el=110,
                          r_el=95, head=[-6, 0, 10])
POSES["pinned_kick"] = P(POSES["pinned_back"], r_hip=[95, 0, 0, 0], r_kn=12, l_kn=40)
# 打斗架势：停在这些姿势上时会有轻微的弹动和晃动
STANCE = {"guard", "sword_ready", "block_high", "block_mid", "blade_point", "sword_block"}


def resolve_pose(spec):
    if isinstance(spec, dict):
        base = POSES.get(spec.get("base", "stand"), POSES["stand"])
        return P(base, **{k: v for k, v in spec.items() if k != "base"})
    if spec not in POSES:
        print("[whitebox] 未知姿势 '%s'，改用 stand。可用：%s" % (spec, ", ".join(sorted(POSES))))
        return POSES["stand"]
    return POSES[spec]



def pose_name(p):
    if isinstance(p, dict):
        return p.get("base", "stand")
    return p


def normalize_track(keys):
    keys = sorted(keys, key=lambda k: k["t"])
    out, pos, face, look, pose = [], [0.0, 0.0], ("deg", 0.0), None, "stand"
    for k in keys:
        k = dict(k)
        pos = list(k.get("pos", pos)); k["pos"] = pos
        if "face_to" in k:
            face = ("to", k["face_to"])
        elif "face" in k:
            f = k["face"]
            named = {"cam": 0, "front": 0, "镜头": 0, "right": 90, "画右": 90, "back": 180, "away": 180,
                     "背对": 180, "left": -90, "画左": -90}
            face = ("move", None) if f in ("move", "行进") else ("deg", float(named.get(f, f)))
        k["_face"] = face
        if "look_at" in k:
            look = k["look_at"] if k["look_at"] not in ("none", None) else None
        k["_look"] = look
        pose = k.get("pose", pose)
        p = resolve_pose(pose)
        over = {x: k[x] for x in BASE if x in k}
        k["_pose"] = P(p, **over) if over else p
        k["_pname"] = pose_name(pose)
        out.append(k)
    if out and out[0]["t"] > 0:
        first = dict(out[0]); first["t"] = 0.0
        out.insert(0, first)
    return out



# ----------------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------------
def rx(d):
    c, s = math.cos(R(d)), math.sin(R(d))
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def ry(d):
    c, s = math.cos(R(d)), math.sin(R(d))
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rz(d):
    c, s = math.cos(R(d)), math.sin(R(d))
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def trunk_m(v):
    return rz(v[2]) @ ry(v[1]) @ rx(v[0])


def limb_m(v, side):
    s = 1 if side == "l" else -1
    return rz(s * v[2]) @ ry(-s * v[1]) @ rx(-v[0]) @ rz(-s * v[3])


def part_of(m, f):
    """旋转矩阵的一部分（f=0 不转，f=1 全转）"""
    ang = math.acos(max(-1.0, min(1.0, (np.trace(m) - 1) / 2)))
    if ang < 1e-5:
        return np.eye(3)
    ax = np.array([m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1]])
    n = np.linalg.norm(ax)
    if n < 1e-6:
        return m if f >= 0.5 else np.eye(3)
    x, y, z = ax / n
    k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + math.sin(ang * f) * k + (1 - math.cos(ang * f)) * (k @ k)


def sstep(a, b, x):
    u = np.clip((np.asarray(x, float) - a) / (b - a), 0, 1)
    return u * u * (3 - 2 * u)


def pchip(ts, vs, t):
    """保形三次插值：平的地方是平的，单调的地方带着速度穿过，不会冲过头。vs: (K,) 或 (K, C)"""
    ts = np.asarray(ts, float)
    vs = np.asarray(vs, float)
    one = vs.ndim == 1
    if one:
        vs = vs[:, None]
    if len(ts) == 1:
        out = np.repeat(vs, len(t), 0)
        return out[:, 0] if one else out
    h = np.diff(ts)[:, None]
    d = np.diff(vs, axis=0) / h
    m = np.zeros_like(vs)
    if len(ts) > 2:
        a, b = d[:-1], d[1:]
        w1, w2 = 2 * h[1:] + h[:-1], h[1:] + 2 * h[:-1]
        same = a * b > 0
        den = np.where(same, w1 / np.where(same, a, 1) + w2 / np.where(same, b, 1), 1)
        m[1:-1] = np.where(same, (w1 + w2) / den, 0)
    k = np.clip(np.searchsorted(ts, t, side="right") - 1, 0, len(ts) - 2)
    hh = h[k]
    u = np.clip((t - ts[k]) / hh[:, 0], 0, 1)[:, None]
    out = ((1 + 2 * u) * (1 - u) ** 2 * vs[k] + u * (1 - u) ** 2 * hh * m[k]
           + u * u * (3 - 2 * u) * vs[k + 1] + u * u * (u - 1) * hh * m[k + 1])
    return out[:, 0] if one else out


def gauss(x, sig):
    """沿时间轴平滑；sig 单位为帧"""
    x = np.asarray(x, float)
    if sig < 0.05:
        return x.copy()
    n = max(1, int(math.ceil(sig * 3.2)))
    k = np.exp(-0.5 * (np.arange(-n, n + 1) / sig) ** 2)
    k /= k.sum()
    flat = x.reshape(len(x), -1)
    pad = np.concatenate([np.repeat(flat[:1], n, 0), flat, np.repeat(flat[-1:], n, 0)])
    out = np.stack([np.convolve(pad[:, c], k, "valid") for c in range(flat.shape[1])], 1)
    return out.reshape(x.shape)


def soft(x, slow, fast, tempo):
    """慢戏多平滑，快打少平滑（tempo：0 慢 → 1 快）"""
    w = tempo.reshape((-1,) + (1,) * (np.ndim(x) - 1))
    return gauss(x, slow) * (1 - w) + gauss(x, fast) * w


# ----------------------------------------------------------------------------
# 身体尺寸（都乘以身高）
# ----------------------------------------------------------------------------
D = dict(foot=0.045, shin=0.235, thigh=0.245, ua=0.165, fa=0.150, hx=0.050, sx=0.110,
         spine=(0.045, 0.115, 0.185), shoulder=0.256, neck=0.285, skull=0.330, head_c=0.405, clav=0.022,
         ball=0.062, seat_off=0.060)
CUM = (0.30, 0.55, 0.80, 1.0)     # 躯干弯曲分给骨盆和三节脊柱，累计比例
LIST = ("spine", "head", "l_sh", "r_sh", "l_hip", "r_hip")
CH = {}                           # 通道在向量里的位置
_n = 0
for _k in BASE:
    if _k == "seat":
        continue
    _w = len(BASE[_k]) if isinstance(BASE[_k], list) else 1
    CH[_k] = slice(_n, _n + _w)
    _n += _w
NCH = _n
# 关节先后：一次姿势变化里，每组关节占用的时间段
GROUP = {"spine": (0.0, 0.88), "head": (0.0, 0.80), "l_hip": (0.0, 0.92), "r_hip": (0.0, 0.92),
         "l_kn": (0.03, 0.95), "r_kn": (0.03, 0.95), "l_sh": (0.08, 1.0), "r_sh": (0.05, 0.97),
         "l_el": (0.16, 1.0), "r_el": (0.14, 1.0), "pitch": (0.0, 1.0), "air": (0.0, 1.0), "root_z": (0.0, 1.0)}
FOLLOW = {"spine": 0.05, "head": 0.08, "l_sh": 0.07, "r_sh": 0.07, "l_el": 0.09, "r_el": 0.09}   # 余势

OPEN_HAND = {"push", "shove", "reach_out", "give", "cover_face", "lean_on_table", "slap", "slap_windup", "hug",
             "flinch", "get_up", "fall_sit"}
FIST = {"jab", "cross", "hook", "uppercut", "elbow", "haymaker_windup", "haymaker", "punch_down", "guard", "clinch",
        "grab_two", "tackle", "wrist_struggle", "grab_collar", "point", "front_kick", "roundhouse", "side_kick",
        "low_sweep", "block_high", "block_mid", "knee_strike"}


def vec_of(p):
    v = np.zeros(NCH)
    for k, s in CH.items():
        x = p.get(k, BASE[k])
        if isinstance(BASE[k], list):
            x = (list(x) + [0] * 4)[:len(BASE[k])]
            v[s] = x
        else:
            v[s] = x or 0
    return v


# ----------------------------------------------------------------------------
# 一个角色
# ----------------------------------------------------------------------------
class Actor:
    def __init__(self, name, keys, height, t, weapon=None):
        self.name, self.keys, self.H, self.t, self.weapon = name, keys, height, t, weapon
        self.N, self.dt = len(t), (t[1] - t[0] if len(t) > 1 else 1 / 24)
        self.fps = 1 / self.dt
        self.noise = Noise(zlib.crc32(name.encode("utf-8")))
        r = self.noise.rnd
        self.breath_T, self.shift_T = r.uniform(3.6, 4.6), r.uniform(6.5, 9.0)
        self.ph = [r.uniform(0, 6.283) for _ in range(8)]
        self.d = {k: (tuple(x * height for x in v) if isinstance(v, tuple) else v * height) for k, v in D.items()}
        self._rise()
        self._blends()
        self._tempo()
        self._pose()
        self._root()

    def f(self, sec):
        return sec * self.fps

    # ---- 从躺着起来：先坐起（臀部不离地），再起身 ----
    def _rise(self):
        out = [self.keys[0]]
        for a, b in zip(self.keys, self.keys[1:]):
            bl = min(b["t"] - a["t"], float(b.get("blend", 0.9)))
            if (a["_pose"].get("pitch") or 0) < -60 and abs(b["_pose"].get("pitch") or 0) < 25 and bl >= 0.3:
                fa = a["_face"]
                deg = fa[1] if fa[0] == "deg" else 0.0
                if fa[0] == "to":
                    deg = None                                  # 朝向随对方变，坐起的位置不好提前算，保持原样
                if deg is not None:
                    back = rz(deg) @ [0, (self.d["foot"] + self.d["shin"] + self.d["thigh"]) * 0.96, 0]
                    m = dict(a, t=b["t"] - bl * 0.52, blend=bl * 0.48, _pname="fall_sit", ease="inout",
                             pos=[a["pos"][0] + back[0], a["pos"][1] + back[1]],
                             _pose=P(POSES["fall_sit"], spine=[16, 0, 0], head=[-8, 0, 0]), _look=b["_look"])
                    b = dict(b, blend=bl * 0.52)
                    out.append(m)
            out.append(b)
        self.keys = out

    # ---- 每次姿势变化用多久 ----
    def _blends(self):
        for a, b in zip(self.keys, self.keys[1:]):
            seg = max(1e-3, b["t"] - a["t"])
            va, vb = vec_of(a["_pose"]), vec_of(b["_pose"])
            big = float(np.abs(vb - va).max()) if a["_pose"] is not b["_pose"] else 0.0
            sat = (a["_pose"].get("seat") is None) != (b["_pose"].get("seat") is None)
            auto = min(1.1, 0.40 + big / 130) if not sat else 1.3     # 没写 blend：变化越大，用时越长
            b["_bl"] = min(seg, float(b.get("blend", auto)))
            b["_big"], b["_sat"] = big, sat

    # ---- 节奏：附近有快动作就是 1 ----
    def _tempo(self):
        w = np.zeros(self.N)
        for a, b in zip(self.keys, self.keys[1:]):
            sp = math.dist(a["pos"], b["pos"]) / max(0.05, b["t"] - a["t"])
            if (b["_bl"] <= 0.30 and b["_big"] > 12) or sp > 2.4:
                w[(self.t >= b["t"] - b["_bl"] - 0.25) & (self.t <= b["t"] + 0.35)] = 1
        self.tempo = np.clip(gauss(w, self.f(0.12)), 0, 1)

    # ---- 姿势曲线 ----
    def _pose(self):
        K, t = self.keys, self.t
        vs = [vec_of(k["_pose"]) for k in K]
        out = np.zeros((self.N, NCH))
        for name, sl in CH.items():
            s0, s1 = GROUP[name]
            ts, xs = [-1.0], [vs[0][sl]]

            def add(tt, v):
                if tt - ts[-1] < 1e-3:
                    xs[-1] = v
                else:
                    ts.append(tt); xs.append(v)
            for i in range(1, len(K)):
                b = K[i]
                bl, t0 = b["_bl"], b["t"] - b["_bl"]
                fast = bl <= 0.22
                e0, e1 = (s0 * 0.5, 1 - (1 - s1) * 0.5) if fast else (s0, s1)
                add(t0 + e0 * bl, vs[i - 1][sl])
                add(t0 + e1 * bl, vs[i][sl])
                if fast and name in FOLLOW:                    # 打到位以后：冲过一点再收回来
                    hold = (K[i + 1]["t"] - K[i + 1]["_bl"] - b["t"]) if i + 1 < len(K) else 9
                    dv = np.clip((vs[i][sl] - vs[i - 1][sl]) * FOLLOW[name], -9, 9)
                    if hold > 0.18 and np.abs(dv).max() > 0.8:
                        add(b["t"] + 0.07, vs[i][sl] + dv)
                        add(b["t"] + min(0.32, hold), vs[i][sl])
            add(t[-1] + 1.0, vs[-1][sl])
            out[:, sl] = pchip(ts, np.array(xs), t)
        # 坐 / 站：坐面高度和“坐着”的权重
        seat = [k["_pose"].get("seat") for k in K]
        ts, w, h = [-1.0], [0.0 if seat[0] is None else 1.0], [seat[0] if seat[0] is not None else None]
        for i in range(1, len(K)):
            b = K[i]
            for tt, s in ((b["t"] - b["_bl"], seat[i - 1]), (b["t"], seat[i])):
                if tt - ts[-1] < 1e-3:
                    ts.pop(); w.pop(); h.pop()
                    tt = max(tt, ts[-1] + 1e-3) if ts else tt
                ts.append(tt); w.append(0.0 if s is None else 1.0); h.append(s)
        for i in range(len(h)):                                 # 站着的时候沿用最近的坐面高度
            if h[i] is None:
                near = [x for x in h[i::-1] if x is not None] + [x for x in h[i:] if x is not None]
                h[i] = near[0] if near else 0.0
        self.seat_w = np.clip(pchip(ts, w, t), 0, 1)
        self.seat_h = pchip(ts, h, t)
        for i in range(1, len(K)):                              # 起身、坐下：先把上身送出去，重心才过得去
            b = K[i]
            if b["_sat"] and b["_bl"] >= 0.5 and max(abs(vs[i][CH["pitch"]][0]), abs(vs[i - 1][CH["pitch"]][0])) < 30:
                up = seat[i] is None
                u = np.clip((t - (b["t"] - b["_bl"])) / b["_bl"], 0, 1)
                c = 0.36 if up else 0.62
                bell = np.where(u < c, sstep(0, c, u), 1 - sstep(c, 1, u))
                lean = max(0.0, 30 - max(vs[i][CH["spine"]][0], vs[i - 1][CH["spine"]][0]) * 0.7)
                out[:, CH["spine"].start] += lean * bell
                out[:, CH["head"].start] -= 0.45 * lean * bell
                for s in ("l_sh", "r_sh"):
                    out[:, CH[s].start] += 12 * bell
        self.P0 = soft(out, self.f(0.045), self.f(0.014), self.tempo)

    # ---- 位移：起步、匀速、收步；拐弯走弧线 ----
    def _root(self):
        K, t = self.keys, self.t
        legs = []
        for i in range(1, len(K)):
            a, b = K[i - 1], K[i]
            L = math.dist(a["pos"], b["pos"])
            if L < 1e-3:
                continue
            t0, t1 = a["t"], b["t"]
            if "ease" not in b and b.get("move") in (None, "none"):
                if b["_sat"]:
                    t0 = t1 - b["_bl"]
                elif L / (t1 - t0) < 0.28:                    # 挪得太慢等于滑行：改成停着，最后走两步到位
                    t0 = max(t0, t1 - (0.45 + L / 0.65))
            legs.append(dict(i=i, a=np.array(a["pos"], float), b=np.array(b["pos"], float), t0=t0, t1=t1, L=L,
                             ease=b.get("ease"), mv=b.get("move")))
        xy = np.tile(np.array(K[0]["pos"], float), (self.N, 1))
        self.style = [None] * self.N
        self.dirv = np.zeros((self.N, 2))
        runs = []
        for g in legs:                                         # 首尾相接、方向没有掉头的合成一条路
            if runs and g["t0"] - runs[-1][-1]["t1"] < 0.02 and g["ease"] is None and runs[-1][-1]["ease"] is None and \
                    np.dot(g["b"] - g["a"], runs[-1][-1]["b"] - runs[-1][-1]["a"]) > -0.3 * g["L"] * runs[-1][-1]["L"]:
                runs[-1].append(g)
            else:
                runs.append([g])
        for run in runs:
            pts = [run[0]["a"]] + [g["b"] for g in run]
            u = [(q - p) / np.linalg.norm(q - p) for p, q in zip(pts, pts[1:])]
            tan = [u[0]] + [(p + q) / max(1e-6, np.linalg.norm(p + q)) for p, q in zip(u, u[1:])] + [u[-1]]
            dense, marks, tot = [], [0.0], 0.0
            for j, g in enumerate(run):
                s = np.linspace(0, 1, 41)[:, None]
                p, q, m0, m1 = pts[j], pts[j + 1], tan[j] * g["L"], tan[j + 1] * g["L"]
                c = ((1 + 2 * s) * (1 - s) ** 2 * p + s * (1 - s) ** 2 * m0 + s * s * (3 - 2 * s) * q + s * s * (s - 1) * m1)
                dense.append(c if j == 0 else c[1:])
                tot += np.linalg.norm(np.diff(c, axis=0), axis=1).sum()
                marks.append(tot)
            path = np.concatenate(dense)
            arc = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
            T0, T1 = run[0]["t0"], run[-1]["t1"]
            if run[0]["ease"] in EASE:
                us = np.linspace(0, 1, 9)
                ts, ds = list(T0 + us * (T1 - T0)), [EASE[run[0]["ease"]](x) * tot for x in us]
            else:
                ts, ds = [g["t0"] for g in run] + [T1], list(marks)
                r = min(0.55, 0.42 * (ts[1] - ts[0]))           # 起步和收步各约半秒，中间匀速
                v = (ds[1] - ds[0]) / ((ts[1] - ts[0]) - r / 2 * (2 if len(run) == 1 else 1))
                r2 = min(0.55, 0.42 * (ts[-1] - ts[-2]))
                v2 = (ds[-1] - ds[-2]) / ((ts[-1] - ts[-2]) - r2 / 2 * (2 if len(run) == 1 else 1))
                ts, ds = [ts[0], ts[0] + r] + ts[1:-1] + [ts[-1] - r2, ts[-1]], \
                         [ds[0], ds[0] + v * r / 2] + ds[1:-1] + [ds[-1] - v2 * r2 / 2, ds[-1]]
            sel = t >= T0
            dist = np.clip(pchip(ts, ds, t[sel]), arc[0], arc[-1])
            for c in (0, 1):
                xy[sel, c] = np.interp(dist, arc, path[:, c])
            inside = (t >= T0) & (t <= T1)
            gr = np.gradient(path, axis=0)
            gr /= np.maximum(1e-9, np.linalg.norm(gr, axis=1))[:, None]
            ahead = np.clip(pchip(ts, ds, t + 0.12), arc[0], arc[-1])
            for c in (0, 1):
                self.dirv[sel, c] = np.interp(ahead, arc, gr[:, c])[sel]
            for g in run:
                for n in np.where((t >= g["t0"]) & (t <= g["t1"]) & inside)[0]:
                    self.style[n] = g["mv"]
        self.xy = soft(xy, self.f(0.05), self.f(0.018), self.tempo)
        self.vel = np.gradient(self.xy, self.dt, axis=0)
        self.speed = gauss(np.linalg.norm(self.vel, axis=1), self.f(0.05))

    # ---- 朝向 ----
    def target_xy(self, tgt, cast):
        if isinstance(tgt, (list, tuple)):
            return np.tile(np.array(tgt[:2], float), (self.N, 1))
        names = tgt.partition(".")[0].split("+")
        for n in names:
            if n not in cast:
                raise ValueError("找不到目标：%s" % tgt)
        return sum(cast[n].xy for n in names) / len(names)

    def facing(self, cast):
        t, K = self.t, self.keys

        def raw(mode):
            kind, v = mode
            if kind == "deg":
                return np.full(self.N, float(v))
            d = self.dirv if kind == "move" else self.target_xy(v, cast) - self.xy
            a = np.degrees(np.arctan2(d[:, 0], -d[:, 1]))
            bad = np.linalg.norm(d, axis=1) < 1e-4
            if bad.all():
                return np.zeros(self.N)
            idx = np.where(~bad)[0]
            a[bad] = a[idx[np.clip(np.searchsorted(idx, np.where(bad)[0]), 0, len(idx) - 1)]]
            return a
        face = raw(K[0]["_face"])
        for a, b in zip(K, K[1:]):
            new = raw(b["_face"])
            i0 = min(self.N - 1, int(round(a["t"] * self.fps)))
            gap = abs(angdiff(new[i0], face[i0]))
            seg = max(1e-3, b["t"] - a["t"])
            turn = min(seg, float(b.get("turn", min(1.0, 0.32 + gap / 190))))
            ts = a["t"]
            if b["_face"][0] == "move" and "turn" not in b and gap > 35 and self.speed[i0] < 0.3 and self.tempo[i0] < 0.3:
                ts = max(0.0, a["t"] - 0.30 * min(1.0, gap / 90))        # 要走之前先转身，不横着迈腿
                i0 = min(self.N - 1, int(round(ts * self.fps)))
            u = sstep(ts, ts + turn, t)
            diff = (new - face + 180) % 360 - 180
            diff[i0:] = np.degrees(np.unwrap(np.radians(diff[i0:])))      # 转到一半不换方向
            face = np.where(t >= ts, face + diff * u, face)
        face = np.degrees(np.unwrap(np.radians(face)))
        self.face = soft(face, self.f(0.09), self.f(0.03), self.tempo)

    # ---- 视线目标 → 头颈角度 ----
    def looking(self, cast):
        N, t, K = self.N, self.t, self.keys
        yaw, pit = np.zeros(N), np.zeros(N)
        cache = {}

        def pts(tg):
            key = str(tg)
            if key not in cache:
                if isinstance(tg, (list, tuple)):
                    cache[key] = np.tile(np.array([tg[0], tg[1], tg[2] if len(tg) > 2 else 1.5], float), (N, 1))
                else:
                    name, _, part = tg.partition(".")
                    ns = name.split("+")
                    if any(n not in cast for n in ns):
                        raise ValueError("找不到目标：%s" % tg)
                    cache[key] = sum(cast[n].point(part or "head") for n in ns) / len(ns)
            return cache[key]
        base = self.face + self.P[:, CH["spine"]][:, 2]
        for i in range(len(K)):
            a, b = K[i], K[min(i + 1, len(K) - 1)]
            t0 = a["t"] + min(0.15, 0.3 * (b["t"] - a["t"]))
            sel = t >= t0 if i else t >= 0
            if b["_look"] is None:
                yaw[sel] = pit[sel] = 0
                continue
            d = pts(b["_look"]) - self.eye
            wy = (np.degrees(np.arctan2(d[:, 0], -d[:, 1])) - base + 180) % 360 - 180
            wp = np.degrees(np.arctan2(-d[:, 2], np.maximum(0.3, np.hypot(d[:, 0], d[:, 1]))))
            front = 1 - sstep(110, 165, np.abs(wy))              # 在背后就不硬拧脖子
            yaw[sel] = (np.clip(wy, -72, 72) * front)[sel]
            pit[sel] = (np.clip(wp, -32, 38) * front)[sel]
        up = 1 - sstep(20, 40, np.abs(self.P0[:, CH["pitch"]][:, 0]))
        self.look = np.stack([soft(yaw, self.f(0.13), self.f(0.06), self.tempo) * up,
                              soft(pit, self.f(0.13), self.f(0.06), self.tempo) * up], 1)

    # ---- 呼吸、重心、架势弹动、转身时头先走、看人 ----
    def layers(self):
        t, P, n, ph = self.t, self.P0.copy(), self.noise, self.ph
        I = lambda k, c=0: CH[k].start + c
        life = np.ones(self.N)
        for a, b in zip(self.keys, self.keys[1:]):
            life[t >= a["t"]] = float(b.get("life", 1.0))
        life = gauss(life, self.f(0.2))
        calm = (1 - sstep(0.15, 0.8, self.speed)) * (1 - 0.65 * self.tempo) * life
        ns = lambda c: np.array([n(x, c) for x in t])
        up = 1 - sstep(20, 40, np.abs(P[:, I("pitch")]))
        br = np.sin(2 * np.pi * t / self.breath_T + ph[0]) * life
        P[:, I("spine")] += 0.9 * br
        P[:, I("head")] -= 0.5 * br
        P[:, I("l_sh", 1)] += 0.7 * br
        P[:, I("r_sh", 1)] += 0.7 * br
        for k, c, amp, ch in (("head", 2, 2.6, 0), ("head", 0, 1.6, 1), ("head", 1, 1.2, 2), ("l_sh", 0, 1.8, 3),
                              ("r_sh", 0, 1.8, 4), ("l_el", 0, 2.6, 5), ("r_el", 0, 2.6, 6), ("spine", 2, 1.0, 7)):
            P[:, I(k, c)] += amp * ns(ch) * calm * up
        st = np.zeros(self.N)
        fist = np.zeros((self.N, 2))
        for a, b in zip(self.keys, self.keys[1:] + self.keys[-1:]):
            s = t >= a["t"] - a.get("_bl", 0) * 0.5
            nm = a["_pname"]
            st[s] = nm in STANCE
            fist[s] = 1.0 if nm in FIST else (0.0 if nm in OPEN_HAND else 0.28)
        st = gauss(st, self.f(0.12)) * life * up
        self.curl = gauss(fist, self.f(0.06))
        if self.weapon:
            self.curl[:, 1] = 1.0
        S = lambda f_, p: np.sin(2 * np.pi * f_ * t + p)
        self.bounce = st * (0.5 + 0.5 * S(1.45, ph[2])) * 0.012 * self.H
        for k, c, amp, f_, p in (("head", 2, 3, .55, 3), ("spine", 1, 2, .4, 4), ("spine", 2, 2.5, .35, 5),
                                 ("l_sh", 0, 3.5, .9, 6), ("r_sh", 0, 2.5, .8, 7)):
            P[:, I(k, c)] += amp * S(f_, ph[p]) * st
        stand = (1 - self.seat_w) * up * (1 - st) * (1 - sstep(25, 40, np.maximum(P[:, I("l_kn")], P[:, I("r_kn")])))
        sh = np.sin(2 * np.pi * t / self.shift_T + ph[1])
        sh = np.tanh(2.2 * sh) * calm * stand
        self.shift = sh * 0.016 * self.H                          # 重心慢慢换腿：脚不动，骨盆移
        P[:, I("spine", 1)] -= 1.8 * sh
        ahead = np.interp(t + 0.20, t, self.face) - self.face     # 头先转
        P[:, I("head", 2)] += np.clip(ahead * 0.75, -42, 42) * up
        P[:, I("spine", 2)] += np.clip(ahead * 0.30, -16, 16) * up
        P[:, I("spine", 2)] += self.look[:, 0] * 0.22
        P[:, I("head", 2)] += self.look[:, 0] * 0.78
        P[:, I("spine")] += self.look[:, 1] * 0.10
        P[:, I("head")] += self.look[:, 1] * 0.90
        P[:, I("head", 2)] = np.clip(P[:, I("head", 2)], -78, 78)
        # 加速时身体往前送，减速时往后坐
        fwd = np.stack([np.sin(np.radians(self.face)), -np.cos(np.radians(self.face))], 1)
        acc = gauss((np.gradient(self.vel, self.dt, axis=0) * fwd).sum(1), self.f(0.09))
        P[:, I("spine")] += np.clip(acc * 1.6, -7, 9) * up * (1 - self.seat_w)
        self.P = P

    # ---- 不含脚步的粗算：给别人的视线、朝向当目标 ----
    def rough(self):
        self.P = self.P0
        self.shift = np.zeros(self.N)
        gz = np.array([self._low(self.P0[n]) for n in range(self.N)])
        self.gz = soft(gz, self.f(0.04), self.f(0.015), self.tempo)
        self.pz = self.gz * (1 - self.seat_w) + (self.seat_h + self.d["seat_off"]) * self.seat_w
        self.pz = self.pz + self.P0[:, CH["air"]][:, 0]
        self._fall()
        pts = [self._trunk(n) for n in range(self.N)]
        self.pts = {k: np.array([p[k] for p in pts]) for k in ("head", "chest", "hip", "eye")}
        self.eye = self.pts["head"]

    def _fall(self):
        """倒下、坐起：身体大幅翻转时，让骨盆走直路，不会先抬高再落下"""
        ip, iz = CH["pitch"].start, CH["root_z"].start
        for a, b in zip(self.keys, self.keys[1:]):
            if abs((a["_pose"].get("pitch") or 0) - (b["_pose"].get("pitch") or 0)) < 40:
                continue
            n0, n1 = (int(np.clip(round(x * self.fps), 0, self.N - 1)) for x in (b["t"] - b["_bl"], b["t"]))
            if n1 - n0 < 2:
                continue
            w = np.array([np.array([*self.xy[n], self.P0[n, iz]]) + rz(self.face[n]) @ rx(self.P0[n, ip]) @ [0, 0, self.pz[n]]
                          for n in range(n0, n1 + 1)])
            e = sstep(0, 1, np.linspace(0, 1, n1 - n0 + 1))[:, None]
            c = w[0] + (w[-1] - w[0]) * e - w
            self.xy[n0:n1 + 1] += c[:, :2]
            self.P0[n0:n1 + 1, iz] += c[:, 2]
            dip = []
            for n in range(n0, n1 + 1):                          # 途中脚不插进地面
                b3 = rz(self.face[n]) @ rx(self.P0[n, ip])
                z = min((b3 @ (np.array([0, 0, self.pz[n]]) + an))[2] for _, _, _, an in self._legs(self.P0[n]))
                dip.append(max(0.0, 0.03 * self.H - z - self.P0[n, iz]))
            dip = np.array(dip) * np.sin(np.pi * np.linspace(0, 1, n1 - n0 + 1)) ** 0.5
            self.P0[n0:n1 + 1, iz] += dip

    def point(self, part):
        if part == "feet":
            return np.concatenate([self.pts["hip"][:, :2], np.zeros((self.N, 1))], 1)
        return self.pts.get(part, self.pts["head"])

    def _legs(self, p):
        """按姿势角度直接算的腿：(大腿, 小腿, 膝, 踝)，相对骨盆中心"""
        out = []
        for s, sg in (("l", 1), ("r", -1)):
            th = limb_m(p[CH[s + "_hip"]], s)
            sh = th @ rx(p[CH[s + "_kn"]][0])
            kn = np.array([sg * self.d["hx"], 0, 0]) + th @ [0, 0, -self.d["thigh"]]
            out.append((th, sh, kn, kn + sh @ [0, 0, -self.d["shin"]]))
        return out

    def _low(self, p):
        """站着时骨盆的高度：最低的脚或膝盖贴着地"""
        low = 0.0
        for th, sh, kn, an in self._legs(p):
            sole = kn + sh @ [0, 0, -self.d["shin"] - self.d["foot"]]
            low = max(low, -kn[2] + 0.035 * self.H, -sole[2])
        return low

    def _trunk(self, n):
        p, d = self.P[n], self.d
        pitch = p[CH["pitch"]][0]
        base = rz(self.face[n]) @ rx(pitch)
        org = np.array([self.xy[n, 0], self.xy[n, 1], p[CH["root_z"]][0]])
        tr = trunk_m(p[CH["spine"]])
        pel = np.array([self.shift[n], 0, self.pz[n]])
        pos, ms = [pel], [part_of(tr, CUM[0])]
        prev = 0.0
        for z, c in zip(d["spine"], CUM[1:] + (1.0,)):
            pos.append(pos[-1] + ms[-1] @ [0, 0, z - prev])
            ms.append(tr if c == 1.0 else part_of(tr, c))
            prev = z
        ch, mc = pos[3], ms[3]
        neck = ch + mc @ [0, 0, d["neck"] - d["spine"][2]]
        hd = trunk_m(p[CH["head"]])
        mn, mh = mc @ part_of(hd, 0.4), mc @ hd
        skull = neck + mn @ [0, 0, d["skull"] - d["neck"]]
        hc = skull + mh @ [0, 0, d["head_c"] - d["skull"]]
        W = lambda v: org + base @ v
        return dict(pos=pos, ms=ms, neck=neck, skull=skull, mn=mn, mh=mh, base=base, org=org,
                    head=W(hc), chest=W(ch + mc @ [0, 0, 0.02 * self.H]), hip=W(pel),
                    eye=W(hc + mh @ [0, -0.062 * self.H, 0.005 * self.H]), eye_dir=base @ mh @ [0, -1, 0])

    # ---- 脚步 ----
    def feet(self):
        N, H, d, t, fps = self.N, self.H, self.d, self.t, self.fps
        pitch, air = np.abs(self.P0[:, CH["pitch"]][:, 0]), self.P0[:, CH["air"]][:, 0]
        rootz = self.P0[:, CH["root_z"]][:, 0]
        off, yo, cw = np.zeros((2, N, 2)), np.zeros((2, N)), np.zeros((2, N))
        up = (1 - sstep(16, 36, pitch)) * (1 - sstep(0.01, 0.07, air)) * (1 - sstep(0.02, 0.1, np.abs(rootz)))
        self.up = 1 - sstep(16, 36, pitch)
        for n in range(N):
            for f, (th, sh, kn, an) in enumerate(self._legs(self.P0[n])):
                off[f, n] = an[:2]
                za, zk = an[2] + self.pz[n], kn[2] + self.pz[n]
                e = 0.05 * H * self.seat_w[n]
                c = (1 - sstep(0.07 * H + e, 0.15 * H + e, za - d["foot"])) * sstep(0.10 * H, 0.17 * H, zk)
                cw[f, n] = c * up[n]
                yo[f, n] = (1 if f == 0 else -1) * (7 + 26 * float(sstep(0.07, 0.34, an[1])))
        cw = np.stack([gauss(c, self.f(0.03)) for c in cw])
        on = cw >= 0.5
        fr = np.radians(self.face)
        c, s = np.cos(fr), np.sin(fr)
        des = np.stack([np.stack([self.xy[:, 0] + c * o[:, 0] - s * o[:, 1],
                                  self.xy[:, 1] + s * o[:, 0] + c * o[:, 1]], 1) for o in off])
        yaw = self.face[None] + yo
        T = self.tempo
        plan, pyaw, lift, pit = des.copy(), yaw.copy(), np.zeros((2, N)), np.zeros((2, N))
        down = np.zeros((2, N))
        st = [dict(m="free", p=None, y=None, n1=0) for _ in (0, 1)]
        last_f, last_n = 1, -999
        self.steps = []
        at = lambda x: int(min(N - 1, max(0, round(x))))
        for n in range(N):
            v, fast = max(self.speed[n], 0.9 * self.speed[at(n + 0.3 * fps)]), T[n]    # 步频按马上要达到的速度定
            for f in (0, 1):
                q = st[f]
                if not on[f, n]:
                    q["m"] = "free"
                elif q["m"] == "free":
                    q.update(m="plant", p=des[f, n].copy(), y=yaw[f, n])
                elif q["m"] == "swing" and n >= q["n1"]:
                    q.update(m="plant", p=q["to"], y=q["yto"])
            moving = v > 0.25
            far = (0.21 + 0.11 * float(sstep(2.0, 3.4, v))) * H             # 一只脚离身体最多多远
            if moving:
                per = np.interp(v, [.25, .6, 1.3, 2.0, 3.0, 5], [.76, .66, .52, .44, .34, .28]) * (1 - 0.25 * fast)
                sw = np.interp(v, [.25, .6, 1.3, 2.0, 3.0, 5], [.46, .43, .39, .35, .32, .30]) * (1 - 0.30 * fast)
            else:
                per, sw = lerp(0.42, 0.14, fast), lerp(0.42, 0.18, fast)
            err = [float(np.linalg.norm(des[f, n] - st[f]["p"])) if st[f]["m"] == "plant" else 0.0 for f in (0, 1)]
            for f in sorted((0, 1), key=lambda k: -err[k]):
                q, o = st[f], st[1 - f]
                if q["m"] != "plant":
                    continue
                if o["m"] == "swing" and not (v > 2.6 or (fast > 0.5 and err[f] > 0.26)):
                    continue
                n1 = n + max(3, int(round(sw * fps)))
                fut = at(n1)
                if moving:
                    if n - last_n < per * fps and err[f] < far * 1.05:
                        continue
                    if last_f == f and o["m"] == "plant" and err[1 - f] > 0.05 and err[f] < 0.45:
                        continue
                    if np.linalg.norm(des[f, fut] - q["p"]) < 0.07 and abs(yaw[f, fut] - q["y"]) < 18:
                        continue
                    hold = (2 * per - sw) / 2 * (1 - 0.35 * fast)
                else:
                    thr = lerp(0.055, 0.085, fast)
                    e2 = np.linalg.norm(des[f, fut] - q["p"])
                    if not (min(err[f], e2) > thr or min(abs(yaw[f, n] - q["y"]), abs(yaw[f, fut] - q["y"])) > 16):
                        continue
                    hold = 0.12
                k = at(n1 + hold * fps)
                while k > n and not on[f, n:k + 1].all():       # 脚马上要离地（踢腿、倒下）就不预支后面的位置
                    k -= 1
                while k > n1 and np.linalg.norm(self.xy[k] - self.xy[fut]) > far:   # 步子不超过腿能自然迈开的距离
                    k -= 1
                q.update(m="swing", n0=n, n1=n1, to=des[f, k].copy(), yto=yaw[f, k])
                self.steps.append((f, n, n1, q["p"], q["to"], q["y"], q["yto"]))
                last_f, last_n = f, n
                break
            for f in (0, 1):
                q = st[f]
                if q["m"] == "plant":
                    plan[f, n], pyaw[f, n], down[f, n] = q["p"], q["y"], 1
                elif q["m"] == "swing":
                    u = (n - q["n0"]) / (q["n1"] - q["n0"])
                    e = u * u * u * (10 - 15 * u + 6 * u * u)
                    e = 0.65 * e + 0.35 * float(sstep(0, 1, u))
                    plan[f, n] = q["p"] + (q["to"] - q["p"]) * e
                    pyaw[f, n] = q["y"] + (q["yto"] - q["y"]) * e
        for f, n0, n1, p0, p1, y0, y1 in self.steps:             # 抬脚、脚跟先离地、脚跟先落地
            L = float(np.linalg.norm(p1 - p0))
            big = min(1.0, L / 0.55)
            y = math.radians((y0 + y1) / 2)
            fw = float(np.dot((p1 - p0) / max(L, 1e-6), [math.sin(y), -math.cos(y)]))
            run = float(sstep(2.2, 3.2, self.speed[at((n0 + n1) / 2)]))
            u = np.clip((np.arange(N) - n0) / (n1 - n0), 0, 1)
            live = (np.arange(N) >= n0) & (np.arange(N) <= n1) & on[f]
            lift[f] += np.where(live, np.sin(np.pi * u ** 0.85) ** 2 * H * (0.014 + 0.030 * big + 0.09 * run), 0)
            s1 = (n1 - n0) / fps
            pre = min(0.17, 0.5 * s1)
            t0, t1 = t[n0], t[n0] + s1
            heel = (30 + 26 * run) * big * max(0.0, fw) + 7 * big
            pit[f] += heel * sstep(t0 - pre, t0 + 0.03, t) * (1 - sstep(t0 + 0.10 * s1, t0 + 0.68 * s1, t))
            pit[f] -= 15 * big * max(0.0, fw) * (1 - run) * sstep(t0 + 0.55 * s1, t1, t) * (1 - sstep(t1, t1 + 0.10, t))
        self.cw, self.plan, self.pyaw, self.lift, self.pit = cw, plan, pyaw, lift, pit * on
        self.down = np.stack([gauss(x, self.f(0.04)) for x in down])
        self.off, self.on = off, on

    # ---- 步子带动的骨盆、肩、手臂，以及骨盆高度 ----
    def body(self):
        N, H, d, t = self.N, self.H, self.d, self.t
        I = lambda k, c=0: CH[k].start + c
        P = self.P = self.P.copy()
        fr = np.radians(self.face)
        c, s = np.cos(fr), np.sin(fr)
        rel = self.plan - self.xy[None]
        fwd = (rel[:, :, 0] * s[None] - rel[:, :, 1] * c[None]) / H        # 每只脚在身体前面多远
        go = sstep(0.12, 0.6, self.speed) * (1 - self.seat_w) * self.up * np.minimum(self.cw[0], self.cw[1])
        go = gauss(go, self.f(0.06))
        run = gauss(sstep(2.2, 3.2, self.speed) * go, self.f(0.05))
        dd = gauss(np.clip(fwd[0] - fwd[1], -0.55, 0.55), self.f(0.035))
        lag = np.interp(t - 0.045, t, dd)
        self.p_yaw = np.clip(-17 * dd, -8, 8) * go
        P[:, I("spine", 2)] += np.clip(27 * lag, -11, 11) * go
        P[:, I("head", 2)] -= np.clip(27 * lag, -11, 11) * go * 0.9
        sup = gauss(self.down[0] - self.down[1], self.f(0.06))
        self.p_roll = -2.4 * sup * go
        P[:, I("spine", 1)] += 1.6 * sup * go
        self.shift = self.shift + gauss(0.013 * H * sup * go, self.f(0.04))
        free = (1 - sstep(16, 34, np.abs(self.P0[:, I("l_sh")]))) * (1 - sstep(16, 34, np.abs(self.P0[:, I("r_sh")])))
        amp = (52 + 40 * run) * go * free
        P[:, I("l_sh")] -= lag * amp
        P[:, I("r_sh")] += lag * amp
        for k, sg in (("l_el", -1), ("r_el", 1)):
            P[:, I(k)] += (7 + 22 * np.clip(sg * lag, -0.4, 0.4) + 58 * run) * go * free
        P[:, I("spine")] += 1.5 * go + 9 * run
        sty = lambda m: gauss(np.array([1.0 if x == m else 0.0 for x in self.style]), self.f(0.15))
        sneak, stag = sty("sneak"), sty("stagger")
        P[:, I("spine")] += 13 * sneak
        wob = np.sin(2 * np.pi * 0.62 * t + self.ph[5])
        P[:, I("spine", 1)] += 6 * wob * stag
        self.shift = self.shift + 0.03 * H * wob * stag
        # 骨盆高度：不超过踩住的那只脚够得着的高度
        Lm = 0.992 * (d["thigh"] + d["shin"])
        pz = self.pz - self.bounce - 0.006 * H * go - 0.05 * H * sneak
        lim = np.full(N, 9.0)
        for f, sg in ((0, 1), (1, -1)):
            hx = self.xy[:, 0] + c * (sg * d["hx"] + self.shift)
            hy = self.xy[:, 1] + s * (sg * d["hx"] + self.shift)
            dist = np.hypot(self.plan[f, :, 0] - hx, self.plan[f, :, 1] - hy)
            ank = d["foot"] + np.where(self.pit[f] > 0, np.sin(np.radians(np.maximum(self.pit[f], 0))) * d["ball"], 0)
            slack = 0.022 * H * sstep(0.02, 0.18, np.abs(fwd[f])) * go
            z = ank + slack + np.sqrt(np.maximum(0.05, Lm ** 2 - np.minimum(dist, 0.95 * Lm) ** 2))
            w = self.cw[f] * self.down[f]
            lim = np.minimum(lim, np.where(w > 0.5, z, 9.0))
        low = np.minimum(pz, lim)
        self.pz = soft(low, self.f(0.055), self.f(0.03), self.tempo)
        self.foot_f = fwd

    # ---- 一帧的全部关节：{骨骼: (3x3, 位置)}，相对角色根节点 ----
    def bake(self, n):
        p, d, H = self.P[n], self.d, self.H
        T = self._trunk(n)
        pos, ms = T["pos"], T["ms"]
        mp = rz(self.p_yaw[n]) @ ry(self.p_roll[n]) @ ms[0]
        J = {"pelvis": (mp, pos[0]), "spine1": (ms[1], pos[1]), "spine2": (ms[2], pos[2]), "chest": (ms[3], pos[3]),
             "neck": (T["mn"], T["neck"]), "head": (T["mh"], T["skull"])}
        ch, mc = pos[3], ms[3]
        for i, (s, sg) in enumerate((("l", 1), ("r", -1))):
            arm = limb_m(p[CH[s + "_sh"]], s)
            a = arm @ [0, 0, -1]
            elev = math.degrees(math.acos(max(-1, min(1, -a[2]))))
            lf = 26 * float(sstep(45, 160, elev)) - 5
            mcl = mc @ rz(-sg * 11 * max(-0.4, -a[1])) @ ry(-sg * lf)
            cl = ch + mc @ [sg * d["clav"], 0, d["shoulder"] - d["spine"][2]]
            sh = cl + mcl @ [sg * (d["sx"] - d["clav"]), 0, 0]
            mu = mc @ arm
            el = sh + mu @ [0, 0, -d["ua"]]
            mf = mu @ rx(-max(0.0, p[CH[s + "_el"]][0]))
            wr = el + mf @ [0, 0, -d["fa"]]
            m0, m1 = max(0, n - 1), min(self.N - 1, n + 1)
            sp = (self.P[m1, CH[s + "_el"].start] - self.P[m0, CH[s + "_el"].start]) / max(1e-6, (m1 - m0) * self.dt)
            sp += (self.P[m1, CH[s + "_sh"].start] - self.P[m0, CH[s + "_sh"].start]) / max(1e-6, (m1 - m0) * self.dt)
            armed = self.weapon and s == "r"
            mh = mf @ rx(0 if armed else max(-16, min(16, 0.045 * sp)))     # 手腕慢半拍
            cu = self.curl[n, i]
            k1 = wr + mh @ [0, 0, -0.050 * H]
            m1_ = mh @ ry(sg * (8 + 74 * cu))
            k2 = k1 + m1_ @ [0, 0, -0.024 * H]
            J.update({"clav_" + s: (mcl, cl), "uarm_" + s: (mu, sh), "farm_" + s: (mf, el), "hand_" + s: (mh, wr),
                      "fing1_" + s: (m1_, k1), "fing2_" + s: (m1_ @ ry(sg * (10 + 88 * cu)), k2)})
        base, org = T["base"], T["org"]
        for f, (s, sg) in enumerate((("l", 1), ("r", -1))):
            th0, sh0, kn0, an0 = self._legs(p)[f]
            hip = pos[0] + mp @ [sg * d["hx"], 0, 0]
            w, pt = float(self.cw[f, n]), float(self.pit[f, n])
            fy = rz(self.pyaw[f, n])
            g = np.array([*self.plan[f, n], self.lift[f, n]])
            if pt > 0:                                          # 脚跟抬起：绕前脚掌转
                aw = g + fy @ [0, -d["ball"], 0] + fy @ rx(pt) @ [0, d["ball"], d["foot"]]
            else:
                aw = g + [0, 0, d["foot"]]
            al = base.T @ (aw - org)
            tgt = (pos[0] + an0) * (1 - w) + al * w
            front = base.T @ fy @ [0, -1, 0]
            pole = (th0 @ [0, -1, 0]) * (1 - w) + (0.6 * front + [0.10 * sg, -0.4, 0]) * w
            dv = tgt - hip
            Ls = d["thigh"] + d["shin"]
            Dn = max(0.24 * Ls, min(0.9992 * Ls, np.linalg.norm(dv)))
            u = dv / max(1e-6, np.linalg.norm(dv))
            pp = pole - np.dot(pole, u) * u
            pp /= max(1e-6, np.linalg.norm(pp))
            ca = (d["thigh"] ** 2 + Dn ** 2 - d["shin"] ** 2) / (2 * d["thigh"] * Dn)
            ca = max(-1, min(1, ca))
            kn = hip + d["thigh"] * (u * ca + pp * math.sqrt(1 - ca * ca))
            an = hip + u * Dn
            z = (hip - kn) / d["thigh"]
            yb = -(pp - np.dot(pp, z) * z)
            yb /= max(1e-6, np.linalg.norm(yb))
            x = np.cross(yb, z)
            mt = np.stack([x, yb, z], 1)
            z2 = (kn - an) / max(1e-6, np.linalg.norm(kn - an))
            y2 = np.cross(z2, x)
            y2 /= max(1e-6, np.linalg.norm(y2))
            ms_ = np.stack([np.cross(y2, z2), y2, z2], 1)
            loose = ms_ @ rx(20)
            flat = base.T @ fy @ rx(pt)
            mf = loose @ part_of(loose.T @ flat, w)
            toe = mf @ rx(-max(0.0, pt) * float(self.down[f, n]) * w)
            J.update({"thigh_" + s: (mt, hip), "shin_" + s: (ms_, kn), "foot_" + s: (mf, an),
                      "toe_" + s: (toe, an + mf @ [0, -d["ball"], -d["foot"] * 0.7])})
        return J, base, org, T


def rest_joints(height):
    """建模用的静止姿势（手臂外展 45 度）：{骨骼: (3x3, 位置)}"""
    H = height
    d = {k: (tuple(x * H for x in v) if isinstance(v, tuple) else v * H) for k, v in D.items()}
    e, z0 = np.eye(3), d["foot"] + d["shin"] + d["thigh"]
    J = {"pelvis": (e, np.array([0, 0, z0])), "neck": (e, np.array([0, 0, z0 + d["neck"]])),
         "head": (e, np.array([0, 0, z0 + d["skull"]]))}
    for k, z in zip(("spine1", "spine2", "chest"), d["spine"]):
        J[k] = (e, np.array([0, 0, z0 + z]))
    for s, sg in (("l", 1), ("r", -1)):
        m = ry(-sg * 45)
        sh = np.array([sg * d["sx"], 0, z0 + d["shoulder"]])
        el = sh + m @ [0, 0, -d["ua"]]
        wr = el + m @ [0, 0, -d["fa"]]
        k1 = wr + m @ [0, 0, -0.050 * H]
        hip = np.array([sg * d["hx"], 0, z0])
        J.update({"clav_" + s: (e, np.array([sg * d["clav"], 0, z0 + d["shoulder"]])), "uarm_" + s: (m, sh),
                  "farm_" + s: (m, el), "hand_" + s: (m, wr), "fing1_" + s: (m, k1),
                  "fing2_" + s: (m, k1 + m @ [0, 0, -0.024 * H]), "thigh_" + s: (e, hip),
                  "shin_" + s: (e, hip - [0, 0, d["thigh"]]), "foot_" + s: (e, hip - [0, 0, d["thigh"] + d["shin"]]),
                  "toe_" + s: (e, np.array([sg * d["hx"], -d["ball"], d["foot"] * 0.3]))})
    return J


def animate(chars, tracks, total, fps):
    """chars: [{name, height, weapon}]；返回 {名字: Actor}，之后逐帧 bake(n)"""
    t = np.arange(total) / fps
    cast = {c["name"]: Actor(c["name"], normalize_track(tracks.get(c["name"], [{"t": 0, "pos": [i * 1.0, 0]}])),
                             c.get("height", 1.75), t, c.get("weapon")) for i, c in enumerate(chars)}
    for step in ("facing", "rough", "looking", "layers", "feet", "body"):
        for a in cast.values():
            getattr(a, step)(cast) if step in ("facing", "looking") else getattr(a, step)()
    return cast
