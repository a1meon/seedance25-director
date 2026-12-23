#!/usr/bin/env python3
"""改提示词专用：导出上一版原文，改完后核对“没点名的地方一个字都没动”。

  python3 prompt_diff.py export SD-XXXXXX work.txt [--root 项目目录]
        从账本导出上一版原文，存成 work.txt（在这个文件上局部替换，不要重写全文）
  python3 prompt_diff.py check <旧版> work.txt --allow 4,8,保持 [--root 项目目录]
        <旧版> 是文件路径或 SD-XXXXXX

--allow 写允许改动的位置，逗号分隔：
  数字 = 旧版的镜头号（拆这一镜、在它后面插入新镜头也算它）；目标 / 素材 / 人物 / 保持 = 对应段落；时间 = 时间段可以重排
有没被允许的改动时退出码 1，逐条列出旧文和新文，照旧文改回去。
"""
import difflib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
import ledger  # noqa: E402

SECTIONS = {"生成目标": "目标", "参考素材职责": "素材", "人物与站位": "人物", "保持一致": "保持"}
ALL = "|".join(list(SECTIONS) + ["镜头脚本"])
HEAD = re.compile(r"^镜头\s*(\d+)\s*｜\s*(?:(\d+\s*-\s*\d+)\s*秒\s*｜)?", re.M)


def load(src, root):
    if os.path.exists(src):
        return open(src, encoding="utf-8").read()
    r = os.path.abspath(root) if root else ledger.find_root(os.getcwd())
    rec = ledger.read_rec(r, src) if r else None
    if not rec:
        sys.exit(f"找不到 {src}：既不是文件，账本里也没有这个 ID")
    return rec["prompt"]


def clean(s):
    return "\n".join(l.rstrip() for l in s.strip().splitlines() if l.strip())


def parse(t):
    secs, parts = {}, re.split(rf"^【({ALL})】[ \t]*$", t, flags=re.M)
    for name, body in zip(parts[1::2], parts[2::2]):
        secs[name] = body
    script = secs.pop("镜头脚本", "")
    hs = list(HEAD.finditer(script))
    shots = [(int(h.group(1)), (h.group(2) or "").replace(" ", ""),
              clean(script[h.end(): hs[i + 1].start() if i + 1 < len(hs) else len(script)]))
             for i, h in enumerate(hs)]
    lead = clean(script[:hs[0].start()] if hs else script)
    return {k: clean(v) for k, v in secs.items()}, lead, shots


def main():
    a, root, allow = sys.argv[1:], None, set()
    for flag in ("--root", "--allow"):
        if flag in a:
            k = a.index(flag)
            v = a[k + 1] if k + 1 < len(a) else ""
            if flag == "--root":
                root = v
            else:
                allow = {x.strip() for x in re.split(r"[,，、]", v) if x.strip()}
            del a[k:k + 2]
    if len(a) != 3 or a[0] not in ("export", "check"):
        print(__doc__)
        return 2
    if a[0] == "export":
        open(a[2], "w", encoding="utf-8").write(load(a[1], root))
        print(f"已导出到 {a[2]}，只在需要改的句子上替换")
        return 0

    (os_, ol, old), (ns, nl, new) = parse(load(a[1], root)), parse(open(a[2], encoding="utf-8").read())
    bad, done = [], []

    def note(ok, title, before="", after=""):
        (done if ok else bad).append((title, before, after))

    for name, key in SECTIONS.items():
        x, y = os_.get(name, ""), ns.get(name, "")
        if x != y:
            note(key in allow, f"【{name}】", x, y)
    if ol != nl:
        note(False, "【镜头脚本】第一镜之前的文字", ol, nl)

    renum = []
    sm = difflib.SequenceMatcher(None, [s[2] for s in old], [s[2] for s in new], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for o, n in zip(old[i1:i2], new[j1:j2]):
                if o[0] != n[0]:
                    renum.append(f"{o[0]}→{n[0]}")
                if o[1] != n[1]:
                    note("时间" in allow, f"镜头{o[0]} 的时间段", o[1] or "（没写）", n[1] or "（没写）")
        elif op == "insert":
            near = old[i1 - 1][0] if i1 else old[0][0] if old else 0
            note(str(near) in allow, f"镜头{near} 旁边新增 {j2 - j1} 镜", "", "\n".join(s[2] for s in new[j1:j2]))
        else:
            o, n = old[i1:i2], new[j1:j2]
            for k, s in enumerate(o):
                tail = n[k:] if k == len(o) - 1 else n[k:k + 1]
                note(str(s[0]) in allow, f"镜头{s[0]}", s[2], "\n".join(x[2] for x in tail) or "（已删除）")

    print("改动位置：" + ("、".join(t for t, _, _ in done) or "无"))
    if renum:
        print("镜头号变化：" + "，".join(renum))
    if not bad:
        print("没点名的地方一个字都没动，可以交付")
        return 0
    print(f"\n有 {len(bad)} 处没被允许的改动，照旧文改回去：")
    for t, x, y in bad:
        print(f"\n[越界] {t}\n  旧：{x}\n  新：{y}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
