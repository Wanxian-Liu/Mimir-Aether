"""P1-2b/2c 回归：WS 看门狗只武装到握手成功；弃线程有硬上限。

根因（2026-11-26）：旧实现 `asyncio.wait_for(_run_blocking_in_daemon_thread(
_blocking_lark_ws_main), timeout=300)` 等的是 `Client.start()`——健康连接下该
函数**永不返回**，于是每 300s 必然超时并弃掉一个**活着**的线程（wait_for 只取消
await，杀不掉 Python 线程）⇒ 5min/次泄漏 1 线程 + 1 条服务端连接 ⇒ 15h38m 打满
TasksMax=256。这三条用例锁住：① 健康长连接不被弃；② 真挂死才弃且计数；③ 弃线程
超上限主动退出交 systemd 重启。
"""
import asyncio
import threading

import pytest

from gateway.platforms import feishu_adapter as fa
from gateway.platforms.base import BasePlatformAdapter


class _Stub:
    """只借用被测方法，不构造整个 adapter（避免依赖配置/网络）。"""

    name = "feishu-stub"
    _run_blocking_in_daemon_thread = BasePlatformAdapter._run_blocking_in_daemon_thread
    _run_ws_attempt = fa.FeishuAdapter._run_ws_attempt
    _wait_ws_handshake = fa.FeishuAdapter._wait_ws_handshake
    _abandon_ws_thread = fa.FeishuAdapter._abandon_ws_thread

    def __init__(self, blocking_fn):
        self._blocking_fn = blocking_fn

    def _blocking_lark_ws_main(self):  # 替换真实现
        return self._blocking_fn()


def test_healthy_long_connection_is_not_abandoned(monkeypatch):
    """连接成功且长跑（> 看门狗窗口）**不得**被弃。"""
    monkeypatch.setattr(fa, "WS_CONNECT_WATCHDOG_SECONDS", 0.4)

    stub = _Stub(blocking_fn=lambda: None)
    stub._ws_shutdown = threading.Event()

    def _healthy():
        stub._ws_connected.set()  # 模拟握手成功
        threading.Event().wait(0.9)  # 长跑，远超看门狗窗口

    stub._blocking_fn = _healthy
    asyncio.run(stub._run_ws_attempt())

    assert getattr(stub, "_ws_watchdog_fires", 0) == 0
    assert getattr(stub, "_ws_abandoned_threads", 0) == 0


def test_hung_handshake_abandons_and_counts(monkeypatch):
    """握手一直不成功 ⇒ 超时弃线程、计数 +1、异常上抛给退避重连。"""
    monkeypatch.setattr(fa, "WS_CONNECT_WATCHDOG_SECONDS", 0.3)

    never = threading.Event()
    stub = _Stub(blocking_fn=lambda: never.wait(3.0))
    stub._ws_shutdown = threading.Event()

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(stub._run_ws_attempt())

    assert stub._ws_watchdog_fires == 1
    assert stub._ws_abandoned_threads == 1


def test_abandoned_threads_capped_by_process_exit(monkeypatch):
    """在弃线程超上限 ⇒ os._exit(1)（systemd Restart=always 兜底回收）。"""
    monkeypatch.setattr(fa, "WS_ABANDONED_THREAD_CAP", 2)
    stub = _Stub(blocking_fn=lambda: None)
    stub._ws_abandoned_threads = 2  # 已达上限

    calls = []
    monkeypatch.setattr(fa.os, "_exit", lambda code: calls.append(code))

    stub._abandon_ws_thread()
    assert calls == [1]
    assert stub._ws_abandoned_threads == 3


def test_requests_timeout_shim_adds_and_preserves():
    """上游 requests.post 无 timeout 时补默认值；已有 timeout 不覆盖。"""

    class _FakeRequests:
        def __init__(self):
            self.kw = None

        def post(self, url, **kw):
            self.kw = kw
            return "resp"

    real = _FakeRequests()
    shim = fa._RequestsWithTimeout(real, 7.0)

    shim.post("u", json={"a": 1})
    assert real.kw["timeout"] == 7.0

    shim.post("u", timeout=1.5)
    assert real.kw["timeout"] == 1.5  # 显式值不被覆盖


def test_install_handshake_timeout_is_idempotent(monkeypatch):
    """重复调用只包一层（不会套娃）。"""
    import lark_oapi.ws.client as lwc

    class _FakeRequests:
        def post(self, url, **kw):
            return "resp"

    orig = _FakeRequests()
    monkeypatch.setattr(lwc, "requests", orig)

    fa._install_lark_handshake_timeout()
    first = lwc.requests
    fa._install_lark_handshake_timeout()

    assert isinstance(first, fa._RequestsWithTimeout)
    assert lwc.requests is first
    assert first._real is orig
