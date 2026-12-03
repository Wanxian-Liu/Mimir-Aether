"""Single-writer access to ``data/persistent.json`` (ADR-001 / IND-05)."""

from __future__ import annotations

import datetime
import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from mimir_constants import get_mimir_data_dir, get_mimir_home

logger = logging.getLogger(__name__)

_REQUIRED_TOP_KEYS = frozenset({"version", "memory", "progress"})

_DEFAULT_MEMORY = {
    "key_decisions": [],
    "learned_patterns": [],
    "active_projects": [],
    "user_preferences": {},
    "skills_used": [],
}

_DEFAULT_PROGRESS = {
    "current_objective": None,
    "completed_milestones": [],
    "pending_tasks": [],
}

_write_lock = threading.Lock()

# ── 单写窗口：跨进程互斥（③ 2026-10-06 · 治「两个写者写坏库」）──────────────
# ADR-001「方案 C 文件级 fcntl 锁」的**正确形态**：锁**旁车锁文件**，不是目标
# 文件本身 —— 与 tmp→replace 原子写兼容（ADR 里「rename 后 fd 失效」的顾虑只
# 对「锁目标文件」成立）。手法与 `agent/compress_cooldown.py::_locked` 同源。
#
# 为什么必须跨进程：内进程 `threading.Lock` 对**另一进程**（`agent/dream_memory.py`
# 是 persistent.json 的第二条写路径）完全无效 —— 2026-10-05「两个写者写坏库」
# 就是这个结构缺口，不是偶发。
_WRITE_WINDOW_WAIT_S = 30.0
_write_window_tls = threading.local()

try:  # pragma: no cover - 非 POSIX 平台无 fcntl
    import fcntl as _fcntl
except ImportError:  # pragma: no cover
    _fcntl = None


def write_lock_path() -> Path:
    """写窗口锁文件路径（与 ``data/`` 同目录 ⇒ 同文件系统 ⇒ flock 语义可靠）。"""
    return get_mimir_data_dir() / ".memory-write.lock"


def _note_window_violation(kind: str, detail: str) -> None:
    """把「没拿到窗口也写了」记成可 grep 的台账行（不静默降级 · AGENTS §5.5）。"""
    ledger = get_mimir_data_dir() / "write_window_violations.jsonl"
    try:
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(ledger, "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "kind": kind,
                        "detail": detail,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    except OSError as e:
        logger.error("WRITE-WINDOW-LEDGER unwritable: %s", e)


@contextmanager
def write_window(timeout_s: float = _WRITE_WINDOW_WAIT_S, on_timeout: str = "warn"):
    """跨进程「单写窗口」——yield ``True``=持锁 / ``False``=未持锁。

    - **可重入**：同一线程嵌套取用只加深计数。必须显式防重入：``flock`` 对
      **同一进程的另一个 fd** 同样互斥 ⇒ 不防会自锁死。
    - ``on_timeout="warn"``：超时后记 ERROR + 台账并**放行**。gateway 收尾写记忆
      不能被锁挂死；「违规」变成可查记录，而不是静默降级。
    - ``on_timeout="abort"``：超时后**不放行**。调用方据此拒写 + 出声（批处理可
      重跑：宁可今晚不蒸馏，也不在别人的窗口里整文件覆写）。
    """
    depth = getattr(_write_window_tls, "depth", 0)
    if depth > 0:  # 可重入：已在窗口内
        _write_window_tls.depth = depth + 1
        try:
            yield True
        finally:
            _write_window_tls.depth -= 1
        return

    if _fcntl is None:  # pragma: no cover - 非 POSIX
        logger.warning("write window unavailable (no fcntl) — unlocked")
        yield True
        return

    p = write_lock_path()
    fd = None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(p), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        logger.error("WRITE-WINDOW: 锁文件不可用 (%s)", exc)
        _note_window_violation("lock_file", str(exc))
        yield False if on_timeout == "abort" else True
        return

    got = False
    try:
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        while True:
            try:
                _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                got = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
        if got:
            _write_window_tls.depth = 1
        else:
            detail = "wait > %.1fs on %s" % (timeout_s, p)
            if on_timeout == "abort":
                logger.error("WRITE-WINDOW: %s — 拒绝进入写段", detail)
                _note_window_violation("abort", detail)
            else:
                logger.error("WRITE-WINDOW: %s — fail-open（继续写 · 已记账）", detail)
                _note_window_violation("fail_open", detail)
        yield got
    finally:
        if got:
            try:
                _fcntl.flock(fd, _fcntl.LOCK_UN)
            except OSError:  # pragma: no cover
                pass
            _write_window_tls.depth = 0
        os.close(fd)


def _fill_missing_defaults(data: dict, source: str = "") -> set:
    """Auto-fill missing required top-level keys with sensible defaults.

    Returns the set of keys that were filled (empty = nothing was missing).
    """
    filled: set = set()
    if "version" not in data:
        data["version"] = "1.4"
        filled.add("version")
    if "memory" not in data or not isinstance(data.get("memory"), dict):
        data["memory"] = dict(_DEFAULT_MEMORY)
        filled.add("memory")
    if "progress" not in data or not isinstance(data.get("progress"), dict):
        data["progress"] = dict(_DEFAULT_PROGRESS)
        filled.add("progress")
    if filled and source:
        logger.info(
            "persistent.json auto-filled missing keys from %s: %s",
            source,
            sorted(filled),
        )
    return filled


def get_persistent_path() -> Path:
    return get_mimir_data_dir() / "persistent.json"


def get_memory_persistent_path() -> Path:
    """Dual-write mirror path (约束第3条): ``$MIMIR_AETHER_HOME/memory/persistent.json``."""
    return get_mimir_home() / "memory" / "persistent.json"


def _load_unlocked(path: Path | None = None) -> dict:
    """Load with validation; raises RuntimeError if unreadable (never returns {})."""
    target = path or get_persistent_path()

    for attempt in (1, 2):
        try:
            if target.exists():
                raw = target.read_text(encoding="utf-8")
                data = json.loads(raw)
                missing = _REQUIRED_TOP_KEYS - data.keys()
                if missing:
                    logger.warning(
                        "persistent.json missing critical keys: %s (attempt %d)",
                        missing,
                        attempt,
                    )
                    if attempt == 1:
                        time.sleep(0.1)
                        continue
                    # Auto-fill instead of crashing — transient missing keys
                    # are normal during hot-reload / concurrent mutation.
                    _fill_missing_defaults(data, source="disk-load")
                return data
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(
                "Failed to read persistent.json (attempt %d): %s", attempt, e
            )
            if attempt == 1:
                time.sleep(0.1)
                continue
        except ValueError:
            # _fill_missing_defaults already logged; continue
            if attempt == 1:
                time.sleep(0.1)
                continue

    bak_path = target.with_suffix(".json.bak")
    if bak_path.exists():
        try:
            data = json.loads(bak_path.read_text(encoding="utf-8"))
            missing = _REQUIRED_TOP_KEYS - data.keys()
            if not missing:
                logger.warning(
                    "persistent.json 不可读，已从 .bak 恢复 (%d 键)", len(data)
                )
                _write_atomic(bak_path.read_text(encoding="utf-8"), target)
                return data
            logger.error(".bak 备份也损坏，缺失: %s", missing)
        except Exception as e:
            logger.error("Failed to read .bak backup: %s", e)

    raise RuntimeError(
        "persistent.json 不可读且无可用备份——拒绝以空状态覆写磁盘。"
        "请检查 data/persistent.json 文件完整性。"
    )


def _write_atomic(raw: str, path: Path | None = None) -> None:
    target = path or get_persistent_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(raw, encoding="utf-8")
    tmp.replace(target)


def _save_unlocked(data: dict, path: Path | None = None) -> None:
    # Auto-fill missing required keys with defaults instead of rejecting.
    # IND-05 protection was too strict: transient missing keys during hot-reload
    # or concurrent mutation are normal — rejecting them silently drops memory.
    filled = _fill_missing_defaults(data, source="pre-save")
    if filled:
        logger.info(
            "persistent.json save: auto-filled %s before write", sorted(filled)
        )

    # ── RS20 治本（2026-09-26）：写盘前消除废弃字段 ──────────────────────────
    # 为什么在这里：_save_unlocked 是 persistent.json 的**唯一咽喉** ——
    #   save() / save_merged() / read_modify_write() 三条路径全部汇到这里。
    # 治的是什么事故：CrossSessionMemory.save() 在 run 收尾用**进程内快照**整文件
    #   重写（内存胜出），而该实例的加载时刻可能早于初始化时刻 ⇒ 旧内存副本
    #   复活已废弃字段。实测：瘦身在 7 分钟后被静默回滚（03:10:34 → 03:17:19）。
    # 为什么懒导入：本模块 import 期不得影响写盘路径。
    # 为什么 fail-open：规范化抛异常时**拒绝写盘**会丢记忆（更坏），故记 ERROR 后
    #   继续写。这不是静默降级 —— 外部哨兵 scripts/check_persistent_invariants.py
    #   已挂进机械检查（每 6h 独立读盘断言），会把「规范化失效」变成红灯。
    try:
        from agent.persistent_normalize import normalize_and_log

        normalize_and_log(data, source="pre-save")
    except Exception as e:  # noqa: BLE001 — 见上：不允许因规范化失败丢记忆
        logger.error("[PERSISTENT-NORMALIZE] 规范化失败（本次写盘未净化）: %s", e)

    target = path or get_persistent_path()
    if target.exists():
        try:
            bak = target.with_suffix(".json.bak")
            bak.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError as e:
            logger.warning("Failed to create .bak backup: %s", e)

    raw = json.dumps(data, ensure_ascii=False, indent=2)
    _write_atomic(raw, target)

    # ── 约束第3条 · 双写 ──
    # 仅默认持久化路径触发 memory/ 镜像写；显式非默认 path（临时/测试文件）不镜像。
    if path is None or path == get_persistent_path():
        _dual_write_mirror(raw)


def _dual_write_mirror(raw: str) -> None:
    """Mirror identical content to ``memory/persistent.json`` (约束第3条).

    Failure is NOT silent: logs ERROR and raises RuntimeError so callers
    (``save_merged`` → False, ``save``/``read_modify_write`` → propagate) can
    surface the drift instead of exiting 0 with a missing replica.
    """
    mirror = get_memory_persistent_path()
    try:
        _write_atomic(raw, mirror)
        logger.info(
            "dual-write OK: data/persistent.json mirrored to %s (%d bytes)",
            mirror,
            len(raw),
        )
    except OSError as e:
        logger.error(
            "DUAL-WRITE FAILED: mirror %s not written (%s) — "
            "data/persistent.json written but memory replica missing/stale",
            mirror,
            e,
        )
        raise RuntimeError(f"dual-write to memory/persistent.json failed: {e}") from e


# ── ByteRover AKL fields (importance / maturity / last_access / decay_factor) ──


def _apply_decay(entry: dict, days_passed: int) -> dict:
    """ByteRover AKL decay: importance *= decay_factor ** days_passed.

    Moved verbatim from ``agent/test_persistent_store_akl.py`` (S1', 2026-10-13)
    so the formula lives on the production side, not only in tests.
    Only lowers the score — never removes the entry (zero-loss).
    """
    factor = entry.get("decay_factor", 0.95) ** days_passed
    entry["importance"] = max(0, int(entry.get("importance", 50) * factor))
    return entry


def _parse_ts(value: object) -> datetime.datetime | None:
    """Parse an ISO-8601 timestamp; return None when absent/unparseable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        ts = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=datetime.timezone.utc)
    return ts


def _apply_lifecycle_decay(data: dict, now: datetime.datetime | None = None) -> int:
    """Entry-level 整并: decay every kd/lp entry by its idle age.

    S1' (2026-10-13, 会议卡 §B). Only lowers ``importance`` — never deletes
    (zero-loss).

    **Idempotency (found by this change's own test, 2026-10-13)**: the score is
    recomputed from the *base* importance, never from the live value — ``int()``
    truncation is not idempotent (90 → 85 → 85 → 85…), so a plain in-place decay
    keeps shaving the score on every call. Base = ``importance_base`` when
    present, else ``max(importance, 50)`` (the AKL default = "never decayed
    yet"). ⇒ a second call in the same day is a no-op, and the score is a pure
    function of ``(last_access, decay_factor)``.

    Returns the number of entries whose ``importance`` actually changed.
    """
    memory = data.get("memory")
    if not isinstance(memory, dict):
        return 0
    now = now or datetime.datetime.now(datetime.timezone.utc)
    changed = 0
    for key in ("key_decisions", "learned_patterns"):
        rows = memory.get(key)
        if not isinstance(rows, list):
            continue
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            ts = _parse_ts(entry.get("last_access"))
            if ts is None:
                continue
            days = max(0, (now - ts).days)
            before = entry.get("importance")
            if "importance_base" not in entry:
                entry["importance_base"] = max(int(before or 0), 50)
            # recompute from the base: _apply_decay stays verbatim, the loop
            # guarantees the score is a pure function of (last_access, factor).
            entry["importance"] = entry["importance_base"]
            _apply_decay(entry, days)
            if entry.get("importance") != before:
                changed += 1
    return changed


def _init_akl_fields(entry: dict, is_new: bool | None = None) -> dict:
    """Initialize ByteRover AKL fields for a knowledge entry (kd or lp).

    R3（2026-12-03）：``created_at`` 是条目的**出生时间**，不是「本轮写回
    时间」。改前它走 ``setdefault``：写回路径（`dream_memory._hydrate_akl_fields`
    每晚遍历全部条目）遇到**缺字段**的条目就补「现在」⇒ 实测 20/20 条 KD
    created_at 同秒（2026-12-03T15:01:24.4045xx）⇒ 龄期失真、同分排序退化
    成「谁后写谁新」。

    ``is_new`` 语义（三态，显式 > 隐式）：
    - ``True``  ：新建条目 ⇒ 缺失时打戳（已有值不覆盖）。
    - ``False`` ：写回路径 ⇒ **从不打戳**（缺失就保持缺失——宁缺不伪造龄期）。
    - ``None``  ：兼容旧调用方 ⇒ 缺失才打戳（= 原 setdefault 语义）。真正的
      根因修复在 `dream_memory._AKL_INHERIT_FIELDS` 带上 created_at：写回时
      该字段已在，本函数自然什么也不做；None 只服务于真正的新条目。
    """
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    entry.setdefault("importance", 50)
    entry.setdefault("maturity", "draft")
    entry.setdefault("last_access", now)
    if is_new is None:
        is_new = "created_at" not in entry
    if is_new and "created_at" not in entry:
        entry["created_at"] = now
    entry.setdefault("access_count", 0)
    entry.setdefault("decay_factor", 0.95)
    return entry


def _update_akl_last_access(entry: dict) -> dict:
    """Update last_access timestamp and bump access_count; decay applied during distillation."""
    entry["last_access"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    entry["access_count"] = int(entry.get("access_count", 0)) + 1
    return entry


def load(path: Path | None = None) -> dict:
    with _write_lock:
        return _load_unlocked(path)


def save(data: dict, path: Path | None = None) -> None:
    with write_window():
        with _write_lock:
            _save_unlocked(data, path)


def read_modify_write(mutator: Callable[[dict], None], path: Path | None = None) -> None:
    """Atomic read-modify-write under the global persistent lock + write window.

    S1' (2026-10-13): before writing back, every ``memory.key_decisions`` /
    ``memory.learned_patterns`` entry is decayed by its idle age
    (``_apply_lifecycle_decay``). Score-only — no entry is ever removed.
    """
    with write_window():
        with _write_lock:
            data = _load_unlocked(path) if (path or get_persistent_path()).exists() else {}
            if not data:
                raise RuntimeError("persistent.json missing; cannot read_modify_write")
            mutator(data)
            _apply_lifecycle_decay(data)
            _save_unlocked(data, path)


def save_merged(
    memory_state: dict,
    merge: Callable[[dict, dict], dict],
    path: Path | None = None,
) -> bool:
    """Load disk snapshot, merge with ``memory_state``, save (CrossSessionMemory)."""
    target = path or get_persistent_path()
    try:
        with write_window():
            with _write_lock:
                if target.exists():
                    disk = _load_unlocked(target)
                else:
                    disk = {}
                merged = merge(disk, memory_state)
                _save_unlocked(merged, target)
        return True
    except (RuntimeError, ValueError, OSError, IOError) as e:
        logger.warning("persistent save_merged failed: %s", e)
        return False
