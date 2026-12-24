"""replay_harness 预热 + H2 测活体路径的回归测试。

根因（2026-12-24）：H2 的 p95 是 20.6ms、p50 5.56ms（抖动 3.7x），
逐次读数显示首次调用 13.33ms、之后稳定 2.38ms —— 不是噪声，是冷启动。
bench 的 timed() 没有预热，第 1 次样本污染 p95；且 H2 测的是已标
[DEPRECATED] 的 build_system_prompt()，活体走的是 build_system_prompt_parts()。
修法：timed() 加 warmup（默认 2 次不计入样本）+ H2 改测 parts。
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HARNESS = REPO / "benchmarks" / "perf" / "replay_harness.py"


def test_timed_has_warmup_param():
    """timed() 必须带 warmup 参数（默认 >0）。"""
    src = HARNESS.read_text(encoding="utf-8")
    m = re.search(r"def timed\(fn, iters: int, warmup: int = (\d+)\)", src)
    assert m, "timed() 缺 warmup 参数：冷启动会污染 p95"
    assert int(m.group(1)) >= 1, "warmup 默认值必须 >=1"


def test_h2_measures_live_path():
    """H2 必须测 build_system_prompt_parts（活体路径），不是已废弃接口。"""
    src = HARNESS.read_text(encoding="utf-8")
    assert "build_system_prompt_parts" in src, "H2 仍在测废弃接口"
    # parts 分支必须在 legacy 分支之前
    i_parts = src.index("build_system_prompt_parts")
    i_legacy = src.index("pb.build_system_prompt(")
    assert i_parts < i_legacy, "parts 分支未优先于 legacy 分支"
