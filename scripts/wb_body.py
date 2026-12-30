# -*- coding: utf-8 -*-
"""
wb_body.py —— 白模人偶的造型、配色和骨架（在 Blender 里运行）

人偶是连续的整体曲面 + 骨架蒙皮，弯肘、屈膝、转身时没有接缝。衣服、裤子、鞋、头发是同一个颜色的深浅，
脸和手是浅肤色：远看一眼分得清是谁，近看分得清正面和背面。没有五官，避免模型把人偶的长相带进成片。
"""
import math

import bpy
import bmesh
import numpy as np
from mathutils import Matrix, Vector

import wb_motion as M


def lin(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def srgb(h):
    h = h.lstrip("#")
    return tuple(lin(int(h[i:i + 2], 16) / 255.0) for i in (0, 2, 4))


PALETTE_HEX = {   # 明快但不荧光的一组对比色，放在浅暖灰场景里彼此分得清
    "coral": "#E27A66", "blue": "#4C7CC8", "mustard": "#E5B04A", "sage": "#62AB8B",
    "lavender": "#9785D3", "teal": "#3E9FA6", "apricot": "#EDA06A", "rose": "#DA809F",
    "slate": "#6D7A90", "cream": "#EFE4D2",
}
ALIAS = {"red": "coral", "yellow": "mustard", "green": "sage", "purple": "lavender", "cyan": "teal",
         "orange": "apricot", "pink": "rose", "black": "slate", "gray": "slate", "grey": "slate",
         "white": "cream",
         "红": "coral", "珊": "coral", "蓝": "blue", "黄": "mustard", "芥": "mustard", "绿": "sage",
         "紫": "lavender", "青": "teal", "橙": "apricot", "杏": "apricot", "粉": "rose", "灰": "slate",
         "黑": "slate", "白": "cream", "米": "cream"}
ORDER = ["coral", "blue", "mustard", "sage", "lavender", "teal", "apricot", "rose"]
SET_HEX = {"floor": "#CDC4B8", "wall": "#D3DADF", "prop": "#AFA598", "weapon": "#59616E", "grip": "#3B414B",
           "world": "#E9EDF1"}
INK, SKIN = srgb("#2C3446"), srgb("#EBC9B2")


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


def mat(rgb, rough=0.72):
    key = tuple(round(v, 4) for v in rgb) + (rough,)
    if key not in _mats:
        m = bpy.data.materials.new("M_%d" % len(_mats))
        m.diffuse_color = (*rgb, 1.0)
        m.roughness = rough
        if m.node_tree is None:
            m.use_nodes = True
        b = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if b:
            b.inputs["Base Color"].default_value = (*rgb, 1.0)
            b.inputs["Roughness"].default_value = rough
            if "Specular IOR Level" in b.inputs:
                b.inputs["Specular IOR Level"].default_value = 0.25
        _mats[key] = m
    return _mats[key]


# ----------------------------------------------------------------------------
# 曲面：沿一根轴的一串椭圆截面
# ----------------------------------------------------------------------------
def loft(bm, secs, m=None, segs=28, sub=5, power=2.0):
    """secs: [(z, 半宽x, 半厚y, 中心x, 中心y)]，沿 z 排列；自动插值成光滑曲面，两端封口"""
    secs = np.array([(list(s) + [0, 0])[:5] for s in secs], float)
    m = m or Matrix.Identity(4)
    k = np.arange(len(secs), dtype=float)
    fine = M.pchip(k, secs, np.linspace(0, k[-1], (len(secs) - 1) * sub + 1))
    rings = []
    for z, a, b, cx, cy in fine:
        ring = []
        for i in range(segs):
            th = 2 * math.pi * i / segs
            c, s = math.cos(th), math.sin(th)
            e = 2.0 / power
            ring.append(bm.verts.new(m @ Vector((cx + a * math.copysign(abs(c) ** e, c),
                                                 cy + b * math.copysign(abs(s) ** e, s), z))))
        rings.append(ring)
    for p, q in zip(rings, rings[1:]):
        for i in range(segs):
            j = (i + 1) % segs
            bm.faces.new((p[i], p[j], q[j], q[i]))
    bm.faces.new(rings[0])
    bm.faces.new(rings[-1])


def blob(bm, r, at, m=None):
    mm = (m or Matrix.Identity(4)) @ Matrix.Translation(at) @ Matrix.Diagonal((*r, 1))
    bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=14, radius=1.0, matrix=mm)


def fuse(name, bm, voxel, smooth=6, ratio=None):
    """把互相穿插的几块融成一张连续的皮"""
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(name + "_raw")
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    r = ob.modifiers.new("r", 'REMESH')
    r.mode, r.voxel_size, r.use_smooth_shade = 'VOXEL', voxel, True
    s = ob.modifiers.new("s", 'SMOOTH')
    s.factor, s.iterations = 0.5, smooth
    dg = bpy.context.evaluated_depsgraph_get()
    out = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    ob.modifiers.clear()
    ob.data = out
    bpy.data.meshes.remove(me)
    out.polygons.foreach_set("use_smooth", [True] * len(out.polygons))
    return ob


def m4(r, p):
    m = Matrix([list(row) for row in r]).to_4x4()
    m.translation = Vector([float(x) for x in p])
    return m


BONES = ["pelvis", "spine1", "spine2", "chest", "neck", "head"] + [
    b + s for s in ("_l", "_r") for b in ("clav", "uarm", "farm", "hand", "fing1", "fing2", "thigh", "shin", "foot", "toe")]
PARENT = {"spine1": "pelvis", "spine2": "spine1", "chest": "spine2", "neck": "chest", "head": "neck"}
for _s in ("_l", "_r"):
    PARENT.update({"clav" + _s: "chest", "uarm" + _s: "clav" + _s, "farm" + _s: "uarm" + _s, "hand" + _s: "farm" + _s,
                   "fing1" + _s: "hand" + _s, "fing2" + _s: "fing1" + _s, "thigh" + _s: "pelvis",
                   "shin" + _s: "thigh" + _s, "foot" + _s: "shin" + _s, "toe" + _s: "foot" + _s})


class Mannequin:
    def __init__(self, name, rgb, height=1.75, weapon=None):
        self.name, self.H, self.weapon = name, height, weapon
        self.rest = M.rest_joints(height)
        self.arm = self._armature()
        top, pants = rgb, mix(rgb, INK, 0.66)
        shoe, hair, skin = mix(rgb, INK, 0.86), mix(rgb, INK, 0.76), mix(SKIN, rgb, 0.10)
        self._top(top)
        self._pants(pants)
        self._shoes(shoe, mix(SKIN, (1, 1, 1), 0.5))
        self._head(skin, hair)
        self._hands(skin)
        if weapon:
            self._weapon(weapon)
        self.qprev = {}

    # ---- 骨架 ----
    def _armature(self):
        H = self.H
        ad = bpy.data.armatures.new(self.name + "_rig")
        ob = bpy.data.objects.new(self.name + "_root", ad)
        bpy.context.scene.collection.objects.link(ob)
        ob.rotation_mode = 'QUATERNION'
        bpy.context.view_layer.objects.active = ob
        bpy.ops.object.mode_set(mode='EDIT')
        Ln = dict(pelvis=(0, 0, .04), spine1=(0, 0, .07), spine2=(0, 0, .07), chest=(0, 0, .09), neck=(0, 0, .045),
                  head=(0, 0, .12), uarm=(0, 0, -.165), farm=(0, 0, -.15), hand=(0, 0, -.05), fing1=(0, 0, -.024),
                  fing2=(0, 0, -.022), thigh=(0, 0, -.245), shin=(0, 0, -.235), foot=(0, -.06, -.03), toe=(0, -.04, 0))
        for b in BONES:
            r, p = self.rest[b]
            e = ad.edit_bones.new(b)
            k = b.split("_")[0]
            v = np.array(Ln[k]) if k in Ln else np.array([0.085 if b.endswith("l") else -0.085, 0, 0])
            e.head = [float(x) for x in p]
            e.tail = [float(x) for x in (p + r @ v * H)]
            if b in PARENT:
                e.parent = ad.edit_bones[PARENT[b]]
        bpy.ops.object.mode_set(mode='OBJECT')
        ob.hide_render = True
        self.bm = {b: ad.bones[b].matrix_local.copy() for b in BONES}
        self.dinv = {b: m4(*self.rest[b]).inverted() for b in BONES}
        for pb in ob.pose.bones:
            pb.rotation_mode = 'QUATERNION'
        return ob

    def _bind(self, ob, rgb, weights, rough=0.72):
        """weights: 一根骨骼的名字，或 {骨骼: 每个顶点的权重}"""
        ob.data.materials.clear()
        ob.data.materials.append(mat(rgb, rough))
        if isinstance(weights, str):
            weights = {weights: np.ones(len(ob.data.vertices))}
        for b, w in weights.items():
            g = ob.vertex_groups.new(name=b)
            for i in np.where(w > 0.004)[0]:
                g.add([int(i)], float(w[i]), 'REPLACE')
        ob.parent = self.arm
        md = ob.modifiers.new("rig", 'ARMATURE')
        md.object = self.arm
        md.use_deform_preserve_volume = True
        return ob

    def _co(self, ob):
        a = np.zeros(len(ob.data.vertices) * 3)
        ob.data.vertices.foreach_get("co", a)
        return a.reshape(-1, 3) / self.H

    def _J(self, b):
        r, p = self.rest[b]
        return r, p / self.H

    # ---- 上衣：躯干 + 袖子 ----
    def _top(self, rgb):
        H, bm = self.H, bmesh.new()
        S = Matrix.Diagonal((H, H, H, 1))
        loft(bm, [(.494, .0985, .0675, 0, .005), (.512, .0990, .0700, 0, .006), (.535, .0965, .0700, 0, .006), (.562, .0910, .066, 0, .005),
                  (.595, .0815, .058, 0, .001), (.632, .0745, .052, 0, -.002), (.668, .0790, .054, 0, -.003),
                  (.708, .0895, .061, 0, -.004), (.745, .0965, .065, 0, -.004), (.778, .0960, .060, 0, -.001),
                  (.802, .0780, .048, 0, .003), (.822, .0520, .039, 0, .006), (.838, .0350, .0335, 0, .005)],
             S, power=2.3)
        for s, sg in (("l", 1), ("r", -1)):
            r, p = self.rest["uarm_" + s]
            A = m4(r, p) @ S
            blob(bm, (.0295, .0325, .029), (-sg * .003, .001, -.007), A)
            loft(bm, [(.004, .0255, .0275), (-.022, .0290, .0320), (-.06, .0290, .0315, 0, -.001), (-.11, .0265, .0280),
                      (-.165, .0240, .0250), (-.195, .0245, .0255, 0, -.001), (-.24, .0222, .0225),
                      (-.285, .0195, .0198), (-.306, .0190, .0195)], A)
            # 斜方肌和腋下：让肩膀和躯干连成一片
            c = Matrix.Translation((sg * .066 * H, .002 * H, .7855 * H)) @ Matrix.Rotation(sg * math.radians(106), 4, 'Y') @ S
            loft(bm, [(-.040, .024, .036), (0, .028, .038), (.040, .034, .036)], c)
        ob = fuse(self.name + "_top", bm, 0.0085 * H / 1.75, 7)
        v = self._co(ob)
        w = {}
        # 躯干沿高度分给几节脊柱
        z = v[:, 2]
        e = [self._J(b)[1][2] for b in ("spine1", "spine2", "chest")]
        s1, s2, s3 = (M.sstep(c - .035, c + .035, z) for c in e)
        tor = {"pelvis": 1 - s1, "spine1": s1 - s2, "spine2": s2 - s3, "chest": s3}
        arm_all = np.zeros(len(v))
        for s, sg in (("l", 1), ("r", -1)):
            r, p = self._J("uarm_" + s)
            q = (v - p) @ r                                         # 上臂坐标系：-z 沿手臂
            along = -q[:, 2]
            side = sg * v[:, 0]
            rad = np.hypot(q[:, 0], q[:, 1])
            a = M.sstep(-.030, .046, along) * (1 - M.sstep(.050, .075, rad)) * M.sstep(.055, .095, side)
            a = np.where((along > .055) & (rad < .06) & (side > .1), 1.0, a)
            el = M.sstep(.165 - .026, .165 + .026, along)
            w["uarm_" + s], w["farm_" + s] = a * (1 - el), a * el
            cl = M.sstep(.030, .085, side) * M.sstep(.735, .790, z) * (1 - a)
            w["clav_" + s] = cl
            arm_all += a + cl
        for b, x in tor.items():
            w[b] = x * (1 - np.clip(arm_all, 0, 1))
        self._relax(ob, w)
        self._bind(ob, rgb, w)

    # ---- 裤子 ----
    def _pants(self, rgb):
        H, bm = self.H, bmesh.new()
        S = Matrix.Diagonal((H, H, H, 1))
        loft(bm, [(.488, .060, .052, 0, .006), (.505, .083, .061, 0, .006), (.530, .0885, .0645, 0, .006),
                  (.560, .086, .062, 0, .005), (.590, .076, .054, 0, .002)], S, power=2.3)
        for sg in (1, -1):
            h = .050 * sg
            loft(bm, [(.540, .034, .046, h * .9, .004), (.505, .0420, .0545, h * .98, .004), (.460, .0455, .0545, h * 1.02, .002),
                      (.400, .0425, .0490, h, -.001), (.340, .0375, .0425, h, -.002), (.285, .0335, .0375, h, -.002),
                      (.255, .0325, .0370, h, .001), (.205, .0330, .0385, h, .005), (.150, .0285, .0325, h, .004),
                      (.095, .0245, .0270, h, .002), (.058, .0240, .0265, h, .001)], S)
        ob = fuse(self.name + "_pants", bm, 0.0085 * H / 1.75, 6)
        v = self._co(ob)
        z, x = v[:, 2], v[:, 0]
        hip = self._J("thigh_l")[1][2]
        kz = self._J("shin_l")[1][2]
        sp = M.sstep(hip + .02, hip + .07, z)
        leg = 1 - M.sstep(hip - .048, hip + .030, z + .25 * np.abs(np.abs(x) - .05))
        left = M.sstep(-.012, .012, x)
        kn = 1 - M.sstep(kz - .030, kz + .030, z)
        w = {"spine1": sp * .5 * (1 - leg), "pelvis": (1 - leg) * (1 - sp * .5)}
        for s, sd in (("l", left), ("r", 1 - left)):
            w["thigh_" + s], w["shin_" + s] = leg * sd * (1 - kn), leg * sd * kn
        self._relax(ob, w)
        self._bind(ob, rgb, w)

    def _relax(self, ob, w, it=6):
        """沿网格把权重抹匀，弯折处才圆"""
        E = np.zeros(len(ob.data.edges) * 2, int)
        ob.data.edges.foreach_get("vertices", E)
        a, b = E.reshape(-1, 2).T
        n = len(ob.data.vertices)
        deg = np.bincount(a, minlength=n) + np.bincount(b, minlength=n)
        ks = list(w)
        X = np.stack([w[k] for k in ks], 1)
        for _ in range(it):
            Y = np.zeros_like(X)
            np.add.at(Y, a, X[b]); np.add.at(Y, b, X[a])
            X = 0.5 * X + 0.5 * Y / np.maximum(1, deg)[:, None]
        X /= np.maximum(1e-6, X.sum(1))[:, None]
        for i, k in enumerate(ks):
            w[k] = X[:, i]

    # ---- 鞋 ----
    def _shoes(self, rgb, sole):
        H = self.H
        for s, sg in (("l", 1), ("r", -1)):
            x0 = sg * .050
            T = Matrix.Diagonal((H, H, H, 1)) @ Matrix.Translation((x0, 0, 0)) @ Matrix.Rotation(math.radians(90), 4, 'X')
            # 旋转后：截面的 x=左右，y=高度，z=朝前（-Y）
            up = [(-.034, .010, .010, 0, .020), (-.029, .0185, .0190, 0, .024), (-.012, .0225, .0235, 0, .028),
                  (.008, .0235, .0250, 0, .029), (.030, .0245, .0200, -sg * .001, .0245), (.055, .0270, .0150, -sg * .002, .0190),
                  (.078, .0275, .0125, -sg * .003, .0165), (.096, .0225, .0105, -sg * .004, .0145), (.106, .012, .007, -sg * .004, .0125)]
            bm = bmesh.new()
            loft(bm, up, T, power=2.2)
            loft(bm, [(.020, .0250, .0275, 0, .003), (.045, .0238, .0262, 0, .001), (.066, .0225, .0245, 0, .001)],
                 Matrix.Diagonal((H, H, H, 1)) @ Matrix.Translation((x0, 0, 0)))
            ob = fuse(self.name + "_shoe_" + s, bm, 0.0058 * H / 1.75, 5)
            for vt in ob.data.vertices:
                vt.co.z = max(vt.co.z, .0075 * H)
            bs = bmesh.new()
            loft(bs, [(z, a * 1.05 + .001, .0052, cx, .0052) for z, a, b, cx, cy in up[1:]], T, power=5)
            so = fuse(self.name + "_sole_" + s, bs, 0.0045 * H / 1.75, 2)
            for o, c in ((ob, rgb), (so, sole)):
                v = self._co(o)
                toe = M.sstep(.045, .078, -v[:, 1])
                self._bind(o, c, {"foot_" + s: 1 - toe, "toe_" + s: toe}, 0.6)

    # ---- 头：头颅、下颌、鼻梁、耳朵；头发盖住头顶和后脑 ----
    def _head(self, skin, hair):
        H = self.H
        S = Matrix.Diagonal((H, H, H, 1))
        rows = [  # z, 半宽, 前, 后
            (.858, .010, -.050, -.030), (.864, .0205, -.0555, -.014), (.874, .0295, -.0575, .004),
            (.886, .0358, -.0575, .020), (.900, .0400, -.0565, .036), (.915, .0428, -.0555, .046),
            (.930, .0445, -.0540, .0525), (.946, .0460, -.0555, .0560), (.962, .0455, -.0520, .0555),
            (.976, .0405, -.0430, .0490), (.987, .0310, -.0290, .0370), (.994, .0180, -.0140, .0210), (.997, .006, -.002, .008)]
        bm = bmesh.new()
        loft(bm, [(z, a, (k - f) / 2, 0, (k + f) / 2) for z, a, f, k in rows], S, segs=40, power=2.15)
        n = S @ Matrix.Translation((0, -.0535, .934)) @ Matrix.Rotation(math.radians(-19), 4, 'X')
        loft(bm, [(.002, .0036, .0030), (-.012, .0044, .0048, 0, -.001), (-.022, .0072, .0072, 0, -.0025), (-.028, .0050, .0045, 0, -.001)], n)
        for sg in (1, -1):
            blob(bm, (.0045, .0100, .0155), (sg * .0455, .006, .918), S)
        ob = fuse(self.name + "_head", bm, 0.0042 * H / 1.75, 4)
        self._bind(ob, skin, "head", 0.62)
        # 脖子
        bm = bmesh.new()
        loft(bm, [(.800, .034, .031, 0, .008), (.825, .0290, .0300, 0, .008), (.850, .0268, .0300, 0, .007), (.890, .0275, .0310, 0, .006)], S)
        ob = fuse(self.name + "_neck", bm, 0.006 * H / 1.75, 3)
        z = self._co(ob)[:, 2]
        a, b = M.sstep(.800, .832, z), M.sstep(.842, .872, z)
        self._bind(ob, skin, {"chest": 1 - a, "neck": a - b, "head": b}, 0.62)
        # 头发：比头大一圈，沿发际线切开
        bm = bmesh.new()
        g = .0085
        loft(bm, [(z + g * float(M.sstep(.93, .985, z)) * 1.25, a + g * (.75 if z < .9 else 1), (k - f) / 2 + g * .78, 0, (k + f) / 2 + .0035) for z, a, f, k in rows[2:]], S, segs=48, power=2.15)
        hb = fuse(self.name + "_hair", bm, 0.0042 * H / 1.75, 4)
        me = bmesh.new()
        me.from_mesh(hb.data)
        # 两刀：额前发际线斜面、耳后到颈后的斜面，留下两者的并集
        kill = []
        for vt in me.verts:
            y, z = vt.co.y / H, vt.co.z / H
            front = (z - .968) - 0.95 * (-(y + .034)) - 1.6 * max(0, abs(vt.co.x / H) - .030)               # 前额：越往后越低
            back = (y - .013) + .42 * (z - .930)
            nape = z > .872 + .10 * (.05 - y)
            if not ((front > 0 and z > .930) or (back > 0 and nape)):
                kill.append(vt)
        bmesh.ops.delete(me, geom=kill, context='VERTS')
        for _ in range(30):                                         # 发际线抹顺
            bd = [vt for vt in me.verts if vt.is_boundary]
            new = {vt: sum((e.other_vert(vt).co for e in vt.link_edges if e.is_boundary), Vector()) / 2 for vt in bd}
            for vt, c in new.items():
                vt.co = vt.co.lerp(c, 0.5)
        bmesh.ops.recalc_face_normals(me, faces=me.faces[:])
        me.to_mesh(hb.data)
        me.free()
        hb.data.polygons.foreach_set("use_smooth", [True] * len(hb.data.polygons))
        so = hb.modifiers.new("thick", 'SOLIDIFY')
        so.thickness, so.offset = .008 * H, -1
        self._bind(hb, hair, "head", 0.8)

    # ---- 手：手掌、四指、拇指 ----
    def _hands(self, rgb):
        H = self.H
        for s, sg in (("l", 1), ("r", -1)):
            A = m4(*self.rest["hand_" + s]) @ Matrix.Diagonal((H * .92, H * .92, H * .94, 1))
            bm = bmesh.new()
            loft(bm, [(.016, .0135, .0150), (-.002, .0130, .0155), (-.016, .0125, .0190), (-.034, .0118, .0225), (-.052, .0098, .0215)], A, power=2.4)
            for k, (y, L, r) in enumerate(((-.0155, .040, .0056), (-.0052, .045, .0059), (.0052, .042, .0057), (.0148, .034, .0050))):
                loft(bm, [(-.044, r * 1.05, r, 0, y), (-.060, r, r, 0, y), (-.052 - L * .6, r * .92, r * .92, -sg * .001, y),
                          (-.052 - L * .93, r * .75, r * .75, -sg * .002, y), (-.052 - L, r * .3, r * .3, -sg * .002, y)], A, segs=14, sub=3)
            t = A @ Matrix.Translation((-sg * .003, -.016, -.012)) @ Matrix.Rotation(math.radians(-32), 4, 'X') @ Matrix.Rotation(math.radians(sg * 14), 4, 'Y')
            loft(bm, [(.004, .0080, .0085), (-.014, .0075, .0078), (-.030, .0062, .0062), (-.042, .0050, .0050), (-.047, .002, .002)], t, segs=14, sub=3)
            ob = fuse(self.name + "_hand_" + s, bm, 0.0036 * H / 1.75, 2)
            r, p = self._J("hand_" + s)
            q = (self._co(ob) - p) @ r
            al = -q[:, 2]
            th = (q[:, 1] < -.0225) & (al < .062)                   # 拇指跟着手掌
            a, b = M.sstep(.042, .058, al), M.sstep(.066, .082, al)
            a, b = np.where(th, 0, a), np.where(th, 0, b)
            self._bind(ob, rgb, {"hand_" + s: 1 - a, "fing1_" + s: a - b, "fing2_" + s: b}, 0.62)

    # ---- 兵器：握在右手 ----
    def _weapon(self, kind):
        H = self.H
        A = m4(*self.rest["hand_r"]) @ Matrix.Translation((.012 * H, 0, -.056 * H))
        L = {"sword": 0.95, "staff": 1.9, "dagger": 0.35, "spear": 2.1}.get(kind, 0.95)
        F = A @ Matrix.Rotation(math.radians(90), 4, 'X')            # 局部 +z 指向刃尖（手的 -y）
        steel, grip = srgb(SET_HEX["weapon"]), srgb(SET_HEX["grip"])
        parts = []

        def part(n, rgb, secs, power=2.0, segs=16):
            bm = bmesh.new()
            loft(bm, secs, F, segs=segs, sub=2, power=power)
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            me = bpy.data.meshes.new(n)
            bm.to_mesh(me); bm.free()
            me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
            ob = bpy.data.objects.new(n, me)
            bpy.context.scene.collection.objects.link(ob)
            self._bind(ob, rgb, "hand_r", 0.4)
            parts.append(ob)
        n = self.name + "_weapon"
        if kind in ("staff", "spear"):
            back = {"staff": 0.5, "spear": 0.35}[kind] * L
            part(n, steel, [(-back, .012, .012), (-back + .02, .015, .015), (L - back - .02, .015, .015), (L - back, .012, .012)])
            if kind == "spear":
                part(n + "_tip", grip, [(L - back - .01, .012, .012), (L - back + .05, .026, .008), (L - back + .20, .002, .001)], 1.4)
        else:
            k = 0.45 if kind == "dagger" else 1.0
            part(n, steel, [(.055, .005, .020 * (0.6 + 0.4 * k)), (.12, .0045, .019 * (0.6 + 0.4 * k)), (L * .86, .004, .015 * (0.6 + 0.4 * k)),
                            (L - .03, .003, .009), (L, .001, .001)], 1.25)
            part(n + "_guard", grip, [(.043, .012, .050 * k), (.050, .015, .056 * k), (.058, .012, .050 * k)], 3)
            part(n + "_grip", grip, [(-.105 * (0.5 + 0.5 * k), .010, .012), (-.09 * (0.5 + 0.5 * k), .015, .017), (-.075 * (0.5 + 0.5 * k), .0115, .013), (.045, .0115, .013)])

    # ---- 写入一帧 ----
    def key(self, actor, n, frame):
        J, base, org, T = actor.bake(n)
        ob = self.arm
        ob.location = [float(x) for x in org]
        self._q("root", ob, Matrix([list(r) for r in base]).to_quaternion(), frame)
        ob.keyframe_insert("location", frame=frame)
        world = {}
        for b in BONES:
            world[b] = m4(*J[b]) @ self.dinv[b] @ self.bm[b]
            if b in PARENT:
                p = PARENT[b]
                loc = (self.bm[p].inverted() @ self.bm[b]).inverted() @ world[p].inverted() @ world[b]
            else:
                loc = self.bm[b].inverted() @ world[b]
            pb = ob.pose.bones[b]
            pb.location = loc.translation
            pb.keyframe_insert("location", frame=frame)
            self._q(b, pb, loc.to_quaternion(), frame)
        # 供机位计算使用的世界坐标
        self.w_head, self.w_chest, self.w_pelvis = Vector(T["head"]), Vector(T["chest"]), Vector(T["hip"])
        self.w_eye, self.w_eye_dir, self.w_face = Vector(T["eye"]), Vector(T["eye_dir"]), float(actor.face[n])

    def _q(self, k, ob, q, frame):
        last = self.qprev.get(k)
        if last is not None and last.dot(q) < 0:
            q.negate()
        self.qprev[k] = q.copy()
        ob.rotation_quaternion = q
        ob.keyframe_insert("rotation_quaternion", frame=frame)
