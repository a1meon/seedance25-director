#!/usr/bin/env python3
"""统计提示词字数，检查 2000 字硬上限。

用法：
  python3 prompt_len.py prompt.txt        # 统计文件
  pbpaste | python3 prompt_len.py         # 从标准输入统计

计数口径：提示词代码块里的全部字符（汉字、字母、数字、标点、@ 引用、括号都算），
不算空格和换行。超过 2000 字时退出码为 1。
"""
import sys

LIMIT = 2000

def count(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())

def main() -> int:
    text = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else sys.stdin.read()
    n = count(text)
    if n > LIMIT:
        print(f"{n} 字，超过 {LIMIT} 字上限 {n - LIMIT} 字")
        return 1
    print(f"{n} 字（上限 {LIMIT}）")
    return 0

if __name__ == "__main__":
    sys.exit(main())
