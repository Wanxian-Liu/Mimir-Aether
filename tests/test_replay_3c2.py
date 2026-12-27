"""阶段 3c-2 · 全量回放前置两改（max_turns=150 仅沙箱 config + 全局 run_health 回放行透传）。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load(name: str):
    path = REPO / "benchmarks" / "replay" / name
    spec = importlib.util.spec_from_file_location("replay_mod_" + name.replace(".py", ""), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_prep_sandbox_sets_replay_max_turns_only_in_sandbox(tmp_path, monkeypatch):
    rr = _load("run_replay.py")
    real_home = tmp_path / "real"
    real_home.mkdir()
    (real_home / "config.yaml").write_text(
        "model:\n  default: deepseek/deepseek-flash\nagent:\n  max_iterations: 90   # natural\n",
        encoding="utf-8",
    )
    root = tmp_path / "sandbox"
    root.mkdir()
    rr._prep_sandbox(root, real_home)
    sandbox_cfg = (root / "config.yaml").read_text(encoding="utf-8")
    assert "max_iterations: 150" in sandbox_cfg
    # natural 真源件不动（90 保留）
    assert "max_iterations: 90" in (real_home / "config.yaml").read_text(encoding="utf-8")
    # 活体读口（mimir_constants）在沙箱 env 下解出 150
    from mimir_constants import resolve_max_iterations

    monkeypatch.setenv("MIMIR_AETHER_HOME", str(root))
    monkeypatch.setenv("MIMIR_HOME", str(root))
    monkeypatch.delenv("MAX_ITERATIONS", raising=False)
    monkeypatch.delenv("HERMES_MAX_ITERATIONS", raising=False)
    monkeypatch.delenv("MIMIRAETHER_MAX_ITERATIONS", raising=False)
    got = resolve_max_iterations(caller="test_3c2")
    assert got.value == 150
    assert "agent.max_iterations" in got.source
    # 反向：真实 home 解出仍是 90
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(real_home))
    monkeypatch.setenv("MIMIR_HOME", str(real_home))
    assert resolve_max_iterations(caller="test_3c2").value == 90


def test_global_ledger_row_has_replay_trigger_source(tmp_path):
    rw = _load("replay_worker.py")
    ledger = tmp_path / "logs" / "run_health.jsonl"
    ledger.parent.mkdir(parents=True)
    natural = {"ts": "2026-12-27T10:00:00", "date": "2026-12-27", "exit_reason": "natural",
               "turns_used": 5, "trigger_source": "feishu"}
    ledger.write_text(json.dumps(natural, ensure_ascii=False) + "\n", encoding="utf-8")
    rh = {"ts": "2026-12-27T11:00:00", "date": "2026-12-27", "exit_reason": "natural",
          "turns_used": 12, "duration_ms": 4321, "trigger_source": "replay"}
    rec = {"exit_reason": "natural", "turns_used": 12, "duration_ms": 4321}
    rw._append_global_run_health(ledger, rh, rec, 87)
    lines = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(lines) == 2
    assert lines[0] == natural  # natural 行未被改
    row = lines[1]
    assert row["trigger_source"] == "replay"
    assert row["duration_ms"] == 4321
    assert row["turns_used"] == 12
    assert row["exit_reason"] == "natural"
    assert row["suite_index"] == 87


def test_worker_resolves_max_turns_from_sandbox_config(tmp_path, monkeypatch):
    rw = _load("replay_worker.py")
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    (sandbox / "config.yaml").write_text("agent:\n  max_iterations: 150\n", encoding="utf-8")
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(sandbox))
    monkeypatch.setenv("MIMIR_HOME", str(sandbox))
    monkeypatch.delenv("MAX_ITERATIONS", raising=False)
    monkeypatch.delenv("HERMES_MAX_ITERATIONS", raising=False)
    monkeypatch.delenv("MIMIRAETHER_MAX_ITERATIONS", raising=False)
    assert rw._resolve_replay_max_turns() == 150
