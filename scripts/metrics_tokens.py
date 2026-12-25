"""G2 每任务 token 读口（只读 · 绝不改写任何被测路径）。

真源（provider usage 落盘字段 · 文件:行）:
  prompt 侧 : ~/.mimiraether/logs/agent.log* 的 `[S2-cache] prompt=<n>` 行
              （打点 agent/callers_mixin.py:425；n 取自 usage["prompt_tokens"]
               agent/callers_mixin.py:384/:392）。逐 API call 一行、带本地时间戳
              ⇒ 按轨迹 run 窗口（session_start.start_time .. session_end.end_time）
              归属到 run；每任务 prompt_tokens = 窗口内各 call 之和
              （与 session_prompt_tokens 累加同口径 · callers_mixin.py:396）。
  completion/total : ~/.mimiraether/data/ops/last_context_usage.json
              （字段 prompt_tokens / completion_tokens / total_tokens；写于
               agent/context_usage_snapshot.py:179-181，调用点 callers_mixin.py:483）。
              单槽 last-writer-wins、每次调用覆写、无 run 关联键（session_id 恒空）
              ⇒ 每任务 completion/total 落「无法判定」+ 计数（不补零、不估），
              读口只作观察值单列（observed_last_context）。

排除面（R11 · 恒 0 或缺字段的行不计、不补零）:
  gateway/platforms/api_server.py:1766-1768 usage（getattr(agent, session_*_tokens, 0) 恒 0）
  ~/.mimiraether/state.db sessions.{input_tokens,output_tokens,cache_*_tokens}（190/190 全 0）
  ~/.mimiraether/data/sessions/sessions.json 同名字段（全 0）
  ~/.mimiraether/data/raw_session_logs.jsonl / step_aggregation / episode_aggregation tokens=0

输出: 三窗（today / last7d / all）每任务 prompt_tokens 的 p50 / p95 + n + D
      + unjudged_runs（窗口内无 prompt 样本的任务数）+ completion/total 无法判定计数。

用法:
  ~/src/MimirAether/.venv/bin/python3 scripts/metrics_tokens.py
  ~/src/MimirAether/.venv/bin/python3 scripts/metrics_tokens.py --date 2026-12-25 --json-only
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

S2_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})[^\n]*\[S2-cache\] prompt=(?P<prompt>\d+)"
)
_LOG_NAME_RE = re.compile(r"^agent\.log(\.\d+)?$")

EXCLUDED_SOURCES = (
    {
        "source": "gateway/platforms/api_server.py:1766-1768",
        "fields": "input_tokens/output_tokens/total_tokens",
        "reason": "R11 第二处恒 0：getattr(agent, session_*_tokens, 0)",
    },
    {
        "source": "~/.mimiraether/state.db sessions",
        "fields": "input_tokens/output_tokens/cache_read_tokens/cache_write_tokens",
        "reason": "190/190 行全 0（恒 0）⇒ 无法判定",
    },
    {
        "source": "~/.mimiraether/data/sessions/sessions.json",
        "fields": "input_tokens/output_tokens/cache_read_tokens/cache_write_tokens",
        "reason": "全 0（恒 0）⇒ 无法判定",
    },
    {
        "source": "~/.mimiraether/data/raw_session_logs.jsonl",
        "fields": "tokens",
        "reason": "恒 0（无模型 usage 来源）",
    },
    {
        "source": "~/.mimiraether/data/step_aggregation.jsonl",
        "fields": "tokens/total_tokens",
        "reason": "恒 0",
    },
)

REASON_COMPLETION = (
    "completion/total 落盘只有单槽 data/ops/last_context_usage.json（每次调用覆写、"
    "无 run 关联键 session_id 恒空）⇒ 每任务 completion/total 落无法判定并计数，不补零不估"
)
REASON_PROMPT = (
    "prompt 侧取 agent.log [S2-cache] prompt= 逐 call 行（callers_mixin.py:425），"
    "按轨迹 run 窗口归属求和（同 session_prompt_tokens 口径 callers_mixin.py:396）"
)


def mt_home() -> Path:
    env = os.environ.get("MIMIR_AETHER_HOME")
    return Path(env) if env else (Path.home() / ".mimiraether")


def mt_paths(home=None) -> dict:
    h = Path(home) if home else mt_home()
    return {
        "home": h,
        "run_health": h / "logs" / "run_health.jsonl",
        "logs": h / "logs",
        "traj": h / "data" / "trajectories",
        "last_usage": h / "data" / "ops" / "last_context_usage.json",
    }


def mt_pct(sorted_vals, q):
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return int(sorted_vals[0])
    idx = (len(sorted_vals) - 1) * q
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return int(round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac))


def mt_load_s2_lines(log_dir: Path):
    """agent.log 家族（agent.log / agent.log.N）的 [S2-cache] 行 -> [(local naive dt, prompt)]。"""
    out = []
    if not log_dir.exists():
        return out
    for pth in sorted(log_dir.glob("agent.log*")):
        if not _LOG_NAME_RE.match(pth.name):
            continue
        try:
            with pth.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m = S2_RE.match(line)
                    if not m:
                        continue
                    try:
                        ts = datetime.strptime(m.group("ts"), "%Y-%m-%d %H:%M:%S")
                    except ValueError:
                        continue
                    out.append((ts, int(m.group("prompt"))))
        except OSError:
            continue
    return out


def mt_load_run_windows(traj_dir: Path):
    """轨迹 run 窗口 -> [{task_id, day, start, end, duration}]（本地 naive 时间）。"""
    wins = []
    if not traj_dir.exists():
        return wins
    local_tz = datetime.now().astimezone().tzinfo
    for d in sorted(traj_dir.iterdir()):
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.jsonl")):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if '"session_start"' not in text or '"session_end"' not in text:
                continue
            st = en = None
            dur = None
            for line in text.splitlines():
                if '"session_start"' in line and st is None:
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if r.get("type") == "session_start":
                        st = r.get("start_time")
                elif '"session_end"' in line:
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if r.get("type") == "session_end":
                        en = r.get("end_time")
                        dur = r.get("duration_seconds")
            if not (isinstance(st, str) and isinstance(en, str)):
                continue
            try:
                a = datetime.fromisoformat(st).astimezone(local_tz).replace(tzinfo=None)
                b = datetime.fromisoformat(en).astimezone(local_tz).replace(tzinfo=None)
            except ValueError:
                continue
            wins.append({
                "task_id": f.stem,
                "day": d.name,
                "start": a,
                "end": b,
                "duration": float(dur) if isinstance(dur, (int, float)) else None,
            })
    return wins


def mt_load_run_health(path: Path):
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


def mt_attribute_prompt(lines, windows):
    """[S2-cache] 行按时间落入 run 窗口 -> ({task_id: {prompt_tokens, calls}}, unattributed)。"""
    ordered = sorted(windows, key=lambda w: w["start"])
    starts = [w["start"] for w in ordered]
    per = {}
    unattributed = 0
    for ts, prompt in lines:
        i = bisect.bisect_right(starts, ts) - 1
        hit = None
        for j in range(max(0, i - 4), min(len(ordered), i + 5)):
            w = ordered[j]
            if w["start"] <= ts <= w["end"]:
                hit = w
                break
        if hit is None:
            unattributed += 1
            continue
        slot = per.setdefault(hit["task_id"], {"prompt_tokens": 0, "calls": 0})
        slot["prompt_tokens"] += prompt
        slot["calls"] += 1
    return per, unattributed


def mt_task_records(rh_rows, windows, per_run):
    """任务 run 记录（口径同读口：turns_used>=1 或 duration>=1s）；prompt 缺样本 => None（不补零）。"""
    dur_by_task = {w["task_id"]: w["duration"] for w in windows}
    day_by_task = {w["task_id"]: w["day"] for w in windows}
    seen = {}
    for r in rh_rows:
        tid = r.get("task_id")
        if not tid:
            continue
        dur = dur_by_task.get(tid)
        is_task = (int(r.get("turns_used") or 0) >= 1) or (isinstance(dur, (int, float)) and dur >= 1)
        if not is_task:
            continue
        seen[tid] = {
            "task_id": tid,
            "date": r.get("date") or day_by_task.get(tid),
            "prompt_tokens": None,
            "calls": 0,
        }
    for tid, rec in seen.items():
        pr = per_run.get(tid)
        if pr is not None:
            rec["prompt_tokens"] = pr["prompt_tokens"]
            rec["calls"] = pr["calls"]
    return sorted(seen.values(), key=lambda x: (str(x["date"]), x["task_id"]))


def mt_summarize_window(recs):
    vals = sorted(r["prompt_tokens"] for r in recs if r["prompt_tokens"] is not None)
    dates = sorted({r["date"] for r in recs if r["prompt_tokens"] is not None and r.get("date")})
    n = len(vals)
    return {
        "status": "ok" if n else "无法判定",
        "n": n,
        "D": len(dates),
        "days": len(dates),
        "since": dates[0] if dates else None,
        "prompt_p50": mt_pct(vals, 0.5),
        "prompt_p95": mt_pct(vals, 0.95),
        "n_calls": sum(r["calls"] for r in recs if r["prompt_tokens"] is not None),
        "task_runs": len(recs),
        "unjudged_runs": len(recs) - n,
        "completion_status": "无法判定",
        "completion_p50": None,
        "completion_p95": None,
        "completion_missing_rows": len(recs),
        "total_status": "无法判定",
        "total_p50": None,
        "total_p95": None,
        "total_missing_rows": len(recs),
    }


def mt_load_last_usage(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return {
        "timestamp": data.get("timestamp"),
        "prompt_tokens": data.get("prompt_tokens"),
        "completion_tokens": data.get("completion_tokens"),
        "total_tokens": data.get("total_tokens"),
        "session_id": data.get("session_id"),
        "model": data.get("model"),
        "caliber": data.get("caliber"),
        "note": "单槽 last-writer-wins 观察值，非每任务口径",
    }


def read_tokens_readout(target_date=None, home=None):
    paths = mt_paths(home)
    rh = mt_load_run_health(paths["run_health"])
    rh_dates = sorted({r.get("date") for r in rh if r.get("date")})
    if target_date is None:
        target_date = rh_dates[-1] if rh_dates else date.today().isoformat()
    tday = date.fromisoformat(target_date)
    d7 = (tday - timedelta(days=6)).isoformat()

    lines = mt_load_s2_lines(paths["logs"])
    windows = mt_load_run_windows(paths["traj"])
    per_run, unattributed = mt_attribute_prompt(lines, windows)
    recs = mt_task_records(rh, windows, per_run)

    preds = [
        ("today", lambda d: d == target_date),
        ("last7d", lambda d: d is not None and d7 <= d <= target_date),
        ("all", lambda d: True),
    ]
    out_w = {}
    for name, pred in preds:
        summary = mt_summarize_window([r for r in recs if pred(r.get("date"))])
        summary["reason"] = REASON_PROMPT + "；" + REASON_COMPLETION
        out_w[name] = summary

    top = dict(out_w["today"])
    top["windows"] = out_w
    top["excluded_sources"] = list(EXCLUDED_SOURCES)
    top["observed_last_context"] = mt_load_last_usage(paths["last_usage"])
    top["s2_lines_total"] = len(lines)
    top["s2_lines_unattributed"] = unattributed
    top["source"] = "agent.log [S2-cache] prompt= (callers_mixin.py:425) + data/ops/last_context_usage.json"
    top["reason"] = REASON_PROMPT + "；" + REASON_COMPLETION
    return top


def render_tokens_table(d):
    L = ["== 每任务 token 读数（G2 三窗） =="]
    for k in ("today", "last7d", "all"):
        w = d["windows"][k]
        L.append(
            f"  {k:<6} [{w['status']}] prompt p50={w['prompt_p50']} p95={w['prompt_p95']} "
            f"n={w['n']} D={w['D']} calls={w['n_calls']} task_runs={w['task_runs']} "
            f"unjudged_runs={w['unjudged_runs']} | completion[{w['completion_status']}] "
            f"missing_rows={w['completion_missing_rows']} | total[{w['total_status']}]"
        )
    obs = d.get("observed_last_context")
    if obs:
        L.append(
            "  观察值 last_context_usage: prompt={} completion={} total={} (非每任务口径)".format(
                obs.get("prompt_tokens"), obs.get("completion_tokens"), obs.get("total_tokens"))
        )
    L.append(f"  s2_lines_total={d.get('s2_lines_total')} unattributed={d.get('s2_lines_unattributed')}")
    return chr(10).join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="G2 每任务 token 读口（只读）")
    ap.add_argument("--date", default=None)
    ap.add_argument("--json-only", action="store_true")
    args = ap.parse_args(argv)
    d = read_tokens_readout(target_date=args.date)
    if args.json_only:
        print(json.dumps(d, ensure_ascii=False, sort_keys=True))
    else:
        print(render_tokens_table(d))
        print("")
        print(json.dumps(d, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
