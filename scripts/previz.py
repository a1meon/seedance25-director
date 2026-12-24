#!/usr/bin/env python3
"""分镜预演：按俯视平面图和机位，算出每一镜里谁在画面左 / 右、前景 / 后景、朝向哪边，
检查镜头之间对不对得上，并可画出铅笔素描风格的分镜草图。只用标准库。

用法：
  python3 previz.py plan.json                        # 逐镜报告 + 连贯检查
  python3 previz.py plan.json --prompt prompt.txt    # 再核对提示词里写的位置和朝向
  python3 previz.py plan.json --sketch 分镜草图      # 画草图，得到 分镜草图.png；本机没有 Chrome 时得到 .html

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
  "out": true 表示离场。草图用的外形：hair 短 / 长 / 髻，sex 男 / 女，outfit 裙 / 袍，tall 身高比例（1 = 约 1.75 米），都只写一次。face 可写角度、人名或布景名。pose：站 坐 跪 蹲 躺 俯身。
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
from urllib.parse import quote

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
                for k in ("hair", "sex", "outfit", "tall"):
                    if k in c:
                        cur[k] = c[k]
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
            for st in state.values():                 # 坐着的人转头不转身，草图用
                if st["pose"] != "坐":
                    st.pop("body", None)
                elif "body" not in st:
                    st["body"] = st["face"]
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

    def cam_text(self, s):
        c = s["cam"]
        t = f"越过{c['ots']}拍{c['on']}" if "ots" in c else ""
        return "，".join(x for x in (t, c.get("move", "固定")) if x)


def to_png(page, png, w, h):
    chrome = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome"),
                               shutil.which("chromium"), shutil.which("chrome")) if p and os.path.exists(p)), None)
    if not chrome:
        return False
    tmp = tempfile.mkdtemp()
    try:
        subprocess.run([chrome, "--headless=new", "--hide-scrollbars", "--no-first-run", "--enable-unsafe-swiftshader", f"--user-data-dir={tmp}/p",
                        "--force-device-scale-factor=2", f"--window-size={w},{h}", f"--screenshot={os.path.abspath(png)}", "file://" + quote(os.path.abspath(page))],
                       capture_output=True, timeout=180)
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
        import sketch
        base = re.sub(r"\.(html|png)$", "", a.sketch)
        page, w, h = sketch.build(p)
        with open(base + ".html", "w", encoding="utf-8") as f:
            f.write(page)
        if os.path.exists(base + ".png"):
            os.remove(base + ".png")
        if to_png(base + ".html", base + ".png", w, h):
            os.remove(base + ".html")
            print("草图：" + base + ".png")
        else:
            print("草图：" + base + ".html（本机没有 Chrome，没转成图片；用浏览器打开就能看）")
    return 1 if p.issues else 0


if __name__ == "__main__":
    sys.exit(main())
