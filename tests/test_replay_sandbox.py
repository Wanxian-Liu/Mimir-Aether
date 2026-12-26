"""阶段 3a · 沙箱 HOME 闸 + 出站短路 + replay cohort 分群（正控 1 + 负控 3 + cohort 1）。

正控：沙箱根内写入放行并真写成功（guard_write + 计数 sandbox_writes）。
负控①：沙箱外写入被拒（guard_write 抛 SandboxViolation + 计数 + 文件未生成；活体工具
        write_file_tool 同拒，报 replay sandbox）。
负控②：出站短路（buzz / feishu / webhook 发送函数在 replay 模式下不发送、只落意图账）。
负控③：沙箱根缺失/相对路径 ⇒ 回放器拒绝启动（fail-closed）。
cohort：读口 cohorts 出 replay / natural 两群，四指标不混。
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from gateway import replay_sandbox as rs


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    rs.reset_counters()
    for k in (rs.REPLAY_MODE_ENV, rs.SANDBOX_ROOT_ENV, rs.TRIGGER_ENV):
        monkeypatch.delenv(k, raising=False)
    yield
    rs.reset_counters()


def _replay_env(monkeypatch, root):
    monkeypatch.setenv(rs.REPLAY_MODE_ENV, "1")
    monkeypatch.setenv(rs.SANDBOX_ROOT_ENV, str(root))
    monkeypatch.setenv(rs.TRIGGER_ENV, "replay")


def test_positive_write_inside_sandbox_allowed(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    (root / "logs").mkdir(parents=True)
    _replay_env(monkeypatch, root)
    target = root / "logs" / "ok.txt"
    got = rs.guard_write(target)
    assert str(got).startswith(str(root.resolve()))
    target.write_text("hello", encoding="utf-8")
    assert target.read_text(encoding="utf-8") == "hello"
    assert rs.counters()["sandbox_writes"] == 1
    assert rs.counters()["rejected_writes"] == 0
    # 非回放模式：guard_write 放行且不改语义
    monkeypatch.delenv(rs.REPLAY_MODE_ENV, raising=False)
    monkeypatch.delenv(rs.TRIGGER_ENV, raising=False)
    outside = tmp_path / "free.txt"
    assert rs.guard_write(outside) == Path(str(outside.resolve()))
    assert rs.counters()["rejected_writes"] == 0


def test_negative_write_outside_sandbox_rejected(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    _replay_env(monkeypatch, root)
    outside = tmp_path / "outside.txt"
    with pytest.raises(rs.SandboxViolation):
        rs.guard_write(outside)
    assert not outside.exists()
    assert rs.counters()["rejected_writes"] == 1
    # 父目录穿越同样被拒
    with pytest.raises(rs.SandboxViolation):
        rs.guard_write(root / ".." / "outside.txt")
    assert rs.counters()["rejected_writes"] == 2
    # 活体工具入口（tools.file_tools.write_file_tool）同拒，文件不落盘
    from tools.file_tools import write_file_tool

    out = write_file_tool(str(outside), "should-not-land")
    assert "replay sandbox" in out
    assert not outside.exists()
    assert rs.counters()["rejected_writes"] == 3
    events = (root / "sandbox_events.jsonl").read_text(encoding="utf-8").splitlines()
    kinds = [json.loads(x).get("kind") for x in events if x.strip()]
    assert kinds.count("write_rejected") >= 2


def test_negative_outbound_short_circuited_not_sent(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    _replay_env(monkeypatch, root)
    monkeypatch.setenv("HOME", str(root))

    # buzz 唯一发件入口短路
    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import buzz_send

    r = buzz_send.send(to="hermes", content="replay-outbound-should-not-send")
    assert r.get("short_circuited") is True
    assert r.get("written") is False
    assert r.get("intent", {}).get("short_circuited") is True

    # feishu 适配器发送短路（未连接也不会走到网络）
    from gateway.platforms.feishu_adapter import FeishuAdapter

    ad = FeishuAdapter.__new__(FeishuAdapter)
    res = asyncio.run(ad.send("chat1", "replay-feishu"))
    assert getattr(res, "message_id", None) == "replay-short-circuited"

    # webhook 适配器发送短路
    from gateway.platforms.webhook import WebhookAdapter

    wh = WebhookAdapter.__new__(WebhookAdapter)
    res2 = asyncio.run(wh.send("webhook:r:d", "replay-webhook"))
    assert getattr(res2, "message_id", None) == "replay-short-circuited"

    intents = (root / "outbound_intents.jsonl").read_text(encoding="utf-8").splitlines()
    chans = [json.loads(x).get("channel") for x in intents if x.strip()]
    assert chans == ["buzz", "feishu", "webhook"]
    assert rs.counters()["blocked_outbound"] == 3


def test_negative_missing_sandbox_root_refuses_start(tmp_path, monkeypatch):
    monkeypatch.setenv(rs.REPLAY_MODE_ENV, "1")
    with pytest.raises(rs.SandboxNotConfigured):
        rs.assert_can_start()
    with pytest.raises(rs.SandboxNotConfigured):
        rs.guard_write(tmp_path / "x.txt")
    with pytest.raises(rs.SandboxNotConfigured):
        rs.guard_outbound("buzz", "x")
    assert not (tmp_path / "x.txt").exists()
    # 相对路径根同样不算配置（fail-closed）
    monkeypatch.setenv(rs.SANDBOX_ROOT_ENV, "relative/sandbox")
    assert rs.sandbox_root() is None
    with pytest.raises(rs.SandboxNotConfigured):
        rs.assert_can_start()
    with pytest.raises(rs.SandboxNotConfigured):
        rs.guard_write(tmp_path / "x.txt")


def test_readout_cohorts_replay_and_natural_separate(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "logs").mkdir(parents=True)
    (home / "data" / "trajectories").mkdir(parents=True)
    natural = {
        "ts": "2026-12-25T10:00:00", "date": "2026-12-25", "exit_reason": "natural",
        "turns_used": 3, "max_turns": 90, "task_id": "t_nat", "session_id": "s_nat",
        "content_len": 10, "content_len_source": "final_content", "has_written": True,
        "duration_ms": 5000, "trigger_source": "feishu",
    }
    replay = dict(natural, task_id="t_rep", session_id="s_rep", duration_ms=7000,
                  trigger_source="replay")
    (home / "logs" / "run_health.jsonl").write_text(
        json.dumps(natural, ensure_ascii=False) + "\n", encoding="utf-8")
    (home / "logs" / "replay_run_health.jsonl").write_text(
        json.dumps(replay, ensure_ascii=False) + "\n", encoding="utf-8")
    (home / "logs" / "replay_runs.jsonl").write_text(
        json.dumps({"date": "2026-12-25", "prompt_tokens": 100,
                    "completion_tokens": 20, "total_tokens": 120}) + "\n",
        encoding="utf-8")
    (home / "logs" / "agent.log").write_text("", encoding="utf-8")
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(home))
    spec = importlib.util.spec_from_file_location(
        "metrics_readout_3a",
        Path(__file__).resolve().parents[1] / "scripts" / "metrics_readout.py",
    )
    mr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mr)
    monkeypatch.setattr(mr, "RUN_HEALTH", home / "logs" / "run_health.jsonl")
    monkeypatch.setattr(mr, "TRAJ_DIR", home / "data" / "trajectories")
    monkeypatch.setattr(mr, "AGENT_LOG", home / "logs" / "agent.log")
    monkeypatch.setattr(mr, "MIMIR_HOME", home)
    d = mr.readout(target_date="2026-12-25")
    coh = d["cohorts"]
    assert set(coh) == {"replay", "natural"}
    assert coh["replay"]["latency_ms"]["windows"]["today"]["p50_ms"] == 7000.0
    assert coh["natural"]["latency_ms"]["windows"]["today"]["p50_ms"] == 5000.0
    assert coh["replay"]["tokens_per_task"]["status"] == "ok"
    assert coh["replay"]["tokens_per_task"]["windows"]["today"]["prompt_p50"] == 100.0
    assert coh["natural"]["throughput"]["windows"]["today"]["runs"] == 1
