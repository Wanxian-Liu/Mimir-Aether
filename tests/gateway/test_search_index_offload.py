"""2026-11-26 修法 A 回归：搜索索引不得占用事件循环主线程。

根因实证：stack-20261126T131939.323721Z-stall-1097818.txt 主线程 48 帧停在
  append_to_transcript -> _append_to_sessions_search_index
  -> chroma_session_indexer._embed_outside_lock -> sentence_transformers.encode
（bge-m3 / xlm_roberta CPU 前向）=> watchdog「no loop heartbeat >= 30s」。

本文件锁两条契约（两向）：
  1. 正控：默认路径下 append_to_transcript **不**跑 embedding（调用方立即返回），
     任务最终由单写者线程池落盘（drain 后可见）。
  2. 负控：MIMIR_SEARCH_INDEX_INLINE=1 回退同步路径时，调用方**确实**被 embedding 阻塞
     —— 证明「不阻塞」是本次改动带来的，不是测试没测到。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SLOW = 0.6  # 模拟一次 bge-m3 CPU 前向


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.delenv("MIMIR_SESSION_DB", raising=False)
    monkeypatch.setenv("OPENCLAW_SESSION_DB", str(tmp_path / "sessions_search.db"))
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(tmp_path))
    monkeypatch.setenv("MIMIR_SESSION_SEARCH_INDEX", "1")
    monkeypatch.delenv("MIMIR_SEARCH_INDEX_INLINE", raising=False)

    from gateway.config import load_gateway_config
    from gateway.session import SessionStore

    return SessionStore(tmp_path / "sessions", load_gateway_config())


def _slow_index(sink):
    def _impl(self, session_id, message):
        time.sleep(SLOW)
        sink.append(session_id)
    return _impl


def test_append_does_not_block_caller(store):
    """正控：append 立即返回，索引在线程池里跑完。"""
    calls: list[str] = []
    with patch(
        "gateway.session.SessionStore._do_append_to_sessions_search_index",
        _slow_index(calls),
    ):
        t0 = time.monotonic()
        store.append_to_transcript("s-off", {"role": "user", "content": "hello"})
        elapsed = time.monotonic() - t0
        assert elapsed < SLOW / 2, f"append blocked caller: {elapsed:.3f}s"

        from gateway.session import drain_search_index

        assert drain_search_index(20.0) is True
    assert calls == ["s-off"], calls


def test_inline_mode_still_blocks_negative_control(store, monkeypatch):
    """负控：INLINE=1 时确实同步阻塞（证明上面的不阻塞来自改动本身）。"""
    monkeypatch.setenv("MIMIR_SEARCH_INDEX_INLINE", "1")
    calls: list[str] = []
    with patch(
        "gateway.session.SessionStore._do_append_to_sessions_search_index",
        _slow_index(calls),
    ):
        t0 = time.monotonic()
        store.append_to_transcript("s-inline", {"role": "user", "content": "hello"})
        elapsed = time.monotonic() - t0
    assert elapsed >= SLOW * 0.8, f"inline should block: {elapsed:.3f}s"
    assert calls == ["s-inline"]


def test_order_preserved_single_writer(store):
    """单写者：并发 append 的索引顺序 = 入队顺序，不许乱序。"""
    calls: list[str] = []
    with patch(
        "gateway.session.SessionStore._do_append_to_sessions_search_index",
        _slow_index(calls),
    ):
        for i in range(5):
            store.append_to_transcript(f"s-{i}", {"role": "user", "content": f"m{i}"})
        from gateway.session import drain_search_index

        assert drain_search_index(60.0) is True
    assert calls == [f"s-{i}" for i in range(5)], calls
