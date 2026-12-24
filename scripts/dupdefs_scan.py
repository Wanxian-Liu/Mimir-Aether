#!usr/bin/env python3
"""dupdefs_scan — AST 跨文件同名顶层 def 扫描 + 守卫基线生成器（阶段 1 · R1/R6）。

口径（唯一，不自创第二口径）:
  扫描面 = git 跟踪面快照（git archive <ref>）中的 .py，只排根 `tests/`（rel 以 "tests/" 开头）。
  @62e1c00bbdc0 = 705 文件 / 269,596 行（与方案卡 R1 一致）。
  dup 判据 = 同一顶层 FunctionDef / AsyncFunctionDef 名出现在 ≥2 个不同文件。
  mergeable 行 = sum(span) - max(span)，span = end_lineno - lineno + 1。
  入口惯例名剔除（8 个，逐条列，不写「等」）:
    main, selftest, _selftest, run, check, scan, evaluate, render
  —— 合并它们需重构入口，不计入工具函数合并量（方案卡 §四 A 席 ④ 同口径）。

用法:
  dupdefs_scan.py [--ref HEAD] [--repo ROOT] [--emit-baseline PATH] [--show-names]
  rc=0 正常；rc=2 参数/环境错。
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from collections import defaultdict

ENTRY_NAMES = (
    "main",
    "selftest",
    "_selftest",
    "run",
    "check",
    "scan",
    "evaluate",
    "render",
)

SKIP_PREFIX = "tests" + os.sep


def scan_sources(sources):
    """纯函数：{rel: source_text} -> {name: [{"file","line","lines"}, ...]}（已剔入口惯例名）。

    只保留跨文件（≥2 个不同文件）的同名顶层 def。
    """
    deflocs = defaultdict(list)
    for rel in sorted(sources):
        text = sources[rel]
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in ENTRY_NAMES:
                    continue
                start = node.lineno
                end = node.end_lineno or node.lineno
                deflocs[node.name].append(
                    {"file": rel, "line": start, "lines": end - start + 1}
                )
    dups = {}
    for name, locs in deflocs.items():
        files = {loc["file"] for loc in locs}
        if len(files) >= 2:
            dups[name] = locs
    return dups


def mergeable_lines(dups):
    """可合并行数 = 每名 sum(span) - max(span) 之和。"""
    total = 0
    for locs in dups.values():
        spans = [loc["lines"] for loc in locs]
        if spans:
            total += sum(spans) - max(spans)
    return total


def _dupdefs_git(repo_root, args, binary=False):
    return subprocess.run(
        ["git", "-C", str(repo_root)] + args,
        capture_output=True,
        check=True,
        text=not binary,
    ).stdout


def resolve_sha(repo_root, ref):
    return _dupdefs_git(repo_root, ["rev-parse", ref]).strip()


def load_snapshot_sources(repo_root, ref):
    """git archive <ref> 取跟踪面快照 -> ({rel: text}, files, lines, sha)。

    只保留 .py 且排除根 tests/（rel 以 "tests/" 开头）。
    """
    sha = resolve_sha(repo_root, ref)
    data = _dupdefs_git(repo_root, ["archive", sha], binary=True)
    sources = {}
    lines = 0
    with tempfile.TemporaryDirectory(prefix="dupdefs_snap_") as tmp:
        tar_path = os.path.join(tmp, "snap.tar")
        with open(tar_path, "wb") as fh:
            fh.write(data)
        with tarfile.open(tar_path, "r:") as tf:
            for member in tf.getmembers():
                if not member.isfile() or not member.name.endswith(".py"):
                    continue
                rel = member.name
                if rel.startswith(SKIP_PREFIX):
                    continue
                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                text = fobj.read().decode("utf-8", errors="replace")
                sources[rel] = text
                lines += len(text.splitlines())
    return sources, len(sources), lines, sha


def scan_ref(repo_root, ref="HEAD"):
    """扫描一个 git ref 的跟踪面生产面 -> (dups, meta)。"""
    sources, nfiles, nlines, sha = load_snapshot_sources(repo_root, ref)
    dups = scan_sources(sources)
    meta = {
        "ref": ref,
        "sha": sha,
        "files": nfiles,
        "lines": nlines,
        "names": len(dups),
        "mergeable_lines": mergeable_lines(dups),
        "excluded_entry_names": list(ENTRY_NAMES),
    }
    return dups, meta


def build_dupdefs_baseline(dups, meta):
    return {"meta": meta, "dups": {name: dups[name] for name in sorted(dups)}}


def check_against_baseline(current_dups, baseline):
    """守卫判据：当前 dup 名集合 ⊆ 基线 ∧ 每名文件数 ≤ 基线。

    返回违规行列表（逐条 "名 文件:行"），空列表 = 通过。
    只守「不新增」——名字消失 / 文件数减少不算违规（阶段 1 减量由其他判据承担）。
    """
    base = baseline.get("dups", {})
    violations = []
    for name in sorted(current_dups):
        locs = current_dups[name]
        if name not in base:
            for loc in locs:
                violations.append(
                    "%s %s:%s (新同名 def · 不在基线)" % (name, loc["file"], loc["line"])
                )
            continue
        base_files = {loc["file"] for loc in base[name]}
        cur_files = {loc["file"] for loc in locs}
        if len(cur_files) > len(base_files):
            extra = sorted(cur_files - base_files)
            for loc in locs:
                if loc["file"] in extra:
                    violations.append(
                        "%s %s:%s (同名 def 文件数 %d > 基线 %d)"
                        % (name, loc["file"], loc["line"], len(cur_files), len(base_files))
                    )
            if not extra:
                for loc in locs:
                    violations.append(
                        "%s %s:%s (同名 def 文件数 %d > 基线 %d)"
                        % (name, loc["file"], loc["line"], len(cur_files), len(base_files))
                    )
    return violations


def main(argv=None):
    ap = argparse.ArgumentParser(description="AST 跨文件同名顶层 def 扫描")
    ap.add_argument(
        "--ref",
        default="HEAD",
        help="git ref（默认 HEAD；基线口径 = 62e1c00bbdc0）",
    )
    ap.add_argument(
        "--repo",
        default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        help="仓根（默认脚本上一级）",
    )
    ap.add_argument("--emit-baseline", metavar="PATH", help="写出基线 JSON")
    ap.add_argument("--show-names", action="store_true", help="打印全部 dup 名")
    args = ap.parse_args(argv)

    try:
        dups, meta = scan_ref(args.repo, args.ref)
    except (subprocess.CalledProcessError, OSError) as exc:
        print("scan failed: %s" % exc, file=sys.stderr)
        return 2

    print(
        "files=%d lines=%d names=%d mergeable_lines=%d sha=%s"
        % (meta["files"], meta["lines"], meta["names"], meta["mergeable_lines"], meta["sha"])
    )
    if args.show_names:
        for name in sorted(dups):
            locs = dups[name]
            print(
                "%s\tfiles=%d\t%s"
                % (
                    name,
                    len({loc["file"] for loc in locs}),
                    " | ".join("%s:%s" % (loc["file"], loc["line"]) for loc in locs),
                )
            )
    if args.emit_baseline:
        baseline = build_dupdefs_baseline(dups, meta)
        out = os.path.abspath(args.emit_baseline)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(baseline, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        digest = hashlib.sha256(open(out, "rb").read()).hexdigest()
        print("baseline=%s sha256=%s" % (out, digest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
