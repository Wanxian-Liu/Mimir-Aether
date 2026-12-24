"""perf_regression_gate.py — 性能回归闸（B5 · 把尺变成闸）

读 benchmarks/perf/baseline.json 的 p50 基线，跑一次 replay_harness，
逐环节比对：p50 退化超过阈值 ⇒ rc=1（告警），否则 rc=0。

用法：
  .venv/bin/python3 benchmarks/perf/perf_regression_gate.py [--threshold 20] [--iters 10]

判据（AGENTS 8.5 形态 1）：
  rc=0 无回归 / rc=1 有环节退化超阈值 / rc=2 参数错或基线缺失 / rc=3 基准跑不起来

为什么要有它：尺子只能手跑 ⇒ 改坏了没人知道。挂进健康闸后
（mimir_health_check.sh R12），每轮巡检自动量一次。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASELINE = HERE / "baseline.json"
HARNESS = HERE / "replay_harness.py"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=float, default=20.0,
                    help="p50 退化容忍百分比（默认 20）")
    ap.add_argument("--iters", type=int, default=10)
    ap.add_argument("--rounds", type=int, default=3,
                    help="重复采样轮数，取 p50 的中位数（默认 3）——压机器噪声")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if not BASELINE.exists():
        print("ERROR: baseline not found: %s" % BASELINE, file=sys.stderr)
        return 2
    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    base_p50 = base.get("p50", {})
    if not base_p50:
        print("ERROR: baseline has no p50 entries", file=sys.stderr)
        return 2

    out = HERE / "results" / "_gate_tmp.json"
    out.parent.mkdir(parents=True, exist_ok=True)

    # 2026-12-24: 单次采样假红实证 —— H1 的 p50 在 1.02~2.45ms 间抖动，
    # 5 次单轮采样里 2 次报 REGRESS（+68%），中位数 1.23ms 低于基线 1.46ms。
    # 修法：跑 rounds 轮，逐环节取 p50 的中位数再比基线（噪声下取中位数收敛）。
    samples: dict[str, list[float]] = {}
    for _ in range(max(1, args.rounds)):
        rc = subprocess.run(
            [sys.executable, str(HARNESS), "--iters", str(args.iters), "--json", str(out)],
            cwd=str(HERE.parent.parent), capture_output=True, text=True,
        )
        if rc.returncode != 0:
            print("ERROR: harness rc=%d %s" % (rc.returncode, rc.stderr[-200:]), file=sys.stderr)
            return 3
        h = json.loads(out.read_text(encoding="utf-8")).get("handlers", {})
        for k, v in h.items():
            if "p50" in v:
                samples.setdefault(k, []).append(v["p50"])
    cur = {}
    for k, vs in samples.items():
        vs_sorted = sorted(vs)
        n = len(vs_sorted)
        med = vs_sorted[n // 2] if n % 2 else (vs_sorted[n // 2 - 1] + vs_sorted[n // 2]) / 2
        cur[k] = {"p50": med, "rounds": n}

    rows = []
    regressed = []
    for name, b in base_p50.items():
        c = cur.get(name, {})
        if "p50" not in c:
            rows.append((name, b, None, "MISSING", c.get("error", "")[:60]))
            continue
        p50 = c["p50"]
        # 基线极小的环节（<1ms）用绝对阈值兜底，避免 0.012→0.03 被判 150% 退化
        if b < 1.0:
            delta = p50 - b
            bad = delta > 1.0
            pct = None
        else:
            pct = (p50 - b) / b * 100.0
            bad = pct > args.threshold
        rows.append((name, b, p50, ("REGRESS" if bad else "ok"), pct))
        if bad:
            regressed.append(name)

    if args.json:
        print(json.dumps({
            "threshold_pct": args.threshold,
            "iters": args.iters,
            "regressed": regressed,
            "rows": [{"name": n, "baseline_p50": b, "current_p50": c, "verdict": v,
                      "delta_pct": p} for n, b, c, v, p in rows],
        }, ensure_ascii=False, indent=2))
    else:
        print("=== 性能回归闸 (threshold=%.0f%%, iters=%d, rounds=%d) ===" % (args.threshold, args.iters, args.rounds))
        for n, b, c, v, p in rows:
            if c is None:
                print("  %-28s baseline=%8.3fms  current=  MISSING  %s" % (n, b, v))
            elif p is None:
                print("  %-28s baseline=%8.3fms  current=%8.3fms  %s (绝对阈值 1ms)" % (n, b, c, v))
            else:
                print("  %-28s baseline=%8.3fms  current=%8.3fms  %+7.1f%%  %s" % (n, b, c, p, v))
        print("verdict: %s" % ("REGRESSED: " + ",".join(regressed) if regressed else "OK"))

    return 1 if regressed else 0


if __name__ == "__main__":
    sys.exit(main())
