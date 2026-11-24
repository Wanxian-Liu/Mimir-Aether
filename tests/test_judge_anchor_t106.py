"""T106 处③ · judge 判据取值位锚定 — 正负控两向

被测件：`environments/judge_anchor.py::anchor_judge_score`（纯函数，零外部依赖）
被测契约：`environments/web_research_env.py::compute_reward()` 的 judge 赋值位
          必须经锚定器，不得把 `_llm_judge()` 返回值直通 reward。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ANCHOR_PATH = REPO / "environments" / "judge_anchor.py"
ENV_PATH = REPO / "environments" / "web_research_env.py"


def _load_anchor():
    spec = importlib.util.spec_from_file_location("t106_judge_anchor", ANCHOR_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


anchor = _load_anchor()


def test_valid_scores_pass_through():
    """正控：合法判据原值返回，不触发任何计数。"""
    for v in (0.0, 0.35, 0.7, 1.0, 1):
        stats = {"total": 0, "clamped": 0, "fallback": 0}
        assert anchor.anchor_judge_score(v, stats=stats) == float(v)
        assert stats == {"total": 1, "clamped": 0, "fallback": 0}
        assert anchor.anchor_judge_score(v, stats={"fallback": 0}) >= 0.0


def test_out_of_range_is_clamped():
    """负控①：越界判据必须被夹住（1.4 -> 1.0 / -0.2 -> 0.0）。"""
    stats = {"total": 0, "clamped": 0, "fallback": 0}
    assert anchor.anchor_judge_score(1.4, stats=stats) == 1.0
    assert anchor.anchor_judge_score(-0.2, stats=stats) == 0.0
    assert anchor.anchor_judge_score(1e9, stats=stats) == 1.0
    assert stats["clamped"] == 3
    assert stats["fallback"] == 0
    assert anchor.JUDGE_ANCHOR_BOUNDS == (0.0, 1.0)


def test_non_finite_falls_back_to_zero():
    """负控②：NaN/±inf 不能进 reward。"""
    stats = {"total": 0, "clamped": 0, "fallback": 0}
    for bad in (float("nan"), float("inf"), float("-inf")):
        assert anchor.anchor_judge_score(bad, stats=stats) == 0.0
    assert stats["fallback"] == 3
    assert stats["clamped"] == 0


def test_non_numeric_falls_back_to_zero():
    """负控③：None/str/bool/容器 一律 0.0（bool 是 int 子类，必须单独拦）。"""
    stats = {"total": 0, "clamped": 0, "fallback": 0}
    for bad in (None, "0.9", True, False, [], {}, object()):
        assert anchor.anchor_judge_score(bad, stats=stats) == 0.0
    assert stats["fallback"] == 7
    assert stats["clamped"] == 0


def test_stats_optional():
    """无 stats 传入时不炸（纯函数可独立调用）。"""
    assert anchor.anchor_judge_score(1.4) == 1.0
    assert anchor.anchor_judge_score(None) == 0.0


def test_reward_assignment_is_anchored():
    """契约：compute_reward 的 judge 赋值位必须调用锚定器（回退该处 => 本测红）。"""
    src = ENV_PATH.read_text(encoding="utf-8")
    assert "anchor_judge_score(" in src, "judge 赋值位没有接入锚定器"
    # 定位 compute_reward 段，确认锚定调用在 reward 组合之前
    seg = src[src.index("async def compute_reward("): src.index("async def evaluate(")]
    assert "correctness = anchor_judge_score(" in seg
    assert seg.index("correctness = anchor_judge_score(") < seg.index("reward = (")
    # judge 来源必须落痕（三条出口：empty / llm / heuristic）
    for src_tag in ('"empty"', '"llm"', '"heuristic"'):
        assert f"_last_judge_source = {src_tag}" in src
