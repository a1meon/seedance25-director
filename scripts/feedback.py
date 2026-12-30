#!/usr/bin/env python3
"""把 skill 的问题反馈交给作者。只在用户说要提交反馈时运行。流程见 references/feedback.md。

内容发到作者的代收点，存进作者的私有仓库，只有作者能看到。用户不用注册、不用登录。

  python3 feedback.py status        能不能提交，以前交过哪些
  python3 feedback.py agree         用户知道内容会发给作者并同意后记一次，以后不再问
  python3 feedback.py submit 正文.md --title 标题 [--names 真名,真名] [--image 图.png#说明]... [--prompts 完整提示词.md]
                                    检查后提交，打印反馈编号
                                    --to FB-编号  补充到自己以前交过的那条下面
                                    --dry-run     只检查不提交
"""
import argparse
import hashlib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import uuid

# 同一个代收点的两个网址，前一个连不上就用后一个。
RELAYS = os.environ.get("SEEDANCE_FEEDBACK_RELAY", "https://feedback.halframe.com https://seedance-feedback.a1meon.workers.dev").split()
HOME = os.path.join(os.path.expanduser("~"), ".seedance25-director")
STATE = os.path.join(HOME, "feedback.json")
MEDIA = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4")

for s in (sys.stdout, sys.stderr):
    if hasattr(s, "reconfigure"):
        s.reconfigure(encoding="utf-8")


def state(**new):
    try:
        data = json.load(open(STATE, encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if new:
        data.update(new)
        os.makedirs(HOME, exist_ok=True)
        json.dump(data, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return data


def relay(path, fields=None, files=(), timeout=60):
    """返回 (状态码, 数据)。状态码 0 表示连不上或没等到结果；换网址重发不会重复，编号由内容算出。"""
    for base in RELAYS:
        code, data = send(base + path, fields, files, timeout)
        if code:
            break
    return code, data


def send(url, fields, files, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": "seedance25-director"})
    if fields is not None:
        mark, parts = uuid.uuid4().hex, []
        for k, v in fields.items():
            parts.append(f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for file, label in files:
            label = re.sub(r'["\r\n]', "", label)
            parts.append(f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="{label}"\r\n'
                         "Content-Type: application/octet-stream\r\n\r\n".encode() + open(file, "rb").read() + b"\r\n")
        req.data = b"".join(parts) + f"--{mark}--\r\n".encode()
        req.add_header("Content-Type", f"multipart/form-data; boundary={mark}")
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats()["x509_ca"] and os.path.exists("/etc/ssl/cert.pem"):
        ctx.load_verify_locations("/etc/ssl/cert.pem")  # python.org 版 Python 没带证书
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as f:
            return f.status, json.loads(f.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except ValueError:
            return e.code, {"error": f"代收点返回 {e.code}"}
    except (OSError, ValueError) as e:
        return 0, {"error": str(getattr(e, "reason", e))}


def problems(title, body, prompts, names):
    """会泄露隐私或明显写坏的地方。返回空列表才能提交。"""
    bad = []
    for where, text in (("标题", title), ("正文", body), ("完整提示词", prompts)):
        for n in names:
            if n in text:
                bad.append(f"{where}里还有真名“{n}”，换成代称")
        for pat, what in ((r"/Users/[^\s/]+|/home/[^\s/]+|[A-Za-z]:\\Users\\", "本机路径"),
                          (r"\bSD-[A-Z0-9]{6}\b", "段落 ID"),
                          (r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}", "邮箱"),
                          (r"(?<!\d)1[3-9]\d{9}(?!\d)", "手机号"),
                          (r"https?://\S+|www\.\S+", "网址"),
                          (r"\b(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]{16,}", "密钥")):
            m = re.search(pat, text)
            if m:
                bad.append(f"{where}里有{what}：{m.group(0)[:12]}…，删掉")
    if not title.strip():
        bad.append("没有标题")
    if len(title) > 80:
        bad.append(f"标题 {len(title)} 字，缩到 80 字以内")
    if re.search(r"<(?:html|body|div|style|script)\b", body, re.I):
        bad.append("正文是网页代码，改成 Markdown")
    if not re.match(r"skill[^\n]*\d+\.\d+", body, re.I):
        bad.append("正文第一行没写 skill 版本，如“skill v6.5 · Seedance 2.6”")
    if len(body) > 6000:
        bad.append(f"正文 {len(body)} 字，太长；完整提示词放进 --prompts，正文只留起作用的几句")
    return bad


def cmd_status(_):
    code, data = relay("/", timeout=15)
    ready = code == 200 and data.get("ok")
    if ready:
        print("[可以提交] 不用注册和登录")
    elif code == 200:
        print("[暂停] 作者的代收点还没开放，正文先留在本机")
    else:
        print("[连不上] ", data.get("error", code), "→ 多半是网络，请用户换个网络再试；正文先留在本机")
    if not state().get("agreed"):
        print("[首次] 还没告诉过用户内容会发给作者。说明后得到同意，运行 feedback.py agree")
    for s in state().get("sent", [])[-10:]:
        print("交过：", s["date"], s["id"], s["title"])
    return 0 if ready else 1


def cmd_agree(_):
    state(agreed=time.strftime("%Y-%m-%d"))
    print("已记下，以后直接提交，不再问")
    return 0


def cmd_submit(a):
    body = open(a.body, encoding="utf-8").read().strip()
    prompts = open(a.prompts, encoding="utf-8").read().strip() if a.prompts else ""
    names = [n.strip() for n in re.split(r"[,，、]", a.names) if n.strip()]
    title = a.title or ("补充" if a.to else "")
    bad, files = problems(title, body, prompts, names), []
    if a.to and not re.fullmatch(r"FB-[0-9A-F]{10}", a.to):
        bad.append("--to 填反馈编号，如 FB-1A2B3C4D5E")
    for img in a.image:
        path, _, label = img.partition("#")
        label = label or os.path.splitext(os.path.basename(path))[0]
        files.append((path, label))
        if not os.path.isfile(path):
            bad.append(f"找不到附件：{path}")
        elif not path.lower().endswith(MEDIA):
            bad.append(f"附件只能是图片或 MP4：{os.path.basename(path)}")
        elif os.path.getsize(path) > 5e6:
            bad.append(f"附件超过 5 MB，截短或压小：{os.path.basename(path)}")
        for n in names:
            if n in label:
                bad.append(f"附件说明里有真名“{n}”，用 图.png#说明 换掉")
    if len(files) > 6 or sum(os.path.getsize(f) for f, _ in files if os.path.isfile(f)) > 10e6:
        bad.append("附件太多：最多 6 个，总共不超过 10 MB")
    if bad:
        print("\n".join("[必须改] " + b for b in bad))
        return 1
    if a.dry_run:
        print(f"检查通过，没有提交。{'补充到 ' + a.to if a.to else '标题：' + title}；附件 {len(files)} 个；完整提示词 {'有' if prompts else '无'}")
        return 0
    if not state().get("agreed"):
        print("[首次] 先告诉用户：提示词原句和截图会发给 skill 作者，只有作者能看到。同意后运行 feedback.py agree，再提交")
        return 1
    # 同样的内容算出同样的校验码，断网重交不会变成两条。
    key = hashlib.sha256("\0".join([title, a.to, body, prompts]).encode()).hexdigest()
    code, data = relay("/submit", {"title": title, "body": body, "prompts": prompts, "to": a.to, "key": key}, files, 180)
    if code == 200 and data.get("id"):
        if not a.to:
            sent = [x for x in state().get("sent", []) if x["id"] != data["id"]]
            state(sent=sent + [{"date": time.strftime("%Y-%m-%d"), "id": data["id"], "title": title}])
        print("已提交，反馈编号：", data["id"])
        return 0
    print("没有提交成功：", data.get("error", code))
    if code == 0 or code >= 500:
        print("正文和截图先别删。过一会儿或换个网络，重新运行同一条命令，不会重复")
    return 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("agree")
    p = sub.add_parser("submit")
    p.add_argument("body")
    p.add_argument("--title", default="")
    p.add_argument("--to", default="", help="自己以前交过的反馈编号")
    p.add_argument("--names", default="", help="不能出现的真名，逗号分隔")
    p.add_argument("--image", action="append", default=[])
    p.add_argument("--prompts")
    p.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    sys.exit(globals()["cmd_" + a.cmd](a))


if __name__ == "__main__":
    main()
