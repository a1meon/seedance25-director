#!/usr/bin/env python3
"""交付前一次查完并存档。只打印要处理的问题；全部通过才存档，打印新 ID。

新写一段：
  python3 deliver.py prompt.txt --plan plan.json --duration 30 [--wu] [--script 台词.txt] [--save record.json] --root 项目
改上一版：
  python3 deliver.py work.txt --old SD-旧ID --allow 4,8 [--plan plan.json] [--set handoff.json] [--save] --root 项目
  有上一段时（--prev ID 或文件；record.json 里写了 prev、旧记录里有 prev 也算）核对首镜有没有换机位；
    用户明说要和上一段接成一个不断的长镜头，加 --continuous 跳过。
    越界改动、允许范围内的硬错误会拦下；没点名的镜头有问题只汇总成一行提醒，不要顺手改。

依次做：prompt_diff（有 --old 时）→ prompt_check → previz 核对（有 --plan 时）→ 段与段之间的机位 → 存账本（有 --save 时）。
其他参数：--speed 语速上限；--keep 词 用户当面要的效果（见 prompt_check.py）。
新写一段、画面里有两个以上角色时必须带 --plan；改稿时平面图没变、只改了表演，不用带。
"""
import argparse
import difflib
import itertools
import json
import math
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import ledger  # noqa: E402
import previz  # noqa: E402


def run(name, *args):
    p = subprocess.run([sys.executable, "-B", os.path.join(HERE, name), *map(str, args)], capture_output=True, text=True)
    if p.returncode not in (0, 1) or p.stderr.strip():
        sys.exit(f"{name} 没跑成：{(p.stderr or p.stdout).strip()[-600:]}")
    return p.returncode, p.stdout


# ---- 段与段之间：上一段末镜和这一段首镜不能是同一个机位 ----
def edge(text, which):
    """首镜或末镜 (镜头号, 镜头行)。要剪掉的控位镜头、首帧镜头不算首镜。"""
    ss = ledger.shots(text)
    if which == "start":
        ss = [x for x in ss if not re.search(r"控位镜头|画面与@图片\d+完全一致", x[1].split("\n")[0] + x[1][:120])] or ss
    if not ss:
        return None, ""
    n, line = ss[0 if which == "start" else -1][0], ss[0 if which == "start" else -1][1].split("\n")[0]
    if re.search(r"同一?个?机位|机位不变", line) and not place(line):      # “同一机位”指的是前一镜的机位
        before = [x[1].split("\n")[0] for x in ledger.shots(text) if x[0] < n and place(x[1].split("\n")[0])]
        line = before[-1] if before else line
    return n, line


def place(line):
    """镜头行里的机位：“镜头在陆沉身后拍沈知微”→“陆沉身后拍沈知微”。"""
    m = re.search(r"镜头(?:仍|再|又|换|重新)?(?:回到|换到|停在|贴在|跟在|到|在)([^，：｜、]+)", line)
    return re.sub(r"的位置|的|处$", "", m.group(1)).strip() if m else ""


def cams_of(text, plan):
    out = {}
    for w in ("start", "end"):
        n = edge(text, w)[0]
        out[w] = previz.cam_of(plan, n) if plan and n else None
    return out


def same_place(a, b):
    return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def seam(t1, c1, t2, c2, mine):
    """t1 的末镜接 t2 的首镜；mine 是当前这一段是哪一边（"start" 或 "end"），问题记在它的镜头上。"""
    (n1, l1), (n2, l2) = edge(t1, "end"), edge(t2, "start")
    if not n1 or not n2:
        return None
    n = n2 if mine == "start" else n1
    fix = "换拍摄方向或换一个主体拍，不能从同一个机位中间拆开" + ("" if mine == "start" else "（要改的话，下一段首镜也可以换）")
    if c1 and c2:                       # 有平面图：按真实机位算
        common = set(c1["set"]) & set(c2["set"])
        if len(common) * 2 < max(len(c1["set"]), len(c2["set"]), 1):
            return None                 # 换了场景
        turn = math.degrees(math.acos(max(-1, min(1, sum(x * y for x, y in zip(c1["dir"], c2["dir"]))))))
        if turn < 20 and math.dist(c1["pos"], c2["pos"]) < 0.6:
            return f"[必须改] 镜头{n} 段与段之间没有切镜：上一段末镜和下一段首镜是同一个机位，{fix}"
        if turn < 30 and c1["main"] == c2["main"]:
            return f"[请确认] 镜头{n} 上一段末镜和下一段首镜拍同一个主体、方向只差 {turn:.0f} 度，接起来像跳了一下：最好把方向拉开，或换一个主体"
        return None
    a, b = place(l1), place(l2)
    if not a or not b:
        return f"[请确认] 镜头{n} 看不出上一段末镜和下一段首镜的机位是不是换了：“{l1[:40]}” → “{l2[:40]}”"
    if same_place(a, b):
        room = [ledger.section(t, "人物与站位").split("\n")[0] for t in (t1, t2)]
        level = "必须改" if difflib.SequenceMatcher(None, *room).ratio() > 0.5 else "请确认"
        return f"[{level}] 镜头{n} 段与段之间没有切镜：上一段末镜在“{a}”，下一段首镜也在“{b}”，{fix}"
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prompt")
    ap.add_argument("--old")
    ap.add_argument("--allow", default="")
    ap.add_argument("--plan")
    ap.add_argument("--duration", type=int)
    ap.add_argument("--wu", action="store_true")
    ap.add_argument("--script")
    ap.add_argument("--speed")
    ap.add_argument("--keep")
    ap.add_argument("--save", nargs="?", const="")
    ap.add_argument("--set", dest="patch")
    ap.add_argument("--prev")
    ap.add_argument("--continuous", action="store_true")
    ap.add_argument("--root")
    a = ap.parse_args()
    root = os.path.abspath(a.root) if a.root else (ledger.find_root(os.getcwd()) or os.getcwd())
    stop, look = [], []

    old = ledger.read_rec(root, a.old) if a.old and not os.path.exists(a.old) else None
    if a.old:
        code, out = run("prompt_diff.py", "check", a.old, a.prompt, "--allow", a.allow, "--root", root)
        body = out.strip()
        if code:
            stop.append(body)
        else:
            print("\n".join(x for x in body.split("\n") if x.startswith(("改动位置", "镜头号变化"))))
        if old and old.get("mode") in ("wu", "mixed"):
            a.wu = True

    args = [a.prompt] + (["--wu"] if a.wu else [])
    if a.plan:
        plan_names = list(dict.fromkeys(n for s in json.load(open(a.plan, encoding="utf-8"))["shots"] for n in s.get("people", {})))
        args += ["--framed", "--names", ",".join(plan_names)]
    for k in ("duration", "script", "speed", "keep"):
        if getattr(a, k):
            args += [f"--{k}", getattr(a, k)]
    _, out = run("prompt_check.py", *args)
    lines = out.strip().split("\n")
    print(lines[0])
    found = [x for x in lines[1:] if x.startswith(("[必须改]", "[请确认]"))]
    extra = {}
    for x in found:                                     # 每条问题后面缩进的几行是对应的安全写法
        extra[x] = list(itertools.takewhile(lambda y: y.startswith("    "), lines[lines.index(x) + 1:]))
    if not a.plan and not a.old:
        cast = ledger.section(open(a.prompt, encoding="utf-8").read(), "人物与站位")
        if len(set(re.findall(r"(?:^|[。；\n])\s*([\u4e00-\u9fffA-Za-z·]{1,8})（", cast))) > 1:
            found.append("[必须改] 有两个以上角色，没带 --plan：没核对每一镜拍得到谁，先做预演（previz#2 #3）")
    if a.plan:
        _, out = run("previz.py", a.plan, "--prompt", a.prompt)
        found += [x.strip() for x in out.split("\n") if x.strip().startswith(("[对不上]", "[请确认]"))]

    # 段与段之间的机位
    text = open(a.prompt, encoding="utf-8").read()
    rec = json.load(open(a.save, encoding="utf-8")) if a.save else {}
    if a.patch:
        rec.update(json.load(open(a.patch, encoding="utf-8")))
    cams = cams_of(text, json.load(open(a.plan, encoding="utf-8")) if a.plan else None)
    if not a.plan and old and old.get("cams"):          # 改稿没带平面图：首末镜的镜头行没变，机位就沿用
        for w in ("start", "end"):
            if edge(old["prompt"], w)[1].split("｜", 1)[-1] == edge(text, w)[1].split("｜", 1)[-1]:
                cams[w] = old["cams"].get(w)
    if not a.continuous:
        prev = a.prev or rec.get("prev") or (old or {}).get("prev")
        if prev:
            up = {"prompt": open(prev, encoding="utf-8").read()} if os.path.exists(prev) else ledger.read_rec(root, prev)
            if up:
                found.append(seam(up["prompt"], (up.get("cams") or {}).get("end"), text, cams["start"], "start"))
            else:
                found.append(f"[请确认] 账本里没有上一段 {prev}，没法核对首镜有没有换机位")
        for r in ledger.load_index(root) if old else []:   # 改的是中间一段：还要接得上后面那段
            if r.get("prev") == old["id"] and not r.get("superseded_by"):
                nx = ledger.read_rec(root, r["id"])
                if nx:
                    found.append(seam(text, cams["end"], nx["prompt"], (nx.get("cams") or {}).get("start"), "end"))
        found = [x for x in found if x]

    # 改稿：只拦点名范围内的问题；其余汇总成一行
    scope, other, was, kept_old = None, [], [], []
    if a.old:
        named = {x for x in re.split(r"[,，、]", a.allow) if x.strip().isdigit()}
        base = open(a.old, encoding="utf-8").read() if os.path.exists(a.old) else (old or {}).get("prompt", "")
        before = {t for _, t in ledger.shots(base)}
        strip = lambda t: t.split("：", 1)[-1] if "：" in t else t
        kept = {strip(t) for t in before}
        scope = named | {str(n) for n, t in ledger.shots(open(a.prompt, encoding="utf-8").read()) if strip(t) not in kept}
        # 旧版就有的全局问题（不属于哪一镜的）也不拦，只告诉用户
        with tempfile.TemporaryDirectory() as t:
            f = os.path.join(t, "old.txt")
            open(f, "w", encoding="utf-8").write(base)
            args[0] = f
            was = [y for y in run("prompt_check.py", *args)[1].split("\n") if not re.search(r"镜头\s*\d+", y)]
    for x in found:
        n = re.search(r"镜头\s*(\d+)", x)
        if scope is not None and n and n.group(1) not in scope:
            other.append(n.group(1))
        elif x in was:
            kept_old.append(x.split("] ", 1)[-1])
        elif x.startswith("[请确认]"):
            look.append(x)
        else:
            stop.append(x)

    for x in stop + look:
        print(x)
        if extra.get(x):
            print("\n".join(extra[x]))
    if kept_old:
        print("[只提醒] 旧版就有、这次没点名的问题，告诉用户，同意再改：" + "；".join(kept_old))
    if other:
        print(f"[只提醒] 没点名的镜头 {'、'.join(sorted(set(other), key=int))} 也有 {len(other)} 处可疑，不要顺手改；需要时用 prompt_check.py 看详情")
    if stop:
        print("没有存档：先处理上面的问题" if a.save is not None else "还不能交付")
        return 1
    if a.save is None:
        print("可以交付" + ("，[请确认] 逐条看过再说" if look else ""))
        return 0

    rec["prompt"] = text.strip()
    rec["cams"] = cams
    if a.prev and not rec.get("prev") and not os.path.exists(a.prev):
        rec["prev"] = a.prev
    if a.old and not os.path.exists(a.old):
        rec["supersedes"] = a.old
    if a.plan and not rec.get("plan"):
        rec["plan"] = os.path.relpath(os.path.abspath(a.plan), root)
    if not a.old and not rec.get("mode"):
        rec["mode"] = "wu" if a.wu else "wen"
    i, tips = ledger.save(root, rec)
    print(f"已存档：{i}")
    for t in tips:
        print("[提醒]", t)
    return 0


if __name__ == "__main__":
    sys.exit(main())
