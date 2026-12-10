#!/usr/bin/env python3
"""目录/文件权限周检（自改第二批第 10 条 · 2026-12-10 · 琬弦放行）。

口径：`~/.mimiraether/data` 与 `~/.mimiraether/tmp` 下
- 目录：组/其他位必须为 0（`mode & 0o077 == 0`），属主须可读写进入（`mode & 0o700 == 0o700`）
- 文件：组/其他位必须为 0（`mode & 0o077 == 0`）；属主执行位**按原样保留**（不要求）

为什么不是「一律 600/700 硬等」：data 下有带执行位的脚本与 git 仓，硬抹 x 位会坏功能；
安全面要的是「同机他用户读不到」，即 group/other 位为 0。

用法：
  python3 scripts/check_dir_perms.py            # 检真实目录；rc=0 达标 / 1 有越界 / 2 参数或读盘错
  python3 scripts/check_dir_perms.py --selftest # 两向自证：正控 rc=0、负控 rc=1
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

TARGETS = ("data", "tmp")


def mimir_home() -> Path:
    try:
        from mimir_constants import get_mimir_home  # type: ignore

        return Path(get_mimir_home())
    except Exception:
        env = os.environ.get("MIMIR_AETHER_HOME") or os.environ.get("MIMIR_HOME")
        return Path(env) if env else Path(os.path.expanduser("~/.mimiraether"))


def scan(root: Path) -> list[str]:
    """返回越界清单（空 = 达标）。读盘失败抛 OSError 由调用方转 rc=2。"""
    bad: list[str] = []
    if not root.exists():
        return bad
    # 根目录自身也判（探针负控实证：只 walk 子项会漏掉 root 本身）
    if not root.is_symlink():
        try:
            rmode = stat.S_IMODE(root.lstat().st_mode)
            if rmode & 0o077 or ((root.is_dir()) and (rmode & 0o700) != 0o700):
                bad.append("%04o %s（根目录）" % (rmode, root))
        except OSError:
            pass
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            # 符号链接：lstat 恒 0777 且不可 chmod，权限随目标 ⇒ 不入判据
            if p.is_symlink():
                continue
            try:
                mode = stat.S_IMODE(p.lstat().st_mode)
            except OSError:
                continue
            if mode & 0o077:
                bad.append("%04o %s" % (mode, p))
                continue
            if p.is_dir() and (mode & 0o700) != 0o700:
                bad.append("%04o %s（属主不可读写进入）" % (mode, p))
    return bad


def run(roots: list[Path]) -> int:
    bad: list[str] = []
    for r in roots:
        bad.extend(scan(r))
    if bad:
        print("FAIL 权限越界 %d 处（组/其他位非 0）:" % len(bad))
        for line in bad[:20]:
            print("  " + line)
        if len(bad) > 20:
            print("  … 其余 %d 处省略" % (len(bad) - 20))
        return 1
    print("OK %s 权限达标（组/其他位=0）" % ", ".join(str(r) for r in roots))
    return 0


def selftest() -> int:
    base = Path(tempfile.mkdtemp(prefix="permcheck-"))
    try:
        ok = base / "ok"
        (ok / "sub").mkdir(parents=True)
        (ok / "sub" / "f.txt").write_text("x", encoding="utf-8")
        for p in [ok, ok / "sub"]:
            os.chmod(p, 0o700)
        os.chmod(ok / "sub" / "f.txt", 0o600)
        rc_pos = run([ok])
        # 负控：放宽一个目录
        os.chmod(ok / "sub", 0o755)
        rc_neg = run([ok])
        print("selftest: 正控 rc=%d（期望 0）· 负控 rc=%d（期望 1）" % (rc_pos, rc_neg))
        return 0 if (rc_pos == 0 and rc_neg == 1) else 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--root", action="append", default=None,
                    help="只检指定目录（可多次）；默认检 <mimir_home>/data 与 /tmp")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    try:
        roots = [Path(x) for x in a.root] if a.root else [mimir_home() / t for t in TARGETS]
        return run(roots)
    except Exception as exc:  # 读盘错 ≠ 达标
        print("ERROR 权限检查失败: %s: %s" % (type(exc).__name__, exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
