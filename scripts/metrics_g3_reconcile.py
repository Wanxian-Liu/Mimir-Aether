#!/usr/bin/env python3
"""G3 双证对拍（纯读 · 不改数据/不改写路径）。

两源:
  A) ~/.mimiraether/logs/run_health.jsonl          （run 级台账）
  B) ~/.mimiraether/data/trajectories/<date>/<session>.jsonl 的 session_end 行（轨迹侧）

对齐键（真源取证 2026-12-25）: 两源**无 trace_id 共有字段**（trace_id 只在轨迹 session_start 里，
run_health 无此列）；实际可用的 run 级关联 = run_health.task_id ↔ 轨迹 session_id（文件 stem）
+ 终止时刻 ±2s（run_health ts 为本地 naive 时间，轨迹 end_time 为 UTC ISO，先换算同时区）。
一对一无歧义才算「可对拍」；其余落「未对齐」（不算不一致，单列计数）。

逐 run 比对字段（口径写死）:
  exit_reason  A.exit_reason ↔ B.session_end.exit_reason
  completed    exit_reason == "natural"（两源各自推导）
  has_written  A 侧仅 content_len_source 存在且 content_len>0 才可读 True；content_len_source 缺失
               或 == "none" 时**落「无法判定」**（content_len 是文本长度不是 has_written 量具——
               记录点早于 B3 半段落盘，2026-12-25 实证 6 条 max_turns 行 content_len=0 但轨迹有
               write_file 调用、agent.log [EXIT] has_written=True ⇒ 定性：轨迹侧对）
               B 侧 = 写盘工具调用（write_file/patch/create_file/edit/write）∨ final_response_summary 非空
  end_time     A.ts(本地→UTC) ↔ B.end_time，容忍 2.0s（亦是对齐判据）
  start_time   A 无起始字段 ⇒ 该字段「无法判定」（G1 扩展面）

输出: 对拍总数 / 一致数 / 不一致清单（run id · 字段 · 两源值）/ 无法判定计数 / 未对齐计数。
rc: 0 = 不一致 0；1 = 有不一致。

用法:
  ~/src/MimirAether/.venv/bin/python3 scripts/metrics_g3_reconcile.py
  ~/src/MimirAether/.venv/bin/python3 scripts/metrics_g3_reconcile.py --json-only
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

MIMIR_HOME = Path(os.path.expanduser(os.environ.get("MIMIR_AETHER_HOME") or "~/.mimiraether"))
RUN_HEALTH = MIMIR_HOME / "logs" / "run_health.jsonl"
TRAJ_DIR = MIMIR_HOME / "data" / "trajectories"
TOLERANCE_SECONDS = 2.0
_WRITE_TOOL_RE = re.compile(r'"tool_name"\s*:\s*"(write_file|patch|create_file|edit|write)"')


def load_rh_ledger(path):
    rows = []
    p = Path(path)
    if not p.exists():
        return rows
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def load_traj_session_ends(traj_dir):
    """返回 {session_id: [session_end record(+_has_written/_file/_date)]}。纯读。"""
    out = defaultdict(list)
    d = Path(traj_dir)
    if not d.exists():
        return out
    for day in sorted(d.iterdir()):
        if not day.is_dir():
            continue
        for f in sorted(day.glob("*.jsonl")):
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
                r["_date"] = day.name
                r["_file"] = str(f)
                r["_wrote_tool"] = wrote
                r["_has_written"] = bool(wrote or r.get("final_response_summary"))
                out[r.get("session_id")].append(r)
    return out


def _parse_local_ts(ts_raw, local_tz):
    try:
        return datetime.fromisoformat(ts_raw).replace(tzinfo=local_tz)
    except (TypeError, ValueError):
        return None


def _parse_utc(ts_raw):
    try:
        return datetime.fromisoformat(ts_raw)
    except (TypeError, ValueError):
        return None


def _align(rows, ends_by_id, local_tz):
    """对齐: task_id ↔ session_id + 终止时刻 ±TOLERANCE；一对一无歧义才收。

    返回 (pairs, unaligned) —— pairs: [(row_idx, end_record, dt)]。
    """
    tentative = {}
    unaligned = {"no_trajectory": [], "time_gap_gt_tolerance": []}
    for i, r in enumerate(rows):
        cands = ends_by_id.get(r.get("task_id"), [])
        if not cands:
            unaligned["no_trajectory"].append({"run_id": r.get("task_id"), "date": r.get("date"),
                                               "ts": r.get("ts")})
            continue
        pts = _parse_local_ts(r.get("ts"), local_tz)
        if pts is None:
            unaligned.setdefault("unparsable_ts", []).append({"run_id": r.get("task_id"), "ts": r.get("ts")})
            continue
        best, best_dt = None, None
        for e in cands:
            et = _parse_utc(e.get("end_time"))
            if et is None:
                continue
            dt = abs((pts - et).total_seconds())
            if best_dt is None or dt < best_dt:
                best, best_dt = e, dt
        if best is None:
            unaligned.setdefault("unparsable_end_time", []).append({"run_id": r.get("task_id")})
            continue
        if best_dt is not None and best_dt <= TOLERANCE_SECONDS:
            tentative[i] = (best, best_dt)
        else:
            unaligned["time_gap_gt_tolerance"].append({
                "run_id": r.get("task_id"), "date": r.get("date"), "ts": r.get("ts"),
                "nearest_end_time": best.get("end_time"), "delta_seconds": round(best_dt or 0.0, 2),
            })
    # 一对一无歧义：同一个 session_end 不能被两条 run_health 行同时认领
    claim = Counter(id(e) for e, _dt in tentative.values())
    pairs = []
    for i, (e, dt) in sorted(tentative.items()):
        if claim[id(e)] == 1:
            pairs.append((i, e, dt))
        else:
            unaligned.setdefault("ambiguous_shared_end", []).append({
                "run_id": rows[i].get("task_id"), "date": rows[i].get("date"),
                "ts": rows[i].get("ts"), "end_time": e.get("end_time"),
            })
    return pairs, unaligned


def reconcile(run_health_path=RUN_HEALTH, traj_dir=TRAJ_DIR, target_date=None):
    rows = load_rh_ledger(run_health_path)
    if target_date:
        rows = [r for r in rows if r.get("date") == target_date]
    ends_by_id = load_traj_session_ends(traj_dir)
    local_tz = datetime.now().astimezone().tzinfo
    pairs, unaligned = _align(rows, ends_by_id, local_tz)

    fields = {
        "exit_reason": {"compared": 0, "mismatch": 0},
        "completed": {"compared": 0, "mismatch": 0},
        "has_written": {"compared": 0, "mismatch": 0, "unjudgeable": 0},
        "end_time": {"compared": 0, "mismatch": 0, "tolerance_seconds": TOLERANCE_SECONDS},
        "start_time": {"compared": 0, "mismatch": 0, "unjudgeable": 0,
                       "reason": "run_health 无起始时刻字段（G1 扩展面）"},
    }
    mismatches = []
    hw_unknown = Counter()
    resolved = []
    bad_pairs = set()

    for i, e, dt in pairs:
        r = rows[i]
        rid = r.get("task_id")
        er_a, er_b = r.get("exit_reason"), e.get("exit_reason")

        # exit_reason
        fields["exit_reason"]["compared"] += 1
        if er_a != er_b:
            fields["exit_reason"]["mismatch"] += 1
            bad_pairs.add(i)
            mismatches.append({"run_id": rid, "date": r.get("date"), "field": "exit_reason",
                               "run_health": er_a, "trajectory": er_b})

        # completed（derived: exit_reason == "natural"）
        ca, cb = er_a == "natural", er_b == "natural"
        fields["completed"]["compared"] += 1
        if ca != cb:
            fields["completed"]["mismatch"] += 1
            bad_pairs.add(i)
            mismatches.append({"run_id": rid, "date": r.get("date"), "field": "completed",
                               "run_health": ca, "trajectory": cb})

        # has_written（A 侧可判条件: content_len_source 存在且非 "none"；"none" 与缺失落无法判定）
        src = r.get("content_len_source")
        if src is not None and src != "none":
            hw_a = (r.get("content_len") or 0) > 0
            hw_b = bool(e.get("_has_written"))
            fields["has_written"]["compared"] += 1
            if hw_a != hw_b:
                fields["has_written"]["mismatch"] += 1
                bad_pairs.add(i)
                mismatches.append({"run_id": rid, "date": r.get("date"), "field": "has_written",
                                   "run_health": hw_a, "trajectory": hw_b})
        else:
            fields["has_written"]["unjudgeable"] += 1
            if src is None:
                hw_unknown["no_content_len_source"] += 1
            else:
                hw_unknown["content_len_source_none"] += 1
                if e.get("_has_written"):
                    resolved.append({
                        "run_id": rid, "date": r.get("date"),
                        "run_health": "content_len=0 content_len_source=none（文本长度量具，非 has_written）",
                        "trajectory": "has_written=True（写盘工具调用）",
                        "定性": "轨迹侧对（agent.log [EXIT] has_written=True 亦证）",
                    })

        # end_time（±tolerance 由对齐判据保证；此处仍显式比对并计读数）
        fields["end_time"]["compared"] += 1
        if dt > TOLERANCE_SECONDS:
            fields["end_time"]["mismatch"] += 1
            bad_pairs.add(i)
            mismatches.append({"run_id": rid, "date": r.get("date"), "field": "end_time",
                               "run_health": r.get("ts"), "trajectory": e.get("end_time"),
                               "delta_seconds": round(dt, 2)})

        # start_time —— A 侧无字段
        fields["start_time"]["unjudgeable"] += 1

    unaligned_counts = {k: len(v) for k, v in unaligned.items()}
    unaligned_samples = {k: v[:10] for k, v in unaligned.items()}

    out = {
        "alignment_key": "run_health.task_id ↔ session_end.session_id + 终止时刻 ±2s（两源无共有 trace_id 列）",
        "sources": {"run_health": str(run_health_path), "trajectories": str(traj_dir)},
        "scope_date": target_date,
        "tolerance_seconds": TOLERANCE_SECONDS,
        "total_run_health_rows": len(rows),
        "pairs_compared": len(pairs),
        "consistent": len(pairs) - len(bad_pairs),
        "mismatch_count": len(mismatches),
        "mismatch_runs": len(bad_pairs),
        "fields": fields,
        "mismatches": mismatches,
        "has_written_unjudgeable_breakdown": dict(hw_unknown),
        "readside_conflicts_resolved": resolved,
        "unaligned": {"counts": unaligned_counts, "samples": unaligned_samples},
    }
    out["rc"] = 0 if not mismatches else 1
    return out


def render(d):
    L = []
    L.append(f"== G3 双证对拍 · run_health ↔ 轨迹 session_end ==")
    L.append(f"对拍总数 pairs_compared={d['pairs_compared']}  一致={d['consistent']}  不一致={d['mismatch_count']}"
             f"  (run_health 总行 {d['total_run_health_rows']})")
    for name, f in d["fields"].items():
        extra = ""
        if f.get("unjudgeable"):
            extra = f" unjudgeable={f['unjudgeable']}"
        L.append(f"  {name:<12} compared={f['compared']} mismatch={f['mismatch']}{extra}")
    if d["mismatches"]:
        L.append("不一致清单:")
        for m in d["mismatches"]:
            L.append("  " + json.dumps(m, ensure_ascii=False, sort_keys=True))
    else:
        L.append("不一致清单: （空）")
    ua = d["unaligned"]
    if ua["counts"]:
        L.append("未对齐: " + json.dumps(ua["counts"], ensure_ascii=False, sort_keys=True))
    return chr(10).join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="G3 双证对拍（只读）")
    ap.add_argument("--run-health", default=str(RUN_HEALTH))
    ap.add_argument("--traj-dir", default=str(TRAJ_DIR))
    ap.add_argument("--date", default=None)
    ap.add_argument("--json-only", action="store_true")
    args = ap.parse_args(argv)
    d = reconcile(args.run_health, args.traj_dir, target_date=args.date)
    if args.json_only:
        print(json.dumps(d, ensure_ascii=False, sort_keys=True))
    else:
        print(render(d))
        print("")
        print(json.dumps(d, ensure_ascii=False, sort_keys=True))
    return int(d["rc"])


if __name__ == "__main__":
    sys.exit(main())
