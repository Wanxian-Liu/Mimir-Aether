
"""P0-1/P0-2（2026-11-25 双边裁决）：分类器挂证据 + 唯一日志出口不静默。

派单：~/wiki/discussions/2026-11-25-双边-议题包二裁决-hermes.md §三 1
"""
import logging

import httpx
import pytest

from agent.error_classifier import (
    FailoverReason,
    _ERROR_MESSAGE_MAX_CHARS,
    classify_api_error,
)


def test_unknown_carries_error_type_and_message():
    """第 7 层 unknown 出口必须带 error_type / error_message（昨夜盘上只留 reason=unknown）。"""
    err = httpx.ProxyError("proxy tunnel failed")
    r = classify_api_error(err, provider="openai", model="gpt-4o")
    assert r.reason is FailoverReason.unknown
    assert r.error_type == "ProxyError"
    assert "proxy tunnel failed" in r.error_message
    assert r.status_code is None


def test_status_code_path_still_carries_evidence():
    """状态码分支（非 unknown）同样带证据——证据挂在唯一构造点 _result 上。"""

    class FakeRespError(Exception):
        status_code = 429

    r = classify_api_error(FakeRespError("rate limit hit"), provider="openai")
    assert r.status_code == 429
    assert r.error_type == "FakeRespError"


def test_error_message_truncated():
    """超长 body 截断到 _ERROR_MESSAGE_MAX_CHARS，防 agent.log 被撑爆。"""
    err = httpx.ProxyError("x" * 5000)
    r = classify_api_error(err)
    assert len(r.error_message) == _ERROR_MESSAGE_MAX_CHARS


def test_log_exit_not_silent_for_unknown(caplog):
    """P0-2：unknown 走 warning（不再是 debug），且一行内含 error_type。"""
    from agent.core_loop import _log_decision_ring_error

    class _Dec:
        should_retry = True
        should_fallback = False
        backoff_seconds = 1.0
        classified_error = classify_api_error(httpx.ProxyError("boom"), provider="openai")

    with caplog.at_level(logging.DEBUG):
        _log_decision_ring_error(logging.getLogger("probe.p0"), "P0PROBE1", _Dec(), httpx.ProxyError("boom"))

    assert any(
        rec.levelno == logging.WARNING and "error_type=ProxyError" in rec.getMessage()
        for rec in caplog.records
    ), [r.getMessage() for r in caplog.records]
