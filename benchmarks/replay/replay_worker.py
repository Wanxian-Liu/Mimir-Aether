"""回放 worker（阶段 3c · 零改动基线回放）：在沙箱 env 下跑**一条** suite 任务，输出一条结果 JSON。

设计
----
- **零改动**：不改 agent 代码；走活体入口 `api_service.AgentManager().get_agent()` →
  `run_conversation(prompt)`（与 `/v1/runs` 同一条路）。
- **fail-closed**：进门前断言 HOME == 沙箱根 且 `assert_can_start()` 过；不满足即 rc=2（拒跑）。
- **采集**（全部读盘，不猜）：
  - exit_reason / turns_used / content_len / duration_ms ← 沙箱 logs/run_health.jsonl 末行（core_loop 自落）
  - prompt_tokens / completion_tokens / api_calls ← agent 会话累加器（callers_mixin 唯一 usage 咽喉）
  - tool_calls ← agent.conversation_history 里 assistant 消息的 tool_calls 计数
- 结果写 --out（JSON），stdout 亦打印一行。
- **全局 run_health 透传（3c-2）**：--global-ledger 给出真实 home 的 logs/run_health.jsonl 时，
  额外 append 一行回放行（trigger_source=replay + duration_ms/turns_used/exit_reason/suite_index）——
  只增回放行，不碰 natural 行。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path


def _last_run_health_row(sandbox: Path) -> dict:
    p = sandbox / "logs" / "run_health.jsonl"
    if not p.exists():
        return {}
    last = {}
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            last = json.loads(line)
        except Exception:
            continue
    return last


def _count_tool_calls(agent) -> int:
    n = 0
    try:
        hist = getattr(agent, "conversation_history", None) or []
    except Exception:
        return 0
    for m in hist:
        tcs = getattr(m, "tool_calls", None)
        if tcs:
            try:
                n += len(tcs)
            except Exception:
                pass
    return n


def _resolve_replay_max_turns() -> int:
    """回放 run 的 turn 上限：读**沙箱 config.yaml**（run_replay._apply_replay_max_turns 落 150）。

    实测（3c-2）：活体入口 api_service.AgentManager.get_agent 把 max_iterations **硬编码 90**
    （被测路径基线期冻结，不改它）⇒ 只在 worker 侧把 agent.max_iterations 设为沙箱真源值；
    natural 流仍走原 90 路径。
    """
    from mimir_constants import resolve_max_iterations

    r = resolve_max_iterations(caller="replay_worker")
    return int(r.value)


async def _run_one(prompt: str):
    from api_service import AgentManager

    mgr = AgentManager()
    agent = await mgr.get_agent("replay")
    try:
        _want_turns = _resolve_replay_max_turns()
        if _want_turns and int(getattr(agent, "max_iterations", 0) or 0) != _want_turns:
            agent.max_iterations = _want_turns
    except Exception:
        pass
    try:
        resp = await agent.run_conversation(prompt)
        err = ""
    except Exception as e:
        resp = ""
        err = "%s: %s" % (type(e).__name__, e)
    return agent, str(resp or ""), err


def _append_global_run_health(ledger: Path, rh: dict, rec: dict, suite_index: int) -> dict:
    """把本条的 run_health 行透传进全局账（真实 home）。只增 trigger_source=replay 行。

    字段取自沙箱 logs/run_health.jsonl 末行（core_loop 自落），缺项用 rec 兜底；
    trigger_source 强制 replay（natural 行口径不动）；suite_index 供对账。
    """
    import datetime as _dt

    row = dict(rh or {})
    now = _dt.datetime.now()
    row.setdefault("ts", now.isoformat(timespec="seconds"))
    row.setdefault("date", now.date().isoformat())
    row["exit_reason"] = row.get("exit_reason") or rec.get("exit_reason", "")
    row["turns_used"] = int(row.get("turns_used", rec.get("turns_used", 0)) or 0)
    if row.get("duration_ms") is None:
        row["duration_ms"] = rec.get("duration_ms")
    row["trigger_source"] = "replay"
    if suite_index is not None and suite_index >= 0:
        row["suite_index"] = int(suite_index)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with open(ledger, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sandbox", required=True)
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--global-ledger", default="", help="真实 home 的 logs/run_health.jsonl（回放行透传落点）")
    ap.add_argument("--suite-index", type=int, default=-1)
    a = ap.parse_args()

    root = Path(os.path.realpath(os.path.abspath(a.sandbox)))
    home = os.environ.get("HOME", "")
    if not home or Path(os.path.realpath(os.path.abspath(home))) != root:
        print("REPLAY_WORKER_REFUSE: HOME(%s) != sandbox(%s)" % (home, root), file=sys.stderr)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from gateway.replay_sandbox import assert_can_start, counters, replay_mode

    if not replay_mode():
        print("REPLAY_WORKER_REFUSE: replay_mode off", file=sys.stderr)
        return 2
    try:
        assert_can_start()
    except Exception as e:
        print("REPLAY_WORKER_REFUSE: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 2

    prompt = Path(a.prompt_file).read_text(encoding="utf-8")
    t0 = time.monotonic()
    agent, resp, err = asyncio.run(_run_one(prompt))
    wall_ms = int(round((time.monotonic() - t0) * 1000))

    rh = _last_run_health_row(root)
    cn = counters()
    rec = {
        "exit_reason": rh.get("exit_reason", ""),
        "turns_used": int(rh.get("turns_used", 0) or 0),
        "content_len": int(rh.get("content_len", 0) or 0),
        "duration_ms": int(rh.get("duration_ms") or wall_ms),
        "wall_ms": wall_ms,
        "prompt_tokens": int(getattr(agent, "session_prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(agent, "session_completion_tokens", 0) or 0),
        "api_calls": int(getattr(agent, "session_api_calls", 0) or 0),
        "tool_calls": _count_tool_calls(agent),
        "final_response_len": len(resp),
        "error": err,
        "sandbox_counters": cn,
        "run_health_row": rh,
    }
    rec["total_tokens"] = rec["prompt_tokens"] + rec["completion_tokens"]
    if a.global_ledger:
        rec["global_run_health_row"] = _append_global_run_health(
            Path(a.global_ledger), rh, rec, a.suite_index)
    Path(a.out).write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: rec[k] for k in ("exit_reason", "turns_used", "duration_ms",
                                          "prompt_tokens", "completion_tokens",
                                          "tool_calls", "final_response_len")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
