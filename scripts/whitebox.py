# -*- coding: utf-8 -*-
"""
whitebox.py —— 用 Blender 生成 Seedance 2.5「粗粒度白模参考视频」

用法（在终端执行，不需要打开 Blender 界面）：
  blender -b --factory-startup -P whitebox.py -- spec.json --out whitebox.mp4
  可选： --blend out.blend    同时保存可继续手调的 .blend
        --stills 6           只渲染 6 张均匀分布的预览帧（PNG，自检用，不出视频）
        --shot-stills        每个机位在其中点各渲染一张预览帧（检查快剪的每一镜）
        --clip 0-15          只渲染 0–15 秒（例如把 30 秒的打戏拆成两段 15 秒）
        --step 1             关键帧采样步长（帧），默认 1（每帧都算，动作最顺）

spec.json 的写法见 references/whitebox-blender.md。
设计原则：
- 统一造型的简洁人偶（蛋形头 + 深色面罩指示朝向、胶囊状躯干四肢），每个角色一种柔和的对比色，
  场景是浅暖灰；没有任何文字 / 轨迹线 / 坐标轴，因为 Seedance 会把画面里出现的标记当成成片内容。
- 动作不机械：关节先后到位（躯干先动、手臂后到）、快动作带一点过冲、站着时有呼吸和重心转移、
  打斗架势里有轻微的弹动、走路有膝盖摆动和躯干反向扭转、转身时头先转；机位有跟随延迟和手持噪声，
  打戏可用甩镜（whip_in / whip_out）。Workbench 不渲染动态模糊，模糊写在提示词里。
"""
import bpy, bmesh, sys, json, math, os, zlib, random
from mathutils import Vector, Matrix, Quaternion

R = math.radians


# ----------------------------------------------------------------------------
# 颜色：输入用 sRGB 十六进制，内部换成线性值（Workbench + Standard 视图变换下画面颜色 = 十六进制颜色）
# ----------------------------------------------------------------------------
def lin(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def srgb(h):
    h = h.lstrip("#")
    return tuple(lin(int(h[i:i + 2], 16) / 255.0) for i in (0, 2, 4))


PALETTE_HEX = {   # 中等明度、降低饱和度的一组对比色：彼此分得清，又不刺眼
    "coral": "#E58A6E", "blue": "#6C93D1", "mustard": "#E2B652", "sage": "#79B486",
    "lavender": "#A08BD2", "teal": "#4FAFAB", "apricot": "#F0A868", "rose": "#DA86A6",
    "slate": "#7D8796", "cream": "#EDE6D6",
}
ALIAS = {"red": "coral", "yellow": "mustard", "green": "sage", "purple": "lavender", "cyan": "teal",
         "orange": "apricot", "pink": "rose", "black": "slate", "gray": "slate", "grey": "slate",
         "white": "cream",
         "红": "coral", "珊": "coral", "蓝": "blue", "黄": "mustard", "芥": "mustard", "绿": "sage",
         "紫": "lavender", "青": "teal", "橙": "apricot", "杏": "apricot", "粉": "rose", "灰": "slate",
         "黑": "slate", "白": "cream", "米": "cream"}
ORDER = ["coral", "blue", "mustard", "sage", "lavender", "teal", "apricot", "rose"]
SET_HEX = {"floor": "#B9B6B0", "wall": "#D3D1CC", "prop": "#9C9891", "weapon": "#4B505A",
           "world": "#DAD9D6", "outline": "#66615D"}
DARK = srgb("#3E4249")

SIZES = {"ecu": 0.20, "cu": 0.38, "mcu": 0.62, "ms": 1.0, "mls": 1.35, "fs": 2.15, "ws": 3.6, "ews": 6.5}
SIZE_CN = {"大特写": "ecu", "特写": "cu", "近景": "mcu", "中近景": "mcu", "中景": "ms", "中全景": "mls",
           "全景": "fs", "远景": "ws", "大远景": "ews"}


def color_of(c, i=0):
    default = srgb(PALETTE_HEX[ORDER[i % len(ORDER)]])
    if c is None:
        return default
    if isinstance(c, (list, tuple)):
        return tuple(c[:3])
    c = str(c).strip()
    if c.startswith("#"):
        return srgb(c)
    k = c.lower()
    if k in PALETTE_HEX:
        return srgb(PALETTE_HEX[k])
    if k in ALIAS:
        return srgb(PALETTE_HEX[ALIAS[k]])
    for a, v in ALIAS.items():
        if not a.isascii() and a in c:
            return srgb(PALETTE_HEX[v])
    return default


def mix(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


_mats = {}


def mat(rgb):
    key = tuple(round(v, 4) for v in rgb)
    if key not in _mats:
        m = bpy.data.materials.new("M_%d" % len(_mats))
        m.diffuse_color = (*key, 1.0)
        m.roughness = 0.9
        _mats[key] = m
    return _mats[key]


def new_obj(name, bm, rgb, parent=None, loc=(0, 0, 0), smooth_shade=True):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = smooth_shade
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    me.materials.append(mat(rgb))
    ob.rotation_mode = 'QUATERNION'
    ob.location = loc
    if parent:
        ob.parent = parent
    return ob


# ----------------------------------------------------------------------------
# 几何：旋转体（胶囊、椭球、蛋形）
# ----------------------------------------------------------------------------
def lathe(bm, prof, segs=18, m=None):
    """prof：从上到下的 (半径, z) 列表；半径为 0 的点是极点"""
    m = m if m is not None else Matrix.Identity(4)
    rings = []
    for r, z in prof:
        if r <= 1e-7:
            rings.append([bm.verts.new(m @ Vector((0.0, 0.0, z)))])
        else:
            rings.append([bm.verts.new(m @ Vector((r * math.cos(2 * math.pi * k / segs),
                                                    r * math.sin(2 * math.pi * k / segs), z)))
                          for k in range(segs)])
    for a, b in zip(rings, rings[1:]):
        if len(a) == 1 and len(b) == 1:
            continue
        for k in range(segs):
            k2 = (k + 1) % segs
            if len(a) == 1:
                bm.faces.new((a[0], b[k], b[k2]))
            elif len(b) == 1:
                bm.faces.new((a[k], a[k2], b[0]))
            else:
                bm.faces.new((a[k], a[k2], b[k2], b[k]))


def capsule(bm, r_top, r_bot, length, at=(0, 0, 0), sx=1.0, sy=1.0, segs=18, rings=5, m=None):
    """从 at 处（顶端球心，半径 r_top）沿 -Z 延伸 length 到底端球心（半径 r_bot）"""
    prof = []
    for i in range(rings + 1):
        a = math.pi / 2 * (1 - i / rings)
        prof.append((r_top * math.cos(a), r_top * math.sin(a)))
    for i in range(1, rings + 1):
        a = math.pi / 2 * i / rings
        prof.append((r_bot * math.cos(a), -length - r_bot * math.sin(a)))
    base = m if m is not None else Matrix.Identity(4)
    lathe(bm, prof, segs, base @ Matrix.Translation(at) @ Matrix.Diagonal((sx, sy, 1, 1)))


def ellipsoid(bm, rx, ry, rz, at=(0, 0, 0), segs=20, rings=12, flat_bottom=None):
    prof = []
    for i in range(rings + 1):
        th = math.pi * i / rings
        z = math.cos(th)
        if flat_bottom is not None:
            z = max(z, -flat_bottom)
        prof.append((math.sin(th), z))
    # 平底：把低于平面的环压到同一高度
    lathe(bm, prof, segs, Matrix.Translation(at) @ Matrix.Diagonal((rx, ry, rz, 1)))


def egg(bm, rx, ry, rz, at=(0, 0, 0), taper=0.16, segs=22, rings=14):
    """上宽下窄的蛋形（头）"""
    prof = []
    for i in range(rings + 1):
        th = math.pi * i / rings
        z = math.cos(th)
        r = math.sin(th) * (1 - taper * max(0.0, -z))
        prof.append((r, z))
    lathe(bm, prof, segs, Matrix.Translation(at) @ Matrix.Diagonal((rx, ry, rz, 1)))


def add_box(bm, size, at=(0, 0, 0), rotz=0.0):
    m = Matrix.Translation(at) @ Matrix.Rotation(rotz, 4, 'Z') @ Matrix.Diagonal((*size, 1))
    bmesh.ops.create_cube(bm, size=1.0, matrix=m)


# ----------------------------------------------------------------------------
# 缓动与噪声
# ----------------------------------------------------------------------------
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
    "hand_to_face": P(r_sh=[48, 5, 0, 60], r_el=140, head=[12, 0, 0]),
    "cover_face": P(l_sh=[52, 5, 0, 55], r_sh=[52, 5, 0, 55], l_el=140, r_el=140, head=[22, 0, 0],
                    spine=[10, 0, 0]),
    "hug": P(l_sh=[75, 0, -30, 0], r_sh=[75, 0, -30, 0], l_el=55, r_el=55, spine=[6, 0, 0]),
    "bow": P(spine=[48, 0, 0], head=[14, 0, 0]),
    "lean_on_table": P(spine=[26, 0, 0], l_sh=[42, 12, 0, 0], r_sh=[42, 12, 0, 0], l_el=6, r_el=6),
    "drink": P(r_sh=[50, 10, 0, 40], r_el=132, head=[-10, 0, 0]),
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

# 可以叠加走路循环的姿势（其余姿势在短促的位移里由姿势本身带腿，不叠加步伐）
WALKABLE = {"stand", "stand_tense", "arms_crossed", "hands_behind", "hands_on_hips", "head_down", "look_up",
            "hold_item", "lean_back", "turn_away", "sword_low", "point", "reach_out"}

CYCLES = {  # 行进叠加：(大腿摆幅, 摆动腿屈膝, 摆臂, 屈肘, 躯干前倾, 步长)
    "walk": (24, 50, 16, 14, 2, 0.70),
    "run": (44, 92, 38, 80, 12, 1.25),
    "sneak": (20, 62, 8, 30, 16, 0.50),
    "stagger": (16, 34, 6, 10, 0, 0.45),
    "shuffle": (12, 28, 0, 0, 0, 0.42),   # 架势里的小碎步
}

# 关节先后：在一次姿势过渡里，每组关节占用的时间段（0–1）
GROUP = {"spine": "spine", "head": "head", "l_sh": "sh", "r_sh": "sh", "l_el": "el", "r_el": "el",
         "l_hip": "hip", "r_hip": "hip", "l_kn": "kn", "r_kn": "kn",
         "pitch": "hip", "seat": "hip", "air": "hip", "root_z": "hip"}
TIMING = {"spine": (0.0, 0.78), "head": (0.0, 0.62), "hip": (0.0, 0.85), "kn": (0.06, 0.92),
          "sh": (0.12, 0.95), "el": (0.26, 1.0)}


# ----------------------------------------------------------------------------
# 人偶
# ----------------------------------------------------------------------------
class Mannequin:
    def __init__(self, name, rgb, height=1.75, weapon=None):
        H = self.H = height
        self.name = name
        self.foot, self.sh_len, self.th = 0.045 * H, 0.235 * H, 0.245 * H
        self.torso = 0.285 * H
        self.ua, self.fa = 0.165 * H, 0.15 * H
        self.stand_h = self.foot + self.sh_len + self.th
        self.seat_off = 0.045 * H
        self.leg = self.sh_len + self.th
        sx, hx = 0.12 * H, 0.052 * H
        shoe = mix(rgb, DARK, 0.30)
        visor = mix(rgb, DARK, 0.45)
        self.root = bpy.data.objects.new(name + "_root", None)
        bpy.context.scene.collection.objects.link(self.root)
        self.root.rotation_mode = 'QUATERNION'
        j = self.j = {}
        # 骨盆
        bm = bmesh.new(); ellipsoid(bm, 0.092 * H, 0.062 * H, 0.07 * H, at=(0, 0, 0.02 * H))
        j["pelvis"] = new_obj(name + "_pelvis", bm, rgb, self.root)
        # 躯干：腹 + 胸两个椭球叠出腰线
        bm = bmesh.new()
        ellipsoid(bm, 0.082 * H, 0.058 * H, 0.085 * H, at=(0, 0.002 * H, 0.095 * H))
        ellipsoid(bm, 0.112 * H, 0.068 * H, 0.088 * H, at=(0, 0, 0.205 * H))
        capsule(bm, 0.04 * H, 0.04 * H, 0.2 * H, sy=0.85, segs=16, rings=4,     # 肩线：把两肩连成一体
                m=Matrix.Translation((0.1 * H, 0.004 * H, 0.266 * H)) @ Matrix.Rotation(R(90), 4, 'Y'))
        j["spine"] = new_obj(name + "_torso", bm, rgb, j["pelvis"])
        # 头：蛋形 + 脖子；正面（本地 -Y）一块深色面罩指示朝向
        piv = self.torso + 0.014 * H
        self.head_c = 0.09 * H
        bm = bmesh.new()
        capsule(bm, 0.028 * H, 0.031 * H, 0.08 * H, at=(0, 0.004 * H, 0.04 * H), segs=16, rings=3)
        egg(bm, 0.05 * H, 0.058 * H, 0.068 * H, at=(0, 0, self.head_c))
        j["head"] = new_obj(name + "_head", bm, rgb, j["spine"], (0, 0, piv))
        bm = bmesh.new()
        ellipsoid(bm, 0.036 * H, 0.033 * H, 0.016 * H, at=(0, -0.027 * H, self.head_c + 0.012 * H),
                  segs=28, rings=12)
        new_obj(name + "_visor", bm, visor, j["head"])
        for s, sign in (("l", 1), ("r", -1)):
            bm = bmesh.new(); capsule(bm, 0.036 * H, 0.027 * H, self.ua)
            j[s + "_sh"] = new_obj(name + "_%s_uarm" % s, bm, rgb, j["spine"], (sign * sx, 0, 0.262 * H))
            bm = bmesh.new(); capsule(bm, 0.023 * H, 0.02 * H, self.fa)
            ellipsoid(bm, 0.017 * H, 0.028 * H, 0.04 * H, at=(0, -0.003 * H, -self.fa - 0.035 * H),
                      segs=14, rings=8)
            j[s + "_el"] = new_obj(name + "_%s_farm" % s, bm, rgb, j[s + "_sh"], (0, 0, -self.ua))
            bm = bmesh.new(); capsule(bm, 0.05 * H, 0.035 * H, self.th)
            j[s + "_hip"] = new_obj(name + "_%s_thigh" % s, bm, rgb, j["pelvis"], (sign * hx, 0, 0))
            bm = bmesh.new(); capsule(bm, 0.031 * H, 0.024 * H, self.sh_len)
            j[s + "_kn"] = new_obj(name + "_%s_shin" % s, bm, rgb, j[s + "_hip"], (0, 0, -self.th))
            bm = bmesh.new()
            fz = -self.sh_len - self.foot * 0.45
            ellipsoid(bm, 0.031 * H, 0.072 * H, self.foot * 0.62, at=(0, -0.03 * H, fz), flat_bottom=0.88,
                      segs=18, rings=10)
            new_obj(name + "_%s_foot" % s, bm, shoe, j[s + "_kn"])
        if weapon:
            wl = {"sword": 0.95, "staff": 1.9, "dagger": 0.35, "spear": 2.1}.get(weapon, 0.95)
            back = {"staff": 0.5, "spear": 0.35}.get(weapon, 0.1) * wl
            hz = -self.fa - 0.035 * H
            bm = bmesh.new()
            if weapon in ("sword", "dagger"):
                add_box(bm, (0.012, wl - back, 0.036), at=(0, -(wl - back) / 2 - 0.03, hz))   # 刃
                add_box(bm, (0.03, 0.025, 0.13), at=(0, -0.03, hz))                          # 护手
                add_box(bm, (0.026, back, 0.026), at=(0, back / 2 - 0.03, hz))                # 柄
            else:
                add_box(bm, (0.028, wl, 0.028), at=(0, -(wl / 2 - back), hz))
            new_obj(name + "_weapon", bm, srgb(SET_HEX["weapon"]), j["r_el"], smooth_shade=False)
        self.prev = None
        self.phase = 0.0
        self.w_face = 0.0
        self.look = [0.0, 0.0]
        self.qprev = {}
        seed = zlib.crc32(name.encode("utf-8"))
        self.noise = Noise(seed)
        r = self.noise.rnd
        self.breath_T = r.uniform(3.6, 4.6)
        self.shift_T = r.uniform(6.5, 9.0)
        self.ph = [r.uniform(0, 6.283) for _ in range(8)]

    # --- 由姿势数值算出关节旋转 ---
    @staticmethod
    def limb_q(v, side):
        fwd, out, sweep, twist = (list(v) + [0, 0, 0, 0])[:4]
        s = 1 if side == "l" else -1
        return (Matrix.Rotation(R(s * sweep), 3, 'Z') @ Matrix.Rotation(R(-s * out), 3, 'Y')
                @ Matrix.Rotation(R(-fwd), 3, 'X') @ Matrix.Rotation(R(-s * twist), 3, 'Z'))

    @staticmethod
    def trunk_q(v):
        p, roll, yaw = (list(v) + [0, 0, 0])[:3]
        return Matrix.Rotation(R(yaw), 3, 'Z') @ Matrix.Rotation(R(roll), 3, 'Y') @ Matrix.Rotation(R(p), 3, 'X')

    def _key_q(self, k, ob, q, frame):
        last = self.qprev.get(k)
        if last is not None and last.dot(q) < 0:
            q.negate()
        self.qprev[k] = q.copy()
        ob.rotation_quaternion = q
        ob.keyframe_insert("rotation_quaternion", frame=frame)

    def apply(self, st, frame):
        p = st["pose"]
        mats = {"spine": self.trunk_q(p["spine"]), "head": self.trunk_q(p["head"])}
        for s in ("l", "r"):
            mats[s + "_sh"] = self.limb_q(p[s + "_sh"], s)
            mats[s + "_hip"] = self.limb_q(p[s + "_hip"], s)
            mats[s + "_el"] = Matrix.Rotation(R(-p[s + "_el"]), 3, 'X')
            mats[s + "_kn"] = Matrix.Rotation(R(p[s + "_kn"]), 3, 'X')
        # 自动落地：让最低的膝 / 脚踩在地面
        low = 0.0
        hx = 0.052 * self.H
        for s, sign in (("l", 1), ("r", -1)):
            knee = mats[s + "_hip"] @ Vector((0, 0, -self.th))
            ankle = knee + mats[s + "_hip"] @ mats[s + "_kn"] @ Vector((0, 0, -self.sh_len - self.foot))
            low = max(low, -knee.z + 0.035 * self.H, -ankle.z)
        pelvis_z = p["seat"] if p.get("seat") is not None else low
        pelvis_z += p.get("air", 0) or 0
        sway = p.get("sway", 0.0)
        self.j["pelvis"].location = (sway, 0, pelvis_z)
        self.j["pelvis"].keyframe_insert("location", frame=frame)
        for k, m in mats.items():
            self._key_q(k, self.j[k], m.to_quaternion(), frame)
        rz = p.get("root_z", 0) or 0
        self.root.location = (st["x"], st["y"], rz)
        fz = Matrix.Rotation(R(st["face"]), 3, 'Z') @ Matrix.Rotation(R(p.get("pitch", 0) or 0), 3, 'X')
        self._key_q("root", self.root, fz.to_quaternion(), frame)
        self.root.keyframe_insert("location", frame=frame)
        # 供机位计算使用的世界坐标
        base = Vector((st["x"], st["y"], rz))
        sp = mats["spine"]
        self.w_pelvis = base + fz @ Vector((sway, 0, pelvis_z))
        self.w_chest = self.w_pelvis + fz @ sp @ Vector((0, 0, self.torso * 0.75))
        hm = fz @ sp @ mats["head"]
        w_piv = self.w_pelvis + fz @ sp @ Vector((0, 0, self.torso + 0.014 * self.H))
        self.w_head = w_piv + hm @ Vector((0, 0, self.head_c))
        self.w_eye = w_piv + hm @ Vector((0, -0.075 * self.H, self.head_c + 0.012 * self.H))
        self.w_eye_dir = hm @ Vector((0, -1, 0))
        self.w_face = st["face"]


# ----------------------------------------------------------------------------
# 轨道求值
# ----------------------------------------------------------------------------
def resolve_pose(spec):
    if isinstance(spec, dict):
        base = POSES.get(spec.get("base", "stand"), POSES["stand"])
        return P(base, **{k: v for k, v in spec.items() if k != "base"})
    if spec not in POSES:
        print("[whitebox] 未知姿势 '%s'，改用 stand。可用：%s" % (spec, ", ".join(sorted(POSES))))
        return POSES["stand"]
    return POSES[spec]


def blend_pose(a, b, u, fast=False):
    """逐关节组错开时间地从 a 过渡到 b；fast（≤0.22 秒）时躯干 ease-out、四肢 snap 过冲"""
    out = {}
    for k in BASE:
        g = GROUP[k]
        s0, s1 = TIMING[g]
        if fast:
            s0, s1 = s0 * 0.5, 1 - (1 - s1) * 0.5
        uu = clamp01((u - s0) / max(1e-6, s1 - s0))
        if fast:
            e = snap(uu) if g in ("sh", "el") else ease_out(uu)
        else:
            e = sine_io(uu)
        va, vb = a.get(k, BASE[k]), b.get(k, BASE[k])
        if isinstance(BASE[k], list):
            n = len(BASE[k])
            va, vb = (list(va) + [0] * n)[:n], (list(vb) + [0] * n)[:n]
            out[k] = [lerp(x, y, e) for x, y in zip(va, vb)]
        elif k == "seat":
            out[k] = None if (va is None and vb is None) else ("seatblend", va, vb, e)
        else:
            out[k] = lerp(va or 0, vb or 0, e)
    return out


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


def point_of(target, chars, cur, level="head"):
    if isinstance(target, (list, tuple)):
        return Vector((target[0], target[1], target[2] if len(target) > 2 else 1.5))
    name, _, part = target.partition(".")
    if "+" in name:
        pts = [point_of(n, chars, cur, level) for n in name.split("+")]
        return sum(pts, Vector()) / len(pts)
    if name in chars and hasattr(chars[name], "w_head"):
        c = chars[name]
        part = part or level
        return {"head": c.w_head, "chest": c.w_chest, "hip": c.w_pelvis,
                "feet": Vector((c.w_pelvis.x, c.w_pelvis.y, 0))}.get(part, c.w_head).copy()
    if name in cur:
        return Vector((cur[name][0], cur[name][1], 1.5))
    raise ValueError("找不到目标：%s" % target)


def eval_face(mode, x, y, vx, vy, chars, cur, fallback):
    kind, v = mode
    if kind == "deg":
        return v
    if kind == "move":
        return math.degrees(math.atan2(vx, -vy)) if abs(vx) + abs(vy) > 1e-4 else fallback
    p = point_of(v, chars, cur)
    dx, dy = p.x - x, p.y - y
    return math.degrees(math.atan2(dx, -dy)) if abs(dx) + abs(dy) > 1e-4 else fallback


def char_state(ch, keys, t, dt, chars, cur):
    i = 0
    while i + 1 < len(keys) and keys[i + 1]["t"] <= t:
        i += 1
    a = keys[i]
    b = keys[i + 1] if i + 1 < len(keys) else a
    seg = max(1e-6, b["t"] - a["t"])
    u = clamp01((t - a["t"]) / seg) if b is not a else 1.0
    moved = (Vector(b["pos"]) - Vector(a["pos"])).length
    prev_still = i == 0 or (Vector(keys[i - 1]["pos"]) - Vector(a["pos"])).length < 0.05
    nxt = keys[i + 2] if i + 2 < len(keys) else None
    next_still = nxt is None or (Vector(nxt["pos"]) - Vector(b["pos"])).length < 0.05
    ease = b.get("ease")
    if ease in EASE:
        up = EASE[ease](u)
    elif not prev_still and not next_still:
        up = u
    elif prev_still and not next_still:
        up = u ** 1.6
    elif next_still and not prev_still:
        up = 1 - (1 - u) ** 1.6
    else:
        up = sine_io(u)
    x, y = lerp(a["pos"][0], b["pos"][0], up), lerp(a["pos"][1], b["pos"][1], up)

    # ---- 姿势：在段末 blend 秒内过渡到 b 的姿势（b 的时刻 = 摆到位的时刻）----
    bl = min(seg, b.get("blend", 0.35))
    pu = clamp01((t - (b["t"] - bl)) / bl) if b is not a else 1.0
    fast = bl <= 0.22
    pose = blend_pose(a["_pose"], b["_pose"], pu, fast)
    if isinstance(pose["seat"], tuple):
        _, va, vb, uu = pose["seat"]
        ha = va + ch.seat_off if va is not None else ch.stand_h
        hb = vb + ch.seat_off if vb is not None else ch.stand_h
        pose["seat"] = lerp(ha, hb, uu)
    transitioning = 0.0 < pu < 1.0

    # ---- 速度与行进叠加 ----
    px, py = ch.prev if ch.prev else (x, y)
    vx, vy = (x - px), (y - py)
    step = math.hypot(vx, vy)
    speed = step / dt if dt > 0 else 0.0
    ch.prev = (x, y)
    mv = b.get("move")
    if mv is None:
        if moved < 0.2 or abs(pose["pitch"]) > 30 or pose["seat"] is not None:
            mv = "none"
        elif seg < 0.8 and not (a["_pname"] in WALKABLE and b["_pname"] in WALKABLE) and \
                not (a["_pname"] in STANCE and b["_pname"] in STANCE):
            mv = "none"       # 打斗里的冲撞、击退：腿由姿势本身决定
        elif a["_pname"] in STANCE or b["_pname"] in STANCE:
            mv = "shuffle" if moved / seg < 3.0 else "run"
        else:
            mv = "run" if moved / seg > 2.6 else "walk"
    if mv == "dash":
        mv = "run"
    walking = 0.0
    if mv in CYCLES and step > 1e-5:
        A, K, S, E, lean, stride = CYCLES[mv]
        ch.phase += step / stride * math.pi
        w = min(1.0, speed / (0.5 if mv != "run" else 1.4))
        walking = w
        ph = ch.phase
        s = math.sin(ph)
        pose["l_hip"][0] += A * s * w
        pose["r_hip"][0] -= A * s * w
        swl = max(0.0, math.cos(ph + 0.35)) ** 1.5
        swr = max(0.0, math.cos(ph + math.pi + 0.35)) ** 1.5
        pose["l_kn"] = max(pose["l_kn"], (K * swl + 5) * w)
        pose["r_kn"] = max(pose["r_kn"], (K * swr + 5) * w)
        pose["spine"][0] += lean * w
        if S > 0 and abs(pose["l_sh"][0]) < 25 and abs(pose["r_sh"][0]) < 25:
            pose["l_sh"][0] -= S * s * w
            pose["r_sh"][0] += S * s * w
            pose["l_el"] = max(pose["l_el"], (E + 10 * max(0.0, -s)) * w)
            pose["r_el"] = max(pose["r_el"], (E + 10 * max(0.0, s)) * w)
            pose["spine"][2] += 4 * s * w     # 肩反向扭转
            pose["head"][2] -= 4 * s * w      # 头保持稳定

    # ---- 朝向：在段首 turn 秒内转到 b 指定的朝向；转身时头先转、躯干次之 ----
    last = ch.w_face
    fa = eval_face(a["_face"], x, y, vx, vy, chars, cur, last)
    fb = eval_face(b["_face"], x, y, vx, vy, chars, cur, last)
    fu = sine_io((t - a["t"]) / min(seg, b.get("turn", 0.4))) if b is not a else 1.0
    face = ang_lerp(fa, fb, fu)
    lying = abs(pose["pitch"]) > 30
    if not lying:
        rem = angdiff(fb, face)
        pose["head"][2] += max(-45.0, min(45.0, rem * 0.5))
        pose["spine"][2] += max(-15.0, min(15.0, rem * 0.18))

    # ---- 视线：头 75%、躯干 25%，带一点跟随延迟 ----
    look = b["_look"] if fu > 0.5 else a["_look"]
    want_yaw, want_pit = 0.0, 0.0
    if look is not None and not lying:
        try:
            tp = point_of(look, chars, cur)
            want = math.degrees(math.atan2(tp.x - x, -(tp.y - y)))
            want_yaw = max(-75.0, min(75.0, angdiff(want, face + pose["spine"][2])))
            d = max(0.3, math.hypot(tp.x - x, tp.y - y))
            want_pit = max(-35.0, min(40.0, math.degrees(math.atan2(ch.H * 0.93 - tp.z, d))))
        except ValueError:
            pass
    al = 1 - math.exp(-dt / 0.12) if dt > 0 else 1.0
    ch.look[0] = lerp(ch.look[0], want_yaw, al)
    ch.look[1] = lerp(ch.look[1], want_pit, al)
    pose["head"][2] += ch.look[0] * 0.75
    pose["spine"][2] += ch.look[0] * 0.25
    pose["head"][0] += ch.look[1]

    # ---- 生命感：呼吸、微动、重心转移、架势弹动 ----
    life = float(b.get("life", 1.0))
    calm = clamp01(1 - speed / 0.6) * (0.35 if (transitioning and fast) else 1.0) * life
    n, ph = ch.noise, ch.ph
    br = math.sin(2 * math.pi * t / ch.breath_T + ph[0])
    pose["spine"][0] += 0.8 * br * life
    pose["head"][0] -= 0.5 * br * life
    pose["l_sh"][1] += 0.6 * br * life
    pose["r_sh"][1] += 0.6 * br * life
    if not lying:
        pose["head"][2] += 3.0 * n(t, 0) * calm
        pose["head"][0] += 1.8 * n(t, 1) * calm
        pose["head"][1] += 1.2 * n(t, 2) * calm
        pose["l_sh"][0] += 2.0 * n(t, 3) * calm
        pose["r_sh"][0] += 2.0 * n(t, 4) * calm
        pose["l_el"] += 3.0 * n(t, 5) * calm
        pose["r_el"] += 3.0 * n(t, 6) * calm
        stance_w = (1 - pu) * (a["_pname"] in STANCE) + pu * (b["_pname"] in STANCE)
        standing = (pose["seat"] is None and (pose["air"] or 0) < 0.01 and
                    max(abs(pose["l_hip"][0]), abs(pose["r_hip"][0])) < 22 and
                    max(pose["l_kn"], pose["r_kn"]) < 25)
        if standing and walking < 0.05:
            s = math.sin(2 * math.pi * t / ch.shift_T + ph[1])
            s = math.copysign(abs(s) ** 0.6, s) * calm * (1 - stance_w)
            sway = s * 0.014 * ch.H
            pose["sway"] = sway
            ang = math.degrees(math.atan2(sway, ch.leg))
            pose["l_hip"][1] -= ang
            pose["r_hip"][1] += ang
            if s > 0:
                pose["r_kn"] += 7 * s; pose["r_hip"][0] += 3 * s
            else:
                pose["l_kn"] += 7 * -s; pose["l_hip"][0] += 3 * -s
            pose["spine"][1] -= 2.0 * s
        if stance_w > 0:
            k = stance_w * life * (0.5 if transitioning else 1.0)
            bounce = 0.5 + 0.5 * math.sin(2 * math.pi * 1.6 * t + ph[2])
            pose["l_kn"] += 5 * bounce * k
            pose["r_kn"] += 5 * bounce * k
            pose["head"][2] += 4 * math.sin(2 * math.pi * 0.55 * t + ph[3]) * k
            pose["spine"][1] += 2.5 * math.sin(2 * math.pi * 0.4 * t + ph[4]) * k
            pose["spine"][2] += 3 * math.sin(2 * math.pi * 0.35 * t + ph[5]) * k
            pose["l_sh"][0] += 4 * math.sin(2 * math.pi * 0.9 * t + ph[6]) * k
            pose["r_sh"][0] += 3 * math.sin(2 * math.pi * 0.8 * t + ph[7]) * k
    for s in ("l", "r"):
        pose[s + "_kn"] = max(0.0, pose[s + "_kn"])
        pose[s + "_el"] = max(0.0, pose[s + "_el"])
    return {"x": x, "y": y, "face": face, "pose": pose}


# ----------------------------------------------------------------------------
# 场景
# ----------------------------------------------------------------------------
def gray_of(p, key, default_hex):
    if "color" in p:
        return color_of(p["color"])
    if key in p:
        g = p[key]
        return (lin(g), lin(g), lin(g * 1.01))
    return srgb(default_hex)


def build_set(sd):
    fx, fy = sd.get("floor", [14, 12])
    bm = bmesh.new(); add_box(bm, (fx, fy, 0.05), at=(0, 0, -0.025))
    new_obj("floor", bm, gray_of(sd, "floor_gray", SET_HEX["floor"]), smooth_shade=False)
    for i, w in enumerate(sd.get("walls", [])):
        (x1, y1), (x2, y2) = w["from"], w["to"]
        h, th = w.get("height", 2.8), w.get("thick", 0.12)
        L = math.hypot(x2 - x1, y2 - y1)
        bm = bmesh.new()
        add_box(bm, (L, th, h), at=((x1 + x2) / 2, (y1 + y2) / 2, h / 2), rotz=math.atan2(y2 - y1, x2 - x1))
        new_obj("wall%d" % i, bm, gray_of(w, "gray", SET_HEX["wall"]), smooth_shade=False)
    for i, p in enumerate(sd.get("props", [])):
        t = p.get("type", "box")
        x, y = p.get("pos", [0, 0])[:2]
        z0 = p.get("z", 0)
        rz = R(p.get("rot", 0))
        s = p.get("size")
        bm = bmesh.new()
        T = Matrix.Translation((x, y, z0)) @ Matrix.Rotation(rz, 4, 'Z')

        def box(size, at):
            m = T @ Matrix.Translation(at) @ Matrix.Diagonal((*size, 1))
            bmesh.ops.create_cube(bm, size=1.0, matrix=m)
        if t == "table":
            w, d, h = s or [1.6, 0.8, 0.75]
            box((w, d, 0.05), (0, 0, h - 0.025))
            for sx in (-1, 1):
                for sy in (-1, 1):
                    box((0.06, 0.06, h - 0.05), (sx * (w / 2 - 0.08), sy * (d / 2 - 0.08), (h - 0.05) / 2))
        elif t == "bench":
            w, d, h = s or [1.2, 0.3, 0.45]
            box((w, d, 0.05), (0, 0, h - 0.025))
            for sx in (-1, 1):
                box((0.05, d * 0.9, h - 0.05), (sx * (w / 2 - 0.1), 0, (h - 0.05) / 2))
        elif t == "chair":
            w, d, h = s or [0.45, 0.45, 0.46]
            box((w, d, 0.06), (0, 0, h - 0.03))
            box((w, 0.05, 0.5), (0, d / 2 - 0.025, h + 0.25))   # 椅背在 +Y 侧，坐的人面向 -Y
            for sx in (-1, 1):
                for sy in (-1, 1):
                    box((0.04, 0.04, h - 0.06), (sx * (w / 2 - 0.04), sy * (d / 2 - 0.04), (h - 0.06) / 2))
        elif t == "sofa":
            w, d, h = s or [2.0, 0.9, 0.44]
            box((w, d, h), (0, 0, h / 2)); box((w, 0.2, 0.45), (0, d / 2 - 0.1, h + 0.22))
            for sx in (-1, 1):
                box((0.18, d, 0.22), (sx * (w / 2 - 0.09), 0, h + 0.11))
        elif t == "bed":
            w, d, h = s or [1.6, 2.1, 0.5]
            box((w, d, h), (0, 0, h / 2)); box((w, 0.08, 0.6), (0, d / 2, h + 0.2))
        elif t == "door":
            w, d, h = s or [0.95, 0.08, 2.1]
            box((0.08, 0.14, h), (-w / 2, 0, h / 2)); box((0.08, 0.14, h), (w / 2, 0, h / 2))
            box((w + 0.16, 0.14, 0.08), (0, 0, h + 0.04))
        elif t in ("cylinder", "pillar"):
            r, h = (s or [0.18, 3.0])[:2]
            bmesh.ops.create_cone(bm, cap_ends=True, segments=24, radius1=r, radius2=r, depth=h,
                                  matrix=T @ Matrix.Translation((0, 0, h / 2)))
        elif t == "stairs":
            w, d, h = s or [2.0, 3.0, 1.5]
            n = int(p.get("steps", 8))
            for k in range(n):
                box((w, d / n, h / n * (k + 1)), (0, -d / 2 + d / n * (k + 0.5), h / n * (k + 1) / 2))
        else:
            w, d, h = s or [1, 1, 1]
            box((w, d, h), (0, 0, h / 2))
        new_obj("prop%d_%s" % (i, t), bm, gray_of(p, "gray", SET_HEX["prop"]), smooth_shade=t in ("cylinder", "pillar"))


# ----------------------------------------------------------------------------
# 机位
# ----------------------------------------------------------------------------
def num_params(d):
    d = dict(d)
    if "size" in d:
        d["frame_h"] = SIZES.get(SIZE_CN.get(d["size"], d["size"]), 1.0)
    return d


def interp_params(a, b, u):
    out = dict(a)
    for k, vb in b.items():
        va = a.get(k)
        if isinstance(vb, (int, float)) and isinstance(va, (int, float)):
            out[k] = lerp(va, vb, u)
        elif isinstance(vb, (list, tuple)) and isinstance(va, (list, tuple)) and len(va) == len(vb) \
                and all(isinstance(q, (int, float)) for q in list(va) + list(vb)):
            out[k] = [lerp(x, y, u) for x, y in zip(va, vb)]
        else:
            out[k] = vb if u > 0.5 else va if va is not None else vb
    return out


def fit_dist(frame_h, lens, aspect):
    sensor_v = 36.0 / aspect if aspect >= 1 else 36.0
    return frame_h * lens / sensor_v


def eval_shot(sh, u, chars, cur, aspect):
    p = num_params(sh)
    if "to" in sh:
        p = interp_params(p, num_params(sh["to"]), EASE.get(sh.get("ease", "inout"), sine_io)(u))
    kind = p.get("type", "static")
    lens = p.get("lens", 35)
    fh = p.get("frame_h", 1.0)
    hmap = {"eye": 0.0, "low": -0.7, "high": 0.9, "ground": -1.35, "平视": 0.0, "低": -0.7, "高": 0.9}

    def focus(name, default="head"):
        if fh <= 0.7: lvl = "head"
        elif fh <= 1.4: lvl = "chest"
        else: lvl = "hip"
        return point_of(name, chars, cur, lvl if default == "auto" else default)
    if kind == "static":
        pos = Vector(p["pos"])
        tgt = point_of(p.get("look_at", [0, 0, 1.2]), chars, cur, "chest")
    elif kind == "single":          # 单人镜头
        on = p["on"]
        tgt = focus(on, "auto")
        if "toward" in p:           # 机位放在 on→toward 轴线附近，offset 为偏离轴线的角度（正负=轴线两侧）
            o = point_of(p["toward"], chars, cur)
            base = math.degrees(math.atan2(o.x - tgt.x, o.y - tgt.y))
            a = R(base + p.get("offset", 25))
        else:                       # angle：0=从正前方默认机位(-Y 侧)拍，90=从画右(+X)侧拍
            a = R(180 - p.get("angle", 0))
        d = p.get("dist") or fit_dist(fh, lens, aspect)
        hz = p.get("height", "eye")
        dz = hmap.get(hz, hz) if not isinstance(hz, (int, float)) else hz
        pos = tgt + Vector((math.sin(a) * d, math.cos(a) * d, dz * min(1.0, d / 2.0)))
    elif kind == "ots":             # 过肩：越过 over 的肩膀拍 on
        A, B = point_of(p["over"], chars, cur, "head"), point_of(p["on"], chars, cur, "head")
        dirv = (B - A); dirv.z = 0
        if dirv.length < 1e-4:
            dirv = Vector((1, 0, 0))
        dirv.normalize()
        side = -1 if str(p.get("side", "R")).upper().startswith("L") else 1
        perp = Vector((dirv.y, -dirv.x, 0)) * side
        pos = A - dirv * p.get("dist", 1.5) + perp * p.get("shoulder", 0.55) + Vector((0, 0, 0.12))
        tgt = B + Vector((0, 0, -0.22))
    elif kind in ("two", "master"):  # 双人 / 全员：机位在人物连线的一侧（side=±1 决定在轴线哪一侧）
        names = p.get("on") or list(chars)
        pts = [point_of(n, chars, cur, "chest") for n in names]
        c = sum(pts, Vector()) / len(pts)
        if len(pts) >= 2:
            axis = pts[-1] - pts[0]; axis.z = 0
        else:
            axis = Vector((1, 0, 0))
        if axis.length < 1e-3: axis = Vector((1, 0, 0))
        axis.normalize()
        perp = Vector((axis.y, -axis.x, 0)) * (1 if p.get("side", 1) >= 0 else -1)
        if "angle" in p and len(pts) < 2:
            a = R(180 - p["angle"]); perp = Vector((math.sin(a), math.cos(a), 0))
        sw = Matrix.Rotation(R(p.get("offset", 0)), 3, 'Z')
        perp = sw @ perp
        spread = max((q - c).length for q in pts) * 2 + (1.4 if kind == "two" else 2.4)
        sensor_h = 36.0 if aspect >= 1 else 36.0 * aspect
        d = p.get("dist") or max(fit_dist(max(fh, 1.2), lens, aspect), spread * lens / sensor_h)
        hz = p.get("height", "eye")
        dz = hmap.get(hz, hz) if not isinstance(hz, (int, float)) else hz
        pos = c + perp * d + Vector((0, 0, 0.25 + dz))
        tgt = c
    elif kind == "follow":          # 跟拍：相对角色朝向（behind/front/side_l/side_r）
        on = p["on"]
        tgt = focus(on, "chest")
        f = chars[on].w_face
        rel = {"behind": 180, "front": 0, "side_l": 90, "side_r": -90}.get(p.get("mode", "behind"), 0) + p.get("offset", 0)
        a = R(f + rel)
        d = p.get("dist", 2.6)
        pos = Vector((tgt.x + math.sin(a) * d, tgt.y - math.cos(a) * d, p.get("z", 1.45)))
    elif kind == "orbit":           # 环绕：a0→a1 写在 angle 与 to.angle
        tgt = point_of(p["on"], chars, cur, "chest")
        a = R(180 - p.get("angle", 0))
        r = p.get("radius", 3.0)
        pos = Vector((tgt.x + math.sin(a) * r, tgt.y + math.cos(a) * r, p.get("z", 1.5)))
    elif kind == "top":             # 俯拍 / 上帝视角
        tgt = point_of(p.get("on", [0, 0, 0]), chars, cur, "hip")
        pos = tgt + Vector((0, -p.get("tilt_back", 0.6), p.get("z", 7.0)))
    elif kind == "pov":             # 主观镜头
        c = chars[p["of"]]
        pos = c.w_eye.copy()
        tgt = point_of(p["look_at"], chars, cur) if "look_at" in p else pos + c.w_eye_dir
    else:
        raise ValueError("未知机位类型：%s" % kind)
    if "raise" in p: pos.z += p["raise"]
    return pos, tgt, lens, p.get("dutch", 0), p.get("shake", 0)


def whip_yaw(s, t):
    """甩镜：whip_in = 镜头开头从侧面猛甩进来落到主体上；whip_out = 镜头结尾猛甩出去。
    写法 "whip_in": "R"（向右甩）或 {"dir": "L", "deg": 55, "dur": 0.15}。返回水平偏转角（度，正 = 向左）"""
    y = 0.0
    for key in ("whip_in", "whip_out"):
        w = s.get(key)
        if not w:
            continue
        if not isinstance(w, dict):
            w = {"dir": w}
        deg, dur = float(w.get("deg", 55)), max(0.04, float(w.get("dur", 0.15)))
        sgn = 1 if str(w.get("dir", "R")).upper().startswith("R") else -1
        if key == "whip_in":
            e = (t - s["start"]) / dur
            if e < 1:
                y += sgn * deg * (1 - ease_out(clamp01(e)))
        else:
            e = (t - (s["end"] - dur)) / dur
            if e > 0:
                y -= sgn * deg * ease_in(clamp01(e))
    return y


def handheld(noise, t, sk, hits):
    """手持噪声 + 命中时的一下震动；返回 (位置偏移, 目标偏移, 滚转角)"""
    dp = Vector((noise(t, 0, 1.6), noise(t, 1, 1.4), noise(t, 2, 1.7))) * 0.018 * sk
    dt_ = Vector((noise(t, 3, 1.5), noise(t, 4, 1.3), noise(t, 5, 1.8))) * 0.03 * sk
    roll = 1.4 * sk * noise(t, 6, 1.2)
    for h in hits:
        e = t - h
        if 0 <= e < 0.4:
            k = math.exp(-e / 0.07) * (1 if sk == 0 else 1 + 0.3 * sk)
            dp += Vector((0.0, 0.0, -0.035 * k)) + Vector((0.02 * k * math.sin(e * 70), 0, 0))
            roll += 2.2 * k * math.sin(e * 55)
    return dp, dt_, roll


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------
def parse_args(argv):
    opt = {"out": None, "blend": None, "stills": 0, "step": 1, "clip": None, "shot-stills": False}
    i = 1
    while i < len(argv):
        k = argv[i].lstrip("-")
        if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
            opt[k] = True; i += 1
        else:
            opt[k] = argv[i + 1]; i += 2
    return opt


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if not argv:
        print(__doc__); return
    spec = json.load(open(argv[0], encoding="utf-8"))
    opt = parse_args(argv)
    if not opt["out"]:
        opt["out"] = os.path.splitext(argv[0])[0] + ".mp4"
    step, stills = int(opt["step"]), int(opt["stills"])

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    fps = int(spec.get("fps", 24))
    dur = float(spec.get("duration", 30))
    if dur > 30:
        print("[whitebox] Seedance 2.5 参考视频总时长上限为 30 秒，已截断到 30 秒。"); dur = 30.0
    W, Hh = spec.get("resolution", [1280, 720])
    aspect = W / Hh
    sc.render.fps = fps
    total = int(round(dur * fps))
    sc.frame_start, sc.frame_end = 1, total
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = W, Hh, 100
    sc.render.engine = 'BLENDER_WORKBENCH'
    sh = sc.display.shading
    sh.light, sh.color_type = 'STUDIO', 'MATERIAL'
    lt = os.environ.get("WB_LIGHT", "paint.sl|1|-40|0.3").split("|")
    try:
        sh.studio_light = lt[0]
    except Exception:
        pass
    sh.use_world_space_lighting = lt[1] == "1"
    sh.studiolight_rotate_z = R(float(lt[2]))
    try:
        sc.view_settings.exposure = float(lt[3])
    except Exception:
        pass
    sh.show_shadows, sh.shadow_intensity = True, 0.22
    sh.show_cavity = False
    sh.show_object_outline = True
    sh.object_outline_color = srgb(SET_HEX["outline"])
    sh.show_specular_highlight = False
    sc.display.render_aa = '8'
    try:
        sc.view_settings.view_transform = 'Standard'
    except Exception:
        pass
    world = bpy.data.worlds.new("W"); world.color = srgb(SET_HEX["world"]); sc.world = world
    try:
        bpy.context.preferences.edit.keyframe_new_interpolation_type = 'LINEAR'
    except Exception:
        pass

    build_set(spec.get("set", {}))
    chars, tracks = {}, {}
    for n, c in enumerate(spec["characters"]):
        m = Mannequin(c["name"], color_of(c.get("color"), n), c.get("height", 1.75), c.get("weapon"))
        chars[c["name"]] = m
        tracks[c["name"]] = normalize_track(spec["tracks"].get(c["name"], [{"t": 0, "pos": [n * 1.0, 0]}]))

    shots = sorted(spec.get("cameras") or [{"start": 0, "end": dur, "type": "master"}], key=lambda s: s["start"])
    cams = []
    for k, s in enumerate(shots):
        cd = bpy.data.cameras.new("cam%d" % k)
        cd.sensor_width, cd.sensor_fit = 36.0, 'AUTO'
        cd.clip_start = 0.05
        co = bpy.data.objects.new("Cam_%02d" % (k + 1), cd)
        co.rotation_mode = 'QUATERNION'
        sc.collection.objects.link(co)
        mk = sc.timeline_markers.new("S%02d" % (k + 1), frame=max(1, int(round(s["start"] * fps)) + 1))
        mk.camera = co
        cams.append(co)
    sc.camera = cams[0]

    frames = list(range(1, total + 1, step))
    if frames[-1] != total:
        frames.append(total)
    cut_frames = {max(1, int(round(s["start"] * fps)) + 1) for s in shots}
    frames = sorted(set(frames) | cut_frames | {f - 1 for f in cut_frames if f > 1})
    cam_state, cam_noise, cam_q = {}, {}, {}
    prev_t = None
    for f in frames:
        t = (f - 1) / fps
        dt = (t - prev_t) if prev_t is not None else 1.0 / fps
        prev_t = t
        cur = {}
        for name, keys in tracks.items():   # 先粗算位置，供 face_to / look_at 互相引用
            j = 0
            while j + 1 < len(keys) and keys[j + 1]["t"] <= t:
                j += 1
            a = keys[j]; b = keys[j + 1] if j + 1 < len(keys) else a
            u = smooth((t - a["t"]) / max(1e-6, b["t"] - a["t"])) if b is not a else 1
            cur[name] = (lerp(a["pos"][0], b["pos"][0], u), lerp(a["pos"][1], b["pos"][1], u))
        for name, ch in chars.items():
            ch.apply(char_state(ch, tracks[name], t, dt, chars, cur), f)
        for k, s in enumerate(shots):
            f0, f1 = int(round(s["start"] * fps)) + 1, int(round(s["end"] * fps))
            if f < f0 - 1 or f > f1 + 1:
                continue
            u = (t - s["start"]) / max(1e-6, s["end"] - s["start"])
            pos, tgt, lens, dutch, sk = eval_shot(s, clamp01(u), chars, cur, aspect)
            lag = s.get("lag", 0.0 if s.get("type") == "static" else 0.15)
            st = cam_state.get(k)
            if st is None:
                st = cam_state[k] = {"pos": pos.copy(), "tgt": tgt.copy(), "t": t}
                cam_noise[k] = Noise(1000 + k * 7919)
            else:
                al = 1 - math.exp(-(t - st["t"]) / lag) if lag > 1e-4 else 1.0
                st["pos"] = st["pos"].lerp(pos, al)
                st["tgt"] = st["tgt"].lerp(tgt, al)
                st["t"] = t
            P_, T_ = st["pos"].copy(), st["tgt"].copy()
            roll = dutch
            hits = s.get("hits", [])
            if sk or hits:
                dp, dtg, rr = handheld(cam_noise[k], t, sk, hits)
                P_ += dp; T_ += dtg; roll += rr
            P_.z = max(0.12, P_.z)
            wy = whip_yaw(s, t)
            if wy:
                dv = T_ - P_
                dv.rotate(Quaternion((0, 0, 1), R(wy)))
                T_ = P_ + dv
            co = cams[k]
            co.location = P_
            q = (T_ - P_).to_track_quat('-Z', 'Y')
            if roll:
                q = q @ Quaternion((0, 0, 1), R(roll))
            lq = cam_q.get(k)
            if lq is not None and lq.dot(q) < 0:
                q.negate()
            cam_q[k] = q.copy()
            co.rotation_quaternion = q
            co.data.lens = lens
            co.keyframe_insert("location", frame=f)
            co.keyframe_insert("rotation_quaternion", frame=f)
            co.data.keyframe_insert("lens", frame=f)

    # 渲染范围
    if opt["clip"] and opt["clip"] is not True:
        a_, _, b_ = str(opt["clip"]).partition("-")
        sc.frame_start = max(1, int(round(float(a_) * fps)) + 1)
        sc.frame_end = min(total, int(round(float(b_) * fps)))
    out = os.path.abspath(opt["out"])
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if opt["blend"] and opt["blend"] is not True:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(opt["blend"]))

    def cam_at(fr):
        for mk in sorted(sc.timeline_markers, key=lambda m: m.frame):
            if mk.frame <= fr and mk.camera:
                sc.camera = mk.camera

    if stills or opt["shot-stills"]:
        sc.render.image_settings.file_format = 'PNG'
        base = os.path.splitext(out)[0]
        todo = []
        if opt["shot-stills"]:
            for k, s in enumerate(shots):
                fr = 1 + int(round((s["start"] + s["end"]) / 2 * fps))
                if sc.frame_start <= fr <= sc.frame_end:
                    todo.append((fr, "%s_shot%02d_%05.2fs.png" % (base, k + 1, (fr - 1) / fps)))
        for n in range(stills):
            fr = sc.frame_start + int((sc.frame_end - sc.frame_start) * (n + 0.5) / stills)
            todo.append((fr, "%s_still_%02d_%05.2fs.png" % (base, n + 1, (fr - 1) / fps)))
        for fr, path in todo:
            sc.frame_set(fr)
            cam_at(fr)
            sc.render.filepath = path
            bpy.ops.render.render(write_still=True)
        print("[whitebox] 预览帧已输出到 %s_*.png（%d 张）" % (base, len(todo)))
        return
    im = sc.render.image_settings
    try:
        im.media_type = 'VIDEO'
    except Exception:
        pass
    im.file_format = 'FFMPEG'
    ff = sc.render.ffmpeg
    ff.format, ff.codec = 'MPEG4', 'H264'
    ff.constant_rate_factor, ff.ffmpeg_preset = 'HIGH', 'GOOD'
    ff.audio_codec = 'NONE'
    sc.render.filepath = out
    sc.render.use_file_extension = False
    bpy.ops.render.render(animation=True)
    secs = (sc.frame_end - sc.frame_start + 1) / fps
    print("[whitebox] 完成：%s （%.1f 秒，%dx%d，%d fps，%d 个机位）" % (out, secs, W, Hh, fps, len(shots)))


if __name__ == "__main__":
    main()
