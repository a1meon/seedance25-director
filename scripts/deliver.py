#!/usr/bin/env python3
"""交付前一次查完并存档。只打印要处理的问题；全部通过才存档，打印新 ID。

新写一段：
  python3 deliver.py prompt.txt --plan plan.json --duration 30 [--wu] [--script 台词.txt] [--save record.json] --root 项目
改上一版：
  python3 deliver.py work.txt --old SD-旧ID --allow 4,8 [--plan plan.json] [--set handoff.json] [--save] --root 项目
    越界改动、允许范围内的硬错误会拦下；没点名的镜头有问题只汇总成一行提醒，不要顺手改。

依次做：prompt_diff（有 --old 时）→ prompt_check → previz 核对（有 --plan 时）→ 存账本（有 --save 时）。
其他参数：--speed 语速上限。平面图没变、只改了表演时，不用带 --plan。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import ledger  # noqa: E402


def run(name, *args):
    p = subprocess.run([sys.executable, "-B", os.path.join(HERE, name), *map(str, args)], capture_output=True, text=True)
    if p.returncode not in (0, 1) or p.stderr.strip():
        sys.exit(f"{name} 没跑成：{(p.stderr or p.stdout).strip()[-600:]}")
    return p.returncode, p.stdout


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
    ap.add_argument("--save", nargs="?", const="")
    ap.add_argument("--set", dest="patch")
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
    for k in ("duration", "script", "speed"):
        if getattr(a, k):
            args += [f"--{k}", getattr(a, k)]
    _, out = run("prompt_check.py", *args)
    lines = out.strip().split("\n")
    print(lines[0])
    found = [x for x in lines[1:] if x.startswith(("[必须改]", "[请确认]"))]
    extra = {x: [y for y in lines[lines.index(x) + 1:]] for x in found if x.startswith("[请确认] 会被做满")}
    if a.plan:
        _, out = run("previz.py", a.plan, "--prompt", a.prompt)
        found += [x.strip() for x in out.split("\n") if x.strip().startswith(("[对不上]", "[请确认]"))]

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
        if x in extra:
            print("\n".join(y for y in extra[x] if y.startswith("    ")))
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

    rec = json.load(open(a.save, encoding="utf-8")) if a.save else {}
    if a.patch:
        rec.update(json.load(open(a.patch, encoding="utf-8")))
    rec["prompt"] = open(a.prompt, encoding="utf-8").read().strip()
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
