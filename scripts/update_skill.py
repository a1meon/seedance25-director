#!/usr/bin/env python3
"""从 GitHub 检查并更新 seedance25-director skill。只在用户主动要求更新时运行。

用法：
  python3 update_skill.py check     # 只比较本地版本和仓库版本，不改任何文件
  python3 update_skill.py apply     # 仓库版本更新时：安装新版到 skills 目录，然后删除旧版目录

仓库：https://github.com/a1meon/seedance25-director （根目录 VERSION 文件记录版本号，如 2.1）
安装位置：<skills 目录>/seedance25-director-v<主>-<次>/，例如 seedance25-director-v2-1
skills 目录：本脚本所在 skill 的上一级目录；若不在 skills 目录里，则用 ~/.claude/skills
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

REPO = "a1meon/seedance25-director"
PREFIX = "seedance25-director"
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXCLUDE = {".git", ".github", "tests", "README.md", ".gitignore", ".DS_Store"}


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v))


def local_version():
    p = os.path.join(SKILL_DIR, "VERSION")
    if os.path.exists(p):
        return open(p).read().strip()
    m = re.search(r"-v(\d+)-(\d+)$", SKILL_DIR)
    return f"{m.group(1)}.{m.group(2)}" if m else "0.0"


def skills_root():
    parent = os.path.dirname(SKILL_DIR)
    if os.path.basename(parent) == "skills":
        return parent
    return os.path.expanduser("~/.claude/skills")


def fetch_repo(dest):
    """优先用 git（支持私有仓库，凭证来自 gh / git 凭证助手）。"""
    url = f"https://github.com/{REPO}.git"
    r = subprocess.run(["git", "clone", "--depth", "1", "-q", url, dest],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"无法获取仓库 {REPO}：{r.stderr.strip()}")


def remote_version_quick():
    try:
        with urllib.request.urlopen(
                f"https://raw.githubusercontent.com/{REPO}/main/VERSION", timeout=15) as f:
            return f.read().decode().strip()
    except Exception:
        return None


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("check", "apply"):
        sys.exit(__doc__)
    cmd = sys.argv[1]
    lv = local_version()

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        rv = remote_version_quick() if cmd == "check" else None
        if rv is None:
            fetch_repo(repo)
            rv = open(os.path.join(repo, "VERSION")).read().strip()

        print(f"本地版本：v{lv}（{SKILL_DIR}）")
        print(f"仓库版本：v{rv}（github.com/{REPO}）")
        if vtuple(rv) <= vtuple(lv):
            print("已是最新版，无需更新。")
            return
        if cmd == "check":
            print("仓库有新版本。运行 `update_skill.py apply` 安装。")
            return

        if not os.path.exists(os.path.join(repo, "SKILL.md")):
            sys.exit("仓库内容不完整（缺 SKILL.md），已取消更新。")
        root = skills_root()
        os.makedirs(root, exist_ok=True)
        major_minor = "-".join(str(x) for x in vtuple(rv)[:2])
        target = os.path.join(root, f"{PREFIX}-v{major_minor}")
        staging = target + ".installing"
        shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(repo, staging, ignore=lambda d, names: [n for n in names if n in EXCLUDE])
        # 校验新版
        skill_md = open(os.path.join(staging, "SKILL.md")).read()
        if f"name: {PREFIX}-v{major_minor}" not in skill_md:
            shutil.rmtree(staging)
            sys.exit("新版 SKILL.md 的 name 与版本号不符，已取消更新。")
        shutil.rmtree(target, ignore_errors=True)
        os.rename(staging, target)

        # 删除旧版：skills 目录下其他 seedance25-director / seedance25-director-v* 目录
        removed = []
        for name in os.listdir(root):
            p = os.path.join(root, name)
            if p == target or not os.path.isdir(p):
                continue
            if name == PREFIX or re.fullmatch(rf"{PREFIX}-v\d+-\d+", name):
                shutil.rmtree(p)
                removed.append(name)
        print(f"已安装新版：{target}")
        print("已删除旧版：" + ("、".join(removed) if removed else "无"))
        print("新版本在下一次调用 skill 时生效。")


if __name__ == "__main__":
    main()
