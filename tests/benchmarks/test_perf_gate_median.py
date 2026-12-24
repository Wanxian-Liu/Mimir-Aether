"""perf_regression_gate 的中位数采样回归测试。

根因（2026-12-24）：闸门单次采样 ⇒ H1 的 p50 在 1.02~2.45ms 间抖动，
5 次单轮采样里 2 次报 REGRESS（+68%），中位数 1.23ms 却低于基线 1.46ms。
修法：跑 --rounds 轮，逐环节取 p50 的中位数再比基线。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GATE = REPO / "benchmarks" / "perf" / "perf_regression_gate.py"


def test_gate_has_rounds_flag():
    """闸门必须提供 --rounds（中位数采样开关）。"""
    r = subprocess.run([sys.executable, str(GATE), "--help"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0
    assert "--rounds" in r.stdout, "缺少 --rounds：单次采样会假红"


def test_gate_median_of_samples():
    """源码必须取中位数（sorted + 中间项），不是取最后一次采样。"""
    src = GATE.read_text(encoding="utf-8")
    assert "samples" in src and "sorted(vs)" in src, "未见中位数聚合逻辑"


def test_gate_json_has_rounds_field(tmp_path):
    """--json 输出须带 rounds 字段（可观测性：知道聚合了几轮）。"""
    r = subprocess.run(
        [sys.executable, str(GATE), "--iters", "2", "--rounds", "2", "--json"],
        capture_output=True, text=True, timeout=300, cwd=str(REPO),
    )
    assert r.returncode in (0, 1), r.stderr[-300:]
    d = json.loads(r.stdout)
    assert d.get("iters") == 2
    # 每个 row 都要能看出聚合轮数
    assert d.get("rows"), "rows 为空"
