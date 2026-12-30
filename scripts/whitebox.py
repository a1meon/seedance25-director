# -*- coding: utf-8 -*-
"""
whitebox.py —— 用 Blender 生成 Seedance「粗粒度白模参考视频」

用法（在终端执行，不需要打开 Blender 界面）：
  blender -b --factory-startup -P whitebox.py -- spec.json --out whitebox.mp4
  可选： --blend out.blend    同时保存可继续手调的 .blend
        --stills 6           只渲染 6 张均匀分布的预览帧（PNG，自检用，不出视频）
        --shot-stills        每个机位在其中点各渲染一张预览帧（检查快剪的每一镜）
        --clip 0-15          只渲染 0–15 秒（例如把 30 秒的打戏拆成两段 15 秒）
        --fast               用 Workbench 快速渲染（没有柔和阴影；没有显卡的机器用它）

spec.json 的写法见 references/whitebox-blender.md。
同目录的 wb_motion.py 算动作，wb_body.py 做人偶和配色，这个文件管场景、机位和渲染。
画面里没有任何文字 / 轨迹线 / 坐标轴，因为 Seedance 会把画面里出现的标记当成成片内容。
"""
import bpy, bmesh, sys, json, math, os
from mathutils import Vector, Matrix, Quaternion

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wb_motion as M  # noqa: E402
from wb_body import Mannequin, SET_HEX, color_of, lin, mat, srgb  # noqa: E402
from wb_motion import EASE, Noise, ang_lerp, clamp01, ease_in, ease_out, lerp, sine_io  # noqa: E402

R = math.radians
SIZES = {"ecu": 0.20, "cu": 0.38, "mcu": 0.62, "ms": 1.0, "mls": 1.35, "fs": 2.15, "ws": 3.6, "ews": 6.5}
SIZE_CN = {"大特写": "ecu", "特写": "cu", "近景": "mcu", "中近景": "mcu", "中景": "ms", "中全景": "mls",
           "全景": "fs", "远景": "ws", "大远景": "ews"}



def new_obj(name, bm, rgb, smooth_shade=True, bevel=0.0):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.polygons.foreach_set("use_smooth", [smooth_shade] * len(me.polygons))
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    me.materials.append(mat(rgb, 0.85))
    if bevel:                                   # 边角倒圆：受光后有一条柔和的亮边
        b = ob.modifiers.new("bevel", 'BEVEL')
        b.width, b.segments, b.limit_method, b.angle_limit = bevel, 4, 'ANGLE', R(40)
        b.harden_normals = True
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    return ob


def add_box(bm, size, at=(0, 0, 0), rotz=0.0):
    m = Matrix.Translation(at) @ Matrix.Rotation(rotz, 4, 'Z') @ Matrix.Diagonal((*size, 1))
    bmesh.ops.create_cube(bm, size=1.0, matrix=m)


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
        new_obj("prop%d_%s" % (i, t), bm, gray_of(p, "gray", SET_HEX["prop"]), smooth_shade=False,
                bevel=0.05 if t in ("sofa", "bed") else 0.012)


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
    opt = {"out": None, "blend": None, "stills": 0, "clip": None, "shot-stills": False, "fast": False}
    i = 1
    while i < len(argv):
        k = argv[i].lstrip("-")
        if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
            opt[k] = True; i += 1
        else:
            opt[k] = argv[i + 1]; i += 2
    return opt


def look(sc, fast):
    """渲染器、灯光和底色"""
    try:
        sc.view_settings.view_transform = 'Standard'
    except Exception:
        pass
    sc.view_settings.exposure = 0.0
    world = bpy.data.worlds.new("W")
    world.color = srgb(SET_HEX["world"])
    sc.world = world
    if fast:
        sc.render.engine = 'BLENDER_WORKBENCH'
        sh = sc.display.shading
        sh.light, sh.color_type = 'STUDIO', 'MATERIAL'
        sh.show_shadows, sh.shadow_intensity, sh.show_cavity, sh.show_specular_highlight = True, 0.18, False, False
        sc.display.render_aa = '8'
        return
    for e in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'):
        try:
            sc.render.engine = e
            break
        except TypeError:
            continue
    if world.node_tree is None:
        world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == 'BACKGROUND')
    bg.inputs[0].default_value = (*srgb(SET_HEX["world"]), 1)
    bg.inputs[1].default_value = 0.58
    ee = sc.eevee
    for k, v in (("taa_render_samples", 8), ("use_shadows", True), ("use_raytracing", False), ("use_fast_gi", False)):
        if hasattr(ee, k):
            setattr(ee, k, v)

    def sun(n, rot, e, col, ang, shadow=True):
        ld = bpy.data.lights.new(n, 'SUN')
        ld.energy, ld.color, ld.angle, ld.use_shadow = e, col, R(ang), shadow
        ob = bpy.data.objects.new(n, ld)
        ob.rotation_euler = [R(x) for x in rot]
        sc.collection.objects.link(ob)
    sun("key", (42, 8, -34), 1.75, (1.0, 0.955, 0.90), 8)        # 主光：前上方偏左，影子边缘柔和
    sun("fill", (60, 0, 130), 0.55, (0.86, 0.92, 1.0), 40, False)  # 背面补一点冷光，反打也看得清体积


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if not argv:
        print(__doc__); return
    spec = json.load(open(argv[0], encoding="utf-8"))
    opt = parse_args(argv)
    if not opt["out"]:
        opt["out"] = os.path.splitext(argv[0])[0] + ".mp4"
    stills = int(opt["stills"])

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    fps = int(spec.get("fps", 24))
    dur = float(spec.get("duration", 30))
    if dur > 30:
        print("[whitebox] Seedance 参考视频总时长上限为 30 秒，已截断到 30 秒。"); dur = 30.0
    W, Hh = spec.get("resolution", [1280, 720])
    aspect = W / Hh
    sc.render.fps = fps
    total = int(round(dur * fps))
    sc.frame_start, sc.frame_end = 1, total
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = W, Hh, 100
    look(sc, bool(opt["fast"]))
    try:
        bpy.context.preferences.edit.keyframe_new_interpolation_type = 'LINEAR'
    except Exception:
        pass

    build_set(spec.get("set", {}))
    actors = M.animate(spec["characters"], spec["tracks"], total, fps)
    chars = {c["name"]: Mannequin(c["name"], color_of(c.get("color"), n), c.get("height", 1.75), c.get("weapon"))
             for n, c in enumerate(spec["characters"])}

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

    frames = range(1, total + 1)
    cam_state, cam_noise, cam_q = {}, {}, {}
    for f in frames:
        t = (f - 1) / fps
        cur = {name: a.xy[f - 1] for name, a in actors.items()}
        for name, ch in chars.items():
            ch.key(actors[name], f - 1, f)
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
