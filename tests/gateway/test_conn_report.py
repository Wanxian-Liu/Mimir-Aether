"""P1-1 对席补报通路（gateway/conn_report.py）· 两向控制。

正控：一行文案形态 / 原因类归一 / kind=9 投递 / 已报幂等
负控：发件入口炸 ⇒ 返回 False 且不抛（补报不得反噬连接）/ 空记录 ⇒ False
"""
from __future__ import annotations

import pytest

from gateway import conn_report


REC = {
    "platform": "feishu",
    "since_h": "09:12",
    "until_h": "09:41",
    "seconds": 1740.0,
    "minutes": 29.0,
    "reason": "ProxyError: 代理握手失败",
    "reported_at": None,
}


def test_build_line_shape_and_reason_class():
    line = conn_report.build_line(REC)
    assert line.startswith("[CONN-RECOVERED] feishu ")
    assert "09:12–09:41" in line
    assert "29.0 分钟" in line
    assert "原因类：代理/ProxyError" in line
    # 一行 = 无换行（裁决要求「一行」）
    assert "\n" not in line
    # 不回写刘哥通道所需字段（chat_id 一律不许出现）
    assert "chat_id" not in line


def test_build_line_derives_minutes_from_seconds_and_marks_unknown_reason():
    rec = {"platform": "api", "since_h": "01:00", "until_h": "01:30", "seconds": 1800}
    line = conn_report.build_line(rec)
    assert "30.0 分钟" in line
    assert "原因类：未记录" in line


def test_classify_reason_keeps_unknown_text_instead_of_unknown():
    assert conn_report.classify_reason("SSL handshake timeout") == "TLS/握手"
    assert conn_report.classify_reason("connect refused") == "连接被拒/复位"
    # 未识别 ⇒ 原样截断返回，不塌成 unknown（不掩盖信息）
    assert conn_report.classify_reason("weird-mode-xyz") == "weird-mode-xyz"


def test_report_recovery_sends_kind9_to_peer_and_marks_reported(monkeypatch):
    calls = {}
    marked = {}

    def fake_send(to, content, kind=1, sender=None):
        calls.update({"to": to, "content": content, "kind": kind, "sender": sender})
        return {"written": True}

    monkeypatch.setattr(conn_report, "_buzz_send", lambda: fake_send)
    import gateway.conn_downtime as cd
    monkeypatch.setattr(cd, "mark_reported", lambda platform, record: marked.update(
        {"platform": platform, "record": record}) or True)

    assert conn_report.report_recovery(REC) is True
    assert calls["to"] == "hermes"
    assert calls["kind"] == 9
    assert calls["sender"] == "mimir"
    assert calls["content"].startswith("[CONN-RECOVERED] feishu ")
    assert marked["platform"] == "feishu"


def test_report_recovery_failure_degrades_without_raising(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("inbox unwritable")

    monkeypatch.setattr(conn_report, "_buzz_send", lambda: boom)
    assert conn_report.report_recovery(REC) is False


def test_report_recovery_empty_and_already_reported(monkeypatch):
    sent = []
    monkeypatch.setattr(conn_report, "_buzz_send", lambda: (lambda *a, **k: sent.append(a)))
    assert conn_report.report_recovery(None) is False
    assert conn_report.report_recovery({**REC, "reported_at": 1.0}) is True
    assert sent == []  # 已结账 ⇒ 不重复投递
