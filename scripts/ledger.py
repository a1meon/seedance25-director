#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ledger.py —— Seedance 提示词「段落账本」：给每一段提示词发唯一 ID，并跨对话找回。

账本放在项目文件夹的 seedance_ledger/ 里（每段一个 JSON + 一个 index.json）。
任何对话只要在同一个项目文件夹里，就能凭 ID 找回上一段的提示词和交接卡。

  python3 ledger.py save  record.json [--root 项目目录]   保存一段，打印新 ID
                                  加 --prompt work.txt 时提示词直接取自文件
  python3 ledger.py get   SD-XXXXXX   [--root 项目目录]   读取一段（含交接卡与完整提示词）
  python3 ledger.py chain SD-XXXXXX   [--root 项目目录]   沿 prev 往前回溯整条剧情链（只列交接卡）
  python3 ledger.py list  [--episode 第3集] [--root 项目目录]

record.json 字段（除 prompt 外都可省略）：
  title      本段一句话标题
  project    项目/剧名          episode  集数/场次
  mode       wen | wu | mixed   format   film | series | short
  prev       剧情上承接的上一段 ID（续写时填）
  supersedes 被本段取代的旧 ID（同一段的修改版时填；旧记录保留并标记为已被取代）
  script     本段对应的剧本原文
  prompt     最终提交给 Seedance 的提示词全文
  handoff    交接卡（对象）：end_blocking 结尾站位 / end_pose 结尾姿态与动作趋势 /
             end_emotion 各角色结尾情绪与强度 / props 道具归属与状态 / wardrobe 服装妆发伤痕泪痕等状态 /
             axis 轴线与机位侧 / last_frame 最后一个画面的景别与构图 / style 视觉风格 /
             sound 声音状态 / open_threads 未完成的动作或悬念
"""
import json, os, sys, random, datetime

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 去掉易混淆的 0 O 1 I
DIRNAME = "seedance_ledger"


def find_root(start):
    d = os.path.abspath(start)
    while True:
        if os.path.isdir(os.path.join(d, DIRNAME)):
            return d
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


def load_index(root):
    p = os.path.join(root, DIRNAME, "index.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []


def save_index(root, idx):
    with open(os.path.join(root, DIRNAME, "index.json"), "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=1)


def new_id(existing):
    while True:
        i = "SD-" + "".join(random.SystemRandom().choice(ALPHABET) for _ in range(6))
        if i not in existing:
            return i


def norm(i):
    i = i.strip().upper().replace("—", "-").replace("_", "-").replace(" ", "")
    if not i.startswith("SD"):
        i = "SD-" + i
    if not i.startswith("SD-"):
        i = "SD-" + i[2:]
    return i


def read_rec(root, i):
    p = os.path.join(root, DIRNAME, norm(i) + ".json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


def show(rec, full=True):
    out = ["ID: %s%s" % (rec["id"], "   [已被 %s 取代]" % rec["superseded_by"] if rec.get("superseded_by") else "")]
    for k, label in (("title", "标题"), ("project", "项目"), ("episode", "集/场"), ("mode", "类型"),
                     ("format", "体裁"), ("prev", "承接自"), ("supersedes", "取代了"), ("created", "时间")):
        if rec.get(k):
            out.append("%s: %s" % (label, rec[k]))
    h = rec.get("handoff") or {}
    if h:
        out.append("—— 交接卡 ——")
        for k, v in h.items():
            out.append("  %s: %s" % (k, v))
    if full:
        if rec.get("script"):
            out += ["—— 对应剧本 ——", rec["script"]]
        out += ["—— 提示词 ——", rec.get("prompt", "")]
    return "\n".join(out)


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__); return 0
    root_arg, episode, prompt_file = None, None, None
    for flag in ("--root", "--episode", "--prompt"):
        if flag in a:
            k = a.index(flag)
            if flag == "--root": root_arg = a[k + 1]
            elif flag == "--prompt": prompt_file = a[k + 1]
            else: episode = a[k + 1]
            del a[k:k + 2]
    cmd = a[0]
    if cmd == "save":
        rec = json.load(open(a[1], encoding="utf-8") if a[1] != "-" else sys.stdin)
        if prompt_file:
            rec["prompt"] = open(prompt_file, encoding="utf-8").read().strip()
        if not rec.get("prompt"):
            print("错误：record 里必须有 prompt 字段"); return 2
        root = os.path.abspath(root_arg) if root_arg else (find_root(os.getcwd()) or os.getcwd())
        os.makedirs(os.path.join(root, DIRNAME), exist_ok=True)
        idx = load_index(root)
        rec["id"] = new_id({r["id"] for r in idx})
        rec["created"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        for k in ("prev", "supersedes"):
            if rec.get(k):
                rec[k] = norm(rec[k])
        if rec.get("supersedes"):
            old = read_rec(root, rec["supersedes"])
            if old:
                old["superseded_by"] = rec["id"]
                json.dump(old, open(os.path.join(root, DIRNAME, old["id"] + ".json"), "w", encoding="utf-8"),
                          ensure_ascii=False, indent=1)
                for r in idx:
                    if r["id"] == old["id"]:
                        r["superseded_by"] = rec["id"]
                if not rec.get("prev") and old.get("prev"):
                    rec["prev"] = old["prev"]      # 修改版继承原来的上文
        json.dump(rec, open(os.path.join(root, DIRNAME, rec["id"] + ".json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        idx.append({k: rec.get(k) for k in ("id", "title", "project", "episode", "mode", "prev", "supersedes", "created")})
        save_index(root, idx)
        print(rec["id"])
        return 0
    root = os.path.abspath(root_arg) if root_arg else find_root(os.getcwd())
    if not root or not os.path.isdir(os.path.join(root, DIRNAME)):
        print("NOT_FOUND: 当前目录及上级目录中没有 %s/ 账本。" % DIRNAME); return 1
    if cmd == "get":
        rec = read_rec(root, a[1])
        if not rec:
            print("NOT_FOUND: 账本中没有 %s。现有 ID：%s" % (norm(a[1]), ", ".join(r["id"] for r in load_index(root)[-12:])))
            return 1
        print(show(rec))
        if rec.get("superseded_by"):
            print("\n提示：这一段已有更新版本 %s，续写前请确认用户成片用的是哪一版。" % rec["superseded_by"])
    elif cmd == "chain":
        seen, i, chain = set(), norm(a[1]), []
        while i and i not in seen:
            seen.add(i)
            rec = read_rec(root, i)
            if not rec: break
            chain.append(rec); i = rec.get("prev")
        for rec in reversed(chain):
            print(show(rec, full=False)); print()
    elif cmd == "list":
        for r in load_index(root):
            if episode and episode not in str(r.get("episode", "")): continue
            print("%s  %-8s %-6s %s%s%s" % (r["id"], r.get("episode") or "-", r.get("mode") or "-", r.get("title") or "",
                  "  ←%s" % r["prev"] if r.get("prev") else "", "  [已被%s取代]" % r["superseded_by"] if r.get("superseded_by") else ""))
    else:
        print(__doc__); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
