#!/usr/bin/env python3
"""CI agent.log 数据面自举（2026-12-27）。

## 为什么需要

`tests/test_window_parity.py` 有两条 **live 闸**读真实 `~/.mimiraether/logs/agent.log*`：
- `test_both_regexes_hit_same_line_class`（判据存活性：TURN_RE 与 EFF_TURN_RE 必须命中同一批行）
- `test_live_log_parity`（真数据 parity ratchet）

CI 机器没有生产日志（bootstrap 之后只有一个 0 行的空档）⇒ 闸报 `rc=2 数据缺失`
⇒ Ralph Tier-0 恒红（实证：run 51072306999，2026-12-22）。

修法有两条路：
1. 让测试 skip —— 违背本仓约定（「正解不是让测试跳过，而是让 CI 自举出所需数据面」，
   见 `.github/workflows/ralph.yml` 的 Bootstrap 步注释）。
2. 让 CI **自举出所需数据面**（与 `tests/fixtures/mech_checks.json` 同款）—— 本脚本就是那份源。

生成的是**受控输入**（时间戳按运行时刻生成，落在 168h 滚动窗口内），不是掩盖：
两条正则、窗口边界、rc 语义在 CI 上仍**真跑**。

用法:
    python3 deploy/data-surface/gen_ci_agent_log.py <agent.log 路径> [--lines N]
"""
import argparse
import os
import sys
from datetime import datetime, timedelta

# 行格式必须同时被 slo_dashboard.TURN_RE 与 EFF_TURN_RE 命中（与 check_window_parity._turn_line 同款）
LINE_TMPL = ("{ts},000 INFO agent.agent_loop: "
             "[{tid}] turn {n}: api=1.0s, 1 tools, total=2.0s")


def build_lines(now=None, n=6):
    now = now or datetime.now()
    out = []
    for i in range(n):
        ts = now - timedelta(minutes=15 * (i + 1))
        out.append(LINE_TMPL.format(
            ts=ts.strftime("%Y-%m-%d %H:%M:%S"),
            tid="%08x" % (0xC0FFEE00 + i + 1),
            n=i + 1,
        ))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("target", help="要写入的 agent.log 路径（父目录不存在会创建）")
    ap.add_argument("--lines", type=int, default=6)
    args = ap.parse_args(argv)

    parent = os.path.dirname(os.path.abspath(args.target))
    os.makedirs(parent, exist_ok=True)
    lines = build_lines(n=max(1, args.lines))
    with open(args.target, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("[gen_ci_agent_log] wrote %d lines -> %s" % (len(lines), args.target))
    return 0


if __name__ == "__main__":
    sys.exit(main())
