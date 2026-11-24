"""T100 · turn 预算真源（config.yaml ``agent.max_iterations``）两向判据.

裁决（第四轮执行单 §五 T100 原文）：
    真源为 config.yaml 结构化键 agent.max_iterations，环境变量裸键降 deprecated，
    不复用 delegation.max_iterations；默认值须等于现行为等价值，A/B 对拍行为零变化。

两向（AGENTS §9 档位 ④）：
- 正控：config 有键 ⇒ 取 config 值，**env 不许覆盖**（source 必须是 config）；
- 负控①：config 缺键、只有 env 裸键 ⇒ 回落 env **且出声**（禁静默）；
- 负控②：两处皆无 ⇒ 落明示默认 90 **且出声**（禁静默取 90 冒充「读到了」）；
- 独立性：delegation.max_iterations 不得被复用（50 ≠ 90）；
- 双字段：每次解析都带 value + source（只报值 = 「值对但来源错」假绿）。

判据：
    cd ~/src/MimirAether && .venv/bin/python3 -m pytest tests/test_t100_max_iterations_source.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import mimir_constants as mc  # noqa: E402

ENV_KEYS = (
    "MAX_ITERATIONS",
    "HERMES_MAX_ITERATIONS",
    "MIMIRAETHER_MAX_ITERATIONS",
)


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """独立家目录 + 清空 deprecated env 键 + 清空出声去重表。"""
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(tmp_path))
    monkeypatch.delenv("MIMIRAETHER_HOME", raising=False)
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    mc._MAX_ITER_WARNED.clear()
    yield tmp_path
    mc._MAX_ITER_WARNED.clear()


def _write_cfg(home: Path, text: str) -> None:
    (home / "config.yaml").write_text(text, encoding="utf-8")


# ── 默认值等价（改动前现行为 = 90）──────────────────────────────────────

def test_default_constant_equals_old_hardcoded_default():
    # 改动前 gateway 读 int(os.getenv("HERMES_MAX_ITERATIONS", "90"))
    assert mc.MAX_ITERATIONS_DEFAULT == 90


# ── 正控：config 为真源，env 不覆盖 ─────────────────────────────────────

def test_config_is_truth_and_env_cannot_override(_isolated_home, monkeypatch, capsys):
    monkeypatch.setenv("MAX_ITERATIONS", "55")
    monkeypatch.setenv("HERMES_MAX_ITERATIONS", "55")
    _write_cfg(_isolated_home, "agent:\n  max_iterations: 77\n")

    res = mc.resolve_max_iterations(caller="test")

    assert res.value == 77
    assert res.source == "config.yaml:agent.max_iterations"
    assert "77" in res.receipt() and "config.yaml" in res.receipt()
    # env 未被消费 ⇒ 不应出现「env 已 deprecated」的回落提示
    assert "已 deprecated（真源" not in capsys.readouterr().err


# ── 负控①：config 缺键 ⇒ 回落 env，但必须出声 ──────────────────────────

def test_env_fallback_is_loud(_isolated_home, monkeypatch, capsys):
    monkeypatch.setenv("MAX_ITERATIONS", "55")
    _write_cfg(_isolated_home, "delegation:\n  max_iterations: 50\n")

    res = mc.resolve_max_iterations(caller="test")

    assert res.value == 55
    assert res.source.startswith("env:") and "deprecated" in res.source
    err = capsys.readouterr().err
    assert "[max-iterations-source]" in err
    assert "deprecated" in err


# ── 负控②：两处皆无 ⇒ 明示默认 + 出声 ──────────────────────────────────

def test_default_is_loud_not_silent(_isolated_home, capsys):
    _write_cfg(_isolated_home, "delegation:\n  max_iterations: 50\n")

    res = mc.resolve_max_iterations(caller="test")

    assert res.value == mc.MAX_ITERATIONS_DEFAULT == 90
    assert res.source == "default"
    err = capsys.readouterr().err
    assert "[max-iterations-source]" in err
    assert "明示默认" in err


# ── 不复用 delegation.max_iterations ──────────────────────────────────

def test_delegation_key_is_not_reused(_isolated_home):
    _write_cfg(_isolated_home, "delegation:\n  max_iterations: 50\n")
    assert mc.resolve_max_iterations(caller="test").value == 90


# ── 显式入参（CLI --max-turns）最高优先 ───────────────────────────────

def test_explicit_arg_wins_over_config(_isolated_home):
    _write_cfg(_isolated_home, "agent:\n  max_iterations: 77\n")
    res = mc.resolve_max_iterations(9, caller="test")
    assert (res.value, res.source) == (9, "explicit")


# ── 旧键 agent.max_turns 兼容 + 出声降级 ──────────────────────────────

def test_legacy_agent_max_turns_still_read_but_warned(_isolated_home, capsys):
    _write_cfg(_isolated_home, "agent:\n  max_turns: 42\n")
    res = mc.resolve_max_iterations(caller="test")
    assert res.value == 42
    assert "max_turns(deprecated)" in res.source
    assert "agent.max_turns 已 deprecated" in capsys.readouterr().err


# ── 非法值不得静默吞掉 ───────────────────────────────────────────────

def test_invalid_config_value_falls_back_loudly(_isolated_home, monkeypatch, capsys):
    monkeypatch.setenv("MAX_ITERATIONS", "55")
    _write_cfg(_isolated_home, "agent:\n  max_iterations: abc\n")
    res = mc.resolve_max_iterations(caller="test")
    assert res.value == 55  # 非法值被跳过 ⇒ 回落 env
    assert "非正整数" in capsys.readouterr().err


# ── CLI 侧同读单源（chat_runner 不再自带 90 兜底逻辑）─────────────────

def test_chat_runner_reads_same_single_source(_isolated_home):
    from mimir_cli.chat_runner import _resolve_max_iterations

    _write_cfg(_isolated_home, "agent:\n  max_iterations: 33\n")

    class Args:
        max_turns = None

    assert _resolve_max_iterations(Args()) == 33


def test_chat_runner_explicit_max_turns_wins(_isolated_home):
    from mimir_cli.chat_runner import _resolve_max_iterations

    _write_cfg(_isolated_home, "agent:\n  max_iterations: 33\n")

    class Args:
        max_turns = 5

    assert _resolve_max_iterations(Args()) == 5
