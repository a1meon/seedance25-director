#!/usr/bin/env python3
"""按章节读参考资料，只打印需要的部分。

  python3 ref.py 文戏 短剧                    任务套餐（见 --list），后面可以再跟体裁或任意章节
  python3 ref.py performance#6.1 directing#8   指定文件和章节；一次可以要好几个
  章节号后加 ! 只要这一节开头的总则，如 performance#0!
  python3 ref.py --find 握手 环绕              按现象或关键词找修法（表格行、小节），不用知道在哪个文件
  python3 ref.py --list [文件名]               列出套餐，或列出某个文件的章节
"""
import os
import re
import sys

REF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "references")

# 套餐 = 这类任务每次都用得上的章节。只在特定情况才用的放进 SKILL.md 第五节的索引，不放这里。
PACKS = {
    "文戏": ["script-analysis#0", "previz#2", "previz#3", "previz#4", "directing#0", "staging#1", "staging#3", "staging#4", "staging#5",
           "performance#0!", "performance#0.1", "performance#0.3", "performance#1", "performance#2", "performance#4", "performance#8",
           "performance#11", "contract#1", "contract#2", "contract#5", "contract#6", "lighting#3"],
    "武戏": ["script-analysis#0.1", "action-design#0", "action-design#2", "action-design#3", "action-design#4", "action-design#5", "action-design#10!",
           "action-design#11", "performance#0!", "performance#0.3", "performance#8.1", "performance#9", "previz#2", "previz#3", "previz#4",
           "staging#1", "staging#3", "staging#4", "staging#5", "contract#2", "contract#5", "contract#6", "lighting#3"],
    "特效": ["vfx-design#1", "vfx-design#3", "vfx-design#4", "vfx-design#6", "vfx-design#7"],
    "改稿": ["workflow#1"],
    "续写": ["workflow#4"],
    "拆段": ["directing#6", "workflow#5", "contract#3"],
    "纠错": ["workflow#6"],
    "资产": ["assets#1", "assets#2", "assets#3", "assets#4", "assets#5", "assets#7"],
    "反馈": ["feedback#1", "feedback#2", "feedback#3"],
    "短剧": ["directing#1.1"], "剧集": ["directing#1.2"], "电影": ["directing#1.3"],
}


def parse(name):
    """文件 → [(编号, 级别, 起, 止)] 和全部行。标题形如 '## 3. xx'、'### 3.1 xx'。"""
    path = os.path.join(REF, name + ("" if name.endswith(".md") else ".md"))
    if not os.path.exists(path):
        have = sorted(f[:-3] for f in os.listdir(REF) if f.endswith(".md"))
        sys.exit(f"没有 {name}.md。现有：{'、'.join(have)}")
    lines, heads, fence = open(path, encoding="utf-8").read().split("\n"), [], False
    for i, l in enumerate(lines):
        if l.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"(#{2,3})\s+(?:(\d+(?:\.\d+)?)[.、\s]|示例([一二三四五六七八九])|)\s*(.*)", l)
        if m:
            num = m.group(2) or (str("一二三四五六七八九".index(m.group(3)) + 1) if m.group(3) else "")
            heads.append((num, len(m.group(1)), i))
    out = []
    for k, (num, lv, i) in enumerate(heads):
        end = next((j for _, l2, j in heads[k + 1:] if l2 <= lv), len(lines))
        out.append((num, lv, i, end))
    return lines, out


def read(spec):
    name, _, sec = spec.partition("#")
    lines, heads = parse(name)
    if sec.endswith("!"):                       # 只要这一节开头的总则，不带小节
        for k, (num, lv, i, j) in enumerate(heads):
            if num == sec[:-1]:
                return "\n".join(lines[i:min([j] + [h[2] for h in heads[k + 1:]])]).strip()
    if not sec:
        return "\n".join(lines)
    for num, _, i, j in heads:
        if num == sec:
            return "\n".join(lines[i:j]).strip().rstrip("-").strip()
    sys.exit(f"{name}.md 没有第 {sec} 节。用 --list {name} 看章节")


def listing(name):
    lines, heads = parse(name)
    for num, lv, i, j in heads:
        n = sum(len(re.sub(r"\s", "", x)) for x in lines[i:j])
        print(f"{'  ' * (lv - 2)}{name}#{num or '?'}  {re.sub(r'^#+ *[0-9.]* *', '', lines[i])}（{n} 字）")


def find(words):
    """表格行直接给；正文命中给所在小节的编号，known-issues 的小节给全文。"""
    for w in words:
        rows, secs = [], []
        for f in sorted(os.listdir(REF)):
            if not f.endswith(".md") or f == "examples.md":
                continue
            name = f[:-3]
            lines, heads = parse(name)
            for num, lv, i, j in heads:
                if name == "known-issues" and re.search(w, lines[i]):
                    secs.insert(0, read(f"{name}#{num}"))
            for i, l in enumerate(lines):
                if re.search(w, l):
                    if l.startswith("|") and l not in rows:
                        rows.append(l)
                    elif not l.startswith("#"):
                        at = [h for h in heads if h[2] <= i < h[3]]
                        if at and at[-1][0]:
                            secs.append(f"→ {name}#{at[-1][0]}")
        print(f"## {w}")
        for x in rows[:8]:
            print(x)
        full = [s for s in secs if not s.startswith("→")][:2]
        for s in full:
            print(s)
        links = sorted({s[2:] for s in secs if s.startswith("→")})
        if links:
            print("相关章节：" + "、".join(links[:10]))
        if not rows and not secs:
            print("没有找到，换个词试试")


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if a[0] == "--list":
        if len(a) > 1:
            for n in a[1:]:
                listing(n)
        else:
            for k, v in PACKS.items():
                print(f"{k}：{' '.join(v)}")
        return 0
    if a[0] == "--find":
        find(a[1:])
        return 0
    specs = []
    for x in a:
        for y in PACKS.get(x, [x]):
            if y not in specs:
                specs.append(y)
    last = None
    for s in specs:
        name = s.split("#")[0]
        if name != last:
            print(f"\n<!-- {name}.md -->")
            last = name
        print(read(s) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
