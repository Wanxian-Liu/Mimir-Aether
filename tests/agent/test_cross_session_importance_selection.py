"""R3（2026-12-03）：cross-session 注入选择按 importance + created_at 保留。

四条判据（对应派单机械件 ①②③④）：
1. 注入选择按 importance 降序（不再尾切）——KD11(importance=38) 这类「老而重要」
   的条目必须进注入面；
2. 同分按 created_at 新者优先；
3. ``MIMIR_CROSS_SESSION_SORT=position`` 回旧行为（尾切），默认新逻辑；
4. 写回不再重打 created_at——``_init_akl_fields`` 仅在新建条目打戳，
   ``_inherit_akl`` 把旧条目的 created_at 继承给同文本新条目。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.prompt_builder import (
    _build_cross_session_context,
    _cross_session_sort_mode,
    _select_memory_rows,
)


@pytest.fixture
def clear_home_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "MIMIR_AETHER_HOME",
        "MIMIRAETHER_HOME",
        "HERMES_HOME",
        "MIMIR_CROSS_SESSION_SORT",
        "MIMIR_CROSS_SESSION_DECISIONS_MAX",
        "MIMIR_CROSS_SESSION_PATTERNS_MAX",
    ):
        monkeypatch.delenv(key, raising=False)


def _write_persistent(tmp_path: Path, decisions: list[dict], patterns: list[dict] | None = None) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "persistent.json").write_text(
        json.dumps(
            {
                "memory": {
                    "key_decisions": decisions,
                    "learned_patterns": patterns or [],
                    "behavioral_constraints": [],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _kd(text: str, importance: int, created_at: str) -> dict:
    return {
        "decision": text,
        "importance": importance,
        "created_at": created_at,
        "last_access": created_at,
    }


def test_injection_selects_by_importance_not_tail(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    clear_home_env: None,
) -> None:
    """重要条目在数组**头部**也必须进注入面（尾切会漏掉它）。"""
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(tmp_path))
    _write_persistent(
        tmp_path,
        [
            _kd("KD-BOOST 重要老条目", 38, "2026-11-01T00:00:00+00:00"),
            _kd("tail-a", 4, "2026-12-03T15:01:24.000001+00:00"),
            _kd("tail-b", 4, "2026-12-03T15:01:24.000002+00:00"),
            _kd("tail-c", 4, "2026-12-03T15:01:24.000003+00:00"),
            _kd("tail-d", 4, "2026-12-03T15:01:24.000004+00:00"),
            _kd("tail-e", 4, "2026-12-03T15:01:24.000005+00:00"),
        ],
    )

    ctx = _build_cross_session_context()
    assert "KD-BOOST 重要老条目" in ctx
    assert "关键决策(5):" in ctx


def test_same_importance_newer_created_at_first(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    clear_home_env: None,
) -> None:
    """同分排序：created_at 新者优先，旧的被挤出 limit。"""
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(tmp_path))
    monkeypatch.setenv("MIMIR_CROSS_SESSION_DECISIONS_MAX", "2")
    _write_persistent(
        tmp_path,
        [
            _kd("same-imp-oldest", 10, "2026-11-01T00:00:00+00:00"),
            _kd("same-imp-mid", 10, "2026-11-15T00:00:00+00:00"),
            _kd("same-imp-new", 10, "2026-12-01T00:00:00+00:00"),
        ],
    )

    ctx = _build_cross_session_context()
    assert "same-imp-new" in ctx
    assert "same-imp-mid" in ctx
    assert "same-imp-oldest" not in ctx


def test_env_sort_position_restores_tail(monkeypatch: pytest.MonkeyPatch, clear_home_env: None) -> None:
    """回滚开关：position ⇒ 尾切（旧行为），且默认值是 importance。"""
    rows = [
        _kd("head-important", 38, "2026-11-01T00:00:00+00:00"),
        _kd("tail-1", 4, "2026-12-03T15:01:24.000001+00:00"),
        _kd("tail-2", 4, "2026-12-03T15:01:24.000002+00:00"),
    ]

    assert _cross_session_sort_mode() == "importance"
    assert [r["decision"] for r in _select_memory_rows(rows, 2)] == [
        "head-important",
        "tail-2",
    ]

    monkeypatch.setenv("MIMIR_CROSS_SESSION_SORT", "position")
    assert _cross_session_sort_mode() == "position"
    assert [r["decision"] for r in _select_memory_rows(rows, 2)] == ["tail-1", "tail-2"]


def test_init_akl_fields_does_not_restamp_created_at() -> None:
    """写回路径（is_new=False）不得重打 created_at；新建条目才打戳。"""
    from agent.persistent_store import _init_akl_fields

    existing = {"decision": "old", "created_at": "2026-11-01T00:00:00+00:00"}
    _init_akl_fields(existing)
    assert existing["created_at"] == "2026-11-01T00:00:00+00:00"

    # 显式写回语义：即便字段缺失也不打戳（龄期不可伪造）
    writeback = {"decision": "legacy-no-created-at"}
    _init_akl_fields(writeback, is_new=False)
    assert "created_at" not in writeback

    # 新建条目：打戳
    fresh: dict = {"decision": "brand-new"}
    _init_akl_fields(fresh, is_new=True)
    assert fresh.get("created_at")


def test_inherit_akl_carries_created_at() -> None:
    """蒸馏写回按文本对齐时，同文本新条目必须继承旧 created_at（根因点）。"""
    from agent.dream_memory import _inherit_akl

    old = [{"decision": "同一条决策", "created_at": "2026-11-01T00:00:00+00:00", "importance": 38}]
    new = [{"decision": "同一条决策", "tip_type": "strategy"}]

    out, inherited = _inherit_akl(old, new, "decision")
    assert out[0]["created_at"] == "2026-11-01T00:00:00+00:00"
    assert out[0]["importance"] == 38
    assert inherited >= 2
