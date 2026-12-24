#!/usr/bin/env python3
"""分镜预演：按俯视平面图和机位，算出每一镜里谁在画面左 / 右、前景 / 后景、朝向哪边，
检查镜头之间对不对得上，并可画出铅笔素描风格的分镜草图。只用标准库。

用法：
  python3 previz.py plan.json                        # 逐镜报告 + 连贯检查
  python3 previz.py plan.json --prompt prompt.txt    # 再核对提示词里写的位置和朝向
  python3 previz.py plan.json --sketch 分镜草图      # 画草图，得到 分镜草图.svg；本机有 Chrome 时另出 .png

plan.json（单位米；x 向画面右为正，y 向画面深处为正；face：0 面向默认机位，90 朝画面右，180 背对，-90 朝画面左）：
{
  "title": "", "aspect": "16:9",
  "set": [{"name": "沙发", "pos": [-1, 3], "size": [2, 0.9, 0.8]}],      # size = 宽、深、高；z 可选，离地高度
  "shots": [
    {"n": 1, "size": "全景", "main": "甲",                                # main = 这一镜的主体
     "cam": {"pos": [0, -3], "height": 1.4, "look": [0, 2], "move": "固定"},
     "people": {"甲": {"pos": [-1, 3], "face": "乙", "pose": "坐", "hold": "杯子", "act": "双手捧着杯子"}},
     "note": "这一镜发生什么"}
  ]
}
机位也可以写成：
  {"ots": "甲", "on": "乙", "side": "L"}          越过甲自己的左 / 右肩拍乙（dist、shoulder 可选）
  {"on": "乙", "angle": -20, "dist": 1.6}          从乙的脸前方偏转 angle 度拍乙（0 = 正面，180 = 背后）
人物状态自动从上一镜结尾继承，只写变化：
  act = 此刻的姿势和手上动作，如 "双手捧着杯子"；
  move_to / face_to / pose_to / hold_to / act_to 是这一镜里发生的变化，结束值带到下一镜；
  直接改 pos / face / pose / hold / act 而上一镜没有对应的变化，会被报成“对不上”；时间跳过了就在这一镜写 "cut": true。
  "out": true 表示离场。hair 写 "长" 时草图画长发，默认短发。face 可写角度、人名或布景名。pose：站 坐 跪 蹲 躺 俯身。
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from html import escape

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


class Plan:
    def __init__(self, data):
        self.d = data
        w, h = (float(x) for x in data.get("aspect", "16:9").split(":"))
        self.aspect = w / h
        self.set = {o["name"]: o for o in data.get("set", [])}
        self.names, self.issues, self.frames = [], [], []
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
                if "hair" in c:
                    cur["hair"] = c["hair"]
                state[name] = cur
            for name, c in changes.items():
                old = before.get(name)
                if "face" in c:
                    f = self.facing(c["face"], state[name]["pos"], state)
                    if old and not cut and abs(diff(f, old["face"])) > 45:
                        self.issues.append(f"{tag} {name}的朝向和上一镜结尾差 {abs(diff(f, old['face'])):.0f} 度：上一镜补转身（face_to），或改回原朝向")
                    state[name]["face"] = f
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
                        st["face"] = angle_to(src, st["pos"])
            for name, c in changes.items():
                if "face_to" in c:
                    state[name]["face"] = self.facing(c["face_to"], state[name]["pos"], state)
            end = {k: dict(v) for k, v in state.items()}
            cam = self.camera(s, start)
            fr = {"shot": s, "cam": cam, "start": self.look(start, cam, s), "end": self.look(end, cam, s), "pos": start, "endpos": end}
            self.check_frame(fr)
            self.frames.append(fr)
            for name, c in changes.items():
                if c.get("out"):
                    state.pop(name)
            before = {k: dict(v) for k, v in state.items()}
        self.check_axis()

    def camera(self, s, state):
        c, size = s["cam"], FRAME[s["size"]]
        main = s.get("main") or c.get("on") or next(iter(s.get("people") or state), None)
        if "ots" in c:
            a, b = state[c["ots"]], state[c["on"]]
            f = vec(angle_to(a["pos"], b["pos"]))
            right = (f[1], -f[0])                    # 人物自己的右手方向
            sign = 1 if c.get("side", "R").upper() == "R" else -1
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
        head = HEAD[state[main]["pose"]] if main in state else 1.0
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

    def look(self, state, cam, s):
        out = {}
        only = s.get("only")
        for name, st in state.items():
            q = self.project(cam, (*st["pos"], HEAD[st["pose"]]))
            seen = q is not None and name == cam["over"] or q is not None and abs(q[0]) < 1.12 and q[1] > -1.15 and q[1] < 2.5 and (not only or name in only)
            if not seen:
                out[name] = None
                continue
            to_cam = angle_to(st["pos"], cam["pos"])
            turn = diff(st["face"], to_cam)
            a = abs(turn)
            v = vec(st["face"])
            side = "画面右侧" if v[0] * cam["r"][0] + v[1] * cam["r"][1] > 0 else "画面左侧"
            facing = ("面向镜头" if a <= 25 else "微侧身面向镜头，脸朝" + side if a <= 65 else "侧对镜头，脸朝" + side if a <= 112
                      else "侧背对镜头，朝向" + side if a <= 145 else "背对镜头")
            rel = q[2] / cam["d"]
            layer = "主体" if name == cam["main"] else "前景" if rel < 0.75 else "后景" if rel > 1.35 else "中景"
            out[name] = {"x": q[0], "y": q[1], "dist": q[2], "layer": layer, "facing": facing, "turn": a,
                         "side": "左侧" if q[0] < -0.18 else "右侧" if q[0] > 0.18 else "中央", "dir": side}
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
        for name, st in {**fr["pos"]}.items():
            for o in self.set.values():
                if o.get("on") or o.get("z", 0) > 0.3 or o["size"][2] < 0.15 or st["pose"] in ("坐", "躺"):
                    continue
                for p in (st["pos"], fr["endpos"][name]["pos"]):
                    if abs(p[0] - o["pos"][0]) < o["size"][0] / 2 - 0.05 and abs(p[1] - o["pos"][1]) < o["size"][1] / 2 - 0.05:
                        self.issues.append(f"{tag} {name}站进了“{o['name']}”里：改位置或走位")
                        break
        for o in self.set.values():
            p = fr["cam"]["pos"]
            if o.get("z", 0) < fr["cam"]["h"] < o.get("z", 0) + o["size"][2] and abs(p[0] - o["pos"][0]) < o["size"][0] / 2 and abs(p[1] - o["pos"][1]) < o["size"][1] / 2:
                self.issues.append(f"{tag} 机位在“{o['name']}”里面：挪开机位")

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
                    if old and old[0] != now and not s.get("axis"):
                        self.issues.append(f"{tag} 左右对调：镜头{old[1]} 是{old[0][0]}在左、{old[0][1]}在右，这一镜反了。换到轴线同侧；有意越轴就写 \"axis\": true 并在提示词里重写左右")
                    order[(a, b)] = (now, s["n"])
            for k, v in seen.items():
                here = (v["dir"], round(fr["pos"][k]["face"]))
                old = last.get(k)
                if old and 30 < v["turn"] < 150 and old[2] and old[0] != here[0] and abs(diff(old[1], here[1])) < 30 and not s.get("axis"):
                    self.issues.append(f"{tag} {k}没转身，脸却从朝{old[0]}变成朝{here[0]}：机位越轴了")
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
        parts = []
        for _, k, v in seen:
            pl = "主体" if v["layer"] == "主体" else v["layer"]
            parts.append(f"画面{v['side']}{'' if pl == '主体' else pl}是{'主体' if pl == '主体' else ''}{k}，{v['facing']}，离镜头约 {v['dist']:.1f} 米")
        return "；".join(parts) or "画面里没有人物"

    def objects(self, fr):
        out = []
        for o in self.set.values():
            z = o.get("z", 0) + o["size"][2] / 2
            q = self.project(fr["cam"], (*o["pos"], z))
            if q and abs(q[0]) < 1 and abs(q[1]) < 1:
                rel = q[2] / fr["cam"]["d"]
                v = "上方" if q[1] > 0.35 else "下方" if q[1] < -0.35 else "中部"
                out.append(f"{o['name']}（{'左' if q[0] < -0.18 else '右' if q[0] > 0.18 else '中'}、{v}、{'前景' if rel < 0.75 else '后景' if rel > 1.35 else '中景'}）")
        return "、".join(out)

    def report(self):
        for fr in self.frames:
            s = fr["shot"]
            print(f"镜头{s['n']}｜{s['size']}｜{s.get('note', '')}")
            print("  开始：" + self.sentence(fr))
            if any({"move_to", "face_to", "pose_to"} & set(c) for c in s.get("people", {}).values()):
                print("  结束：" + self.sentence(fr, "end"))
            acts = [f"{k}：{fr['pos'][k]['act']}" + (f" → {fr['endpos'][k]['act']}" if fr["endpos"][k]["act"] != fr["pos"][k]["act"] else "")
                    for k, v in fr["start"].items() if v and (fr["pos"][k]["act"] or fr["endpos"][k]["act"])]
            if acts:
                print("  动作：" + "；".join(acts))
            objs = self.objects(fr)
            if objs:
                print("  布景：" + objs)

    def check_prompt(self, text):
        part = text.split("【镜头脚本】")[-1].split("【保持一致】")[0]
        heads = list(re.finditer(r"^镜头\s*(\d+)\s*｜.*$", part, re.M))
        bodies = {int(h.group(1)): (h.group(0), re.sub(r"\{.*?\}", "", part[h.end(): n.start() if n else len(part)], flags=re.S))
                  for h, n in zip(heads, heads[1:] + [None])}
        if sorted(bodies) != sorted(f["shot"]["n"] for f in self.frames):
            self.issues.append(f"镜头数对不上：预演 {[f['shot']['n'] for f in self.frames]}，提示词 {sorted(bodies)}")
        for fr in self.frames:
            s, n = fr["shot"], fr["shot"]["n"]
            if n not in bodies:
                continue
            head, body = bodies[n]
            clauses = re.split(r"[，。；：\n]", body)
            for name, v in fr["start"].items():
                if not v:
                    continue
                where, back = None, False
                for i, c in enumerate(clauses):
                    if name not in c:
                        continue
                    for j, e in enumerate(clauses[i:i + 5]):
                        if j and any(o in e for o in self.names if o != name):
                            break
                        m = re.search(r"(?<!朝)(?<!向)(?<!到)画面(左|右|中央|正中)", e)
                        if m and where is None:
                            where = m.group(1)
                        if "背对镜头" in e:
                            back = True
                want = {"左侧": "左", "右侧": "右", "中央": "中央"}[v["side"]]
                got = "中央" if where in ("中央", "正中") else where
                if got is None:
                    self.issues.append(f"镜头{n} 提示词没写{name}在画面哪里（预演在{v['side']}，{v['layer']}）")
                elif got != want and {got, want} == {"左", "右"}:
                    self.issues.append(f"镜头{n} 提示词把{name}写在画面{got}，预演在{v['side']}")
                act = fr["pos"][name]["act"]
                if act and name != fr["cam"]["over"] and fr is not self.frames[0] and FRAME[s["size"]] > 0.5:
                    grams = {act[i:i + 2] for i in range(len(act) - 1)}
                    if sum(g in body for g in grams) < len(grams) * 0.4:
                        self.issues.append(f"镜头{n} 没接住{name}的动作：这一镜开始时他应该“{act}”")
                if v["turn"] > 112 and not back:
                    self.issues.append(f"镜头{n} {name}{v['facing']}，提示词没写")
                if v["turn"] < 65 and back and fr["end"].get(name) and fr["end"][name]["turn"] < 112:
                    self.issues.append(f"镜头{n} 提示词写{name}背对镜头，预演是{v['facing']}")

    # ---------- 草图（铅笔素描） ----------
    def tone(self, name):
        return f"url(#h{self.names.index(name) % 4})"

    def hand(self, act, side, neck, hip):
        """按 act 里的字决定这只手放哪，返回 [肘, 手]（左右、高、前后），没写就自然下垂。"""
        me = "左" if side < 0 else "右"
        text = "，".join(c for c in re.split(r"[，、；。]", act or "") if me + "手" in c or me + "臂" in c or re.search(r"双手|两手|双臂|抱臂", c))
        s, n, f = side, neck[1], neck[2]
        if re.search(r"抱臂|抱在胸|环抱", text):
            return [(s * .25, n - .26, f + .1), (-s * .1, n - .22, f + .2)]
        if re.search(r"口袋|插兜|叉腰", text):
            return [(s * .31, n - .27, f - .06), (s * .19, hip[1] + .06, hip[2] + .07)]
        if re.search(r"举|抬|捂|擦|扬", text):
            return [(s * .27, n - .16, f + .2), (s * .17, n + .1, f + .32)]
        if re.search(r"捧|端|攥|握紧|握着|合|拿|提着", text) and not re.search(r"提着", text):
            return [(s * .25, n - .27, f + .06), (s * .06, n - .24, f + .3)]
        if re.search(r"搭|按|扶|伸|推|递|指|撑|抓|扣|握住|拉", text):
            return [(s * .24, n - .2, f + .18), (s * .15, n - .2, f + .46)]
        return None

    def limb(self, pts, w, tone):
        d = "M" + " L".join("%.1f %.1f" % p for p in pts)
        base = f'fill="none" stroke-linecap="round" stroke-linejoin="round" d="{d}"'
        line = max(1.5, min(3, w * .06))
        out = f'<path {base} stroke="#3b3b3b" stroke-width="{w + line:.1f}"/><path {base} stroke="#fbfaf6" stroke-width="{max(1, w - line):.1f}"/>'
        return out + (f'<path {base} stroke="{tone}" stroke-width="{max(1, w - line):.1f}"/>' if tone else "")

    def mane(self, cx, cy, m):
        """长发：垂到肩下的一片。正面时画在脖子和身体后面，背面时画在最上面。"""
        h = m * 1.32
        p = (f'M {cx - m * 1.05:.1f} {cy - h * .3:.1f} C {cx - m * 1.45:.1f} {cy + h * .5:.1f} {cx - m * 1.25:.1f} {cy + h * 1.2:.1f} {cx - m * 1.4:.1f} {cy + h * 1.9:.1f} '
             f'Q {cx - m * .7:.1f} {cy + h * 2.15:.1f} {cx:.1f} {cy + h * 2:.1f} Q {cx + m * .7:.1f} {cy + h * 2.15:.1f} {cx + m * 1.4:.1f} {cy + h * 1.9:.1f} '
             f'C {cx + m * 1.25:.1f} {cy + h * 1.2:.1f} {cx + m * 1.45:.1f} {cy + h * .5:.1f} {cx + m * 1.05:.1f} {cy - h * .3:.1f} Z')
        return f'<path d="{p}" fill="#fbfaf6" stroke="#333" stroke-width="1.6"/><path d="{p}" fill="url(#hair)"/>'

    def head(self, cx, cy, m, face, back, long=False):
        """m = 头宽的一半；face = 脸朝画面右为正（-1 到 1）。"""
        h, g = m * 1.32, []
        if long:
            g.append(self.mane(cx, cy, m))
        if back:
            g.append(f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{m * 1.04:.1f}" ry="{h * 1.02:.1f}" fill="#fbfaf6" stroke="#333" stroke-width="1.8"/>'
                     f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{m:.1f}" ry="{h:.1f}" fill="url(#hair)"/>')
            for k in range(-4, 5):
                x = cx + k * m * .22
                g.append(f'<path d="M {cx + k * m * .06:.1f} {cy - h * .92:.1f} Q {x + k * m * .06:.1f} {cy - h * .3:.1f} {x * .98 + cx * .02:.1f} {cy + h * (1.95 if long else .86 - abs(k) * .1):.1f}" fill="none" stroke="#3a3a3a" stroke-width="1.1"/>')
            return "".join(g)
        o = face * m
        jaw = cx + o * .22
        g.append(f'<path d="M {cx - m:.1f} {cy - h * .15:.1f} C {cx - m:.1f} {cy - h * 1.15:.1f} {cx + m:.1f} {cy - h * 1.15:.1f} {cx + m:.1f} {cy - h * .15:.1f} '
                 f'C {cx + m * .98:.1f} {cy + h * .5:.1f} {jaw + m * .5:.1f} {cy + h * .98:.1f} {jaw:.1f} {cy + h:.1f} C {jaw - m * .5:.1f} {cy + h * .98:.1f} {cx - m * .98:.1f} {cy + h * .5:.1f} {cx - m:.1f} {cy - h * .15:.1f} Z" '
                 'fill="#fdfcf9" stroke="#333" stroke-width="1.8"/>')
        mid = cx + o * .62
        # 构造线：脸的中线和眼线
        g.append(f'<path d="M {cx + o * .2:.1f} {cy - h * .9:.1f} Q {mid + o * .25:.1f} {cy:.1f} {jaw:.1f} {cy + h * .98:.1f} M {cx - m * .96:.1f} {cy:.1f} Q {cx:.1f} {cy + m * .14:.1f} {cx + m * .96:.1f} {cy:.1f}" fill="none" stroke="#999" stroke-width=".8" opacity=".6"/>')
        # 背光一侧的脸颊排线
        sd = -1 if face >= 0 else 1
        g.append(f'<path d="M {cx + sd * m * .97:.1f} {cy - h * .1:.1f} C {cx + sd * m * .95:.1f} {cy + h * .5:.1f} {jaw + sd * m * .5:.1f} {cy + h * .95:.1f} {jaw:.1f} {cy + h * .98:.1f} C {jaw + sd * m * .35:.1f} {cy + h * .6:.1f} {cx + sd * m * .55:.1f} {cy + h * .4:.1f} {cx + sd * m * .97:.1f} {cy - h * .1:.1f} Z" fill="url(#h0)"/>')
        squeeze = max(.3, 1 - abs(face) * .62)
        for e in (-1, 1):
            if abs(face) > .8 and e * face < 0:
                continue
            ex, w = mid + e * m * .42 * squeeze, m * .2 * squeeze
            if abs(ex - cx) > m * .93:
                continue
            g.append(f'<path d="M {ex - w:.1f} {cy + m * .06:.1f} Q {ex:.1f} {cy - m * .1:.1f} {ex + w:.1f} {cy + m * .06:.1f}" fill="none" stroke="#222" stroke-width="{max(1.1, m * .045):.1f}"/>'
                     f'<circle cx="{ex + o * .05:.1f}" cy="{cy + m * .05:.1f}" r="{m * .075:.1f}" fill="#2a2a2a"/>'
                     f'<path d="M {ex - w * 1.2:.1f} {cy - m * .22:.1f} Q {ex:.1f} {cy - m * .34:.1f} {ex + w * 1.2:.1f} {cy - m * .24:.1f}" fill="none" stroke="#3a3a3a" stroke-width="{max(1, m * .05):.1f}"/>')
        s = 1 if face >= 0 else -1
        nx = mid + o * .2
        g.append(f'<path d="M {mid + s * m * .04:.1f} {cy + m * .05:.1f} L {nx + s * m * .14:.1f} {cy + m * .48:.1f} Q {nx + s * m * .04:.1f} {cy + m * .56:.1f} {nx - s * m * .06:.1f} {cy + m * .5:.1f}" fill="none" stroke="#444" stroke-width="1.2"/>')
        mx = cx + o * .52
        g.append(f'<path d="M {mx - m * .24 * squeeze:.1f} {cy + m * .8:.1f} Q {mx:.1f} {cy + m * .86:.1f} {mx + m * .24 * squeeze:.1f} {cy + m * .8:.1f} M {mx - m * .1 * squeeze:.1f} {cy + m * .94:.1f} L {mx + m * .1 * squeeze:.1f} {cy + m * .94:.1f}" fill="none" stroke="#333" stroke-width="1.2"/>')
        # 头发：外轮廓 + 顺着发丝的线
        part = cx + o * .45 - (m * .25 if face >= 0 else -m * .25)
        hair = (f'M {cx - m * 1.06:.1f} {cy + h * .16:.1f} C {cx - m * 1.35:.1f} {cy - h * 1.4:.1f} {cx + m * 1.35:.1f} {cy - h * 1.4:.1f} {cx + m * 1.06:.1f} {cy + h * .16:.1f} '
                f'Q {cx + m * 1.0:.1f} {cy - h * .22:.1f} {cx + m * .8:.1f} {cy - h * .34:.1f} Q {cx + m * .45:.1f} {cy - h * .42:.1f} {part:.1f} {cy - h * .74:.1f} '
                f'Q {cx - m * .35:.1f} {cy - h * .4:.1f} {cx - m * .8:.1f} {cy - h * .3:.1f} Q {cx - m * 1.0:.1f} {cy - h * .2:.1f} {cx - m * 1.06:.1f} {cy + h * .16:.1f} Z')
        g.append(f'<path d="{hair}" fill="#fbfaf6" stroke="#333" stroke-width="1.6"/><path d="{hair}" fill="url(#hair)"/>')
        for k in (-.75, -.45, -.15, .2, .5, .8):       # 发丝
            g.append(f'<path d="M {part:.1f} {cy - h * .78:.1f} Q {part + k * m * .6:.1f} {cy - h * 1.05:.1f} {cx + k * m * 1.2:.1f} {cy - h * .42:.1f}" fill="none" stroke="#2f2f2f" stroke-width="1.1"/>')
        return "".join(g)

    def figure(self, cam, st, tone, sx, op):
        v = vec(st["face"])
        r = (v[1], -v[0])                               # 人物自己的右手方向

        def at(side, up, fwd):
            return (st["pos"][0] + r[0] * side + v[0] * fwd, st["pos"][1] + r[1] * side + v[1] * fwd, up)
        pose, act = st["pose"], st.get("act", "")
        bones = {
            "站": ((0, .92, 0), (0, 1.38, 0), [(.09, .9, 0), (.11, .48, .03), (.12, .05, 0), (.13, .03, .16)]),
            "俯身": ((0, .9, -.1), (0, 1.12, .3), [(.09, .88, -.1), (.11, .48, .02), (.12, .05, 0), (.13, .03, .16)]),
            "坐": ((0, .5, 0), (0, .96, 0), [(.1, .5, 0), (.12, .5, .42), (.12, .06, .4), (.13, .03, .56)]),
            "跪": ((0, .5, 0), (0, .95, 0), [(.1, .5, 0), (.12, .06, .15), (.12, .06, -.3)]),
            "蹲": ((0, .35, -.1), (0, .75, .08), [(.1, .35, -.1), (.16, .5, .28), (.14, .06, .08), (.15, .03, .22)]),
            "躺": ((0, .15, 0), (0, .15, -.5), [(.1, .15, 0), (.11, .15, .4), (.11, .12, .85)]),
        }
        hip, neck, leg = bones[pose]
        lean = .1 if "前倾" in act and pose in ("站", "坐") else 0
        neck = (0, neck[1] - lean * .25, neck[2] + lean)
        hu, hf = HEAD[pose] - lean * .3, {"俯身": .4, "蹲": .12, "躺": -.75}.get(pose, lean * 1.35)
        unit = sx((0, 0))[1]
        parts = []

        def chain(pts, w, t):
            q = [self.project(cam, at(*p)) for p in pts]
            if all(q):
                scale = sum(p[3] for p in q) / len(q)
                parts.append((sum(p[2] for p in q) / len(q), self.limb([sx(p) for p in q], w * scale * unit, t)))
        for s in (-1, 1):
            chain([(s * a, b, c) for a, b, c in leg], .13, "url(#h2)")
            arm = self.hand(act, s, neck, hip)
            if not arm:
                arm = ([(s * .22, .72, .08), (s * .13, .6, .3)] if pose == "坐" else [(s * .27, .15, -.25), (s * .25, .12, .02)] if pose == "躺"
                       else [(s * .24, neck[1] - .3, neck[2] - .02), (s * .22, neck[1] - .55, neck[2] + .08)])
            chain([(s * .18, neck[1] - .05, neck[2])] + arm, .085, tone)
            h = self.project(cam, at(*arm[1]))
            if h:
                x, y = sx(h)
                rad = .05 * h[3] * unit
                parts.append((h[2] - .02, f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="{rad:.1f}" ry="{rad * 1.15:.1f}" fill="#fdfcf9" stroke="#333" stroke-width="1.5"/>'))
        waist = [(hip[i] * .55 + neck[i] * .45) for i in range(3)]
        body = [(-.12, hip[1], hip[2]), (.12, hip[1], hip[2]), (.105, waist[1], waist[2]), (.17, neck[1] - .03, neck[2]), (.05, neck[1] + .03, neck[2]),
                (-.05, neck[1] + .03, neck[2]), (-.17, neck[1] - .03, neck[2]), (-.105, waist[1], waist[2])]
        q = [self.project(cam, at(*p)) for p in body]
        hq, nq = self.project(cam, at(0, hu, hf)), self.project(cam, at(0, neck[1], neck[2]))
        if all(q) and hq and nq:
            p = " ".join("%.1f,%.1f" % sx(k) for k in q)
            w = .13 * q[0][3] * unit
            j = 'stroke-linejoin="round"'
            depth = sum(k[2] for k in q) / len(q)
            parts.append((depth, f'<polygon points="{p}" fill="#3b3b3b" stroke="#3b3b3b" stroke-width="{w + 3:.1f}" {j}/><polygon points="{p}" fill="#fbfaf6" stroke="#fbfaf6" stroke-width="{max(1, w - 1):.1f}" {j}/>'
                                 f'<polygon points="{p}" fill="{tone}" stroke="{tone}" stroke-width="{max(1, w - 1):.1f}" {j}/>'))
            (cx, cy), (ax, ay) = sx(hq), sx(nq)
            m = .1 * hq[3] * unit
            side = v[0] * cam["r"][0] + v[1] * cam["r"][1]
            back = abs(diff(st["face"], angle_to(st["pos"], cam["pos"]))) > 112
            near = min(hq[2], depth)
            parts.append((near - .01 if not back else depth + .01, self.limb([(cx, cy + m * .6), (ax, ay)], m * .95, None)))
            parts.append((near - .03, self.head(cx, cy, m, side, back, back and st.get("hair") == "长")))
            if not back and st.get("hair") == "长":
                parts.append((depth + .5, self.mane(cx, cy, m)))
        g = "".join(p for _, p in sorted(parts, key=lambda t: -t[0]))
        return f'<g opacity="{op}">{g}</g>'

    def svg_panel(self, fr, W, H):
        cam, out = fr["cam"], []

        def sx(q):
            return W / 2 + q[0] * W / 2, H / 2 - q[1] * H / 2

        items, tags, lines = [], [], []
        for o in self.set.values():
            w, d, h = (v / 2 for v in o["size"])
            z0, (x, y) = o.get("z", 0), o["pos"]
            a = math.radians(o.get("rot", 0))
            base = [(x + p * math.cos(a) - q * math.sin(a), y + p * math.sin(a) + q * math.cos(a)) for p, q in ((-w, -d), (w, -d), (w, d), (-w, d))]
            low, top = [(*b, z0) for b in base], [(*b, z0 + 2 * h) for b in base]
            faces = [([low[i], low[(i + 1) % 4], top[(i + 1) % 4], top[i]], i % 2) for i in range(4)] + [(top, 0)]
            shapes = []
            for fc, dark in faces:
                pts = [self.project(cam, p) for p in self.clip(cam, fc)]
                if len(pts) >= 3 and all(pts):
                    shapes.append((sum(p[2] for p in pts) / len(pts), " ".join("%.1f,%.1f" % sx(p) for p in pts), dark))
            if not shapes:
                continue
            shapes.sort(reverse=True)
            g = "".join(f'<polygon points="{p}" fill="#faf8f3" stroke="#555" stroke-width="1.5" stroke-linejoin="round"/>'
                        f'<polygon points="{p}" fill="url(#{"h1" if dark else "wash"})" stroke="#777" stroke-width=".7" transform="translate(1.2 -.9)"/>' for _, p, dark in shapes)
            c = self.project(cam, (x, y, z0 + 2 * h))
            if c and abs(c[0]) < 0.95 and abs(c[1]) < 0.95:
                p, q = sx(c)
                tags.append((p, q - 5, o["name"], 12, "#666"))
            items.append((min(s[0] for s in shapes) if c is None else c[2], g))
        for name in fr["pos"]:
            v, w = fr["start"].get(name), fr["end"].get(name)
            st, en, tone = fr["pos"][name], fr["endpos"][name], self.tone(name)
            if v and name == cam["over"]:            # 过肩的前景：按画面惯例画在边缘，不按真实透视放大
                e = 1 if v["x"] > 0 else -1
                cx, u, cy = W / 2 + e * W * .4, min(W, H * 1.4), H * .45
                y = cy + u * .16
                p = (f'M {cx - e * u * .23:.0f} {H + 20} L {cx - e * u * .22:.0f} {y + u * .16:.0f} C {cx - e * u * .2:.0f} {y + u * .06:.0f} {cx - e * u * .13:.0f} {y + u * .03:.0f} {cx - e * u * .045:.0f} {y:.0f} '
                     f'L {cx - e * u * .04:.0f} {cy + u * .1:.0f} L {cx + e * u * .04:.0f} {cy + u * .1:.0f} L {cx + e * W * .3:.0f} {y + u * .05:.0f} L {cx + e * W * .3:.0f} {H + 20} Z')
                items.append((0, f'<path d="{p}" fill="#fbfaf6" stroke="#333" stroke-width="2.2"/><path d="{p}" fill="{tone}"/>' + self.head(cx, cy, u * .1, 0, True, st.get("hair") == "长")))
                tags.append((cx, cy - u * .15 - 6, name + "（背）", 14, "#222"))
                continue
            if not v and not w:
                continue
            here = st if v else en
            items.append(((v or w)["dist"], self.figure(cam, here, tone, sx, 1)))
            q = self.project(cam, (*here["pos"], HEAD[here["pose"]] + 0.21))
            if q:
                p = sx(q)
                tags.append((p[0], p[1], name, 14, "#222"))
            if v and w and math.dist(st["pos"], en["pos"]) > 0.3:
                items.append((w["dist"], self.figure(cam, en, tone, sx, 0.32)))
                p, q = self.project(cam, (*st["pos"], 0.9)), self.project(cam, (*en["pos"], 0.9))
                (a, b), (c, d) = sx(p), sx(q)
                mx, my = (a + c) / 2, (b + d) / 2 - 14
                lines.append(f'<path d="M {a:.0f} {b:.0f} Q {mx:.0f} {my:.0f} {c:.0f} {d:.0f}" fill="none" stroke="#fbfaf6" stroke-width="7"/>'
                             f'<path d="M {a:.0f} {b:.0f} Q {mx:.0f} {my:.0f} {c:.0f} {d:.0f}" fill="none" stroke="#1f1f1f" stroke-width="2.6" stroke-dasharray="9 5" marker-end="url(#ar)"/>')
        out = [g for _, g in sorted(items, key=lambda t: -t[0])] + lines
        text = "".join(f'<text x="{min(max(a, 7 * len(t) + 6), W - 7 * len(t) - 6):.0f}" y="{min(max(b, 18), H - 8):.0f}" font-size="{z}" fill="{c}" text-anchor="middle" stroke="#fbfaf6" stroke-width="4" paint-order="stroke">{escape(t)}</text>'
                       for a, b, t, z, c in tags)
        return f'<g filter="url(#pencil)">{"".join(out)}</g>{text}'

    def clip(self, cam, pts, near=0.15):
        def z(p):
            return (p[0] - cam["pos"][0]) * cam["f"][0] + (p[1] - cam["pos"][1]) * cam["f"][1] - near
        out = []
        for p, q in zip(pts, pts[1:] + pts[:1]):
            a, b = z(p), z(q)
            if a >= 0:
                out.append(p)
            if (a >= 0) != (b >= 0):
                t = a / (a - b)
                out.append(tuple(p[i] + (q[i] - p[i]) * t for i in range(3)))
        return out

    def svg_top(self, fr, S):
        c, xs, ys = fr["cam"]["pos"], [fr["cam"]["pos"][0]], [fr["cam"]["pos"][1]]
        for f in self.frames:
            for st in list(f["pos"].values()) + list(f["endpos"].values()):
                xs.append(st["pos"][0]); ys.append(st["pos"][1])
        for o in self.set.values():
            xs += [o["pos"][0] - o["size"][0] / 2, o["pos"][0] + o["size"][0] / 2]
            ys += [o["pos"][1] - o["size"][1] / 2, o["pos"][1] + o["size"][1] / 2]
        span = max(max(xs) - min(xs), max(ys) - min(ys)) + .8
        mx, my = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2

        def m(p):
            return S / 2 + (p[0] - mx) / span * S, S / 2 - (p[1] - my) / span * S
        g, tags = [f'<rect width="{S}" height="{S}" fill="none" stroke="#888"/>'], []
        for o in self.set.values():
            x, y = m(o["pos"])
            w, d = o["size"][0] / span * S, o["size"][1] / span * S
            g.append(f'<rect x="{x - w / 2:.1f}" y="{y - d / 2:.1f}" width="{max(w, 1.5):.1f}" height="{max(d, 1.5):.1f}" fill="url(#h0)" stroke="#666" transform="rotate({-o.get("rot", 0)} {x:.1f} {y:.1f})"/>')
        x, y = m(c)
        half = math.atan(fr["cam"]["H"] / 2 * self.aspect / fr["cam"]["d"])
        a0 = math.atan2(fr["cam"]["f"][1], fr["cam"]["f"][0])
        L = min(S * .5, (fr["cam"]["d"] + .5) / span * S)
        e = [(x + L * math.cos(a0 + k * half), y - L * math.sin(a0 + k * half)) for k in (1, -1)]
        g.append(f'<path d="M {e[0][0]:.1f} {e[0][1]:.1f} L {x:.1f} {y:.1f} L {e[1][0]:.1f} {e[1][1]:.1f}" fill="none" stroke="#555" stroke-dasharray="4 2"/><rect x="{x - 4:.1f}" y="{y - 3:.1f}" width="8" height="6" fill="#222"/>')
        for name, st in fr["pos"].items():
            x, y = m(st["pos"])
            v = vec(st["face"])
            g.append(f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{x + v[0] * 11:.1f}" y2="{y - v[1] * 11:.1f}" stroke="#222" stroke-width="1.8"/><circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="#fbfaf6" stroke="#222" stroke-width="1.5"/>')
            tags.append(f'<text x="{x:.1f}" y="{y + 15:.1f}" font-size="9" fill="#333" text-anchor="middle">{escape(name[0])}</text>')
            q = m(fr["endpos"][name]["pos"])
            if math.dist((x, y), q) > 3:
                g.append(f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{q[0]:.1f}" y2="{q[1]:.1f}" stroke="#222" stroke-dasharray="3 2" marker-end="url(#ar)"/>')
        return f'<g filter="url(#pencil)">{"".join(g)}</g>{"".join(tags)}'

    def defs(self):
        def hatch(i, gap, w, ang, cross=False, col="#4a4a4a"):
            two = f'<line x1="0" y1="0" x2="{gap}" y2="0" stroke="{col}" stroke-width="{w}"/>' if cross else ""
            return (f'<pattern id="{i}" width="{gap}" height="{gap}" patternUnits="userSpaceOnUse" patternTransform="rotate({ang})">'
                    f'<line x1="0" y1="0" x2="0" y2="{gap}" stroke="{col}" stroke-width="{w}"/>{two}</pattern>')
        return ('<defs><marker id="ar" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M1 1L9 5L1 9" fill="none" stroke="#1f1f1f" stroke-width="2"/></marker>'
                + hatch("h0", 9, 1, 38, col="#8a8a8a") + hatch("h1", 5, 1.5, 38, col="#6a6a6a") + hatch("h2", 5, 1.6, 52, col="#5a5a5a")
                + hatch("h3", 6, 1.2, 38, True, "#6a6a6a") + hatch("hair", 3, 1.9, 14, col="#3a3a3a") + hatch("wash", 16, .7, 38, col="#c4c0b8")
                + '<filter id="pencil" x="-5%" y="-5%" width="110%" height="110%"><feTurbulence type="fractalNoise" baseFrequency=".035" numOctaves="2" seed="4" result="n"/>'
                  '<feDisplacementMap in="SourceGraphic" in2="n" scale="4.5" xChannelSelector="R" yChannelSelector="G" result="a"/>'
                  '<feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="9" result="g"/><feColorMatrix in="g" type="matrix" values="0 0 0 0 .984  0 0 0 0 .98  0 0 0 0 .965  0 0 0 1.5 -.62" result="s"/>'
                  '<feComposite in="s" in2="a" operator="in" result="t"/><feMerge><feMergeNode in="a"/><feMergeNode in="t"/></feMerge></filter>'
                  '<filter id="paper" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency=".7" numOctaves="3" seed="2"/><feColorMatrix type="matrix" values="0 0 0 0 .45  0 0 0 0 .43  0 0 0 0 .38  0 0 0 .22 -.05"/></filter></defs>')

    def sheet(self):
        port = self.aspect < 1
        cols = min(len(self.frames), 4 if port else 3)
        W = 300 if port else 480
        H = round(W / self.aspect)
        cap, gap, top = 118, 20, 56
        rows = math.ceil(len(self.frames) / cols)
        tw, th = cols * (W + gap) + gap, top + rows * (H + cap + gap) + gap
        g = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{tw}" height="{th}" viewBox="0 0 {tw} {th}" font-family="Kaiti SC,STKaiti,KaiTi,Noto Serif CJK SC,serif">{self.defs()}'
             f'<rect width="{tw}" height="{th}" fill="#fbfaf6"/><rect width="{tw}" height="{th}" filter="url(#paper)"/><text x="{gap}" y="36" font-size="22" fill="#222">{escape(self.d.get("title") or "分镜草图")}</text>'
             f'<text x="{tw - gap}" y="36" font-size="13" fill="#666" text-anchor="end">虚线箭头 = 走位，浅色人形 = 走位终点，小图 = 俯视机位</text>']
        per = max(10, (W - 96) // 14)
        for i, fr in enumerate(self.frames):
            s = fr["shot"]
            x, y = gap + i % cols * (W + gap), top + i // cols * (H + cap + gap)
            S = 84
            g.append(f'<g transform="translate({x} {y})"><clipPath id="c{i}"><rect width="{W}" height="{H}"/></clipPath><g clip-path="url(#c{i})">{self.horizon(fr, W, H)}{self.svg_panel(fr, W, H)}</g>'
                     f'<g transform="translate({W - S} {H + 30})">{self.svg_top(fr, S)}</g>'
                     f'<path filter="url(#pencil)" d="M -3 0 L {W + 4} 0 M {W} -4 L {W} {H + 3} M {W + 3} {H} L -4 {H} M 0 {H + 4} L 0 -3" fill="none" stroke="#2a2a2a" stroke-width="2.4"/>'
                     f'<text y="{H + 21}" font-size="16" font-weight="bold" fill="#222">镜头{s["n"]}｜{s["size"]}｜{escape(self.cam_text(s))}</text>')
            note = s.get("note", "")
            rows_, k = [], 0
            while k < len(note) and len(rows_) < 4:
                e = k + per + (1 if note[k + per:k + per + 1] in tuple("，。！？；：、”）…") else 0)
                rows_.append(note[k:e])
                k = e
            for k, t in enumerate(rows_):
                g.append(f'<text y="{H + 43 + k * 18}" font-size="14" fill="#444">{escape(t)}</text>')
            g.append("</g>")
        return "".join(g) + "</svg>"

    def horizon(self, fr, W, H):
        cam = fr["cam"]
        q = self.project(cam, (cam["pos"][0] + cam["f"][0] * 30, cam["pos"][1] + cam["f"][1] * 30, 0))
        y = H / 2 - q[1] * H / 2
        return (f'<g filter="url(#pencil)"><rect y="{y:.0f}" width="{W}" height="{H - y:.0f}" fill="url(#wash)"/><line x1="0" y1="{y:.0f}" x2="{W}" y2="{y:.0f}" stroke="#999"/></g>') if 0 < y < H else ""

    def cam_text(self, s):
        c = s["cam"]
        t = f"越过{c['ots']}拍{c['on']}" if "ots" in c else ""
        return "，".join(x for x in (t, c.get("move", "固定")) if x)


def to_png(svg, png):
    chrome = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome"),
                               shutil.which("chromium"), shutil.which("chrome")) if p and os.path.exists(p)), None)
    if not chrome:
        return False
    w, h = re.search(r'width="(\d+)" height="(\d+)"', open(svg, encoding="utf-8").read()).groups()
    tmp = tempfile.mkdtemp()
    try:
        page = os.path.join(tmp, "a.html")
        with open(page, "w", encoding="utf-8") as f:
            f.write("<meta charset=utf-8><style>body{margin:0}svg{display:block}</style>" + open(svg, encoding="utf-8").read())
        try:
            subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", f"--user-data-dir={tmp}/p",
                            f"--window-size={w},{h}", f"--screenshot={os.path.abspath(png)}", "file://" + page],
                           capture_output=True, timeout=60)
        except (subprocess.TimeoutExpired, OSError):
            pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return os.path.exists(png)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("--prompt")
    ap.add_argument("--sketch")
    a = ap.parse_args()
    p = Plan(json.load(open(a.plan, encoding="utf-8")))
    p.report()
    if a.prompt:
        p.check_prompt(open(a.prompt, encoding="utf-8").read())
    print()
    for x in dict.fromkeys(p.issues):
        print("[对不上]", x)
    if not p.issues:
        print("预演通过：各镜头的位置、朝向、道具和轴线对得上")
    if a.sketch:
        base = re.sub(r"\.(svg|png)$", "", a.sketch)
        with open(base + ".svg", "w", encoding="utf-8") as f:
            f.write(p.sheet())
        if os.path.exists(base + ".png"):
            os.remove(base + ".png")
        print("草图：" + (base + ".png" if to_png(base + ".svg", base + ".png") else base + ".svg（本机没有 Chrome，没转成 PNG）"))
    return 1 if p.issues else 0


if __name__ == "__main__":
    sys.exit(main())
