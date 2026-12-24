"""把 previz.py 算好的分镜画成铅笔素描。由 previz.py --sketch 调用，不单独运行。

这里只算人物关节、家具拆件和标注；立体造型、打光和铅笔笔触在 assets/sketch.html 里用 WebGL 画。
"""
import json
import math
import os
import re
from html import escape

HERE = os.path.dirname(os.path.abspath(__file__))


def add(a, b, k=1.0):
    return [a[i] + b[i] * k for i in range(3)]


def sub(a, b):
    return [a[i] - b[i] for i in range(3)]


def norm(a):
    n = math.sqrt(sum(x * x for x in a)) or 1
    return [x / n for x in a]


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def bend(a, b, l1, l2, pole):
    """两段骨头：从 a 够向 b，中间关节朝 pole 弯。返回（中间关节, 末端）。"""
    d = sub(b, a)
    n = max(1e-4, math.sqrt(dot(d, d)))
    u = [x / n for x in d]
    n = min(n, (l1 + l2) * 0.995)
    x = (l1 * l1 - l2 * l2 + n * n) / (2 * n)
    y = math.sqrt(max(0, l1 * l1 - x * x))
    p = norm(add(pole, u, -dot(pole, u)))
    return add(add(a, u, x), p, y), add(a, u, n)


def hand_goal(act, me, sitting):
    """按动作文字决定手的位置：(左右, 前, 高)，相对颈根；返回 (目标, 手指方向, 是否握)。"""
    text = "，".join(c for c in re.split(r"[，、；。]", act or "")
                    if me + "手" in c or me + "臂" in c or re.search(r"双手|两手|双臂|抱臂|双拳", c))
    both = re.search(r"双手|两手|双拳", text)
    if not text:
        return None
    if re.search(r"抱臂|抱在胸|环抱|双臂抱", text):
        return (-.09, .2, -.24), (-1, .1, .1), 0
    if re.search(r"口袋|插兜", text):
        return (.17, .06, -.47), (-.15, .25, -1), 0
    if re.search(r"叉腰", text):
        return (.17, .02, -.36), (-.6, .5, -.3), 0
    if re.search(r"捂|掩|擦", text):
        return (.03, .17, .06), (-.5, .1, .8), 0
    if re.search(r"举过头|高举", text):
        return (.1, .2, .42), (0, .1, 1), 1
    if re.search(r"举|抬", text):
        return (.17, .3, -.04), (-.1, .5, .8), 1
    if re.search(r"垂", text):
        return None
    if re.search(r"提着|拎", text):
        return (.24, .03, -.6), (0, .05, -1), 1
    if re.search(r"按在|撑", text):
        return (.16, .42, -.42), (0, .9, -.35), 0
    if re.search(r"搭|扶|伸|推|递|指|抓|扣|拉|搂|摸", text):
        return (.12, .5, -.17), (-.05, 1, .1), 0
    if re.search(r"捧|端|攥|握|合十|拿|托|夹", text):
        return ((.045 if both else .1), .27 if not sitting else .25, -.3), (-.55 if both else -.2, .75, .25), 1
    if re.search(r"膝|腿", text):
        return (.12, .36, -.42), (0, 1, -.25), 0
    return None


def prop_of(name):
    for k, words in ((2, "酒杯 红酒 香槟 高脚杯"), (1, "杯 碗 茶盏 罐 瓶"), (3, "手机 电话 遥控 卡片 照片"), (4, "剑 刀 匕首 棍 枪 伞 鞭"),
                     (5, "桶 包 袋 箱 篮 灯笼"), (6, "纸 信 单 书 文件 合同 本 票 画")):
        if any(w in (name or "") for w in words.split()):
            return k
    return 0


def skeleton(st, name, tone, ghost=False, walk=False, pos=None, gaze=0.0):
    act, pose = st.get("act", ""), st["pose"]
    turn = (st["face"] - st.get("body", st["face"]) + 180) % 360 - 180
    turn = max(-75, min(75, turn))
    a = math.radians(st["face"] - turn)
    v = [math.sin(a), -math.cos(a), 0]
    s = [v[1], -v[0], 0]                                     # 人物自己的右手方向
    x, y = pos or st["pos"]
    fem = st.get("sex", "女" if st.get("hair", "短") in ("长",) else "男") == "女"
    k = float(st.get("tall", 0.96 if fem else 1.0))

    def at(side, fwd, up):
        return [x + (s[0] * side + v[0] * fwd) * k, y + (s[1] * side + v[1] * fwd) * k, up * k]
    lean = 0.13 if "前倾" in act else 0.0
    pel, nk = {"站": ((0, 0, .95), (0, .0 + lean, 1.42)), "坐": ((0, -.04, .53), (0, .0 + lean, 1.0)), "跪": ((0, -.08, .5), (0, 0, .97)),
               "蹲": ((0, -.12, .36), (0, .1, .79)), "躺": ((0, 0, .13), (0, -.47, .15)), "俯身": ((0, -.12, .93), (0, .25, 1.24))}[pose]
    P, N = at(*pel), at(*nk)
    up = norm(sub(N, P))
    front = [0, 0, 1] if pose == "躺" else norm(add(v, up, -dot(v, up)))
    # 头
    nod = -.42 if re.search(r"低头|垂头|垂眼|看着手", act) else .35 if re.search(r"仰头|抬头|抬眼", act) else -.03
    if pose == "躺":
        hf, hu = [0, 0, 1], [-v[0], -v[1], 0]
    else:
        t = a + math.radians(turn)
        hf = norm([math.sin(t), -math.cos(t), nod])
        hu = norm(add([0, 0, 1], hf, -hf[2]))
    C = add(add(add(N, up, .085 * k), hu, .095 * k), hf, .022 * k)
    sw = .165 if fem else .19
    j = [P, add(N, up, -.14 * k), N, C]
    dirs = []
    for me, sg in (("左", -1), ("右", 1)):
        sh = add(add(N, s, sg * sw * k), up, -.055 * k)
        goal = hand_goal(act, me, pose == "坐")
        if goal:
            (gs, gf, gu), fd, _ = goal
            hand = add(add(add(N, s, sg * gs * k), front, gf * k), up if pose != "站" else [0, 0, 1], gu * k)
            fd = norm(add(add([v[i] * fd[1] for i in range(3)], s, sg * fd[0]), [0, 0, 1], fd[2]))
        elif pose == "坐":
            hand, fd = at(sg * .13, .3, .63), norm([v[0] - s[0] * sg * .3, v[1] - s[1] * sg * .3, -.22])
        elif pose == "躺":
            hand, fd = at(sg * .27, .05, .06), [v[0], v[1], 0]
        elif pose == "跪":
            hand, fd = at(sg * .14, .2, .56), norm([v[0], v[1], -.5])
        elif pose == "蹲":
            hand, fd = at(sg * .16, .32, .52), norm([v[0], v[1], -.4])
        elif pose == "俯身":
            hand, fd = at(sg * .14, .5, .82), norm([v[0], v[1], -.7])
        else:
            swing = (.2 * -sg if walk else .02)
            hand, fd = at(sg * (.25 if walk else .235), swing, .9 if walk else .87), norm([v[0] * (swing + .12) - s[0] * sg * .08, v[1] * (swing + .12) - s[1] * sg * .08, -1])
        pole = [s[i] * sg * .75 - front[i] * .8 for i in range(3)]
        pole[2] -= .55
        el, wr = bend(sh, hand, .285 * k, .255 * k, pole)
        j += [sh, el, wr]
        dirs.append(fd)
    for sg in (-1, 1):
        h = add(add(P, s, sg * .088 * k), up, -.045 * k)
        if pose in ("站", "俯身"):
            foot = at(sg * (.09 if walk else .115), (.3 * sg if walk else .05 * sg), .085 if not walk or sg > 0 else .13)
            kn, an = bend(h, foot, .43 * k, .42 * k, v)
        elif pose == "坐":
            kn, an = at(sg * .115, .41, .5), at(sg * .115, .4 + .05 * sg, .085)
        elif pose == "跪":
            kn, an = at(sg * .1, .16, .07), at(sg * .1, -.3, .07)
        elif pose == "蹲":
            kn, an = at(sg * .17, .28, .5), at(sg * .13, .02, .085)
        else:
            kn, an = at(sg * .1, .42, .14 if sg < 0 else .3), at(sg * .11, .84 if sg < 0 else .7, .08)
        j += [h, kn, an]
    hair = {"短": 0, "长": 1, "髻": 2, "束发": 2}.get(st.get("hair", "短"), 0)
    if st.get("hair") == "髻" and not fem:
        hair = 3
    robe = 1 if st.get("outfit") in ("裙", "长裙", "袍", "古装", "婚纱", "礼服") else 0
    lp = rp = 0
    kind = prop_of(st.get("hold"))
    if kind:
        left = "左手" in act and "右手" not in act or re.search(r"左手[^，。右]*" + re.escape((st.get("hold") or "")[-1:]), act or "")
        lp, rp = (kind, 0) if left else (0, kind)
    fist = 0
    if re.search(r"左手[^，。右]*(攥|握|抓|扣)", act):
        fist = 1
    if re.search(r"右手[^，。左]*(攥|握|抓|扣)", act):
        fist = 2
    if re.search(r"(双手|双拳|两手)[^，。]*(攥|握|抓|扣)", act):
        fist = 3
    xs = [min(p[i] for p in j) for i in range(3)], [max(p[i] for p in j) for i in range(3)]
    mid = [(xs[0][i] + xs[1][i]) / 2 for i in range(3)]
    rad = max(math.dist(mid, p) for p in j) + (.95 if kind == 4 else .3)
    rows = [p + [0] for p in j] + [front + [0], hf + [0], hu + [gaze], dirs[0] + [0], dirs[1] + [0],
                                   [1 if fem else 0, hair, tone, 1 if ghost else 0], [robe, lp, rp, fist], mid + [rad]]
    return [round(c, 4) for r in rows for c in r]


def furniture(o):
    """按名字把一个布景拆成能认出来的几块：每块 = 中心、转角、半尺寸、圆角（圆柱 +2）。"""
    n, (x, y), (w, d, h) = o["name"], o["pos"], o["size"]
    z, rot = o.get("z", 0), math.radians(o.get("rot", 0))
    out = []

    def b(cx, cy, cz, hx, hy, hz, r=.015, round_=False):
        out.extend([x + cx * math.cos(rot) - cy * math.sin(rot), y + cx * math.sin(rot) + cy * math.cos(rot), z + cz, rot,
                    max(hx, .004), max(hy, .004), max(hz, .004), (2 if round_ else 0) + min(r, .3)])
    W, Dp = w / 2, d / 2
    if "沙发" in n:
        arm = min(.11, W * .2)
        b(0, .01, .2, W - .03, Dp - .03, .14, .03)
        b(0, Dp - .1, h * .55, W, .1, h * .45, .06)
        for s in (-1, 1):
            b(s * (W - arm), 0, .3, arm, Dp, .28, .06)
        m = max(1, round((w - .4) / .75))
        cw = (W - arm * 2) / m
        for i in range(m):
            cx = -W + 2 * arm + cw * (2 * i + 1)
            b(cx, -.06, .4, cw - .008, Dp - .1, .07, .05)
            b(cx, Dp - .24, .62, cw - .015, .075, .17, .06)
    elif re.search(r"床", n):
        b(0, 0, h * .3, W, Dp, h * .2, .02)
        b(0, 0, h * .7, W - .02, Dp - .03, h * .28, .07)
        b(0, Dp - .04, h * .95, W, .04, h * .95, .02)
        for s in ((-1, 1) if w > 1.3 else (0,)):
            b(s * W * .48, Dp - .3, h * 1.05, min(.3, W * .7), .17, .07, .06)
    elif re.search(r"桌|茶几|案|吧台椅", n) and not re.search(r"床头柜", n):
        b(0, 0, h - .02, W, Dp, .02, .008)
        if re.search(r"圆", n):
            out[-1] += 2
            b(0, 0, h / 2, .04, .04, h / 2, .01, True)
        else:
            b(0, 0, h - .07, W - .06, Dp - .06, .03, .004)
            for sx in (-1, 1):
                for sy in (-1, 1):
                    b(sx * (W - .05), sy * (Dp - .05), h / 2 - .02, .024, .024, h / 2 - .02, .006)
    elif re.search(r"椅|凳", n):
        seat = min(.45, h)
        b(0, 0, seat - .02, W, Dp, .025, .012)
        k = max(2, round(w / .8) + 1)
        for i in range(k):
            for sy in (-1, 1):
                b(-W + .04 + (w - .08) * i / (k - 1), sy * (Dp - .04), seat / 2 - .02, .018, .018, seat / 2 - .02, .006)
        if h > .6:
            b(0, Dp - .03, seat + (h - seat) * .62, W, .02, (h - seat) * .36, .015)
            for s in (-1, 1):
                b(s * (W - .03), Dp - .03, h * .5, .018, .018, h * .5, .006)
    elif "门" in n:
        t = .03
        horiz = w >= d
        L = max(w, d) / 2

        def g(a, c, cz, ha, hc, hz, r=.006):
            b(*((a, c) if horiz else (c, a)), cz, *((ha, hc) if horiz else (hc, ha)), hz, r)
        for s in (-1, 1):
            g(s * (L + .035), 0, h / 2, .04, t + .03, h / 2 + .03)
        g(0, 0, h + .035, L + .075, t + .03, .04)
        g(0, 0, h / 2, L, t, h / 2)
        for cz, hz in ((h * .27, h * .17), (h * .71, h * .2)):
            for s in (-1, 1):
                g(s * L * .47, -t if horiz else t, cz, L * .33, .012, hz, .008)
        g(L * .82, -t - .04 if horiz else t + .04, h * .48, .05, .012, .012, .01)
    elif "窗" in n:
        horiz = w >= d
        L = max(w, d) / 2

        def g(a, cz, ha, hz, th=.035):
            b(*((a, 0) if horiz else (0, a)), cz, *((ha, th) if horiz else (th, ha)), hz, .006)
        for s in (-1, 1):
            g(s * L, h / 2, .035, h / 2 + .03)
        for cz in (0, h):
            g(0, cz, L + .035, .035, .05 if cz else .09)
        g(0, h / 2, L, .012, .02)
        m = max(1, round(2 * L / .7))
        for i in range(1, m):
            g(-L + 2 * L * i / m, h / 2, .014, h / 2, .02)
    elif re.search(r"柱|树|塔|灯", n):
        if "塔" in n:
            for i in range(5):
                b(0, 0, h * (i + .5) / 5, W * (1 - i * .17), W * (1 - i * .17), h / 10 * .8, .02, True)
        elif "灯" in n:
            b(0, 0, h / 2, .015, .015, h / 2, .004, True)
            b(0, 0, h - .1, max(.12, W), max(.12, W), .12, .02, True)
            b(0, 0, .015, max(.1, W * .8), max(.1, W * .8), .015, .005, True)
        else:
            b(0, 0, h / 2, W, W, h / 2, .01, True)
    elif re.search(r"柜|架|台|橱", n):
        b(0, 0, h / 2 - .02, W - .015, Dp - .015, h / 2 - .02, .01)
        b(0, 0, h - .02, W, Dp, .02, .008)
        m = max(1, round(w / .5))
        for i in range(m):
            b(-W + w * (i + .5) / m, -Dp, h * .48, W / m - .02, .012, h * .42, .006)
    else:
        b(0, 0, h / 2, W, Dp, h / 2, .015)
    return out


def walls(plan, cam):
    """有门窗时，在门窗所在的面补一堵墙。"""
    out, seen = [], set()
    for o in plan.set.values():
        if not re.search(r"门|窗", o["name"]) or o.get("rot"):
            continue
        axis = 1 if o["size"][0] >= o["size"][1] else 0
        c = o["pos"][axis]
        side = 1 if cam["pos"][axis] > c else -1
        if (axis, side) in seen or abs(cam["pos"][axis] - c) < .25:
            continue
        others = [s["pos"][axis] for f in plan.frames for s in f["pos"].values()]
        if any((p - c) * side < -.6 for p in others):         # 墙外还有人，不封死
            continue
        seen.add((axis, side))
        n = [0, 0, 0]
        n[axis] = side
        out += [*n, -side * c + .02]
    return out[:16]


def build(plan):
    port = plan.aspect < 1
    n = len(plan.frames)
    cols = min(n, 4 if port else 3)
    W = 320 if port else 520
    H = round(W / plan.aspect)
    tones = [.84, .46, .66, .34, .75]
    panels = []
    for fr in plan.frames:
        s, cam = fr["shot"], fr["cam"]
        half = cam["H"] / 2 / cam["d"]
        joints, tags, arrows = [], [], []

        def spot(p, up):
            q = plan.project(cam, (p[0], p[1], up))
            return q and ((q[0] + 1) * W / 2, (1 - q[1]) * H / 2)
        order = sorted(fr["pos"], key=lambda k: (fr["start"].get(k) or fr["end"].get(k) or {"dist": 99})["dist"])
        for name in order:
            v, w = fr["start"].get(name), fr["end"].get(name)
            if not v and not w or len(joints) >= 6 * 96:
                continue
            st, en = fr["pos"][name], fr["endpos"][name]
            tone = tones[plan.names.index(name) % len(tones)]
            if v and name == cam["over"]:                    # 过肩的前景按画面惯例放在边缘，不按真实透视放大
                e = 1 if v["x"] > 0 else -1
                z = cam["d"] / 1.42
                lat = e * (.74 if plan.aspect > 1 else 1.02) * half * plan.aspect * z
                p = [cam["pos"][i] + cam["f"][i] * z + cam["r"][i] * lat for i in range(2)]
                turn = dict(st, face=math.degrees(math.atan2(cam["f"][0], -cam["f"][1])) - e * 14, act="")
                turn.pop("body", None)
                main = fr["pos"][cam["main"]]
                turn["pose"] = "站" if st["pose"] == main["pose"] == "站" else st["pose"]
                sk = skeleton(turn, name, tone, pos=p)
                want = cam["h"] + (.12 * half * 2 * .5 + (cam["aim"] - cam["h"]) / cam["d"]) * z
                dz = want - sk[14]                           # 头的高度对到画面中线略上
                for i in list(range(0, 16)) + [23]:
                    sk[i * 4 + 2] += dz
                joints += sk
                tags.append((W / 2 + e * W * .37, H * .1 + 8, name + "（背）"))
                continue
            here = st if v else en
            moving = bool(v and w and math.dist(st["pos"], en["pos"]) > .3)
            joints += skeleton(here, name, tone)
            q = spot(here["pos"], here.get("top", 0) or {"站": 1.8, "坐": 1.38, "跪": 1.38, "蹲": 1.2, "躺": .55, "俯身": 1.5}[here["pose"]])
            if q:
                tags.append((q[0], q[1], name))
            if moving and len(joints) < 6 * 96:
                joints += skeleton(en, name, tone, ghost=True, walk=False)
                a, b = spot(st["pos"], .03), spot(en["pos"], .03)
                if a and b:
                    arrows.append((a, b))
        boxes = [round(c, 4) for o in plan.set.values() for c in furniture(o)][:80 * 8]
        for st in fr["pos"].values():                        # 坐着却没写椅子的，补一把
            if st["pose"] == "坐" and not any(math.dist(st["pos"], o["pos"]) < max(o["size"][:2]) / 2 + .15 and re.search(r"沙发|床|椅|凳|座|台阶|榻|车", o["name"]) for o in plan.set.values()) and len(boxes) < 70 * 8:
                a = math.radians(st["face"])
                boxes += [round(c, 4) for c in furniture({"name": "椅", "pos": [st["pos"][0] - math.sin(a) * .06, st["pos"][1] + math.cos(a) * .06], "size": [.46, .46, .88], "rot": st.get("body", st["face"])})]
        ov = [f'<svg viewBox="0 0 {W} {H}"><defs><marker id="m" viewBox="0 0 12 12" refX="9" refY="6" markerWidth="7" markerHeight="7" orient="auto"><path d="M1.5 1.5L10 6L2 10.5" fill="none" stroke="#1d1d1f" stroke-width="1.7" stroke-linecap="round"/></marker></defs>']
        for (ax, ay), (bx, by) in arrows:
            ay, by = min(ay, H - 14), min(by, H - 14)
            path = f'M{ax:.0f} {ay:.0f} Q{(ax + bx) / 2:.0f} {max(ay, by) + 14:.0f} {bx:.0f} {by:.0f}'
            ov.append(f'<path d="{path}" fill="none" stroke="#f8f6f0" stroke-width="6" opacity=".85"/><path d="{path}" fill="none" stroke="#1d1d1f" stroke-width="2.1" stroke-linecap="round" marker-end="url(#m)"/>')
        used = []
        for x, y, t in sorted(tags, key=lambda k: k[0]):
            tw = 8 * len(t) + 6
            x, y = min(max(x, tw), W - tw), min(max(y, 20), H - 10)
            while any(abs(x - a) < tw + b and abs(y - c) < 17 for a, b, c in used):
                y += 17
            used.append((x, tw, y))
            ov.append(f'<text x="{x:.0f}" y="{y:.0f}" font-size="15" text-anchor="middle" fill="#1d1d1f" stroke="#f8f6f0" stroke-width="4" paint-order="stroke">{escape(t)}</text>')
        light = norm([-cam["f"][0] * .85 - cam["r"][0] * .7, -cam["f"][1] * .85 - cam["r"][1] * .7, .9])
        panels.append({"head": f'镜头{s["n"]}｜{s["size"]}｜{plan.cam_text(s)}', "note": s.get("note", ""), "overlay": "".join(ov) + "</svg>",
                       "top": top_view(plan, fr, 92), "joints": joints, "boxes": boxes, "walls": walls(plan, cam), "light": light,
                       "cam": {"p": [*cam["pos"], cam["h"]], "f": [*cam["f"], 0], "r": [*cam["r"], 0], "k": [half * plan.aspect, half],
                               "t": (cam["aim"] - cam["h"]) / cam["d"]}})
    data = {"title": plan.d.get("title") or "分镜草图", "w": W, "h": H, "cols": cols, "panels": panels}
    page = open(os.path.join(HERE, "..", "assets", "sketch.html"), encoding="utf-8").read()
    page = page.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    rows = math.ceil(n / cols)
    return page, max(cols, 2) * (W + 22) - 22 + 48, 60 + rows * (H + 9 + 96 + 26) + 24


def top_view(plan, fr, S):
    c = fr["cam"]
    xs, ys = [c["pos"][0]], [c["pos"][1]]
    for f in plan.frames:
        for st in list(f["pos"].values()) + list(f["endpos"].values()):
            xs.append(st["pos"][0])
            ys.append(st["pos"][1])
    for o in plan.set.values():
        xs += [o["pos"][0] - o["size"][0] / 2, o["pos"][0] + o["size"][0] / 2]
        ys += [o["pos"][1] - o["size"][1] / 2, o["pos"][1] + o["size"][1] / 2]
    span = max(max(xs) - min(xs), max(ys) - min(ys)) + .9
    mx, my = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2

    def m(p):
        return S / 2 + (p[0] - mx) / span * S, S / 2 - (p[1] - my) / span * S
    g = [f'<svg width="{S}" height="{S}" viewBox="0 0 {S} {S}"><rect x=".5" y=".5" width="{S - 1}" height="{S - 1}" fill="none" stroke="#aaa"/>']
    for o in plan.set.values():
        x, y = m(o["pos"])
        w, d = max(1.6, o["size"][0] / span * S), max(1.6, o["size"][1] / span * S)
        g.append(f'<rect x="{x - w / 2:.1f}" y="{y - d / 2:.1f}" width="{w:.1f}" height="{d:.1f}" fill="#e6e2d8" stroke="#888" stroke-width=".8" transform="rotate({-o.get("rot", 0)} {x:.1f} {y:.1f})"/>')
    x, y = m(c["pos"])
    a0, half = math.atan2(c["f"][1], c["f"][0]), math.atan(c["H"] / 2 * plan.aspect / c["d"])
    L = min(S * .5, (c["d"] + .5) / span * S)
    e = [(x + L * math.cos(a0 + k * half), y - L * math.sin(a0 + k * half)) for k in (1, -1)]
    g.append(f'<path d="M{e[0][0]:.1f} {e[0][1]:.1f}L{x:.1f} {y:.1f}L{e[1][0]:.1f} {e[1][1]:.1f}" fill="none" stroke="#777" stroke-dasharray="3 2"/><rect x="{x - 4:.1f}" y="{y - 3:.1f}" width="8" height="6" rx="1" fill="#222"/>')
    for name, st in fr["pos"].items():
        x, y = m(st["pos"])
        a = math.radians(st["face"])
        q = m(fr["endpos"][name]["pos"])
        if math.dist((x, y), q) > 3:
            g.append(f'<path d="M{x:.1f} {y:.1f}L{q[0]:.1f} {q[1]:.1f}" stroke="#222" stroke-dasharray="3 2"/>')
        g.append(f'<path d="M{x:.1f} {y:.1f}L{x + math.sin(a) * 10:.1f} {y + math.cos(a) * 10:.1f}" stroke="#222" stroke-width="1.6"/><circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="#f8f6f0" stroke="#222" stroke-width="1.4"/>'
                 f'<text x="{x:.1f}" y="{y + 14:.1f}" font-size="9" text-anchor="middle" fill="#444">{escape(name[0])}</text>')
    return "".join(g) + "</svg>"
