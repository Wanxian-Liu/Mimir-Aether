"""P1-1（2026-11-25 双边裁决问 2）：断连时长账本 —— 零 token 状态文件。

正控：down→up 返回带 seconds 的停摆记录；重复 down 不改首次 since。
负控：未断连时 up 返回 None；已上报的区间不再二次返回。
"""
import os

import pytest

from gateway.conn_downtime import (
    mark_reported,
    note_down,
    note_up,
    pending,
    report_line,
)


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMIR_CONN_DOWNTIME_PATH", str(tmp_path / "conn.json"))
    yield


def test_down_then_up_returns_downtime():
    note_down("feishu", reason="ws_connect_watchdog", now=1000.0)
    rec = note_up("feishu", now=4600.0)
    assert rec is not None
    assert rec["seconds"] == 3600.0
    assert rec["minutes"] == 60.0
    assert "断连了" in report_line(rec)


def test_repeat_down_keeps_first_since():
    note_down("feishu", now=1000.0)
    note_down("feishu", reason="again", now=2000.0)
    rec = note_up("feishu", now=3000.0)
    assert rec["seconds"] == 2000.0


def test_up_without_down_is_none():
    assert note_up("feishu", now=1000.0) is None


def test_reported_segment_not_returned_twice():
    note_down("feishu", now=0.0)
    rec = note_up("feishu", now=60.0)
    mark_reported("feishu", rec)
    assert note_up("feishu", now=120.0) is None


def test_pending_reports_open_down():
    note_down("feishu", now=0.0)
    assert [p["platform"] for p in pending()] == ["feishu"]
