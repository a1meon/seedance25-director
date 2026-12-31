#!/usr/bin/env python3
"""分镜预演：按俯视平面图和机位，算出每一镜里谁在画面左 / 右、前景 / 后景、朝向哪边，
每一镜拍得到哪些布景，检查镜头之间对不对得上。只用标准库。

用法：
  python3 previz.py plan.json                        # 逐镜报告 + 连贯检查
  python3 previz.py plan.json --prompt prompt.txt    # 再核对提示词里写的位置、朝向，和写进画面的布景拍不拍得到

plan.json（单位米；x 向画面右为正，y 向画面深处为正；face：0 面向默认机位，90 朝画面右，180 背对，-90 朝画面左）：
{
  "title": "", "aspect": "16:9",
  "set": [{"name": "沙发", "pos": [-1, 3], "size": [2, 0.9, 0.8]}],      # size = 宽、深、高；z 可选，离地高度；aka 可选，提示词里的别名，如 ["门"]；人能站上去的台子写 "stand": true
  "shots": [
    {"n": 1, "size": "全景", "main": "甲",                                # main = 这一镜的主体
     "cam": {"pos": [0, -3], "height": 1.4, "look": [0, 2], "move": "固定"},
     "people": {"甲": {"pos": [-1, 3], "face": "乙", "pose": "坐", "hold": "杯子", "act": "双手捧着杯子"}},
     "note": "这一镜发生什么"}
  ]
}
同一场戏有几张场景图（正打、反打、侧面）时，在最外层写每张图是从哪拍向哪的：
  "images": [{"id": "@图片3", "pos": [0, -3], "look": [0, 2]}, {"id": "@图片4", "pos": [0, 6], "look": [0, 2]}]
  每一镜按拍摄方向自动配最接近的一张，也可以在镜头上写 "img": "@图片4" 指定；
  几张图互相对不上的布景写 "in": "@图片4"，只在用这张图的镜头里算数。
机位也可以写成：
  {"ots": "甲", "on": "乙", "side": "右"}         在甲身后拍乙，side = 甲在画面左侧还是右侧前景（dist、shoulder 可选）
  {"on": "乙", "angle": -20, "dist": 1.6}          从乙的脸前方偏转 angle 度拍乙（0 = 正面，180 = 背后）
人物状态自动从上一镜结尾继承，只写变化：
  act = 此刻的姿势和手上动作，如 "双手捧着杯子"；
  move_to / face_to / pose_to / hold_to / act_to 是这一镜里发生的变化，结束值带到下一镜；
  "moving": "快跑"  切镜时这个人还在运动，值写速度；下一镜要用 move_to 接着动；
  直接改 pos / face / pose / hold / act 而上一镜没有对应的变化，会被报成“对不上”。
镜头上的标记（都会在报告里列出来请作者确认）：
  "cut": "原因"      跳过这一镜的连续性核对，只用于时间或地点确实中断的地方；
  "profile": "理由"  表情镜头有意用正侧面；"back": "理由" 有意不给脸。
输出分两种：[对不上] 要改平面图、机位或文字；[请确认] 可能是有意的，看一眼再决定。
  "only": ["甲"] 表示画面里只有甲；只拍物件的镜头写 "only": []。
  "out": true 表示离场。face 可写角度、人名或布景名。pose：站 坐 跪 蹲 躺 俯身。
"""
import argparse
import json
import math
import re
import sys

FRAME = {"大远景": 9, "远景": 7, "大全景": 5, "全景": 3.0, "中全景": 2.3, "中景": 1.5, "中近景": 1.05,
         "近景": 0.8, "特写": 0.45, "大特写": 0.25}
HEAD = {"站": 1.6, "坐": 1.18, "跪": 1.15, "蹲": 0.95, "躺": 0.2, "俯身": 1.2}


def vec(face):
    a = math.radians(face)
    return math.sin(a), -math.cos(a)


def angle_to(p, q):
    return math.degrees(math.atan2(q[0] - p[0], -(q[1] - p[1])))


def diff(a, b):
    return (a - b + 180) % 360 - 180


# ---- 从提示词里读位置。左右一律指观众看到的画面 ----
SIDE = re.compile(r"最?([左右])(?:半?边|侧|端|前景|后景|中景|[前后上下]方|[上下]角|半部)|(?:中间|中央|正中|居中)(?:偏([左右]))?")
NOT_PLACE = re.compile(r"(?:朝|向|往|到|从|自|看|望|偏|着)(?:画面)?的?$")
AWAY = re.compile(r"画外|看向|望向|看着|望着|盯着|朝|走向|走到|退到|随着镜头|进入画面|入画")


OFFVOICE = re.compile(r"声|音|说|喊|问|喝|骂|叫|笑(?!意)|唱|念|答|接话|脚步")


def side_in(clause, names, at=None):
    """这一小句里的位置词：左 / 右 / 中 / 中左 / 中右。方向（朝右、走到右边）和相对别人的左右（某人左边）不算。"""
    best = None
    for m in SIDE.finditer(clause):
        pre = clause[:m.start()]
        if NOT_PLACE.search(pre) or re.search(r"(?:[他她它]|" + "|".join(map(re.escape, names or ["\0"])) + r")(?:自己)?的?$", pre):
            continue
        val = m.group(1) or "中" + (m.group(2) or "")
        gap = 0 if at is None else min(abs(m.start() - at), abs(m.end() - at))
        if best is None or gap < best[0]:
            best = (gap, val)
    return best and best[1]


def place_of(name, body, names):
    """name 第一次写明的左右。先看同一小句，再看后面几小句（遇到别人为止），再看前面单独成句的“左边，”。"""
    others = [o for o in names if o != name]
    for part in re.split(r"[。；：\n]", body):
        cl = re.split(r"[，、]", part)
        for i, c in enumerate(cl):
            if name not in c:
                continue
            got = side_in(c, others, c.index(name))
            for e in cl[i + 1:i + 5]:
                if got or any(o in e for o in others):
                    break
                got = side_in(e, others)
            if not got and i and re.fullmatch(r"(?:画面)?最?[左右][边侧](?:近处|远处|前景|后景|最?深处)?|中间(?:偏[左右])?", cl[i - 1].strip()):
                got = side_in(cl[i - 1], others)
            if got:
                return got
    return None


def clash(said, lo, hi):
    """写的左右和画面范围 lo–hi（-1 最左，1 最右）是否矛盾。"""
    return {"左": lo > 0.18, "右": hi < -0.18, "中": lo > 0.5 or hi < -0.5, "中左": lo > 0.18 or hi < -0.75, "中右": hi < -0.18 or lo > 0.75}[said]


def shown(word, clause):
    """这一小句是不是把 word 当成画面里看得见的东西来写。只当参照物（挨着它、坐在它上面）不算。"""
    if word not in clause or AWAY.search(clause):
        return False
    w = re.escape(word)
    where = r"(?:左|右|中间|中央|正中|前景|后景|中景|近处|远处|深处|上方|下方|身后|背后|之间|后面|前面|背景|画面)"
    return bool(re.search(where + r"[^是]{0,8}(?:是|有|露出|立着|摆着)[^，]*" + w + r"(?:[\u4e00-\u9fff]{0,2}$|(?=[、和与及])|的(?:一角|边缘|侧面|一侧|轮廓|局部|底部|[上下]半))", clause)
                or re.search(w + r"[^，]{0,4}(?:在|占|立|横|位于|摆|挡|铺|露|站|坐|靠|虚化)[^，]{0,10}" + where, clause)
                or re.search(w + r"向[^，]{0,8}延伸|(?:能看到|看得到|看得见|露出)[^，]*" + w, clause))


class Plan:
    def __init__(self, data):
        self.d = data
        w, h = (float(x) for x in data.get("aspect", "16:9").split(":"))
        self.aspect = w / h
        self.set = {o["name"]: o for o in data.get("set", [])}
        self.images = {m["id"]: m for m in data.get("images", [])}
        for o in self.set.values():
            if o.get("in") and o["in"] not in self.images:
                sys.exit(f"布景“{o['name']}”的 in 写了 {o['in']}，images 里没有这张图")
        self.names, self.issues, self.notes, self.frames = [], [], [], []
        self.run()

    def point(self, ref, state):
        if isinstance(ref, (list, tuple)):
            return ref
        if ref in state:
            return state[ref]["pos"]
        if ref in self.set:
            return self.set[ref]["pos"]
        sys.exit(f"plan 里找不到“{ref}”：它既不是这一镜的人物，也不是 set 里的布景")

    def facing(self, ref, pos, state):
        return float(ref) if isinstance(ref, (int, float)) else angle_to(pos, self.point(ref, state))

    def run(self):
        state, before = {}, {}
        for i, s in enumerate(self.d["shots"], 1):
            s.setdefault("n", i)
            if s["size"] not in FRAME:
                sys.exit(f"镜头{s['n']} 的景别“{s['size']}”不认识，可用：{'、'.join(FRAME)}")
            tag, cut = f"镜头{s['n']}", s.get("cut")
            if cut:
                why = f"（{cut}）" if isinstance(cut, str) else "（没写原因）"
                self.notes.append(f"{tag} 用 cut 跳过了连续性核对{why}：只有时间或地点确实中断才能用")
            changes = s.get("people", {})
            for name, c in changes.items():
                if name not in self.names:
                    self.names.append(name)
                old = state.get(name)
                if old is None and "pos" not in c:
                    sys.exit(f"{tag} 里“{name}”第一次出现，要写 pos 和 face")
                cur = dict(old or {"pose": "站", "hold": "", "act": ""})
                for k in ("pos", "pose", "hold", "act"):
                    if k in c:
                        if old and not cut:
                            if k == "pos" and math.dist(c[k], old[k]) > 0.3:
                                self.issues.append(f"{tag} {name}的位置和上一镜结尾差 {math.dist(c[k], old[k]):.1f} 米：上一镜补走位（move_to），或改回原位")
                            if k == "pose" and c[k] != old[k]:
                                self.issues.append(f"{tag} {name}从“{old[k]}”直接变成“{c[k]}”：缺起身 / 坐下的过程")
                            if k == "hold" and c[k] != old[k]:
                                self.issues.append(f"{tag} {name}手里从“{old[k] or '空手'}”变成“{c[k] or '空手'}”：缺拿起 / 放下 / 交接")
                            if k == "act" and old[k] and c[k] != old[k]:
                                self.issues.append(f"{tag} {name}的动作从“{old[k]}”直接变成“{c[k]}”：上一次出现时补 act_to，或在这一镜从“{old[k]}”演起")
                        cur[k] = c[k]
                state[name] = cur
            for name, c in changes.items():
                old = before.get(name)
                if "face" in c:
                    f = self.facing(c["face"], state[name]["pos"], state)
                    if old and not cut and abs(diff(f, old["face"])) > 45:
                        self.issues.append(f"{tag} {name}的朝向和上一镜结尾差 {abs(diff(f, old['face'])):.0f} 度：上一镜补转身（face_to），或改回原朝向")
                    state[name]["face"], state[name]["at"] = f, c["face"]
                elif "face" not in state[name]:
                    sys.exit(f"{tag} 里“{name}”第一次出现，要写 face")
            start = {k: dict(v) for k, v in state.items()}
            for name, c in changes.items():
                st = state[name]
                src = st["pos"]
                for k in ("pose", "hold", "act"):
                    if k + "_to" in c:
                        st[k] = c[k + "_to"]
                if "move_to" in c:
                    st["pos"] = list(self.point(c["move_to"], start))
                    if "face_to" not in c and math.dist(src, st["pos"]) > 0.3:
                        st["face"], st["at"] = angle_to(src, st["pos"]), None
            for name, c in changes.items():
                if "face_to" in c:
                    state[name]["face"], state[name]["at"] = self.facing(c["face_to"], state[name]["pos"], state), c["face_to"]
            end = {k: dict(v) for k, v in state.items()}
            cam = self.camera(s, start)
            cam["img"], cam["gap"] = self.image(s, cam)
            fr = {"shot": s, "cam": cam, "moves": {}, "moving": {k: c["moving"] for k, c in changes.items() if c.get("moving")}, "start": self.look(start, cam, s), "end": self.look(end, cam, s), "pos": start, "endpos": end}
            for name in changes:
                v = [end[name]["pos"][i] - start[name]["pos"][i] for i in (0, 1)]
                if math.hypot(*v) > 0.3:
                    fr["moves"][name] = v
            for name, v in fr["start"].items():
                if v and s.get("only") != [] and not (start[name]["act"] or end[name]["act"] or name in fr["moves"]):
                    self.issues.append(f"{tag} 画面里有{name}，没写 act：没有戏份的人也要有正在做的事，否则会呆站着；不需要他就收紧景别或换机位")
            self.check_frame(fr)
            self.check_motion(self.frames[-1] if self.frames else None, fr)
            self.frames.append(fr)
            for name, c in changes.items():
                if c.get("out"):
                    state.pop(name)
            before = {k: dict(v) for k, v in state.items()}
        self.check_axis()

    def image(self, s, cam):
        """这一镜配哪张场景图：指定的优先，否则取拍摄方向最接近的；gap = 两者差多少度。"""
        if not self.images:
            return None, 0
        if s.get("img") and s["img"] not in self.images:
            sys.exit(f"镜头{s['n']} 的 img 写了 {s['img']}，images 里没有这张图")
        gap = {k: abs(diff(math.degrees(math.atan2(cam["f"][0], cam["f"][1])), math.degrees(math.atan2(m["look"][0] - m["pos"][0], m["look"][1] - m["pos"][1]))))
               for k, m in self.images.items()}
        best = s.get("img") or min(gap, key=gap.get)
        return best, gap[best]

    def camera(self, s, state):
        c, size = s["cam"], FRAME[s["size"]]
        main = s.get("main") or c.get("on") or (None if s.get("only") == [] else next(iter(s.get("people") or state), None))
        if "ots" in c:
            a, b = state[c["ots"]], state[c["on"]]
            f = vec(angle_to(a["pos"], b["pos"]))
            right = (f[1], -f[0])                    # 人物自己的右手方向
            sign = 1 if c.get("side", "左") in ("左", "R", "r") else -1      # 前景在画面左 = 越过他自己的右肩
            d = c.get("dist", 1.1)
            half = size * self.aspect / 2 / (math.dist(a["pos"], b["pos"]) + d)
            # 前景的肩占画面一侧边缘，主体落在另一侧，不互相挡住
            k = sign * c.get("shoulder", 0.2 + 0.6 * half * d)
            pos = [a["pos"][0] - f[0] * d + right[0] * k, a["pos"][1] - f[1] * d + right[1] * k]
            to = (b["pos"][0] - pos[0], b["pos"][1] - pos[1])
            turn = sign * math.atan(0.25 * half)     # 镜头略转向前景一侧，主体就偏到另一侧
            look = [pos[0] + to[0] * math.cos(turn) - to[1] * math.sin(turn), pos[1] + to[0] * math.sin(turn) + to[1] * math.cos(turn)]
            main, height = c["on"], c.get("height", HEAD[a["pose"]] + 0.1)
        elif "pos" in c:
            pos, look = c["pos"], self.point(c.get("look", main), state)
            height = c.get("height", 1.4)
        else:
            p = state[c["on"]]
            v = vec(p["face"] + c.get("angle", 0))
            d = c.get("dist", 1.6)
            pos, look, main = [p["pos"][0] + v[0] * d, p["pos"][1] + v[1] * d], p["pos"], s.get("main") or c["on"]
            height = c.get("height", HEAD[p["pose"]])
        target = state[main]["pos"] if main in state else look
        head = self.floor(target) + HEAD[state[main]["pose"]] if main in state else 1.0
        n = math.dist(pos, look) or 1
        fwd = ((look[0] - pos[0]) / n, (look[1] - pos[1]) / n)
        depth = max(0.4, (target[0] - pos[0]) * fwd[0] + (target[1] - pos[1]) * fwd[1])
        aim = c.get("aim", head - 0.02 if size < 0.9 else head - size * 0.28 if size < 2 else 0.95)
        return {"pos": pos, "h": height, "f": fwd, "r": (fwd[1], -fwd[0]), "d": depth, "H": size, "aim": aim, "main": main,
                "over": c.get("ots")}

    def project(self, cam, p):
        dx, dy = p[0] - cam["pos"][0], p[1] - cam["pos"][1]
        z = dx * cam["f"][0] + dy * cam["f"][1]
        if z < 0.12:
            return None
        k = cam["d"] / (z * cam["H"] / 2)
        x = (dx * cam["r"][0] + dy * cam["r"][1]) * k / self.aspect
        tilt = (cam["aim"] - cam["h"]) / cam["d"]
        return x, ((p[2] - cam["h"]) / z - tilt) * z * k, z, k

    def floor(self, p):
        """脚下的高度：站在 stand 的台子上就是台面高。"""
        return max([o.get("z", 0) + o["size"][2] for o in self.set.values() if o.get("stand")
                    and abs(p[0] - o["pos"][0]) <= o["size"][0] / 2 and abs(p[1] - o["pos"][1]) <= o["size"][1] / 2], default=0)

    def look(self, state, cam, s):
        out = {}
        only = s.get("only")
        for name, st in state.items():
            q = self.project(cam, (*st["pos"], self.floor(st["pos"]) + HEAD[st["pose"]]))
            seen = q is not None and name == cam["over"] or q is not None and abs(q[0]) < 1.12 and q[1] > -1.15 and q[1] < 2.5 and (not only or name in only)
            if not seen:
                out[name] = None
                continue
            to_cam = angle_to(st["pos"], cam["pos"])
            turn = diff(st["face"], to_cam)
            a = abs(turn)
            v = vec(st["face"])
            side = "右" if v[0] * cam["r"][0] + v[1] * cam["r"][1] > 0 else "左"
            facing = ("正面" if a <= 25 else f"斜侧面，露出大半张脸，脸朝{side}" if a < 75 else f"正侧面，露出半张脸，脸朝{side}" if a <= 105
                      else f"斜后侧，只露出一点侧脸，朝{side}" if a <= 145 else "背对镜头")
            rel = q[2] / cam["d"]
            layer = "主体" if name == cam["main"] else "前景" if rel < 0.75 else "后景" if rel > 1.35 else "中景"
            out[name] = {"x": q[0], "y": q[1], "dist": q[2], "layer": layer, "facing": facing, "turn": a,
                         "side": "左边" if q[0] < -0.18 else "右边" if q[0] > 0.18 else "中间", "dir": side}
        return out

    def check_frame(self, fr):
        s, tag = fr["shot"], f"镜头{fr['shot']['n']}"
        main = fr["cam"]["main"]
        view = fr["start"].get(main)
        ends = fr["end"].get(main)
        if main in fr["start"] and not view and not ends:
            self.issues.append(f"{tag} 主体{main}不在画面里：调整机位或 look")
        close = FRAME[s["size"]] < 1.6
        if view and close and view["turn"] > 112 and not s.get("back"):
            self.issues.append(f"{tag} 用{s['size']}拍{main}，拍到的却是后背：换机位；有意不给脸就写 \"back\": true")
        elif s.get("back"):
            why = f"（{s['back']}）" if isinstance(s["back"], str) else "（没写理由）"
            self.notes.append(f"{tag} 标了 back，有意不给脸{why}")
        alone = {k for k in fr["pos"] if fr["start"].get(k) or fr["end"].get(k)} == {main}
        side_on = [v for v in (view, ends) if v and 75 <= v["turn"] <= 105]
        if alone and side_on and FRAME[s["size"]] <= 1.05:
            if s.get("profile"):
                why = f"（{s['profile']}）" if isinstance(s["profile"], str) else "（没写理由）"
                self.notes.append(f"{tag} 标了 profile，有意用正侧面{why}")
            else:
                self.notes.append(f"{tag} 用{s['size']}单拍{main}，机位在正侧面，只看得到半张脸：要看清表情就换到斜侧面；有意为之就写 \"profile\": \"理由\"")
        if s.get("only"):
            hid = [k for k, v in self.look(fr["pos"], fr["cam"], {**s, "only": None}).items() if v and k not in s["only"]]
            if hid:
                self.notes.append(f"{tag} 用 only 排除了{'、'.join(hid)}，但按机位拍得到：挪机位或收紧景别，或确认画面里就是会带到")
        for name, st in {**fr["pos"]}.items():
            for o in self.set.values():
                if o.get("on") or o.get("stand") or o.get("z", 0) > 0.3 or o["size"][2] < 0.15:
                    continue
                for x in (st, fr["endpos"][name]):
                    p = x["pos"]
                    if x["pose"] not in ("坐", "躺") and abs(p[0] - o["pos"][0]) < o["size"][0] / 2 - 0.05 and abs(p[1] - o["pos"][1]) < o["size"][1] / 2 - 0.05:
                        self.issues.append(f"{tag} {name}站进了“{o['name']}”里：改位置或走位")
                        break
        for o in self.set.values():
            p = fr["cam"]["pos"]
            if o.get("z", 0) < fr["cam"]["h"] < o.get("z", 0) + o["size"][2] and abs(p[0] - o["pos"][0]) < o["size"][0] / 2 and abs(p[1] - o["pos"][1]) < o["size"][1] / 2:
                self.issues.append(f"{tag} 机位在“{o['name']}”里面：挪开机位")

    def across(self, cam, v):
        """平面图上的一个方向在画面里是朝左还是朝右；主要朝着纵深时返回 None。"""
        n = math.hypot(*v)
        k = (v[0] * cam["r"][0] + v[1] * cam["r"][1]) / n if n else 0
        return "右" if k > 0.3 else "左" if k < -0.3 else None

    def check_motion(self, a, b):
        """切镜处的运动：接没接住、实际方向变没变、画面方向反没反。"""
        if a is None or b["shot"].get("cut"):
            return
        t0, t1 = f"镜头{a['shot']['n']}", f"镜头{b['shot']['n']}"
        for k, pace in a["moving"].items():
            how = f"“{pace}”" if isinstance(pace, str) else "在运动"
            if k not in b["pos"]:
                continue
            if k not in b["moves"]:
                if b["start"].get(k):
                    self.issues.append(f"{t1} {k}在{t0}结尾还{how}，这一镜却停在原地：补 move_to 接着动，或让{k}在{t0}里先停下")
                continue
        for k, v1 in b["moves"].items():
            v0 = a["moves"].get(k)
            if not v0:
                continue
            turn = abs(diff(math.degrees(math.atan2(v1[0], v1[1])), math.degrees(math.atan2(v0[0], v0[1]))))
            if k in a["moving"] and turn > 60:
                self.notes.append(f"{t0} 到 {t1} {k}的实际行进方向变了 {turn:.0f} 度：画面里要看得到转向")
            d0, d1 = self.across(a["cam"], v0), self.across(b["cam"], v1)
            if d0 and d1 and d0 != d1:
                why = f"{k}自己转了向" if turn > 60 else "行进方向没变，是机位换到了另一侧"
                self.notes.append(f"{t0} 到 {t1} {k}在画面里从向{d0}变成向{d1}（{why}）：确认观众看得懂这个变化")

    def check_axis(self):
        last, order = {}, {}
        for fr in self.frames:
            s = fr["shot"]
            tag = f"镜头{s['n']}"
            seen = {k: v for k, v in fr["start"].items() if v}
            names = sorted(seen)
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    gap = seen[a]["x"] - seen[b]["x"]
                    if abs(gap) < 0.15:
                        continue
                    now = (a, b) if gap < 0 else (b, a)
                    old = order.get((a, b))
                    if old and old[0] != now and not s.get("cut"):
                        self.notes.append(f"{tag} 左右对调：镜头{old[1]} 是{old[0][0]}在左、{old[0][1]}在右，这一镜按机位算反过来。有意换边就在提示词里按新的左右写；不是有意的就把机位换回两人连线的同一侧")
                    order[(a, b)] = (now, s["n"])
            for k, v in seen.items():
                here = (v["dir"], round(fr["pos"][k]["face"]))
                old = last.get(k)
                if old and 30 < v["turn"] < 150 and old[2] and old[0] != here[0] and abs(diff(old[1], here[1])) < 30 and not s.get("cut"):
                    self.notes.append(f"{tag} {k}没转身，脸从朝{old[0]}变成朝{here[0]}：是机位换到了另一侧，确认是有意的")
                last[k] = (*here, 30 < v["turn"] < 150)
            for a in names:
                for b in names[names.index(a) + 1:]:
                    x, y = fr["end"].get(a), fr["end"].get(b)
                    if x and y and abs(x["x"] - y["x"]) > 0.15:
                        order[(a, b)] = ((a, b) if x["x"] < y["x"] else (b, a), s["n"])
            for k, v in fr["end"].items():
                if v:
                    last[k] = (v["dir"], round(fr["endpos"][k]["face"]), 30 < v["turn"] < 150)

    def sentence(self, fr, which="start"):
        seen = sorted(((v["x"], k, v) for k, v in fr[which].items() if v))
        dist = [v["dist"] for _, _, v in seen]
        parts = []
        for _, k, v in seen:
            far = ""
            if len(dist) > 1 and max(dist) - min(dist) > 0.6:
                far = "，离镜头最近" if v["dist"] == min(dist) else "，离镜头最远" if v["dist"] == max(dist) else ""
            parts.append(f"{v['side']}是{'主体' if v['layer'] == '主体' else ''}{k}，{v['facing']}{far}（{v['dist']:.1f} 米）")
        return "；".join(parts) or "画面里没有人物"

    def extent(self, cam, o):
        """布景的整个外形（长方体六个面）裁到画框里，返回看得见的范围 (x0, x1, y0, y1)，拍不到返回 None。"""
        if o.get("in") and o["in"] != cam.get("img"):
            return None
        (cx, cy), (w, d, h), z0 = o["pos"], o["size"], o.get("z", 0)
        pts = []
        for i in range(8):
            dx, dy = cx + (w / 2 if i & 1 else -w / 2) - cam["pos"][0], cy + (d / 2 if i & 2 else -d / 2) - cam["pos"][1]
            z = dx * cam["f"][0] + dy * cam["f"][1]
            pts.append((dx * cam["r"][0] + dy * cam["r"][1], z0 + (h if i & 4 else 0) - cam["h"] - (cam["aim"] - cam["h"]) / cam["d"] * z, z))
        ky = cam["H"] / 2 / cam["d"]
        kx = ky * self.aspect
        planes = [lambda p: p[2] - 0.12, lambda p: kx * p[2] - p[0], lambda p: kx * p[2] + p[0], lambda p: ky * p[2] - p[1], lambda p: ky * p[2] + p[1]]
        seen = []
        for face in ((0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)):
            poly = [pts[i] for i in face]
            for g in planes:
                new = []
                for a, b in zip(poly, poly[1:] + poly[:1]):
                    ga, gb = g(a), g(b)
                    if ga >= 0:
                        new.append(a)
                    if ga * gb < 0:
                        t = ga / (ga - gb)
                        new.append(tuple(a[k] + (b[k] - a[k]) * t for k in range(3)))
                poly = new
                if not poly:
                    break
            seen += [(p[0] / (kx * p[2]), p[1] / (ky * p[2])) for p in poly]
        if not seen:
            return None
        xs, ys = [p[0] for p in seen], [p[1] for p in seen]
        box = min(xs), max(xs), min(ys), max(ys)
        edge = max(map(abs, box)) > 0.999
        return None if edge and (box[1] - box[0] < 0.06 or box[3] - box[2] < 0.06) else box      # 只擦到一条边不算入画

    def hidden(self, cam, o):
        if o.get("in") and o["in"] != cam.get("img"):
            return "只在" + o["in"] + "里有，这一镜用的是" + str(cam.get("img"))
        (cx, cy), (w, d, _) = o["pos"], o["size"]
        z = [(cx + a * w / 2 - cam["pos"][0]) * cam["f"][0] + (cy + b * d / 2 - cam["pos"][1]) * cam["f"][1] for a in (-1, 1) for b in (-1, 1)]
        return "在镜头背后" if max(z) < 0.12 else "在画框外"

    def objects(self, fr):
        out = []
        for o in self.set.values():
            b = self.extent(fr["cam"], o)
            if not b:
                continue
            x, y = (b[0] + b[1]) / 2, (b[2] + b[3]) / 2
            side = "横跨左右" if b[0] < -0.5 and b[1] > 0.5 else "左边" if x < -0.18 else "右边" if x > 0.18 else "中间"
            v = "偏上" if y > 0.35 else "偏下" if y < -0.35 else "中部"
            c = fr["cam"]
            rel = ((o["pos"][0] - c["pos"][0]) * c["f"][0] + (o["pos"][1] - c["pos"][1]) * c["f"][1]) / c["d"]
            out.append(f"{o['name']}（{side}、{v}、{'近处' if rel < 0.75 else '远处' if rel > 1.35 else '和主体差不多远'}）")
        return "、".join(out) or "无"

    def view(self, cam):
        a = abs(math.degrees(math.atan2(cam["f"][0], cam["f"][1])))
        return ("正对场景：物体的左右和画面一致" if a <= 20 else "从对面往回拍：物体自己的左右和画面对不上，不写“某物的左侧”" if a >= 160
                else "侧拍或斜拍：物体的左右和画面对不上，不写“某物的左侧”")

    def off(self, fr, name):
        """画外的人在机位的哪一边。"""
        p, c = fr["pos"][name]["pos"], fr["cam"]
        return "右" if (p[0] - c["pos"][0]) * c["r"][0] + (p[1] - c["pos"][1]) * c["r"][1] > 0 else "左"

    def report(self):
        for fr in self.frames:
            s = fr["shot"]
            print(f"镜头{s['n']}｜{s['size']}｜{s.get('note', '')}")
            print("  机位：" + self.view(fr["cam"]))
            print("  开始：" + self.sentence(fr))
            if any({"move_to", "face_to", "pose_to"} & set(c) for c in s.get("people", {}).values()):
                print("  结束：" + self.sentence(fr, "end"))
            acts = [f"{k}：{fr['pos'][k]['act']}" + (f" → {fr['endpos'][k]['act']}" if fr["endpos"][k]["act"] != fr["pos"][k]["act"] else "")
                    for k, v in fr["start"].items() if v and (fr["pos"][k]["act"] or fr["endpos"][k]["act"])]
            if acts:
                print("  动作：" + "；".join(acts))
            print("  布景：" + self.objects(fr))
            if self.images:
                print("  场景图：" + (fr["cam"]["img"] if fr["cam"]["gap"] <= 75 or s.get("img") else f"没有哪张拍到这个方向（最接近 {fr['cam']['img']}，差 {fr['cam']['gap']:.0f} 度）：背景虚化或换角度，不编陈设"))
            flow = []
            for k, v in fr["moves"].items():
                d, a, b = self.across(fr["cam"], v), fr["start"].get(k), fr["end"].get(k)
                way = f"在画面里向{d}" if d else "朝纵深" + ("远处" if v[0] * fr["cam"]["f"][0] + v[1] * fr["cam"]["f"][1] > 0 else "近处")
                io = f"，开始时在画外，从{self.off(fr, k)}边进入" if b and not a else "，走出画面" if a and not b else "，全程在画外" if not a else ""
                on = fr["moving"].get(k)
                flow.append(f"{k}{way}{io}" + (f"，切镜时还在{on if isinstance(on, str) else '运动'}" if on else ""))
            if flow:
                print("  运动：" + "；".join(flow))

    def names_in(self, name, clause):
        """这一小句提到了 name，而不是名字里包含它的另一个人。"""
        for o in self.names:
            if o != name and name in o:
                clause = clause.replace(o, "")
        return name in clause

    def check_gaze(self, n, name, fr, clauses):
        """“看向右边画外”没写名字，按平面图里他面朝谁来核对方向。"""
        at, who = fr["endpos"][name].get("at") or fr["pos"][name].get("at"), None
        if not isinstance(at, str) or fr["pos"][name].get("at") != at:
            return                                      # 朝向是角度，或这一镜里转了头，不猜
        for c in clauses:
            who = next((o for o in self.names if self.names_in(o, c)), who)
            m = re.search(r"(?:看|望|盯)[^，]{0,4}([左右])边?画外", c)
            if not m or who not in (None, name):
                continue
            seen = self.extent(fr["cam"], self.set[at]) if at in self.set else fr["start"].get(at)
            pos = self.set[at]["pos"] if at in self.set else fr["pos"][at]["pos"]
            d = self.across(fr["cam"], [pos[i] - fr["pos"][name]["pos"][i] for i in (0, 1)])
            if not seen and d and d != m.group(1):
                self.notes.append(f"镜头{n} 提示词写{name}看向{m.group(1)}边画外，按机位{at}在{d}边：确认他看的是不是{at}")

    def check_prompt(self, text):
        part = text.split("【镜头脚本】")[-1].split("【保持一致】")[0]
        heads = list(re.finditer(r"^镜头\s*(\d+)\s*｜.*$", part, re.M))
        bodies = {int(h.group(1)): (h.group(0), re.sub(r"\{.*?\}", "", part[h.end(): n.start() if n else len(part)], flags=re.S))
                  for h, n in zip(heads, heads[1:] + [None])}
        if sorted(bodies) != sorted(f["shot"]["n"] for f in self.frames):
            self.issues.append(f"镜头数对不上：预演 {[f['shot']['n'] for f in self.frames]}，提示词 {sorted(bodies)}")
        told = {i: {int(x) for x in re.findall(r"\d+", ns)} for i, ns in re.findall(r"^(@图片\d+)用于镜头([\d、，,和 ]+)", text, re.M)}
        for i, ns in told.items():
            real = {f["shot"]["n"] for f in self.frames if f["cam"]["img"] == i and (f["cam"]["gap"] <= 75 or f["shot"].get("img"))}
            if i in self.images and ns != real:
                self.notes.append(f"{i} 提示词写用于镜头{'、'.join(map(str, sorted(ns)))}，按拍摄方向该是镜头{'、'.join(map(str, sorted(real))) or '（没有）'}")
        for fr in self.frames:
            s, n = fr["shot"], fr["shot"]["n"]
            if n not in bodies:
                continue
            head, body = bodies[n]
            clauses = re.split(r"[，。；：\n]", body)
            parts = re.split(r"[，。；：\n]", body)
            for o in self.set.values():
                words = [o["name"], *o.get("aka", [])]
                box = self.extent(fr["cam"], o)
                for c in parts:
                    if not any(shown(w, c) for w in words):
                        continue
                    if box is None:
                        self.issues.append(f"镜头{n} 提示词把{o['name']}写进了画面（“{c.strip()}”），按机位它{self.hidden(fr['cam'], o)}，拍不到：删掉，或改机位；人物要看它只写“看向某边画外”，不写名字")
                        break
                    word = next(w for w in words if w in c)
                    said = side_in(c, self.names, c.index(word))
                    if said and clash(said, box[0], box[1]):
                        self.issues.append(f"镜头{n} 提示词把{o['name']}写在{said}边，预演在{'右' if box[0] > 0 else '左'}边")
                        break
            for m in re.finditer(r"([左右])边?画外的?(" + "|".join(re.escape(x) for x in sorted([*self.names, *[w for o in self.set.values() for w in (o["name"], *o.get("aka", []))]], key=len, reverse=True)) + ")", body):
                o = next((o for o in self.set.values() if m.group(2) in (o["name"], *o.get("aka", []))), None)
                seen = self.extent(fr["cam"], o) if o else fr["start"].get(m.group(2))
                at = o["pos"] if o else fr["pos"].get(m.group(2), {}).get("pos")
                who = fr["pos"].get(fr["cam"]["main"])
                if seen:
                    self.issues.append(f"镜头{n} 提示词说{m.group(2)}在画外，按机位拍得到：写成画面里的东西，或改机位")
                elif at and who:
                    d = self.across(fr["cam"], (at[0] - who["pos"][0], at[1] - who["pos"][1]))
                    if d and d != m.group(1):
                        self.issues.append(f"镜头{n} 提示词说{m.group(2)}在{m.group(1)}边画外，按机位在{d}边")
            plain = re.sub(r"（[^）]*）", "", body)
            for name in self.names:
                m = re.search(re.escape(name) + r"[^。；，]{0,12}从([左右])[边侧][^。；，]{0,8}(?:进入?画面|入画|进来|进画面)", plain)
                if name in fr["pos"] and m:
                    if fr["start"].get(name):
                        self.issues.append(f"镜头{n} 提示词写{name}从{m.group(1)}边进入画面，按机位{name}这一镜开始时已经在画面里")
                    elif self.off(fr, name) != m.group(1):
                        self.issues.append(f"镜头{n} 提示词写{name}从{m.group(1)}边进入画面，按机位该从{self.off(fr, name)}边")
                elif s.get("only") != [] and name in fr["pos"] and not fr["start"].get(name) and fr["end"].get(name) and not re.search(r"进入?画面|入画|走进|跑进|冲进|进来", body):
                    self.notes.append(f"镜头{n} {name}开始时在画外、后来才入画，提示词没写从哪边进来")
            for name, v in ({} if s.get("only") == [] else fr["start"]).items():   # 物件镜头不核对人物站位
                if not v:
                    c = None if fr["end"].get(name) else next((c for c in parts if self.names_in(name, c) and not (OFFVOICE.search(c) and "画外" in body)), None)
                    if c:
                        self.issues.append(f"镜头{n} 按机位拍不到{name}，提示词写了“{c.strip()[:20]}”，会被画进来：看向他只写方向（“看向右边画外”），他的反应放进拍得到他的镜头")
                    continue
                self.check_gaze(n, name, fr, clauses)
                back = False
                for i, c in enumerate(clauses):
                    if name not in c:
                        continue
                    for j, e in enumerate(clauses[i:i + 5]):
                        if j and any(o in e for o in self.names if o != name):
                            break
                        if "背对镜头" in e:
                            back = True
                got = place_of(name, body, self.names)
                alone = sum(1 for x in fr["start"].values() if x) == 1
                if got is None:
                    if not (alone and (v["side"] == "中间" or re.search(r"占满|充满", body))):
                        self.issues.append(f"镜头{n} 提示词没写{name}在左边、右边还是中间（预演在{v['side']}）")
                elif clash(got, v["x"], v["x"]):
                    self.issues.append(f"镜头{n} 提示词把{name}写在{'中间偏' + got[1] if len(got) > 1 else got + ('间' if got == '中' else '边')}，预演在{v['side']}")
                turned = {x["dir"] for x in (v, fr["end"].get(name)) if x and 25 < x["turn"] < 146}
                if turned and v["turn"] > 25 and name != fr["cam"]["over"]:
                    said = None
                    for i, c in enumerate(clauses):
                        if name in c and said is None:
                            for j, e in enumerate(clauses[i:i + 5]):
                                if j and any(o in e for o in self.names if o != name):
                                    break
                                m = re.search(r"朝(?:向|着)?(?:画面)?([左右])(?![手脚肩臂腿])", e)
                                if m:
                                    said = m.group(1)
                                    break
                    if said and said not in turned:
                        self.issues.append(f"镜头{n} 提示词写{name}脸朝{said}，预演是朝{v['dir']}")
                act = fr["pos"][name]["act"]
                if act and name != fr["cam"]["over"] and fr is not self.frames[0] and FRAME[s["size"]] > 0.5:
                    grams = {act[i:i + 2] for i in range(len(act) - 1)}
                    if sum(g in body for g in grams) < len(grams) * 0.4:
                        self.notes.append(f"镜头{n} 好像没接住{name}的动作：这一镜开始时他应该“{act}”（按字面比对，换了说法就不用改）")
                if v["turn"] > 112 and not back:
                    self.issues.append(f"镜头{n} {name}{v['facing']}，提示词没写")
                if v["turn"] < 65 and back and fr["end"].get(name) and fr["end"][name]["turn"] < 112:
                    self.issues.append(f"镜头{n} 提示词写{name}背对镜头，预演是{v['facing']}")


def cam_of(plan, n):
    """第 n 镜的机位，给 deliver.py 核对上一段末镜和这一段首镜用。"""
    p = Plan(plan)
    for fr in p.frames:
        if fr["shot"]["n"] == n:
            c = fr["cam"]
            return {"pos": [round(x, 2) for x in c["pos"]], "dir": [round(x, 3) for x in c["f"]], "main": c["main"], "set": sorted(p.set)}
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("--prompt")
    a = ap.parse_args()
    p = Plan(json.load(open(a.plan, encoding="utf-8")))
    p.report()
    if a.prompt:
        p.check_prompt(open(a.prompt, encoding="utf-8").read())
    print()
    for x in dict.fromkeys(p.issues):
        print("[对不上]", x)
    for x in dict.fromkeys(p.notes):
        print("[请确认]", x)
    if not p.issues:
        print("预演通过：各镜头的位置、朝向、道具和动作对得上" + ("，还有上面几条要确认" if p.notes else ""))
    return 1 if p.issues else 0


if __name__ == "__main__":
    sys.exit(main())
