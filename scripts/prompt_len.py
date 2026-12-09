#!/usr/bin/env python3
"""统计提示词字数，检查硬上限：文戏 2000 字，武戏 3000 字。

用法：
  python3 prompt_len.py prompt.txt          # 文戏（默认上限 2000）
  python3 prompt_len.py prompt.txt --wu     # 武戏（上限 3000）
  pbpaste | python3 prompt_len.py [--wu]    # 从标准输入统计

计数口径：提示词代码块里的全部字符（汉字、字母、数字、标点、@ 引用、括号都算），
不算空格和换行。含打斗镜头的段落（含文武混合段）按武戏算。超过上限时退出码为 1。
"""
import sys

def count(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())

def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--wu"]
    limit = 3000 if "--wu" in sys.argv[1:] else 2000
    text = open(args[0], encoding="utf-8").read() if args else sys.stdin.read()
    n = count(text)
    if n > limit:
        print(f"{n} 字，超过 {limit} 字上限 {n - limit} 字")
        return 1
    print(f"{n} 字（上限 {limit}）")
    return 0

if __name__ == "__main__":
    sys.exit(main())
