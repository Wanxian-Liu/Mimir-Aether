"""回放沙箱 HOME 闸（阶段 3a · R14 基线尺前置 · fail-closed）。

为什么存在
----------
方案卡 R14（2026-12-26 刘哥「是」）把阶段 2 收口的主尺改成「零改动基线回放（≥130 条）」。
回放会把真实任务重新跑一遍——**回放 run 绝不能碰真实 HOME / 记忆 / 日志 / 出站通道**：
一条误发的飞书消息或一次误写 ``~/.mimiraether/memory`` 就能把整批基线读数污染成不可信。

本模块 = 回放侧唯一的沙箱契约面（三条）：

1. **沙箱根 fail-closed**：回放模式下必须有 ``MIMIR_REPLAY_SANDBOX_ROOT``（绝对路径）。
   缺根 / 相对路径 ⇒ 抛 :class:`SandboxNotConfigured` —— 回放器**拒绝启动**、写闸**拒绝放行**。
2. **写闸**：``guard_write(path)`` —— 回放模式下任何落到沙箱根之外的路径一律拒绝并计数
   （:class:`SandboxViolation`，父类 ``PermissionError``）。非回放模式原样返回（零侵入）。
3. **出站短路**：``guard_outbound(channel, ...)`` —— 回放模式下 buzz／feishu／webhook 的
   发送函数在入口短路：**只把意图记到 ``<sandbox>/outbound_intents.jsonl``，不发送**。
   非回放模式返回 ``allowed=True``，调用方照常发送。

回放模式判定
------------
``MIMIR_REPLAY_MODE`` ∈ {1,true,yes,on} ⇒ 回放；∈ {0,false,no,off} ⇒ 明确非回放；
未设时回落 ``MIMIR_TRIGGER_SOURCE == "replay"``（run_context 的 trigger_source 同名字段）。

计数（进程内 + 事件台账）
------------------------
``counters()`` -> ``{"rejected_writes": n, "blocked_outbound": n, "sandbox_writes": n}``；
每次拒绝/短路另 append 一行到 ``<sandbox>/sandbox_events.jsonl``（拿不到沙箱根时不抛，只计数）。

回滚：``MIMIR_REPLAY_MODE`` 未设且 ``MIMIR_TRIGGER_SOURCE`` != replay ⇒ 三个函数全为 no-op
（guard_write 只做一次 abspath 归一，guard_outbound 返回 allowed=True）。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Iterator

REPLAY_MODE_ENV = "MIMIR_REPLAY_MODE"
SANDBOX_ROOT_ENV = "MIMIR_REPLAY_SANDBOX_ROOT"
TRIGGER_ENV = "MIMIR_TRIGGER_SOURCE"

_TRUTHY = ("1", "true", "yes", "on")
_FALSY = ("0", "false", "no", "off")

_counters: dict[str, int] = {
    "rejected_writes": 0,
    "blocked_outbound": 0,
    "sandbox_writes": 0,
}


class SandboxNotConfigured(RuntimeError):
    """回放模式已开但沙箱根未配置（或缺绝对路径）—— fail-closed。"""


class SandboxViolation(PermissionError):
    """回放模式下试图写到沙箱根之外。"""


def reset_counters() -> None:
    """测试用：清空进程内计数（不动事件台账文件）。"""
    for k in _counters:
        _counters[k] = 0


def counters() -> dict[str, int]:
    return dict(_counters)


def replay_mode() -> bool:
    """当前进程是否处于回放模式（env 优先，其次 trigger_source）。"""
    raw = (os.environ.get(REPLAY_MODE_ENV) or "").strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    return (os.environ.get(TRIGGER_ENV) or "").strip().lower() == "replay"


def sandbox_root() -> Path | None:
    """解析沙箱根；未设 / 相对路径 ⇒ None（不回退到默认目录：fail-closed）。"""
    raw = (os.environ.get(SANDBOX_ROOT_ENV) or "").strip()
    if not raw:
        return None
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        return None
    return p


def require_sandbox_root() -> Path:
    root = sandbox_root()
    if root is None:
        _rs_bump("rejected_writes")
        raise SandboxNotConfigured(
            "replay sandbox root not configured: set %s to an absolute path"
            % SANDBOX_ROOT_ENV
        )
    return root


def assert_can_start(require: bool = True) -> Path | None:
    """回放器启动闸（fail-closed）。

    ``require=True``（默认）：回放器调用——**无论** env 是否把模式标成 replay，
    没配沙箱根就拒绝启动（回放器自己声明它在做回放）。
    ``require=False``：只读检查——非回放模式返回 None，不抛。
    """
    if not require and not replay_mode():
        return None
    return require_sandbox_root()


def _rs_bump(kind: str, n: int = 1) -> None:
    _counters[kind] = int(_counters.get(kind, 0)) + n


def _record_event(kind: str, payload: dict[str, Any]) -> None:
    """事件台账：落 <sandbox>/sandbox_events.jsonl；拿不到根/写失败一律吞掉。"""
    try:
        root = sandbox_root()
        if root is None:
            return
        root.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind}
        rec.update(payload)
        with open(root / "sandbox_events.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # 观测设施不得拖垮调用方
        pass


def _rs_inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def guard_write(path: Any) -> Path:
    """写闸：回放模式下只允许写沙箱根内；越界 ⇒ 计数 + 抛 SandboxViolation。

    非回放模式：只做 abspath/realpath 归一后返回（行为与原路径一致）。
    """
    p = Path(os.path.abspath(os.path.expanduser(str(path))))
    try:
        real = Path(os.path.realpath(p))
    except OSError:  # pragma: no cover - 极端路径
        real = p
    if not replay_mode():
        return real
    root = require_sandbox_root()
    root_real = Path(os.path.realpath(root))
    if not _rs_inside(real, root_real):
        _rs_bump("rejected_writes")
        _record_event("write_rejected", {"path": str(real), "root": str(root_real)})
        raise SandboxViolation(
            "replay sandbox: write outside sandbox root rejected: %s (root=%s)"
            % (real, root_real)
        )
    _rs_bump("sandbox_writes")
    return real


def _digest(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8", "replace")).hexdigest()[:12]


def guard_outbound(channel: str, content: str = "", **meta: Any) -> dict[str, Any]:
    """出站短路：回放模式下不发送，只把意图落 <sandbox>/outbound_intents.jsonl。

    返回：``{"allowed": True, "short_circuited": False}``（非回放）
        或 ``{"allowed": False, "short_circuited": True, "channel": ..., "recorded": 路径}``。
    回放模式下缺沙箱根 ⇒ SandboxNotConfigured（fail-closed，不冒风险放行发送）。
    """
    if not replay_mode():
        return {"allowed": True, "short_circuited": False}
    root = require_sandbox_root()
    root_real = Path(os.path.realpath(root))
    target = root_real / "outbound_intents.jsonl"
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "channel": str(channel or "unknown"),
        "content_len": len(content or ""),
        "content_sha1": _digest(content or ""),
        "meta": {str(k): str(v)[:200] for k, v in list(meta.items())[:12]},
    }
    recorded = None
    try:
        root_real.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        recorded = str(target)
    except OSError:  # 记账失败也要短路（不因记不上而放行发送）
        recorded = None
    _rs_bump("blocked_outbound")
    return {
        "allowed": False,
        "short_circuited": True,
        "channel": rec["channel"],
        "recorded": recorded,
    }


def sandbox_layout(root: Any) -> dict[str, Path]:
    """沙箱目录布局：HOME / 日志 / 记忆 / 数据 / 临时 全部在根下。"""
    r = Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(root)))))
    return {
        "root": r,
        "home": r,
        "logs": r / "logs",
        "memory": r / "memory",
        "data": r / "data",
        "tmp": r / "tmp",
    }


@contextlib.contextmanager
def enter_sandbox(root: Any = None) -> Iterator[Path]:
    """进入沙箱：HOME/MIMIR_AETHER_HOME/MIMIR_HOME/TMPDIR + cwd 全指沙箱根。

    退出时逐键恢复原 env 与 cwd（异常也恢复）。缺根 ⇒ SandboxNotConfigured。
    """
    r = Path(root) if root is not None else require_sandbox_root()
    r = Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(r)))))
    layout = sandbox_layout(r)
    for key in ("logs", "memory", "data", "tmp"):
        layout[key].mkdir(parents=True, exist_ok=True)
    env_updates = {
        "HOME": str(r),
        "MIMIR_AETHER_HOME": str(r),
        "MIMIR_HOME": str(r),
        "TMPDIR": str(layout["tmp"]),
        REPLAY_MODE_ENV: "1",
        SANDBOX_ROOT_ENV: str(r),
        TRIGGER_ENV: "replay",
    }
    saved_env = {k: os.environ.get(k) for k in env_updates}
    saved_cwd = os.getcwd()
    os.environ.update(env_updates)
    os.chdir(str(r))
    try:
        yield r
    finally:
        try:
            os.chdir(saved_cwd)
        except OSError:  # pragma: no cover
            pass
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
