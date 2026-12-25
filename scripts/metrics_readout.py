#!/usr/bin/env python3
"""G4 纯读口 · MimirAether 今日读数（只读；绝不改写任何被测路径）。

四指标（口径真源：wiki 方案卡 §四 阶段 2 + 大会 B 席 G1–G4 规格）:
  1) 端到端延迟   轨迹 data/trajectories/<date>/<session>.jsonl 的 session_end.duration_seconds
  2) 每任务 token  usage 真源 —— G2 未装前给「无法判定」（现唯一来源 agent.log [S2-cache] prompt= 只有
                  prompt 侧、无 task_id 关联键）→ 只作观察值单列
  3) 成功率        run_health.jsonl exit_reason（natural=成功）分子/分母绝对量 + 分母=0 报「无读数」
  4) 吞吐          run_health.jsonl 按日 runs 数 + completed task_id 去重计数 + 重复行占比

输出：人读表（默认）＋ 一行 JSON；--json-only 只出 JSON。
判据：每条指标都带 样本数 n 与 可用天数 D（及起始日）——不足 7 天如实报。

用法:
  ~/src/MimirAether/.venv/bin/python3 scripts/metrics_readout.py
  ~/src/MimirAether/.venv/bin/python3 scripts/metrics_readout.py --date 2026-12-25 --json-only
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path

MIMIR_HOME = Path(os.path.expanduser(os.environ.get("MIMIR_AETHER_HOME") or "~/.mimiraether"))
RUN_HEALTH = MIMIR_HOME / "logs" / "run_health.jsonl"
TRAJ_DIR = MIMIR_HOME / "data" / "trajectories"
AGENT_LOG = MIMIR_HOME / "logs" / "agent.log"

SUCCESS_EXITS = {"natural"}
S2_RE = re.compile(r"^(?P<day>\d{4}-\d{2}-\d{2}) .*\[S2-cache\] prompt=(?P<prompt>\d+)")


def _pct(sorted_vals, q):
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    idx = (len(sorted_vals) - 1) * q
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac, 2)


def load_run_health(path=RUN_HEALTH):
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def load_session_end(days=None):
    """轨迹 session_end 行（含 duration_seconds / exit_reason）。纯读。"""
    out = []
    if not TRAJ_DIR.exists():
        return out
    for d in sorted(TRAJ_DIR.iterdir()):
        if not d.is_dir():
            continue
        if days is not None and d.name not in days:
            continue
        for f in sorted(d.glob("*.jsonl")):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                if '"session_end"' not in line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("type") != "session_end":
                    continue
                r["_date"] = d.name
                out.append(r)
    return out


def load_s2cache_days():
    """agent.log [S2-cache] prompt= → {day: {"prompt_tokens": int, "calls": int}}（观察值）。"""
    agg = {}
    if not AGENT_LOG.exists():
        return agg
    with AGENT_LOG.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = S2_RE.match(line)
            if not m:
                continue
            day = m.group("day")
            slot = agg.setdefault(day, {"prompt_tokens": 0, "calls": 0})
            slot["prompt_tokens"] += int(m.group("prompt"))
            slot["calls"] += 1
    return agg


def readout(target_date=None):
    rh = load_run_health()
    rh_dates = sorted({r.get("date") for r in rh if r.get("date")})
    ends = load_session_end()
    end_dates = sorted({r["_date"] for r in ends})
    s2 = load_s2cache_days()
    s2_dates = sorted(s2)

    if target_date is None:
        target_date = rh_dates[-1] if rh_dates else date.today().isoformat()

    day_rows = [r for r in rh if r.get("date") == target_date]
    day_ends = [r for r in ends if r["_date"] == target_date]

    # 1) 延迟
    dur = sorted(float(r["duration_seconds"]) for r in day_ends
                 if isinstance(r.get("duration_seconds"), (int, float)) and r["duration_seconds"] > 0)
    latency = {
        "status": "ok" if dur else "无法判定",
        "n": len(dur),
        "p50_ms": _pct(dur, 0.5) * 1000 if dur else None,
        "p95_ms": _pct(dur, 0.95) * 1000 if dur else None,
        "days": len(end_dates),
        "since": end_dates[0] if end_dates else None,
    }
    if not dur:
        latency["reason"] = "当日轨迹无 session_end.duration_seconds（G1 写路径未装前用轨迹口径兜底）"

    # 2) 每任务 token
    s2_day = s2.get(target_date)
    tokens = {
        "status": "无法判定",
        "reason": "G2 未装：usage 真源无 task_id 关联键；agent.log [S2-cache] prompt= 只含 prompt 侧",
        "observed_prompt_tokens_day": s2_day["prompt_tokens"] if s2_day else None,
        "observed_llm_calls": s2_day["calls"] if s2_day else 0,
        "days": len(s2_dates),
        "since": s2_dates[0] if s2_dates else None,
    }

    # 3) 成功率
    n = len(day_rows)
    succ = sum(1 for r in day_rows if r.get("exit_reason") in SUCCESS_EXITS)
    exit_counts = Counter(r.get("exit_reason", "unknown") for r in day_rows)
    success = {
        "status": "ok" if n else "无读数",
        "value": round(succ / n, 4) if n else None,
        "numerator": succ,
        "denominator": n,
        "exit_reasons": dict(exit_counts),
        "days": len(rh_dates),
        "since": rh_dates[0] if rh_dates else None,
    }

    # 4) 吞吐
    done_ids = {r.get("task_id") for r in day_rows if r.get("exit_reason") in SUCCESS_EXITS and r.get("task_id")}
    dup_rows = n - len({(r.get("task_id"), r.get("session_id")) for r in day_rows})
    throughput = {
        "status": "ok" if n else "无读数",
        "completed_task_ids": len(done_ids),
        "runs": n,
        "dup_rows": dup_rows,
        "dup_rate": round(dup_rows / n, 4) if n else None,
        "tasks_per_day": len(done_ids),
        "days": len(rh_dates),
        "since": rh_dates[0] if rh_dates else None,
    }

    return {
        "date": target_date,
        "latency_ms": latency,
        "tokens_per_task": tokens,
        "success_rate": success,
        "throughput": throughput,
    }


def render_table(d):
    L = []
    L.append(f"== MimirAether 今日读数 · {d['date']} ==")
    lat = d["latency_ms"]
    L.append(f"端到端延迟   p50={lat['p50_ms']}ms p95={lat['p95_ms']}ms  n={lat['n']}  D={lat['days']}(自 {lat['since']})"
             + ("" if lat["status"] == "ok" else f"  [{lat['status']}]"))
    tok = d["tokens_per_task"]
    obs = tok["observed_prompt_tokens_day"]
    L.append(f"每任务token  [{tok['status']}] 观察值时点 prompt_tokens={obs} calls={tok['observed_llm_calls']} D={tok['days']}(自 {tok['since']})")
    s = d["success_rate"]
    L.append(f"成功率       {s['value']}  ({s['numerator']}/{s['denominator']})  D={s['days']}(自 {s['since']})  exits={s['exit_reasons']}")
    t = d["throughput"]
    L.append(f"吞吐         {t['tasks_per_day']} completed task/日  runs={t['runs']}  dup_rows={t['dup_rows']} ({t['dup_rate']})  D={t['days']}(自 {t['since']})")
    return chr(10).join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="G4 纯读口 · 今日读数（只读）")
    ap.add_argument("--date", default=None)
    ap.add_argument("--json-only", action="store_true")
    args = ap.parse_args(argv)
    d = readout(target_date=args.date)
    if args.json_only:
        print(json.dumps(d, ensure_ascii=False, sort_keys=True))
    else:
        print(render_table(d))
        print("")
        print(json.dumps(d, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
