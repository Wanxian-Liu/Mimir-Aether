#!/usr/bin/env python3
"""R4 会话相 dry-run（零写入）：读一段会话 → 提炼判断层教训 → 过五道门 → 打印读数。

用法（runbook 一行口径）：
    ~/src/MimirAether/.venv/bin/python3 ~/src/MimirAether/scripts/session_reflect_dryrun.py --only-day 2026-12-03

读数口径：`read_messages`（取数条数）/ `read_sessions`（会话数）/ `candidates`（模型产出）/
`accepted`（过门）/ `cost_cny`（估算费用，非账单）/ `examples`（前 2 条示例）。
`--write` 才会落盘（需 env MIMIR_SESSION_REFLECT=1）；默认零写入。
"""

import argparse
import json
import os
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from agent import session_reflect as sr  # noqa: E402


def main() -> int:
    home = os.path.expanduser("~/.mimiraether")
    ap = argparse.ArgumentParser(description="R4 会话相 dry-run（零写入）")
    ap.add_argument("--db", default=os.path.join(home, "data", "sessions_search.db"))
    ap.add_argument("--persistent", default=os.path.join(home, "data", "persistent.json"))
    ap.add_argument("--only-day", default=None, help="YYYY-MM-DD（只跑该日开始的会话）")
    ap.add_argument("--limit", type=int, default=4000)
    ap.add_argument("--write", action="store_true", help="真写入（还需 MIMIR_SESSION_REFLECT=1）")
    args = ap.parse_args()

    report = sr.run(
        db_path=args.db,
        persistent_path=args.persistent,
        dry_run=not args.write,
        limit=args.limit,
        only_day=args.only_day,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
