"""判据：run_ralph_tier0.sh 的硬编码测试清单里，有多少路径在盘上不存在。

背景（2026-12-23）：Gate2 显式清单 23 条路径仍指向旧位置 agent/test_*.py
（测试已迁 tests/agent/），pytest 遇不存在路径报 usage error rc=4，
导致「2472 passed 却 FAIL」。

判据语义：
  missing=0    => 过（清单全部可解析）
  missing>0    => 拦（有失效路径，Gate2 会 rc=4）

用法：
  ~/src/MimirAether/.venv/bin/python3 scripts/check_ralph_tier0_paths.py
  rc=0 过 / rc=1 拦
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "run_ralph_tier0.sh"
PAT = re.compile(r"(?:^|\s)((?:tests/)?(?:agent|gateway)/test_[\w./-]*\.py)")


def main() -> int:
    if not SCRIPT.exists():
        print(f"ERROR: {SCRIPT} not found", file=sys.stderr)
        return 2
    text = SCRIPT.read_text(encoding="utf-8")
    paths = list(dict.fromkeys(m.group(1) for m in PAT.finditer(text)))
    missing = [x for x in paths if not (ROOT / x).exists()]
    print(f"清单路径数={len(paths)} missing={len(missing)}")
    for x in missing[:20]:
        print(f"  MISSING: {x}")
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
