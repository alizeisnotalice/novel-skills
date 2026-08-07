#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""novel-hanhua 的章节校验与合并工具。

check:
  python3 hanhua_check.py check --source <原文章节目录> --translated <汉化目录>
  按文件名匹配源/译文章节（普通：1_小说名.txt；外传/if：外伝_201_小说名.txt），
  对比段落数并报告漏章、多余译文与段落数差异。

merge:
  python3 hanhua_check.py merge --source <汉化目录> --out <汉化/全本_小说名.txt>
  按话数顺序合并译文章节，写入翻译后的作品信息页头。

纯 Python 标准库实现，无第三方依赖。
"""

import argparse
import re
import sys
from pathlib import Path

# 与 narou-downloader 一致的章节文件名：<编号>_<小说名>.txt 或 <分组>_<编号>_<小说名>.txt
CHAPTER_RE = re.compile(r"^(?:(\d+)|(外伝|外传|if|IF)_(\d+))_(.+)\.txt$")
FULLBOOK_RE = re.compile(r"^全本_(.+)\.txt$")


def chapter_key(filename):
    """解析章节文件名，返回 (话数, 分组) 元组；不是章节文件时返回 None。"""
    m = CHAPTER_RE.match(filename)
    if not m:
        return None
    if m.group(1) is not None:
        return int(m.group(1)), ""
    return int(m.group(3)), m.group(2)


def chapter_files(directory):
    """返回目录中的章节文件：{文件名: (话数, 分组)}，跳过全本、术语表和隐藏文件。"""
    result = {}
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.name.startswith("."):
            continue
        if path.suffix.lower() != ".txt":
            continue
        key = chapter_key(path.name)
        if key is not None:
            result[path.name] = key
    return result


def count_paragraphs(path):
    """按空行（含全角空格占位行）分隔统计段落数（含标题块）。"""
    text = path.read_text(encoding="utf-8")
    count = 0
    in_block = False
    for line in text.split("\n"):
        if line.strip():
            if not in_block:
                count += 1
                in_block = True
        else:
            in_block = False
    return count


def cmd_check(args):
    source_dir = Path(args.source)
    trans_dir = Path(args.translated)
    if not source_dir.is_dir():
        sys.exit(f"错误：源目录不存在：{source_dir}")
    if not trans_dir.is_dir():
        sys.exit(f"错误：汉化目录不存在：{trans_dir}")

    sources = chapter_files(source_dir)
    if args.until is not None:
        sources = {name: key for name, key in sources.items() if key[0] <= args.until}
    translations = chapter_files(trans_dir)
    by_key = {}
    for name, key in translations.items():
        by_key.setdefault(key, []).append(name)
    source_keys = set(sources.values())

    errors = []
    warnings = []
    for name, key in sorted(sources.items(), key=lambda x: (x[1][0], x[1][1], x[0])):
        matched = by_key.get(key, [])
        if not matched:
            errors.append(f"缺译文：{name}")
            continue
        tname = matched[0]
        src_paras = count_paragraphs(source_dir / name)
        tgt_paras = count_paragraphs(trans_dir / tname)
        if src_paras != tgt_paras:
            warnings.append(
                f"段落数差异：{name}（源 {src_paras} 段） vs {tname}（译 {tgt_paras} 段）"
            )
        else:
            print(f"OK：{name} -> {tname}（{src_paras} 段）")

    for key, names in sorted(by_key.items(), key=lambda x: (x[0][0], x[0][1])):
        for name in names:
            if key not in source_keys:
                errors.append(f"多余译文：{name}")

    if errors:
        print("\n".join(errors))
        sys.exit(1)
    if warnings:
        print("\n".join(warnings))
        print(f"警告：{len(warnings)} 处段落数差异，请人工确认后修正。")
        sys.exit(2)
    print(f"校验通过：{len(sources)} 个章节全部有对应译文且段落数一致。")


def cmd_merge(args):
    trans_dir = Path(args.source)
    out_path = Path(args.out)
    if not trans_dir.is_dir():
        sys.exit(f"错误：汉化目录不存在：{trans_dir}")

    chapters = sorted(
        chapter_files(trans_dir).items(),
        key=lambda x: (x[1][0], x[1][1], x[0]),
    )
    if not chapters:
        sys.exit("错误：汉化目录中没有可合并的译文章节。")

    m = FULLBOOK_RE.match(out_path.name)
    novel_name = m.group(1) if m else out_path.stem
    lines = [novel_name, "（由 novel-hanhua 汉化，译名以 术语表.md 为准）", ""]
    for name, _ in chapters:
        text = (trans_dir / name).read_text(encoding="utf-8").strip()
        lines.append(text)
        lines.append("")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"已合并 {len(chapters)} 个章节 -> {out_path}")


def main():
    parser = argparse.ArgumentParser(description="novel-hanhua 章节校验与合并工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="校验源/译文章节对应与段落数")
    p_check.add_argument("--source", required=True, help="原文章节目录（如 <小说名>/章节）")
    p_check.add_argument("--translated", required=True, help="汉化目录（如 <小说名>/汉化）")
    p_check.add_argument("--until", type=int, default=None, help="只校验话数 <= N 的章节（用于部分翻译/断点续翻）")
    p_check.set_defaults(func=cmd_check)

    p_merge = sub.add_parser("merge", help="按话数顺序合并译文章节为全本")
    p_merge.add_argument("--source", required=True, help="汉化目录（如 <小说名>/汉化）")
    p_merge.add_argument("--out", required=True, help="输出文件路径（如 <汉化>/全本_<小说名>.txt）")
    p_merge.set_defaults(func=cmd_merge)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
