"""loc_gate.py — 源行数单次一数（B1 立尺 · W0）

口径（固定，可横比）：
  - 只数 .py
  - 排除目录：.venv* / .worktrees / archive / skills / .git / node_modules
  - 输出：文件数 / 总行数 / 非空行数 / 注释行数

用法：
  .venv/bin/python3 benchmarks/perf/loc_gate.py [--root PATH] [--json]

判据（AGENTS 8.5 形态 1）：
  rc=0 正常出数；rc=2 参数错。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

EXCLUDE_DIRS = {
    ".venv", ".worktrees", "archive", "skills",
    ".git", "node_modules", "__pycache__", ".mypy_cache", ".ruff_cache",
    ".pytest_cache",
}


def is_excluded(path: str) -> bool:
    parts = path.split(os.sep)
    for part in parts:
        if part in EXCLUDE_DIRS:
            return True
        if part.startswith(".venv"):
            return True
    return False


def count_file(path: str):
    """返回 (总行数, 非空行, 注释行)。"""
    total = nonblank = comment = 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                total += 1
                s = line.strip()
                if not s:
                    continue
                nonblank += 1
                if s.startswith("#"):
                    comment += 1
    except OSError:
        return (0, 0, 0)
    return (total, nonblank, comment)


def scan(root: str) -> dict:
    files = 0
    total = nonblank = comment = 0
    per_dir = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith(".venv")]
        for fn in filenames:
            if not fn.endswith(".py"):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root)
            if is_excluded(rel):
                continue
            t, nb, c = count_file(full)
            files += 1
            total += t
            nonblank += nb
            comment += c
            top = rel.split(os.sep)[0]
            per_dir[top] = per_dir.get(top, 0) + t
    return {
        "root": os.path.basename(os.path.abspath(root)),
        "files": files,
        "total_lines": total,
        "nonblank_lines": nonblank,
        "comment_lines": comment,
        "per_dir": dict(sorted(per_dir.items(), key=lambda kv: -kv[1])),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not os.path.isdir(args.root):
        print("ERROR: root not a dir: %s" % args.root, file=sys.stderr)
        return 2
    r = scan(args.root)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print("files=%d total_lines=%d nonblank=%d comment=%d" % (
            r["files"], r["total_lines"], r["nonblank_lines"], r["comment_lines"]))
        for k, v in list(r["per_dir"].items())[:12]:
            print("  %-20s %8d" % (k, v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
