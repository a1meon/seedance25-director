#!/usr/bin/env python3
"""在 NAS 或本地的项目资产目录里找角色、场景、道具、音色素材。素材只读；mark 只往资产索引里记场次。

  python3 assets.py root                       看已登记的资产根目录
  python3 assets.py root add 目录 / root remove 目录
                                               登记一次，以后都从这里找。根目录是放各个项目文件夹的那一层
  python3 assets.py projects [剧名]             列出项目
  python3 assets.py list 剧名                   这个项目有哪些资产，每类一行
  python3 assets.py find 剧名 沈知微 婚房 陆沉:西装 [--ep 1-2]
                                               按名字找；冒号后面是造型或视角的关键词
                                               --ep 1-2 或 --ep 第3集：★ 写明用在这一场，☆ 同一集别的场
                                               --all 连旧版本也列
  python3 assets.py mark 剧名 1-2 文件...        记下这些素材用在 1-2 这一场，只加不减。文件写 find 列出的路径
                                               整集一次记：mark 剧名 场次.json，内容是 {"1-1": ["文件", …], …}
  python3 assets.py scripts 剧名                项目文件夹里的剧本文件
  python3 assets.py check 文件...               只查文件合不合 Seedance 的素材限制

剧名也可以直接给项目文件夹的路径。目录约定见 references/assets.md。
"""
import argparse
import difflib
import json
import os
import re
import struct
import sys
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor

CONFIG = os.environ.get("SEEDANCE_ASSETS_CONFIG") or os.path.join(os.path.expanduser("~"), ".seedance25-director", "assets.json")
IMAGE, AUDIO = (".png", ".jpg", ".jpeg", ".webp"), (".mp3", ".wav")
KINDS = (("角色", "角色|人物|人设"), ("场景", "场景"), ("道具", "道具"), ("音色", "音色|音频|声音"))
HOME_DIR = re.compile(r"资产库?$")
SKIP = re.compile(r"^[.~$@#]|缓存|^resources$|剧本", re.I)
DATED = re.compile(r"\d{6,8}[_\- ]")
# 类别里只用来分堆的文件夹，不是资产名
SORTING = re.compile(r"(?:通用|其他|其它|未分类|新建文件夹.*)|.*(?:角色|人物|场景|道具)(?:资产|图)?")
INDEX, DEPTH = "资产索引.json", 4
# 官方上限是 6000，但正好 6000 的图有时传不上去，所以按 5999 算
MAX_SIDE, MIN_SIDE, MAX_BYTES = 5999, 300, 30_000_000

for s in (sys.stdout, sys.stderr):
    if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="utf-8")


def nfc(s):
    return unicodedata.normalize("NFC", s)


def key(s):
    """比对用：忽略大小写、空格、书名号和标点。"""
    return re.sub(r"[\W_]+", "", nfc(s)).casefold()


def load(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def roots():
    r = load(CONFIG).get("roots")
    return [x for x in r if isinstance(x, str)] if isinstance(r, list) else []


def save_roots(items):
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({**load(CONFIG), "roots": items}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CONFIG)


def subdirs(path):
    try:
        with os.scandir(path) as it:
            return sorted((e.name for e in it if not re.match(r"[.~$@#]", e.name) and e.is_dir()), key=nfc)
    except OSError:
        return []


def kind_of(folder):
    name = nfc(folder)
    return next((k for k, p in KINDS if re.search(p, name)), None)


# ---------- 项目 ----------

def asset_home(path):
    """项目里放资产的那个文件夹；path 本身就是资产文件夹时返回它自己。"""
    return home_in(path, subdirs(path))


def home_in(path, subs):
    if len({kind_of(d) for d in subs} - {None}) >= 2:
        return path
    home = [d for d in subs if HOME_DIR.fullmatch(nfc(d))]
    return os.path.join(path, home[0]) if home else None


def project(path, home):
    base = os.path.basename(os.path.normpath(path))
    if HOME_DIR.fullmatch(nfc(base)):
        base = os.path.basename(os.path.dirname(os.path.normpath(path)))
    title = re.sub(r"^\d{6,8}[_\- ]+(?:[^_\- ]{1,4}[_\- ]+)?", "", nfc(base)) or nfc(base)
    index, old = load(os.path.join(home, INDEX)), load(os.path.join(home, "导出清单.json"))
    snap = old.get("snapshot") if isinstance(old.get("snapshot"), dict) else {}
    info = index.get("project") if isinstance(index.get("project"), dict) else {}
    extra = info.get("aliases") if isinstance(info.get("aliases"), list) else []
    was = snap.get("project") if isinstance(snap.get("project"), dict) else {}
    names = [title]
    for n in [info.get("name"), *extra, was.get("name")]:
        if isinstance(n, str) and key(n) and key(n) not in [key(x) for x in names]:
            names.append(nfc(n).strip("《》"))
    return {"path": path, "home": home, "names": names, "index": index, "old": snap}


def projects():
    """根目录下四层以内的项目，一部剧里按集分的也各算一个。同一个项目只算一次。"""
    out, seen = [], set()

    with ThreadPoolExecutor(12) as pool:
        level = roots()
        for depth in range(DEPTH + 1):
            below = []
            for path, subs in zip(level, pool.map(subdirs, level)):
                home = home_in(path, subs)
                if home and os.path.realpath(home) not in seen:
                    seen.add(os.path.realpath(home))
                    out.append((path, home))
                if home == path and not depth:
                    continue
                below += [os.path.join(path, d) for d in subs if not SKIP.search(nfc(d))
                          and not (home and (HOME_DIR.fullmatch(nfc(d)) or kind_of(d)))]
            level = below
        return list(pool.map(lambda x: project(*x), out))


def need_roots():
    items = roots()
    if not items:
        sys.exit("还没登记资产根目录。问用户项目都放在 NAS 或本地的哪个文件夹，再运行：assets.py root add 目录")
    gone = [r for r in items if not os.path.isdir(r)]
    for r in gone:
        print(f"[连不上] {r}　NAS 可能没连接，请用户在访达或资源管理器里先打开它", file=sys.stderr)
    if len(gone) == len(items):
        sys.exit(2)


def pick(name):
    if os.path.isdir(name):
        # 用户直接给了文件夹，就算目录分法认不出来也照样找
        return project(name, asset_home(name) or name)
    need_roots()
    every, q = projects(), key(name)
    if not q:
        sys.exit("剧名是空的")
    hit = [p for p in every if q in map(key, p["names"])]
    hit = hit or [p for p in every if any(q in key(n) or (len(key(n)) >= 2 and key(n) in q) for n in p["names"])]
    if len(hit) == 1:
        return hit[0]
    if hit:
        print(f"「{name}」对上了 {len(hit)} 个项目，请确认是哪个，再用路径查：")
    else:
        def near(p):
            return max(difflib.SequenceMatcher(None, q, key(n)).find_longest_match(0, len(q), 0, len(key(n))).size for n in p["names"])
        hit = [p for p in every if near(p) >= min(3, len(q))]
        print(f"没有叫「{name}」的项目。" + ("名字接近的，请用户确认：" if hit else "现有项目："))
        hit = hit or every
    for p in hit:
        print(f"- {' / '.join(p['names'])}　{p['path']}")
    sys.exit(2)


# ---------- 资产 ----------

def tidy(stem):
    """去掉下载时加的 (1) 和末尾的类别名。"""
    s = re.sub(r"(?:\s*\(\d+\))+$", "", stem.strip())
    return re.sub(r"[ _]+(?:角色|场景|道具|服饰道具|音色)(?:\.\w{3,4})?$", "", s).strip()


def episode_of(folder):
    """第三集、第3集、EP3、10 → 集数；别的返回 None。"""
    m = re.fullmatch(r"(?:第|EP?)?\s*(\d+|[一二三四五六七八九十]+)\s*集?", folder, re.I)
    if not m or not m.group(1).isdigit() and not re.search("[第集]", folder):
        return None
    return number(m.group(1))


def describe(rel):
    """相对路径 → 类别、资产名、造型、版本、按集分的文件夹。"""
    parts = nfc(rel).split("/")
    folders, stem = parts[:-1], os.path.splitext(parts[-1])[0]
    audio = parts[-1].lower().endswith(AUDIO)
    kind, episode = None, None
    if folders and kind_of(folders[0]):
        kind = kind_of(folders.pop(0))
    while folders:
        if episode_of(folders[0]) is not None:
            episode = episode_of(folders.pop(0))
        elif kind and SORTING.fullmatch(folders[0]):
            folders.pop(0)
        else:
            break
    if audio:
        kind = "音色"
    m = re.search(r"_v(\d+)$", stem, re.I)
    version = int(m.group(1)) if m else 0
    stem = tidy(stem[:m.start()] if m else stem)
    if folders:
        name, middle = folders[0], folders[1:]
        rest = stem[len(name):].strip(" _") if stem.startswith(name) else stem
        variant = " ".join([x for x in middle if x not in rest] + ([rest] if rest else []))
    else:
        # 开头的编号（DJ-018）不是资产名
        flat = re.sub(r"^[A-Z]{1,3}-?\d+[A-Z]? (?=\S)", "", re.sub(r"[ _]+", " ", stem))
        name, _, variant = flat.partition(" ")
    if audio:
        name = re.sub(r"\s*(?:的)?(?:音色|声音|音频)(?:参考)?$", "", name) or name
        variant = "" if key(variant) in ("音色", "音色参考") else variant
    return {"kind": kind or "未分类", "name": name, "variant": variant, "version": version, "episode": episode}


def texts(v):
    return [str(x) for x in v if isinstance(x, (str, int))] if isinstance(v, list) else [str(v)] if v and isinstance(v, (str, int)) else []


def scan(p):
    notes = {}
    for it in p["old"].get("items") or []:
        if isinstance(it, dict) and isinstance(it.get("target"), str):
            notes[nfc(it["target"])] = {"usage": texts(it.get("usage_note")), "note": it.get("note") or ""}
    files = p["index"].get("files")
    for rel, it in (files.items() if isinstance(files, dict) else ()):
        if isinstance(it, dict):
            notes.setdefault(nfc(rel), {}).update(it)
    out, same = [], {}
    for d, subs, names in os.walk(p["home"]):
        subs[:] = sorted((x for x in subs if not SKIP.search(nfc(x))), key=nfc)
        for f in sorted(names, key=nfc):
            if re.match(r"[.~$@#]", f) or not f.lower().endswith(IMAGE + AUDIO):
                continue
            full = os.path.join(d, f)
            rel = os.path.relpath(full, p["home"]).replace(os.sep, "/")
            a = describe(rel)
            extra = notes.get(nfc(rel), {})
            a.update(path=full, rel=rel, status=extra.get("status") or "", note=str(extra.get("note") or ""),
                     usage=texts(extra.get("usage")))
            if a["episode"] is not None:
                # 按集存的目录里同一张图每集一份：同名同大小的合并，集数记在一起
                try:
                    k = (key(a["name"]), key(a["variant"]), f.lower()[-4:], os.path.getsize(full))
                except OSError:
                    continue
                if k in same:
                    same[k]["usage"].append(f"第{a['episode']}集")
                    continue
                same[k] = a
                a["usage"].append(f"第{a['episode']}集")
            out.append(a)
    return out


def current(items):
    """每个造型只留最新版。放进资产目录的就是能用的，不看状态；“停用”是轻图修正后留下的旧图，跳过。
    造型名只要有一点不同就分开列，宁可多列一张，不悄悄丢掉。"""
    groups, out = {}, []
    for a in items:
        if a["status"] == "停用":
            continue
        # 不带版本号的文件名看不出谁新谁旧，各算各的
        g = (a["kind"], a["name"], a["variant"]) + (() if a["version"] else (a["rel"],))
        groups.setdefault(g, []).append(a)
    for g in groups.values():
        best = max(a["version"] for a in g)
        out += [a for a in g if a["version"] == best]
    return out


CN = {c: i for i, c in enumerate("零一二三四五六七八九")}


def number(s):
    if s.isdigit():
        return int(s)
    a, ten, b = s.partition("十")
    return (CN.get(a, 1) if ten else 0) * 10 + CN.get(b if ten else a, 0)


def places(text):
    """'1-2、2-1前序 第五集' → 场 {(1,2),(2,1)}，整集 {5}"""
    scenes = {(int(a), int(b)) for a, b in re.findall(r"(?<!\d)(\d{1,3})\s*[-－–]\s*(\d{1,3})(?!\d)", text)}
    whole = {number(x) for x in re.findall(r"第\s*(\d+|[一二三四五六七八九十]+)\s*集", text)}
    return scenes, whole


def used_in(a, ep):
    """2 = 写明用在这一场或这一集，1 = 写的是同一集的别的场，0 = 没写。"""
    scenes, whole = places(" ".join(a["usage"]))
    want, want_ep = places(ep)
    if re.fullmatch(r"\s*\d+\s*", ep):
        want_ep = {int(ep)}
    if scenes & want or whole & want_ep or {e for e, _ in scenes} & want_ep:
        return 2
    return int(bool(({e for e, _ in scenes} | whole) & {e for e, _ in want}))


# ---------- 素材限制 ----------

def image_size(path):
    with open(path, "rb") as f:
        h = f.read(32)
        if h[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", h[16:24])
        if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
            if h[12:16] == b"VP8X":
                return int.from_bytes(h[24:27], "little") + 1, int.from_bytes(h[27:30], "little") + 1
            if h[12:16] == b"VP8L":
                n = int.from_bytes(h[21:25], "little")
                return (n & 0x3FFF) + 1, (n >> 14 & 0x3FFF) + 1
            w, hh = struct.unpack("<HH", h[26:30])
            return w & 0x3FFF, hh & 0x3FFF
        if h[:2] != b"\xff\xd8":
            return None
        f.seek(2)
        while True:
            b = f.read(4)
            if len(b) < 4 or b[0] != 0xFF:
                return None
            if 0xC0 <= b[1] <= 0xCF and b[1] not in (0xC4, 0xC8, 0xCC):
                hh, w = struct.unpack(">xHH", f.read(5))
                return w, hh
            f.seek(struct.unpack(">H", b[2:])[0] - 2, 1)


RATE1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
RATE2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


def seconds(path):
    if path.lower().endswith(".wav"):
        with open(path, "rb") as f:
            if f.read(12)[8:] != b"WAVE":
                return None
            rate = 0
            while len(h := f.read(8)) == 8:
                n = struct.unpack("<I", h[4:])[0]
                if h[:4] == b"data":
                    return min(n, os.path.getsize(path) - f.tell()) / rate if rate else None
                body = f.read(n + n % 2) if h[:4] == b"fmt " else f.seek(n + n % 2, 1)
                if h[:4] == b"fmt ":
                    rate = struct.unpack("<I", body[8:12])[0]
        return None
    with open(path, "rb") as f:
        h, start = f.read(10), 0
        if h[:3] == b"ID3":
            start = 10 + (h[6] << 21 | h[7] << 14 | h[8] << 7 | h[9])
        f.seek(start)
        b = f.read(65536)
    for i in range(len(b) - 4):
        v, rate, hz = b[i + 1] >> 3 & 3, b[i + 2] >> 4, b[i + 2] >> 2 & 3
        if b[i] == 0xFF and b[i + 1] >> 5 == 7 and v != 1 and b[i + 1] >> 1 & 3 == 1 and 0 < rate < 15 and hz < 3:
            freq = (44100, 48000, 32000)[hz] // {3: 1, 2: 2, 0: 4}[v]
            x = max(b.find(b"Xing", i, i + 60), b.find(b"Info", i, i + 60))
            if x > 0 and b[x + 7] & 1:
                return struct.unpack(">I", b[x + 8:x + 12])[0] * (1152 if v == 3 else 576) / freq
            return (os.path.getsize(path) - start - i) * 8 / ((RATE1 if v == 3 else RATE2)[rate] * 1000)
    return None


def limits(path):
    """返回 (尺寸或时长, [超限的地方])。"""
    try:
        size = os.path.getsize(path)
        if path.lower().endswith(AUDIO):
            t = seconds(path)
            bad = [] if t is None or 2 <= t <= 30 else ["单段要在 2–30 秒"]
            if size > 15_000_000:
                bad.append("超过 15 MB")
            return (f"{t:.1f} 秒" if t is not None else "时长读不出"), bad
        wh = image_size(path)
    except (OSError, ValueError, IndexError, struct.error):
        return "读不出", ["文件打不开或已损坏"]
    bad = [f"{size / 1e6:.1f} MB，要小于 30 MB"] if size >= MAX_BYTES else []
    if not wh or not min(wh):
        return "尺寸读不出", bad
    w, h = wh
    if max(w, h) > MAX_SIDE:
        bad.append(f"长边超过 {MAX_SIDE}")
    if min(w, h) < MIN_SIDE:
        bad.append(f"短边不到 {MIN_SIDE}")
    if not 0.4 <= w / h <= 2.5:
        bad.append(f"宽高比 {w / h:.2f}，要在 0.4–2.5")
    return f"{w}×{h}", bad


# ---------- 命令 ----------

def match(items, term):
    """返回 (名字对上的, 名字里带着这个词的)。"""
    name, _, want = re.sub("：", ":", term).partition(":")
    q, words = key(name), [key(w) for w in re.split(r"[,，、\s]+", want) if key(w)]
    if not q:
        return [], []

    def called(x):
        n = key(x["name"])
        return n == q or x["kind"] == "音色" and len(q) >= 2 and (q in n or len(n) >= 2 and n in q)

    exact = [x for x in items if called(x)]
    near = [x for x in items if x not in exact and (q in key(x["name"]) or len(key(x["name"])) >= 2 and key(x["name"]) in q)]
    if not any(x["kind"] != "音色" for x in exact):
        exact, near = exact + near, []
    if words:
        exact = [x for x in exact if x["kind"] == "音色" or all(w in key(x["variant"] + x["note"]) for w in words)]
    return exact, near


def line(a, ep):
    size, bad = limits(a["path"])
    bits = [a["kind"], a["name"] + (f"｜{a['variant']}" if a["variant"] else "｜默认"), size]
    if a["usage"]:
        bits.append("用于 " + " ".join(a["usage"]))
    if a["note"]:
        bits.append(a["note"])
    star = ("", "☆ ", "★ ")[used_in(a, ep) if ep else 0]
    return f"{star}{'　'.join(bits)}\n    {a['rel']}" + (f"\n    [超限] {'；'.join(bad)}" if bad else "")


def cmd_find(o):
    p = pick(o.project)
    found = scan(p)
    items = found if o.all else current(found)
    print(f"项目：{' / '.join(p['names'])}\n目录：{p['home']}\n（下面的路径都接在这个目录后面）")
    missing, unknown = 0, 0
    for term in o.terms:
        exact, near = match(items, term)
        exact.sort(key=lambda x: (-used_in(x, o.ep) if o.ep else 0, [k for k, _ in KINDS].index(x["kind"]) if x["kind"] != "未分类" else 9, x["rel"]))
        print(f"\n## {term}（{len(exact)}）")
        for a in exact:
            print(line(a, o.ep))
        if not exact:
            missing += 1
            whole, _ = match(items, term.replace("：", ":").split(":")[0])
            if ":" in term.replace("：", ":") and whole:
                print("没有这个造型。现有：" + "、".join(a["variant"] or "默认" for a in whole))
            else:
                unknown += 1
                names = {key(a["name"]): a["name"] for a in items}
                close = difflib.get_close_matches(key(term.split(":")[0]), names, 3, 0.5)
                print("没找到。" + ("名字接近的：" + "、".join(names[c] for c in close) if close else ""))
        elif near:
            print("名字里也有这个词：" + "、".join(sorted({a["name"] for a in near})))
    if unknown:
        print("\n## 现有资产（剧本和资产叫法不同时，从这里对）")
        overview(items, 60)
    return 1 if missing else 0


def overview(items, most=None):
    """每类一行：名字×造型数。most 限制每类列多少个。"""
    for kind in [k for k, _ in KINDS] + ["未分类"]:
        count = {}
        for a in items:
            if a["kind"] == kind:
                count[a["name"]] = count.get(a["name"], 0) + 1
        if count:
            print(f"{kind}（{len(count)}）：" + "、".join(n + (f"×{c}" if c > 1 else "") for n, c in list(count.items())[:most])
                  + ("……" if most and len(count) > most else ""))


def cmd_list(o):
    p = pick(o.project)
    items = current(scan(p))
    print(f"项目：{' / '.join(p['names'])}\n目录：{p['home']}")
    overview(items)
    if not items:
        print("还没有资产")
    return 0


def update_index(home, change, wait=15):
    """和轻图共用一把锁，两边同时写也不会互相盖掉。索引坏了就不写。"""
    path, guard = os.path.join(home, INDEX), os.path.join(home, ".资产索引.qingtu-lock")
    until = time.time() + wait
    while True:
        try:
            os.close(os.open(guard, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if time.time() > until:  # 别的电脑中途断开留下的
                try:
                    os.remove(guard)
                except OSError:
                    pass
            else:
                time.sleep(0.12)
    tmp = os.path.join(home, f".{uuid.uuid4()}.qingtu-tmp")
    try:
        data = {}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8-sig") as f:
                    data = json.load(f)
            except ValueError:
                data = None
            if not isinstance(data, dict):
                sys.exit(f"{path} 读不了，没有记场次")
        data.setdefault("schema", 1)
        if not isinstance(data.get("files"), dict):
            data["files"] = {}
        change(data["files"])
        data["updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        for f in (tmp, guard):
            try:
                os.remove(f)
            except OSError:
                pass


def cmd_mark(o):
    if o.ep.lower().endswith(".json"):
        plan = load(o.ep)
        if not plan or not all(isinstance(v, list) for v in plan.values()):
            sys.exit('场次文件要写成 {"1-1": ["文件", …], …}')
    elif o.files:
        plan = {o.ep: o.files}
    else:
        sys.exit("要写用了哪些文件")
    p = pick(o.project)
    have = {nfc(a["rel"]): a for a in scan(p)}
    todo, asked = {}, 0
    for ep, files in plan.items():
        marks = [x for x in re.split(r"[,，、\s]+", ep) if x]
        if not marks or not all(re.fullmatch(r"\d{1,3}[-－–]\d{1,3}|第?\d{1,3}集", x) for x in marks):
            sys.exit(f"场次写成 1-2，或 第3集，不能是「{ep}」。什么都没记")
        for f in files:
            rel = nfc(os.path.relpath(f, p["home"]).replace(os.sep, "/") if os.path.isabs(f) else f)
            if rel not in have:
                sys.exit(f"资产目录里没有 {f}。什么都没记")
            asked += 1
            new = [m for m in marks if m not in have[rel]["usage"] and m not in todo.get(rel, [])]
            if new:
                todo.setdefault(rel, []).extend(new)
    if todo:
        def change(files):
            for rel, new in todo.items():
                k = next((x for x in files if nfc(x) == rel), rel)
                it = files[k] if isinstance(files.get(k), dict) else {}
                now = texts(it["usage"]) if "usage" in it else have[rel]["usage"]
                files[k] = {**it, "usage": now + [m for m in new if m not in now]}
        update_index(p["home"], change)
    print(f"给 {len(todo)} 个素材记了场次" if todo else f"这 {asked} 个素材之前都记过了")
    return 0


def cmd_scripts(o):
    """文件名或上级文件夹带“剧本”的，和剧名开头的文档。"""
    p = pick(o.project)
    top = p["path"] if os.path.normpath(p["path"]) != os.path.normpath(p["home"]) or not HOME_DIR.search(nfc(os.path.basename(p["home"]))) else os.path.dirname(p["home"])
    found = []
    for d, subs, names in os.walk(top):
        deep = os.path.relpath(d, top).count(os.sep)
        subs[:] = [x for x in subs if not re.match(r"[.~$@#]", x)] if deep < 2 else []
        for f in names:
            full = os.path.join(d, f)
            if re.match(r"[.~$@#]", f) or not f.lower().endswith((".docx", ".doc", ".pdf", ".md", ".txt", ".fountain")):
                continue
            where = nfc(os.path.relpath(full, top))
            if "剧本" in where or any(len(key(n)) >= 2 and key(n) in key(f) for n in p["names"]):
                found.append((os.path.getmtime(full), full))
    for t, full in sorted(found, reverse=True):
        print(f"- {time.strftime('%Y-%m-%d', time.localtime(t))}　{full}")
    if not found:
        print("项目文件夹里没有剧本")
    return 0


def cmd_projects(o):
    need_roots()
    q = key(o.name or "")
    for p in projects():
        if not q or any(q in key(n) for n in p["names"]):
            print(f"- {' / '.join(p['names'])}　{p['path']}")
    return 0


def cmd_root(o):
    items = roots()
    if o.action:
        if not o.dir:
            sys.exit("要写目录")
        d = os.path.abspath(os.path.expanduser(o.dir))
        if o.action == "add":
            if not os.path.isdir(d):
                sys.exit(f"打不开 {d}。NAS 要先连接；Windows 上先把 NAS 映射成盘符")
            items = items if d in items else items + [d]
        else:
            items = [x for x in items if x != d]
        save_roots(items)
    for r in items:
        print(f"- {r}" + ("" if os.path.isdir(r) else "　[连不上]"))
    if not items:
        print("还没登记")
    return 0


def cmd_check(o):
    code = 0
    for f in o.files:
        size, bad = limits(f)
        code = code or int(bool(bad))
        print(f"{'[超限] ' if bad else '[可用] '}{os.path.basename(f)}　{size}" + (f"　{'；'.join(bad)}" if bad else ""))
    return code


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("root")
    c.add_argument("action", nargs="?", choices=("add", "remove"))
    c.add_argument("dir", nargs="?")
    c.set_defaults(run=cmd_root)
    c = sub.add_parser("projects")
    c.add_argument("name", nargs="?")
    c.set_defaults(run=cmd_projects)
    c = sub.add_parser("list")
    c.add_argument("project")
    c.set_defaults(run=cmd_list)
    c = sub.add_parser("find")
    c.add_argument("project")
    c.add_argument("terms", nargs="+")
    c.add_argument("--ep", default="")
    c.add_argument("--all", action="store_true")
    c.set_defaults(run=cmd_find)
    c = sub.add_parser("mark")
    c.add_argument("project")
    c.add_argument("ep")
    c.add_argument("files", nargs="*")
    c.set_defaults(run=cmd_mark)
    c = sub.add_parser("scripts")
    c.add_argument("project")
    c.set_defaults(run=cmd_scripts)
    c = sub.add_parser("check")
    c.add_argument("files", nargs="+")
    c.set_defaults(run=cmd_check)
    o = ap.parse_args()
    return o.run(o)


if __name__ == "__main__":
    sys.exit(main())
