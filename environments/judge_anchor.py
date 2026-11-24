"""机械产数器 · judge 判据取值位锚定（T106 处③ · 2026-11-24）

来历：`environments/web_research_env.py` 的 `compute_reward()` 原先 100% 依赖
提示词里的 "scale 0.0 to 1.0" 约定来保证 `_llm_judge()` 返回值合法——判据越界 /
NaN / 非数值时**没有拦截、没有落痕**，污染会直接进 reward 组合。

本模块把「赋值位」变成显式锚点（纯函数、零外部依赖，故可单测）：
  非数值(None/str/bool/缺键) ⇒ 0.0 且计 fallback
  NaN / +-inf                ⇒ 0.0 且计 fallback
  越界                        ⇒ 夹到 [0.0, 1.0] 且计 clamped
  合法                        ⇒ 原值返回
计数经 `stats` 上交（total/clamped/fallback），供日志与 wandb 取用。
"""
from __future__ import annotations

import logging
import math
from typing import Dict, Optional

logger = logging.getLogger(__name__)

JUDGE_ANCHOR_BOUNDS = (0.0, 1.0)


def anchor_judge_score(
    raw: object,
    *,
    source: str = "unknown",
    stats: Optional[Dict[str, int]] = None,
) -> float:
    """把任意 judge 返回物收敛到 [0, 1] 内的有限 float（判据取值位锚定）。"""

    def _bump(key: str) -> None:
        if stats is not None:
            stats[key] = stats.get(key, 0) + 1

    _bump("total")
    lo, hi = JUDGE_ANCHOR_BOUNDS

    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        _bump("fallback")
        logger.warning(f"judge anchor: non-numeric score {raw!r} (source={source}) -> 0.0")
        return 0.0

    value = float(raw)
    if not math.isfinite(value):
        _bump("fallback")
        logger.warning(f"judge anchor: non-finite score {value!r} (source={source}) -> 0.0")
        return 0.0

    if value < lo or value > hi:
        clamped = min(hi, max(lo, value))
        _bump("clamped")
        logger.warning(
            f"judge anchor: out-of-range {value} (source={source}) clamped -> {clamped}"
        )
        return clamped

    return value
