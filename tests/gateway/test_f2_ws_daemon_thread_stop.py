"""F2 — the gateway stop path must not join a never-returning thread (2026-09-15).

Incident: **every** gateway stop was a hard kill.  ``journalctl --user -u
mimiraether.service`` showed, in order::

    Stopping mimiraether.service...
    [Feishu] WS thread did not exit within 5s timeout
    stop-sigterm timed out. Killing.
    Killing process <pid> with signal SIGKILL      (30s after "Stopping")
    Started mimiraether.service                    (restart)

Root cause (controlled reproduction, python 3.12.3): the lark WS long connection
ran on the *default* ThreadPoolExecutor via ``asyncio.to_thread`` and never
returns.  ``asyncio.run()`` cleanup ends with ``loop.<sd>_default_executor()`` ->
``executor.<sd>(wait=True)``, an UNBOUNDED join of that worker, so the process
just sits there until systemd's ``TimeoutStopSec=30`` SIGKILLs it.  Measured
hang: 30.04s, and instrumenting the cleanup step by step pinned the hang to the
default-executor step — the main coroutine had *already returned* before it.

Fix (F2, single idea): a never-returning blocking callable must not be scheduled
on the default executor.  ``BasePlatformAdapter._run_blocking_in_daemon_thread``
runs it in a dedicated *daemon* thread, which defeats both joiners (not in
``concurrent.futures.thread._threads_queues``; ``daemon=True`` keeps interpreter
finalization away).  Feishu (the incident) and DingTalk (identical latent
pattern, adapter currently disabled) both use it.

Probe discipline (RS17): ``test_control_old_form_reproduces_the_hang`` runs the
OLD form in a subprocess and asserts it really does hang.  Without that control,
"the new form exits fast" could just mean the probe is blind.
"""
from __future__ import annotations

import ast
import asyncio
import os
import pathlib
import subprocess
import sys
import threading
import time

import pytest

from gateway.platforms.feishu_adapter import FeishuAdapter

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
BASE = REPO_ROOT / "gateway" / "platforms" / "base.py"
FEISHU = REPO_ROOT / "gateway" / "platforms" / "feishu_adapter.py"
DINGTALK = REPO_ROOT / "gateway" / "platforms" / "dingtalk.py"

# Long-lived connections whose blocking entry point never returns.
LONG_LIVED_TARGETS = {"_blocking_lark_ws_main", "_stream_client"}

HANG_TIMEOUT = 6.0      # the old form must still be hung after this long
# Wall-clock budget for the child process.  Must swallow a cold import of
# lark_oapi under load: 2026-09-27, CLEAN_TIMEOUT=12.0 produced 3/3 false
# failures on a busy box (same file: 52.6/56.9/70.8s) while an idle run took
# 11.9s.  Do NOT tighten this to recover "fastness" -- that claim lives in
# SCENARIO_BUDGET_MS below, which import cost cannot pollute.
CLEAN_TIMEOUT = float(os.environ.get("MIMIR_F2_CLEAN_TIMEOUT", "30.0"))
# The phase F2 actually fixes: asyncio.run() returning while the daemon
# thread is left behind.  Measured after the child's own import.
SCENARIO_BUDGET_MS = float(os.environ.get("MIMIR_F2_SCENARIO_BUDGET_MS", "6000"))

CHILD_SRC = '''\
import asyncio
import sys
import threading
import time

_T0 = time.monotonic()
from gateway.platforms.feishu_adapter import FeishuAdapter
_T_IMPORT = time.monotonic()

BLOCK = threading.Event()


class _FakeAdapter(FeishuAdapter):
    """``name`` is a read-only property on BasePlatformAdapter -> shadow it."""

    name = "feishu-f2-test"


def _make_adapter() -> FeishuAdapter:
    adapter = object.__new__(_FakeAdapter)   # bypass __init__: 1 attr suffices
    adapter._ws_thread = None
    return adapter


async def _scenario(mode: str) -> None:
    adapter = _make_adapter()
    if mode == "daemon":
        task = asyncio.ensure_future(
            adapter._run_blocking_in_daemon_thread(BLOCK.wait)  # never returns
        )
    else:  # "executor": the pre-F2 form
        task = asyncio.ensure_future(asyncio.to_thread(BLOCK.wait))
    await asyncio.sleep(0.3)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


def main() -> None:
    asyncio.run(_scenario(sys.argv[1]))
    print(f"F2_IMPORT_MS={(_T_IMPORT - _T0) * 1000:.0f}", flush=True)
    print(f"F2_SCENARIO_MS={(time.monotonic() - _T_IMPORT) * 1000:.0f}", flush=True)
    print("F2_ASYNCIO_RUN_RETURNED", flush=True)


main()
'''


def _run_child(tmp_path: pathlib.Path, mode: str, timeout: float):
    script = tmp_path / "f2_child.py"
    script.write_text(CHILD_SRC, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, str(script), mode],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=timeout, env=env,
    )


def _callee_name(func: ast.AST) -> str:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _fake_adapter() -> FeishuAdapter:
    class _Fake(FeishuAdapter):
        name = "feishu-f2-unit"

    adapter = object.__new__(_Fake)
    adapter._ws_thread = None
    return adapter


# ------------------------------------------------------- structural ban (F2-2)
@pytest.mark.parametrize("path", [FEISHU, DINGTALK], ids=["feishu", "dingtalk"])
def test_long_lived_callable_is_never_scheduled_on_default_executor(path) -> None:
    """to_thread()/run_in_executor() must not receive a never-returning target."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if _callee_name(node.func) not in {"to_thread", "run_in_executor"}:
            continue
        for cand in list(node.args) + [kw.value for kw in node.keywords]:
            names = set()
            if isinstance(cand, ast.Attribute):
                names.add(cand.attr)
                if isinstance(cand.value, ast.Attribute):
                    names.add(cand.value.attr)
            if names & LONG_LIVED_TARGETS:
                offenders.append(node.lineno)
    assert offenders == [], (
        f"{path.name}: a never-returning callable is scheduled on the default "
        f"executor (lines {offenders}); the process stop will hang until SIGKILL"
    )


def test_call_sites_use_the_daemon_thread_helper() -> None:
    assert "def _run_blocking_in_daemon_thread(self" in BASE.read_text(encoding="utf-8")
    assert "daemon=True" in BASE.read_text(encoding="utf-8")
    # 2026-11-26 P1-2b：feishu 的 WS 看门狗改成「只等握手成功」，因此调用方需要
    # future 句柄（ensure_future 形式）；纯 await 形式拿不到句柄。两种形式都要求
    # 经由该 helper —— 绝不许回落到 to_thread / run_in_executor（上一条用例已锁死）。
    allowed = (
        "await self._run_blocking_in_daemon_thread(",
        "asyncio.ensure_future( self._run_blocking_in_daemon_thread(",
    )
    for path in (FEISHU, DINGTALK):
        flat = " ".join(path.read_text(encoding="utf-8").split())
        assert any(a in flat for a in allowed), path.name


# ------------------------------------------------------- semantics preserved
def test_worker_exception_reaches_the_awaiter() -> None:
    """Callers rely on this for reconnect / circuit-breaker logic."""
    adapter = _fake_adapter()

    def boom() -> None:
        raise RuntimeError("stream client exploded")

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="stream client exploded"):
            await adapter._run_blocking_in_daemon_thread(boom)

    asyncio.run(scenario())


def test_cancelling_the_awaiting_task_propagates_cancelled_error() -> None:
    adapter = _fake_adapter()
    block = threading.Event()

    async def scenario() -> None:
        task = asyncio.ensure_future(adapter._run_blocking_in_daemon_thread(block.wait))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


# ------------------------------------------------- behavioral green + control
def _child_phase_ms(stdout: str, key: str) -> float:
    for line in stdout.splitlines():
        if line.startswith(key + "="):
            return float(line.split("=", 1)[1])
    raise AssertionError(f"child did not report {key} (stdout={stdout!r})")


def test_asyncio_run_returns_with_the_daemon_thread(tmp_path) -> None:
    """GREEN: the process exits cleanly even though the callable never returns.

    2026-09-27: the bound moved off subprocess wall clock and onto the child's
    OWN scenario phase.  The wall-clock budget has to swallow a cold
    ``import lark_oapi`` (seconds under load), which made the old
    ``elapsed < 8.0`` claim fail 3/3 on a busy box while the identical file
    passed in 11.9s idle.  The stop path itself is ~0.3s, so
    SCENARIO_BUDGET_MS stays a sharp, load-robust discriminator.
    """
    done = _run_child(tmp_path, "daemon", CLEAN_TIMEOUT)
    assert done.returncode == 0, done.stderr
    assert "F2_ASYNCIO_RUN_RETURNED" in done.stdout
    scenario_ms = _child_phase_ms(done.stdout, "F2_SCENARIO_MS")
    assert scenario_ms < SCENARIO_BUDGET_MS, (
        f"stop path took {scenario_ms:.0f}ms (pre-F2 hung past 30s)"
    )


def test_control_old_form_reproduces_the_hang(tmp_path) -> None:
    """CONTROL: the pre-F2 form must still hang -> the probe can discriminate."""
    t0 = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        _run_child(tmp_path, "executor", HANG_TIMEOUT)
    assert time.monotonic() - t0 >= HANG_TIMEOUT * 0.8
