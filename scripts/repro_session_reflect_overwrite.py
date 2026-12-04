#!/usr/bin/env python3
"""R4 会话相 D2 · 「活写结果被会话结束保存覆盖」复现器（正负控共用）。

时序模型（与 2026-12-04 实事故一致）：
  1 会话开始：agent 从 persistent.json 载入进程内快照（此时无脚本独占两键）
  2 会话中：session_reflect 脚本把 memory.learned_from_sessions / memory.session_reflect_state
    写进 persistent.json（独立写者，与 agent 进程无耦合）
  3 会话结束：CrossSessionMemory.save() 回写进程内快照

缺陷面：agent/cross_session_memory.py::merge_disk_into_memory 对 memory 段只做白名单合并
（active_projects / learned_patterns / key_decisions / behavioral_constraints），
脚本独占的两键「磁盘有而内存无」⇒ 静默丢弃。

用法：
  ./.venv/bin/python3 scripts/repro_session_reflect_overwrite.py \
      --home /tmp/r4d2_sandbox \
      --live  <会话开始态 persistent.json> \
      --snapshot <脚本活写后的 persistent.json> \
      --expect lost|alive
rc：0 = 实测与 --expect 一致；1 = 不一致；2 = 环境/参数错

注意：--home 是**沙箱**数据根（会被写），真活文件只作输入（只读拷贝）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True, help="沙箱 MIMIR_AETHER_HOME（会被写）")
    ap.add_argument("--live", required=True, help="会话开始态 persistent.json（只读输入）")
    ap.add_argument("--snapshot", required=True, help="脚本活写后 persistent.json（只读输入）")
    ap.add_argument("--expect", choices=["lost", "alive"], required=True)
    args = ap.parse_args()

    home = Path(args.home).resolve()
    live = Path(args.live).resolve()
    snap = Path(args.snapshot).resolve()
    for f in (live, snap):
        if not f.exists():
            print(f"[env] missing input: {f}")
            return 2
    if home in (live.parent, snap.parent):
        print("[env] --home 不得指向真数据目录")
        return 2

    data_dir = home / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    target = data_dir / "persistent.json"
    (data_dir / ".distilled").unlink(missing_ok=True)
    for junk in target.parent.glob("persistent.json.bak*"):
        junk.unlink(missing_ok=True)
    shutil.copyfile(live, target)

    os.environ["MIMIR_AETHER_HOME"] = str(home)
    sys.path.insert(0, str(REPO))
    from agent.cross_session_memory import CrossSessionMemory  # noqa: E402

    mem = CrossSessionMemory(file_path=target)
    loader = getattr(mem, "load", None)
    if loader is None:
        print("[env] CrossSessionMemory 无 load() —— 脚本需更新")
        return 2
    loader()
    mem_before = json.loads(json.dumps(mem._data))
    print(f"[step1] 会话开始：进程内 memory 键 = {sorted(mem_before.get('memory', {}))}")

    shutil.copyfile(snap, target)
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    disk_state = on_disk.get("memory", {}).get("session_reflect_state")
    print(f"[step2] 脚本活写后磁盘：learned_from_sessions="
          f"{len(on_disk.get('memory', {}).get('learned_from_sessions') or [])} 条，"
          f"cursor={(disk_state or {}).get('cursor')}")

    ok = mem.save()
    after = json.loads(target.read_text(encoding="utf-8"))
    rows = after.get("memory", {}).get("learned_from_sessions")
    state = after.get("memory", {}).get("session_reflect_state")
    n = len(rows) if isinstance(rows, list) else None
    ev = [len(r.get("evidence") or []) for r in rows] if isinstance(rows, list) else None
    cursor = (state or {}).get("cursor") if isinstance(state, dict) else None

    alive = isinstance(rows, list) and isinstance(state, dict)
    verdict = "alive" if alive else "lost"
    print(f"[step3] save() rc={ok} -> learned_from_sessions={n} evidence={ev} cursor={cursor}")
    print(f"RESULT: {verdict} (expect {args.expect})")
    if alive:
        print(f"READING: n={n} evidence={ev} cursor={cursor} bytes={target.stat().st_size}")
    else:
        print(f"READING: n=None evidence=None cursor=None bytes={target.stat().st_size}")
    return 0 if verdict == args.expect else 1


if __name__ == "__main__":
    raise SystemExit(main())
