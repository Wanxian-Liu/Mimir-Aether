#!/usr/bin/env python3
"""G4 纯读口 · MimirAether 今日读数（只读；绝不改写任何被测路径）。

四指标（口径真源：wiki 方案卡 §四 阶段 2 + 大会 B 席 G1–G4 规格）:
  1) 端到端延迟   轨迹 data/trajectories/<date>/<session>.jsonl 的 session_end.duration_seconds
  2) 每任务 token  usage 真源 —— G2 未装前给「无法判定」（现唯一来源 agent.log [S2-cache] prompt= 只有
                  prompt 侧、无 task_id 关联键）→ 只作观察值单列，不得当作每任务 token
  3) 成功率        run_health.jsonl exit_reason + has_written（临时口径 provisional：
                  「exit natural ∧ has_written」，待 G3 双证后定）；max_turns∧has_written 另计一栏，
                  不并入失败（分母剔除，见 definition）
  4) 吞吐          run_health.jsonl 按日 runs 数 + completed task_id 去重计数 + 重复行占比

D 口径（2026-12-25 口径订正 1）: 有样本的去重日期数（不是日历跨度）。
每指标分三窗输出：今日 / 近 7 天（target_date-6..target_date 日历日）/ 全部，各带 n 与 D。

has_written 来源（2026-12-25 口径订正 2）: 轨迹 session_end 所在文件的写盘工具调用证据
（write_file/patch/create_file/edit/write 任一）∨ final_response_summary 非空；
按 run_health.task_id ↔ session_end.session_id 且终止时刻 ±2s 对齐取轨迹侧值；
未对齐时回落 run_health content_len>0（仅当 content_len_source 存在）。

输出：人读表（默认）＋ 一行 JSON；--json-only 只出 JSON。
JSON 既有字段名不改（只增不改）。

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
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

MIMIR_HOME = Path(os.path.expanduser(os.environ.get("MIMIR_AETHER_HOME") or "~/.mimiraether"))
RUN_HEALTH = MIMIR_HOME / "logs" / "run_health.jsonl"
TRAJ_DIR = MIMIR_HOME / "data" / "trajectories"
AGENT_LOG = MIMIR_HOME / "logs" / "agent.log"

try:
    import metrics_tokens  # G2 每任务 token 读口（同目录脚本）
except ImportError:  # pragma: no cover - 按包路径加载时的兜底
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import metrics_tokens

TASK_RUN_DEFINITION = (
    "任务 run == run_health 行 turns_used>=1 或（对齐轨迹）duration_seconds>=1s；"
    "探针/心跳行单列计数，不入延迟分位"
)

SUCCESS_EXITS = {"natural"}
S2_RE = re.compile(r"^(?P<day>\d{4}-\d{2}-\d{2}) .*\[S2-cache\] prompt=(?P<prompt>\d+)")
# 轨迹 tool_call 的写盘类工具（对齐 agent_loop._check_has_written 的 _WRITE_TOOLS）
_WRITE_TOOL_RE = re.compile(r'"tool_name"\s*:\s*"(write_file|patch|create_file|edit|write)"')
END_MATCH_TOLERANCE = 2.0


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
    """轨迹 session_end 行（含 duration_seconds / exit_reason / 写盘工具证据）。纯读。"""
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
            if '"session_end"' not in text:
                continue
            wrote = bool(_WRITE_TOOL_RE.search(text))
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
                r["_file"] = str(f)
                r["_wrote_tool"] = wrote
                r["_has_written"] = bool(wrote or r.get("final_response_summary"))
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


def _end_index(ends):
    idx = defaultdict(list)
    for e in ends:
        idx[e.get("session_id")].append(e)
    return idx


def _match_end(run_row, by_id, local_tz):
    """按 task_id ↔ session_id + 终止时刻 ±2s 取最近轨迹 session_end（只为 has_written 取值）。"""
    cands = by_id.get(run_row.get("task_id"), [])
    if not cands:
        return None
    ts_raw = run_row.get("ts")
    if not isinstance(ts_raw, str):
        return None
    try:
        ts = datetime.fromisoformat(ts_raw).replace(tzinfo=local_tz)
    except ValueError:
        return None
    best, best_dt = None, None
    for e in cands:
        et = e.get("end_time")
        if not isinstance(et, str):
            continue
        try:
            dt = abs((ts - datetime.fromisoformat(et)).total_seconds())
        except ValueError:
            continue
        if best_dt is None or dt < best_dt:
            best, best_dt = e, dt
    if best_dt is not None and best_dt <= END_MATCH_TOLERANCE:
        return best
    return None


def _row_has_written(row, by_id, local_tz):
    """run 级 has_written: 轨迹写盘证据（对齐成功时）；否则回落 run_health content_len。"""
    e = _match_end(row, by_id, local_tz)
    if e is not None:
        return bool(e.get("_has_written"))
    if row.get("content_len_source") is not None:
        return (row.get("content_len") or 0) > 0
    return False


def _D(dates):
    return len({d for d in dates if d})


def _task_run_ids(rh, ends):
    """任务 run 总体的 task_id 集（turns_used>=1 或 duration_seconds>=1s；缺能力判据不纳入）。"""
    dur_by_id = {}
    for e in ends:
        dur = e.get("duration_seconds")
        if isinstance(dur, (int, float)):
            dur_by_id[e.get("session_id")] = dur
    ids = set()
    for r in rh:
        tid = r.get("task_id")
        if not tid:
            continue
        dur = dur_by_id.get(tid) or 0
        if int(r.get("turns_used") or 0) >= 1 or dur >= 1:
            ids.add(tid)
    return ids


def _readout_core(rh, ends, s2, tok_mod, target_date=None):
    """四指标核心计算（rh/ends/s2/tok_mod 由调用方给——主账与 cohort 分群共用同一套口径）。"""
    rh_dates = sorted({r.get("date") for r in rh if r.get("date")})
    by_id = _end_index(ends)
    local_tz = datetime.now().astimezone().tzinfo
    task_ids = _task_run_ids(rh, ends)

    if target_date is None:
        target_date = rh_dates[-1] if rh_dates else date.today().isoformat()
    tday = date.fromisoformat(target_date)
    d7 = (tday - timedelta(days=6)).isoformat()

    win_preds = [
        ("today", lambda d: d == target_date),
        ("last7d", lambda d: d is not None and d7 <= d <= target_date),
        ("all", lambda d: True),
    ]
    hw_flags = [_row_has_written(r, by_id, local_tz) for r in rh]

    latency_w, token_w, success_w, thru_w = {}, {}, {}, {}
    for wname, pred in win_preds:
        # 1) 延迟（G1 duration_ms · 阶段 2d 真源 = run_health.duration_ms；总体定义不变：任务 run）
        #    判据（方案卡）：duration_ms 列存在且 >0 的行入分位；=0 计数为 0 才算 ok；
        #    缺键旧行（或非数值/负值/None）计 unjudgeable（无法判定，不估不补零）。
        rh_idx = [i for i, r in enumerate(rh) if pred(r.get("date"))]
        judged = [i for i in rh_idx if rh[i].get("task_id") in task_ids]
        excluded_probe = len(rh_idx) - len(judged)
        dur_ms: list[float] = []
        zero_n = 0
        unjudgeable_n = 0
        for i in judged:
            row = rh[i]
            if "duration_ms" not in row:
                unjudgeable_n += 1
                continue
            v = row.get("duration_ms")
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                unjudgeable_n += 1
            elif v > 0:
                dur_ms.append(float(v))
            elif v == 0:
                zero_n += 1
            else:
                unjudgeable_n += 1
        dur = sorted(dur_ms)
        dates = sorted({rh[i].get("date") for i in judged
                        if isinstance(rh[i].get("duration_ms"), (int, float))
                        and not isinstance(rh[i].get("duration_ms"), bool)
                        and rh[i].get("duration_ms") > 0})
        # 旧轨迹口径（兜底兼容面）：窗口内**尚无** duration_ms 行（上一代行全缺键）时回落到轨迹
        # session_end.duration_seconds，并显式标 source=trajectory_fallback（不冒充新口径）。
        raw_samp = [e for e in ends if pred(e.get("_date"))
                    and isinstance(e.get("duration_seconds"), (int, float)) and e["duration_seconds"] > 0]
        samp = [e for e in raw_samp if e.get("session_id") in task_ids]
        traj_dur = sorted(float(e["duration_seconds"]) for e in samp)
        traj_dates = sorted({e["_date"] for e in samp})
        if dur or zero_n:
            source = "run_health.duration_ms"
            lat_excl, lat_raw = excluded_probe, len(rh_idx)
            lat_n, lat_D = len(dur), len(dates)
            lat_p50 = round(_pct(dur, 0.5), 1) if dur else None
            lat_p95 = round(_pct(dur, 0.95), 1) if dur else None
            lat_since = dates[0] if dates else None
            if dur and zero_n == 0:
                lat_status = "ok"
            elif dur or zero_n:
                lat_status = "不达标"   # =0 行 >0 ⇒ 写路径退化（=0 计数须为 0 才算 ok）
            else:
                lat_status = "无法判定"
        else:
            source = "trajectory_fallback"
            lat_excl, lat_raw = len(raw_samp) - len(samp), len(raw_samp)
            lat_n, lat_D = len(traj_dur), len(traj_dates)
            lat_p50 = round(_pct(traj_dur, 0.5) * 1000, 1) if traj_dur else None
            lat_p95 = round(_pct(traj_dur, 0.95) * 1000, 1) if traj_dur else None
            lat_since = traj_dates[0] if traj_dates else None
            lat_status = "ok" if traj_dur else "无法判定"
        latency_w[wname] = {
            "status": lat_status,
            "source": source,
            "n": lat_n,
            "D": lat_D,
            "days": lat_D,
            "p50_ms": lat_p50,
            "p95_ms": lat_p95,
            "since": lat_since,
            "zero_duration_n": zero_n,
            "unjudgeable_n": unjudgeable_n,
            "excluded_probe_n": lat_excl,
            "raw_n": lat_raw,
            "traj_basis": {
                "n": len(traj_dur),
                "excluded_probe_n": len(raw_samp) - len(samp),
                "raw_n": len(raw_samp),
                "p50_ms": round(_pct(traj_dur, 0.5) * 1000, 1) if traj_dur else None,
                "p95_ms": round(_pct(traj_dur, 0.95) * 1000, 1) if traj_dur else None,
            },
        }

        # 2) 每任务 token（G2 装入：metrics_tokens 真源；原有字段名不改，只增）
        s2days = sorted(d for d in s2 if pred(d))
        mod_w = tok_mod["windows"][wname]
        token_w[wname] = dict(mod_w)
        token_w[wname].update({
            "n": mod_w["n"],
            "D": mod_w["D"],
            "days": mod_w["D"],
            "observed_prompt_tokens": sum(s2[d]["prompt_tokens"] for d in s2days) if s2days else None,
            "observed_llm_calls": sum(s2[d]["calls"] for d in s2days),
            "since": mod_w["since"],
            "reason": mod_w.get("reason"),
        })

        # 3) 成功率（临时口径 provisional：exit natural ∧ has_written；max_turns∧has_written 单列、不进失败）
        idxs = [i for i, r in enumerate(rh) if pred(r.get("date"))]
        n = len(idxs)
        natural = [i for i in idxs if rh[i].get("exit_reason") in SUCCESS_EXITS]
        succ = sum(1 for i in natural if hw_flags[i])
        mt_written = sum(1 for i in idxs if rh[i].get("exit_reason") == "max_turns" and hw_flags[i])
        failures = n - succ - mt_written
        denom = n - mt_written
        wdates = sorted({rh[i].get("date") for i in idxs if rh[i].get("date")})
        success_w[wname] = {
            "status": "ok" if n else "无读数",
            "value": round(succ / denom, 4) if denom else None,
            "numerator": succ,
            "denominator": denom,
            "n": n,
            "D": len(wdates),
            "days": len(wdates),
            "since": wdates[0] if wdates else None,
            "failures": failures,
            "max_turns_with_written": mt_written,
            "exit_reasons": dict(Counter(rh[i].get("exit_reason", "unknown") for i in idxs)),
        }

        # 4) 吞吐
        done_ids = {rh[i].get("task_id") for i in idxs
                    if rh[i].get("exit_reason") in SUCCESS_EXITS and rh[i].get("task_id")}
        dup_rows = n - len({(rh[i].get("task_id"), rh[i].get("session_id")) for i in idxs})
        thru_w[wname] = {
            "status": "ok" if n else "无读数",
            "n": n,
            "D": len(wdates),
            "days": len(wdates),
            "completed_task_ids": len(done_ids),
            "runs": n,
            "dup_rows": dup_rows,
            "dup_rate": round(dup_rows / n, 4) if n else None,
            "tasks_per_day": len(done_ids),
            "since": wdates[0] if wdates else None,
        }

    latency = dict(latency_w["today"])
    if not latency["n"]:
        latency["reason"] = ("当日无 duration_ms>0 的 run_health 行（缺键旧行计 unjudgeable、"
                             "=0 行计 zero_duration_n；G1 写路径生效后新行带 duration_ms）")
    latency["windows"] = latency_w
    latency["task_run_definition"] = TASK_RUN_DEFINITION
    latency["excluded_probe_n"] = latency_w["today"].get("excluded_probe_n")

    tokens = dict(token_w["today"])
    tokens["observed_prompt_tokens_day"] = token_w["today"]["observed_prompt_tokens"]
    tokens["windows"] = token_w
    tokens["task_run_definition"] = TASK_RUN_DEFINITION
    tokens["excluded_sources"] = tok_mod.get("excluded_sources")
    tokens["observed_last_context"] = tok_mod.get("observed_last_context")
    tokens["source"] = tok_mod.get("source")

    success = dict(success_w["today"])
    success["provisional"] = True
    success["definition"] = "exit natural ∧ has_written（临时口径，待 G3 双证后定）；分母剔除 max_turns∧has_written"
    success["has_written_source"] = "轨迹写盘工具证据 ∨ 非空交付摘要（task_id↔session_id ±2s 对齐）；未对齐回落 content_len>0"
    success["windows"] = success_w

    throughput = dict(thru_w["today"])
    throughput["windows"] = thru_w

    return {
        "date": target_date,
        "latency_ms": latency,
        "tokens_per_task": tokens,
        "success_rate": success,
        "throughput": throughput,
    }


REPLAY_LEDGER_NAME = 'replay_run_health.jsonl'
REPLAY_RUNS_NAME = 'replay_runs.jsonl'


def load_replay_run_health(path=None):
    # 回放 run 账（logs/replay_run_health.jsonl）——每行 trigger_source 强制标 replay
    p = Path(path) if path is not None else (MIMIR_HOME / 'logs' / REPLAY_LEDGER_NAME)
    rows = load_run_health(p)
    for r in rows:
        if not isinstance(r, dict):
            continue
        r['trigger_source'] = 'replay'
        r['_cohort'] = 'replay'
    return rows


def _replay_tokens_block(target_date):
    # replay 群 token 面：读 logs/replay_runs.jsonl（回放器逐条记录；无文件 ⇒ n=0 无读数）
    p = MIMIR_HOME / 'logs' / REPLAY_RUNS_NAME
    rows = load_run_health(p)
    tday = date.fromisoformat(target_date)
    d7 = (tday - timedelta(days=6)).isoformat()
    preds = [
        ('today', lambda d: d == target_date),
        ('last7d', lambda d: d is not None and d7 <= d <= target_date),
        ('all', lambda d: True),
    ]

    def _nums(rs, key):
        out = []
        for r in rs:
            v = r.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(float(v))
        return sorted(out)

    def _summ(rs):
        pt = _nums(rs, 'prompt_tokens')
        ct = _nums(rs, 'completion_tokens')
        tt = _nums(rs, 'total_tokens')
        dates = sorted({r.get('date') for r in rs if r.get('date')})
        return {
            'status': 'ok' if pt else '无读数',
            'n': len(pt),
            'D': len(dates),
            'days': len(dates),
            'since': dates[0] if dates else None,
            'prompt_p50': _pct(pt, 0.5),
            'prompt_p95': _pct(pt, 0.95),
            'n_calls': len(rs),
            'task_runs': len(rs),
            'unjudged_runs': len(rs) - len(pt),
            'completion_status': 'ok' if ct else '无读数',
            'completion_p50': _pct(ct, 0.5),
            'completion_p95': _pct(ct, 0.95),
            'completion_missing_rows': len(rs) - len(ct),
            'total_status': 'ok' if tt else '无读数',
            'total_p50': _pct(tt, 0.5),
            'total_p95': _pct(tt, 0.95),
            'total_missing_rows': len(rs) - len(tt),
            'reason': None if pt else '回放器逐条记录 logs/replay_runs.jsonl（3c 落地后写入）',
        }

    out_w = {name: _summ([r for r in rows if pred(r.get('date'))]) for name, pred in preds}
    today_rows = [r for r in rows if preds[0][1](r.get('date'))]
    top = dict(out_w['today'])
    top['windows'] = out_w
    top['observed_prompt_tokens_day'] = (
        sum(int(r.get('prompt_tokens') or 0) for r in today_rows) if today_rows else None
    )
    top['observed_llm_calls'] = len(today_rows)
    top['excluded_sources'] = []
    top['observed_last_context'] = None
    top['source'] = 'logs/replay_runs.jsonl (回放器逐条记录)'
    top['reason'] = out_w['today'].get('reason')
    return top


def _cohorts_readout(rh, ends, s2, tok_mod, target_date):
    # 按 cohort 分群（3a · R14）：replay / natural 两群各出四指标，不混
    #   replay 群 = 回放账（logs/replay_run_health.jsonl，强制 trigger_source=replay）
    #             + 回放器 token 账（logs/replay_runs.jsonl）
    #   natural 群 = 主账中 trigger_source != replay 的行（缺字段旧行按 natural 计）
    replay_rows = load_replay_run_health()
    natural_rows = [
        r for r in rh
        if str(r.get('trigger_source') or '').strip().lower() != 'replay'
    ]
    replay_tok = _replay_tokens_block(target_date)
    return {
        'replay': _readout_core(replay_rows, [], {}, replay_tok, target_date=target_date),
        'natural': _readout_core(natural_rows, ends, s2, tok_mod, target_date=target_date),
    }


def readout(target_date=None):
    rh = load_run_health()
    ends = load_session_end()
    s2 = load_s2cache_days()
    tok_mod = metrics_tokens.read_tokens_readout(target_date=target_date)
    d = _readout_core(rh, ends, s2, tok_mod, target_date=target_date)
    # 3a · R14 分群（只增键不改既有字段）：replay / natural 各出四指标
    d['cohorts'] = _cohorts_readout(rh, ends, s2, tok_mod, d['date'])
    return d


def _winline(tag, s):
    return f"  {tag} n={s['n']} D={s['D']}"


def render_table(d):
    L = []
    L.append(f"== MimirAether 今日读数 · {d['date']} ==")
    lat = d["latency_ms"]
    L.append(f"端到端延迟   p50={lat['p50_ms']}ms p95={lat['p95_ms']}ms  n={lat['n']}  D={lat['D']}(自 {lat['since']})"
             + ("" if lat["status"] == "ok" else f"  [{lat['status']}]"))
    for k in ("today", "last7d", "all"):
        w = lat["windows"][k]
        L.append(f"  {k:<6} p50={w['p50_ms']}ms p95={w['p95_ms']}ms n={w['n']} D={w['D']} "
                 f"unjudgeable_n={w.get('unjudgeable_n')} zero_duration_n={w.get('zero_duration_n')} "
                 f"excluded_probe_n={w.get('excluded_probe_n')} src={w.get('source')}")
    tok = d["tokens_per_task"]
    L.append(f"每任务token  [{tok['status']}] prompt p50={tok.get('prompt_p50')} p95={tok.get('prompt_p95')} "
             f"n={tok['n']} D={tok['D']}(自 {tok['since']}) | completion/total[{tok.get('completion_status')}] "
             f"missing_rows={tok.get('completion_missing_rows')} | 观察值时点 prompt_tokens={tok['observed_prompt_tokens_day']} "
             f"calls={tok['observed_llm_calls']}")
    for k in ("today", "last7d", "all"):
        w = tok["windows"][k]
        L.append(f"  {k:<6} [{w['status']}] prompt p50={w.get('prompt_p50')} p95={w.get('prompt_p95')} "
                 f"n={w['n']} D={w['D']} calls={w.get('n_calls')} task_runs={w.get('task_runs')} "
                 f"unjudged_runs={w.get('unjudged_runs')} | completion[{w.get('completion_status')}] "
                 f"missing_rows={w.get('completion_missing_rows')} | total[{w.get('total_status')}]")
    s = d["success_rate"]
    L.append(f"成功率[provisional] {s['value']}  ({s['numerator']}/{s['denominator']})  n={s['n']} D={s['D']}(自 {s['since']})  "
             f"exits={s['exit_reasons']}  max_turns∧has_written={s['max_turns_with_written']}")
    for k in ("today", "last7d", "all"):
        w = s["windows"][k]
        L.append(f"  {k:<6} value={w['value']} ({w['numerator']}/{w['denominator']}) n={w['n']} D={w['D']} "
                 f"failures={w['failures']} max_turns∧has_written={w['max_turns_with_written']} exits={w['exit_reasons']}")
    t = d["throughput"]
    L.append(f"吞吐         {t['tasks_per_day']} completed task/日  runs={t['runs']}  dup_rows={t['dup_rows']} "
             f"({t['dup_rate']})  D={t['D']}(自 {t['since']})")
    for k in ("today", "last7d", "all"):
        w = t["windows"][k]
        L.append(f"  {k:<6} completed_task_ids={w['completed_task_ids']} runs={w['runs']} n={w['n']} D={w['D']} "
                 f"dup_rows={w['dup_rows']} ({w['dup_rate']})")
    coh = d.get('cohorts') or {}
    for name in ('replay', 'natural'):
        c = coh.get(name) or {}
        lat_c = c.get('latency_ms') or {}
        suc_c = c.get('success_rate') or {}
        L.append(f"  [cohort {name}] latency p50={lat_c.get('p50_ms')}ms n={lat_c.get('n')} D={lat_c.get('D')} | "
                 f"success={suc_c.get('value')} ({suc_c.get('numerator')}/{suc_c.get('denominator')}) n={suc_c.get('n')} | "
                 f"runs={(c.get('throughput') or {}).get('runs')} | token_status={(c.get('tokens_per_task') or {}).get('status')}")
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
