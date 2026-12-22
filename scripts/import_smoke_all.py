"""全量模块 import 冒烟 —— 建基线用。

用法:
    ~/src/MimirAether/.venv/bin/python3 scripts/import_smoke_all.py
    ~/src/MimirAether/.venv/bin/python3 scripts/import_smoke_all.py --json

口径: 枚举 agent/ tools/ gateway/ 下所有 .py（排除 __pycache__ / tests / migrations），
     逐个 importlib.import_module，记录 ok / fail(reason)。
"""
import argparse
import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SKIP_DIRS = {"__pycache__", "tests", "migrations", ".venv", ".git"}
SCAN_ROOTS = ["agent", "tools", "gateway"]


def discover():
    mods = []
    for base in SCAN_ROOTS:
        d = ROOT / base
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*.py")):
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            rel = p.relative_to(ROOT)
            if rel.name == "__init__.py":
                mod = ".".join(rel.parts[:-1])
            else:
                mod = ".".join(rel.with_suffix("").parts)
            if mod:
                mods.append(mod)
    return mods


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    mods = discover()
    if args.limit:
        mods = mods[: args.limit]

    ok, fail = [], []
    for m in mods:
        try:
            importlib.import_module(m)
            ok.append(m)
        except Exception as e:
            fail.append({"module": m, "error": f"{type(e).__name__}: {e}"[:300]})

    if args.json:
        print(json.dumps({"total": len(mods), "ok": len(ok), "fail": fail},
                         ensure_ascii=False, indent=2))
    else:
        print(f"total={len(mods)} ok={len(ok)} fail={len(fail)}")
        for f in fail:
            print(f"  FAIL {f['module']}: {f['error']}")
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
