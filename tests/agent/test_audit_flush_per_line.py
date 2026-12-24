"""回归测试：_audit_flush 逐条 try —— 首条写失败不得丢掉剩余队列。

2026-12-24 修：旧版把 while 整段包在一个 try 里，首条写失败即跳出，
队列剩余 1~2000 条审计记录全部静默丢失。
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent import exec_mixin


def test_audit_flush_survives_first_write_failure(monkeypatch, tmp_path):
    """首条写失败，剩余条目仍须写出。"""
    calls = {"n": 0}
    real_open = open

    def flaky_open(path, mode="r", *a, **kw):
        if mode == "a":
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("disk full")
        return real_open(path, mode, *a, **kw)

    monkeypatch.setattr("builtins.open", flaky_open)
    monkeypatch.setattr(exec_mixin, "_audit_log_path", lambda: str(tmp_path / "audit.log"))

    exec_mixin._AUDIT_QUEUE.clear()
    for i in range(5):
        exec_mixin._AUDIT_QUEUE.append(f"line-{i}\n")

    exec_mixin._audit_flush()

    written = (tmp_path / "audit.log").read_text(encoding="utf-8").splitlines()
    assert len(written) == 4, f"首条失败后应写出剩余 4 条，实际 {len(written)}"
    assert exec_mixin._AUDIT_QUEUE == exec_mixin.deque(), "队列须已排空"


def test_audit_flush_writes_all_when_ok(monkeypatch, tmp_path):
    """正常路径：全部写出，无 stderr 告警。"""
    monkeypatch.setattr(exec_mixin, "_audit_log_path", lambda: str(tmp_path / "audit.log"))
    exec_mixin._AUDIT_QUEUE.clear()
    for i in range(3):
        exec_mixin._AUDIT_QUEUE.append(f"ok-{i}\n")

    exec_mixin._audit_flush()

    written = (tmp_path / "audit.log").read_text(encoding="utf-8").splitlines()
    assert written == ["ok-0", "ok-1", "ok-2"]


def test_audit_flush_emits_stderr_on_failure(monkeypatch, tmp_path, capsys):
    """失败须在 stderr 留一行告警（AGENTS §5.5 审计留痕不得静默清除）。"""
    def always_fail(path, mode="r", *a, **kw):
        if mode == "a":
            raise OSError("read-only fs")
        raise AssertionError("unexpected")

    monkeypatch.setattr("builtins.open", always_fail)
    monkeypatch.setattr(exec_mixin, "_audit_log_path", lambda: str(tmp_path / "audit.log"))

    exec_mixin._AUDIT_QUEUE.clear()
    exec_mixin._AUDIT_QUEUE.append("x\n")
    exec_mixin._audit_flush()

    err = capsys.readouterr().err
    assert "AUDIT-FLUSH-FAIL" in err
    assert "dropped=1/1" in err
