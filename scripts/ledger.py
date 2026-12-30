#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ledger.py —— 段落账本：每段提示词一个唯一 ID，跨对话找回。默认只打印需要的最少内容。

账本在项目文件夹的 seedance_ledger/ 里（每段一个 JSON + index.json）。都可加 --root 项目目录。

读：
  get ID                     概要 + 锁定要求 + 交接卡（默认）
  get ID --shot 3,4|last [--around]   只看这几镜；--around 加前一镜的结尾和后一镜的开头
  get ID --field 素材,质感    只看字段：目标 质感 素材 人物 保持 台词 剧本 交接 锁定 上传 平面图，或记录里的任意字段名
  get ID --full              完整记录
  versions ID                同一段的所有修改版，标出最新版和成片版
  chain ID [--cards 2]       剧情承接链，每段一行；--cards N 附最近 N 段的交接卡
  find 关键词 [--episode 第3集] [--limit 20]   查标题、集数；没有再查剧本和提示词正文
  list [--episode 第3集] [--all]   默认只列没被取代的
  resume [--episode 第3集]    恢复工作状态：最近几段 + 最后一段的锁定要求和交接卡
写：
  save record.json [--prompt work.txt]            存一段，打印新 ID
  save --from 旧ID --prompt work.txt [--set patch.json]   存修改版：其余字段从旧记录继承，patch 里的覆盖（handoff 按项合并）
  used ID [--note 成片反馈]   标出用户真正拿去出片的那一版

字段：title project episode mode(wen|wu|mixed) format(film|series|short) script prompt handoff locks plan uploads
  prev 剧情承接的上一段；supersedes 被本段取代的旧稿；generated 实际生成标记。三者互不代替。
"""
import datetime
import json
import os
import random
import re
import sys

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 去掉易混淆的 0 O 1 I
DIRNAME = "seedance_ledger"
INDEX_KEYS = ("id", "title", "project", "episode", "mode", "prev", "supersedes", "created")
# 修改版不继承的字段：每个版本自己的
OWN = {"id", "created", "prompt", "supersedes", "superseded_by", "generated", "revision_notes", "prompt_file", "cams"}
CARD = {"end_blocking": "结尾站位", "end_pose": "姿态与动作趋势", "end_emotion": "情绪与强度", "props": "道具",
        "wardrobe": "服装妆发伤痕", "axis": "轴线与机位侧", "light": "光线", "last_frame": "最后画面", "last_cam": "末镜机位",
        "style": "画面质感", "sound": "声音", "open_threads": "未完成的动作或悬念"}
SECT = {"素材": "参考素材职责", "人物": "人物与站位", "保持": "保持一致"}
FIELD = {"剧本": "script", "交接": "handoff", "锁定": "locks", "上传": "uploads", "平面图": "plan"}


def find_root(start):
    d = os.path.abspath(start)
    while True:
        if os.path.isdir(os.path.join(d, DIRNAME)):
            return d
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


def path(root, name):
    return os.path.join(root, DIRNAME, name + ".json")


def write(p, obj):
    """先写临时文件再替换，中途断掉不会留下半个账本。"""
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def load_index(root):
    p = path(root, "index")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []


def save_index(root, idx):
    write(path(root, "index"), idx)


def new_id(root, existing):
    while True:
        i = "SD-" + "".join(random.SystemRandom().choice(ALPHABET) for _ in range(6))
        if i not in existing and not os.path.exists(path(root, i)):
            return i


def norm(i):
    i = i.strip().upper().replace("—", "-").replace("_", "-").replace(" ", "")
    if not i.startswith("SD"):
        i = "SD-" + i
    if not i.startswith("SD-"):
        i = "SD-" + i[2:]
    return i


def read_rec(root, i):
    p = path(root, norm(i))
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


def as_text(v):
    if isinstance(v, dict):
        return "\n".join(f"  {CARD.get(k, k)}: {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)}" for k, x in v.items() if x)
    if isinstance(v, (list, tuple)):
        return "\n".join(f"  - {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)}" for x in v)
    return str(v)


def section(text, name):
    m = re.search(rf"【{name}】[ \t]*\n(.*?)(?=\n【(?:生成目标|参考素材职责|人物与站位|镜头脚本|保持一致)】|\Z)", text or "", re.S)
    return m.group(1).strip() if m else ""


def shots(text):
    body = section(text, "镜头脚本") or (text or "")
    hs = list(re.finditer(r"^镜头\s*(\d+)\s*｜", body, re.M))
    return [(int(h.group(1)), body[h.start(): hs[k + 1].start() if k + 1 < len(hs) else len(body)].strip()) for k, h in enumerate(hs)]


def versions_of(idx, i):
    """只用 index 沿 supersedes 找同一段的所有版本，旧 → 新。"""
    by = {r["id"]: r for r in idx}
    group, todo = set(), [i]
    while todo:
        x = todo.pop()
        if x in group or x not in by:
            continue
        group.add(x)
        todo += [y for y in (by[x].get("supersedes"), by[x].get("superseded_by")) if y]
        todo += [r["id"] for r in idx if r.get("supersedes") == x]
    return [r for r in idx if r["id"] in group]


def status(idx, i):
    """这一段的最新版和成片版。"""
    vs = versions_of(idx, i)
    live = [r["id"] for r in vs if not r.get("superseded_by")]
    used = [r["id"] for r in vs if r.get("generated")]
    return vs, (live[-1] if live else None), (used[-1] if used else None)


def line(r):
    tag = "  ★成片版" if r.get("generated") else ""
    tag += f"  →已改为 {r['superseded_by']}" if r.get("superseded_by") else ""
    return f"{r['id']}  {r.get('episode') or '-'}  {r.get('title') or ''}{'  ←接 ' + r['prev'] if r.get('prev') else ''}{tag}"


def head(rec):
    return "ID: " + rec["id"] + "".join(f"\n{label}: {rec[k]}" for k, label in
           (("title", "标题"), ("episode", "集/场"), ("mode", "类型"), ("format", "体裁"), ("prev", "剧情承接自"),
            ("supersedes", "修改自"), ("plan", "平面图")) if rec.get(k))


def card(rec):
    out = []
    if rec.get("locks"):
        out.append("—— 用户锁定，不许动 ——\n" + as_text(rec["locks"]))
    if rec.get("handoff"):
        out.append("—— 交接卡 ——\n" + as_text(rec["handoff"]))
    return "\n".join(out) or "（没有交接卡，用 --shot last 看结尾镜头）"


def version_note(idx, rec):
    _, live, used = status(idx, rec["id"])
    if used and used != rec["id"]:
        return f"注意：成片用的是 {used}，续写和改稿以它为准。"
    if not used and live and live != rec["id"]:
        return f"注意：这一段还有更新的 {live}，没有标记哪一版出过片；先问用户成片用的是哪一版。"
    return ""


def pick_shots(rec, want, around):
    ss = shots(rec.get("prompt"))
    if not ss:
        return "这条记录里没有可识别的镜头"
    pos = [len(ss) - 1] if want == "last" else [k for k, (n, _) in enumerate(ss) if str(n) in re.split(r"[,，、]", want)]
    if not pos:
        return f"没有镜头{want}，现有：{', '.join(str(n) for n, _ in ss)}"
    sents = lambda t: [x for x in re.split(r"(?<=[。！？])", t.replace("\n", "")) if x.strip()]
    out = []
    for k in pos:
        if around and k > 0 and k - 1 not in pos:
            out.append(f"（前一镜 镜头{ss[k-1][0]} 的结尾）…" + "".join(sents(ss[k - 1][1])[-2:]))
        out.append(ss[k][1])
        if around and k + 1 < len(ss) and k + 1 not in pos:
            out.append(f"（后一镜的开头）" + "".join(sents(ss[k + 1][1])[:2]) + "…")
    return "\n".join(out)


def pick_field(rec, name):
    p = rec.get("prompt", "")
    if name in SECT:
        v = section(p, SECT[name])
    elif name in ("目标", "质感"):
        g = [x for x in section(p, "生成目标").split("\n") if x.strip()]
        v = "\n".join(g) if name == "目标" else (g[-1] if g else "")
    elif name == "台词":
        v = "\n".join(re.findall(r"\{(.*?)\}", p, re.S))
    else:
        v = rec.get(FIELD.get(name, name))
    return f"[{name}]\n" + (as_text(v) if v else "（空）")


def save(root, rec):
    """返回 (新 ID, 提示)。修改版缺的字段从旧记录继承。"""
    os.makedirs(os.path.join(root, DIRNAME), exist_ok=True)
    idx, tips = load_index(root), []
    for k in ("prev", "supersedes"):
        if rec.get(k):
            rec[k] = norm(rec[k])
    old = read_rec(root, rec["supersedes"]) if rec.get("supersedes") else None
    if rec.get("supersedes") and not old:
        tips.append(f"账本里没有 {rec['supersedes']}，没法继承它的字段")
    if old:
        new_card = rec.get("handoff")
        for k, v in old.items():
            if k not in OWN and not rec.get(k):
                rec[k] = v
        if isinstance(new_card, dict) and isinstance(old.get("handoff"), dict):
            rec["handoff"] = {**old["handoff"], **new_card}
        a, b = shots(old.get("prompt")), shots(rec["prompt"])
        if a and b and a[-1][1].split("：", 1)[-1] != b[-1][1].split("：", 1)[-1] and not new_card:
            tips.append("结尾镜头改过，交接卡还是旧版的：核对一下，要改就用 --set 更新")
    elif rec.get("prev"):
        up = read_rec(root, rec["prev"])
        if not up:
            tips.append(f"账本里没有上一段 {rec['prev']}")
        for k in ("project", "episode", "format", "plan"):
            if up and not rec.get(k) and up.get(k):
                rec[k] = up[k]
    rec["id"] = new_id(root, {r["id"] for r in idx})
    rec["created"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    rec.pop("superseded_by", None)
    write(path(root, rec["id"]), rec)
    if old:
        old["superseded_by"] = rec["id"]
        write(path(root, old["id"]), old)
        for r in idx:
            if r["id"] == old["id"]:
                r["superseded_by"] = rec["id"]
    idx.append({k: rec.get(k) for k in INDEX_KEYS})
    save_index(root, idx)
    return rec["id"], tips


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    opt, val = {}, ("--root", "--episode", "--prompt", "--shot", "--field", "--cards", "--limit", "--from", "--set", "--note")
    for f in val:
        if f in a:
            k = a.index(f)
            if k + 1 >= len(a):
                print(f"{f} 后面要跟内容")
                return 2
            opt[f] = a[k + 1]
            del a[k:k + 2]
    for f in ("--around", "--full", "--all"):
        if f in a:
            opt[f] = True
            a.remove(f)
    cmd, arg = a[0], (a[1] if len(a) > 1 else None)
    root = os.path.abspath(opt["--root"]) if "--root" in opt else find_root(os.getcwd())

    if cmd == "save":
        root = root or os.getcwd()
        rec = {}
        if arg:
            rec = json.load(open(arg, encoding="utf-8") if arg != "-" else sys.stdin)
        if "--set" in opt:
            rec.update(json.load(open(opt["--set"], encoding="utf-8")))
        if "--from" in opt:
            rec["supersedes"] = opt["--from"]
        if "--prompt" in opt:
            rec["prompt"] = open(opt["--prompt"], encoding="utf-8").read().strip()
        if not rec.get("prompt"):
            print("错误：没有提示词。用 --prompt 文件，或在 record 里写 prompt")
            return 2
        i, tips = save(root, rec)
        print(i)
        for t in tips:
            print("[提醒]", t)
        return 0

    if not root or not os.path.isdir(os.path.join(root, DIRNAME)):
        print(f"NOT_FOUND: 当前目录及上级目录中没有 {DIRNAME}/ 账本。")
        return 1
    idx = load_index(root)
    if opt.get("--episode"):
        shown = [r for r in idx if opt["--episode"] in str(r.get("episode") or "")]
    else:
        shown = idx

    if cmd in ("get", "versions", "chain", "used"):
        rec = read_rec(root, arg) if arg else None
        if not rec:
            print(f"NOT_FOUND: 账本中没有 {norm(arg) if arg else '（没写 ID）'}。最近的：{', '.join(r['id'] for r in idx[-6:])}")
            return 1
    if cmd == "get":
        if opt.get("--full"):
            print(head(rec) + "\n" + card(rec))
            for k, v in rec.items():
                if k not in ("cams", "id", "title", "episode", "mode", "format", "prev", "supersedes", "plan", "locks", "handoff", "prompt") and v:
                    print(f"[{k}]\n{as_text(v)}")
            print("—— 提示词 ——\n" + rec.get("prompt", ""))
        elif opt.get("--shot") or opt.get("--field"):
            if opt.get("--field"):
                print("\n".join(pick_field(rec, x) for x in re.split(r"[,，、]", opt["--field"]) if x))
            if opt.get("--shot"):
                print(pick_shots(rec, opt["--shot"], opt.get("--around")))
        else:
            ss = shots(rec.get("prompt"))
            print(head(rec) + (f"\n镜头: {ss[0][0]}–{ss[-1][0]}" if ss else "") + "\n" + card(rec))
        note = version_note(idx, rec)
        if note:
            print(note)
    elif cmd == "versions":
        vs, live, used = status(idx, rec["id"])
        for r in vs:
            print(f"{r['id']}  {r.get('created') or ''}  {r.get('title') or ''}" + ("  ←最新" if r["id"] == live else "") + ("  ★成片版" if r["id"] == used else ""))
        if not used:
            print("还没有标记哪一版出过片")
    elif cmd == "chain":
        by, seen, i, chain = {r["id"]: r for r in idx}, set(), rec["id"], []
        while i and i in by and i not in seen:
            seen.add(i)
            chain.append(by[i])
            i = by[i].get("prev")
        for r in reversed(chain):
            _, live, used = status(idx, r["id"])
            other = used or live
            print(line({**r, "superseded_by": None}) + (f"  （{'成片用' if used else '最新是'} {other}）" if other and other != r["id"] else ""))
        for r in list(reversed(chain[:int(opt.get("--cards", 0))])):
            print(f"\n{r['id']}\n{card(read_rec(root, r['id']))}")
    elif cmd == "used":
        rec["generated"] = {"at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "note": opt.get("--note", "")}
        write(path(root, rec["id"]), rec)
        for r in idx:
            if r["id"] == rec["id"]:
                r["generated"] = rec["generated"]["at"]
        save_index(root, idx)
        print(f"已标记 {rec['id']} 为成片版")
    elif cmd == "find":
        lim, w = int(opt.get("--limit", 20)), arg or ""
        hit = [r for r in shown if w in f"{r['id']} {r.get('title')} {r.get('episode')}"]
        if not hit:
            for r in reversed(shown):          # 标题里没有才翻正文，只打印命中的那一句
                x = read_rec(root, r["id"]) or {}
                t = f"{x.get('script') or ''}\n{x.get('prompt') or ''}"
                k = t.find(w)
                if w and k >= 0:
                    hit.append({**r, "title": f"{r.get('title') or ''}  …{t[max(0, k - 12):k + 24]}…".replace("\n", " ")})
                if len(hit) >= lim:
                    break
        for r in hit[-lim:]:
            print(line(r))
        if not hit:
            print("没有找到")
            return 1
    elif cmd == "list":
        rows = [r for r in shown if opt.get("--all") or not r.get("superseded_by") or r.get("generated")]
        for r in rows:
            print(line(r))
        if len(rows) < len(shown):
            print(f"（另有 {len(shown) - len(rows)} 个旧版没列，加 --all 看）")
    elif cmd == "resume":
        live = [r for r in shown if not r.get("superseded_by")]
        if not live:
            print("账本是空的")
            return 1
        for r in live[-5:]:
            print(line(r))
        rec = read_rec(root, live[-1]["id"])
        print("\n最后一段：\n" + head(rec) + "\n" + card(rec))
        vs, _, used = status(idx, rec["id"])
        print(f"改过 {len(vs) - 1} 次；" + (f"成片版是 {used}" if used else "还没有标记成片版"))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
