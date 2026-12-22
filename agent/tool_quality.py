"""
Tool Quality Tracker — Per-tool execution quality tracking with SQLite persistence.

Learned from OpenSpace grounding/core/quality/ (manager.py + types.py + store.py):
  - Track per-tool success rate, latency, and LLM-flagged issues
  - Persistent SQLite with exponential-backoff retry
  - Quality-aware ranking (penalize tools with recent failures)
  - Rolling window of recent executions (last 20)
  - Incremental evolution trigger (every N global executions)

Design: Zero external deps beyond Python stdlib sqlite3.
Persistence to <MIMIR_AETHER_HOME>/data/tool_quality.db
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, UTC
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def tool_quality_enabled() -> bool:
    """Default on (OS-TQM-02): session recording + registry ranking."""
    return os.environ.get("MIMIR_TOOL_QUALITY", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def tool_quality_prompt_enabled() -> bool:
    """Degraded-tool read-only block in system prompt (same gate as tracking)."""
    return tool_quality_enabled()

# ── Prompt-hint hygiene (2026-09-12) ────────────────────────────────────────
# 背景：测试夹具经生产 tool_quality.db 泄漏进 system prompt，被当成
# "production telemetry shows low success rates"（crash_tool 433/0、
# orphan_tool 430/0 等）。同时 total_calls>=3 的门槛让单样本工具
# 也进入提示 —— 统计上无意义。
# ⚠️ **单一真源（2026-09-12 · 审计整改 R-②）**：本常量是全仓**唯一**「夹具工具名」
# 定义。历史上存在第二份：docs/archive/world-model-20260803/wm_voe_learning.py:305
# `_SELF_HEAL_EXCLUDE`。该文件属**归档死代码**（世界模型已废弃，全仓零 import）——
# 因此**不反向 import**（活的 agent/ 不得依赖 docs/archive/），改为把其**有生产库
# 证据支持**的成员收编到本常量。差异与依据（生产 data/tool_quality.db 只读实测 2026-09-12）：
#   · echo(4722/4722) · nonexistent(2/0) → 生产库存在，且 tools/ 注册表**无**同名工具
#     （仅出现于 agent/test_agent_loop*.py 的本地 register_tool）⇒ 测试循环自注册夹具。
#   · noop_tool · tool_a → 生产库未出现，但既有测试/基线声明 ⇒ 防御性保留。
#   · calc / crash_tool / orphan_tool / tool_b → 生产库存在，测试夹具（既有）。
# 保留 **BUG-08 教训**：真实工具（read_file / session_search / terminal …）**永不**进
# 本名单——误排会让 self-heal 与提示学到噪音。日后新增成员必须附生产库计数证据，
# 并由 tests/agent/test_tool_quality_prompt_filter.py 的单一真源守卫锁定。
_FIXTURE_TOOL_NAMES = frozenset({
    "calc",
    "crash_tool",
    "echo",
    "nonexistent",
    "noop_tool",
    "orphan_tool",
    "tool_a",
    "tool_b",
})
_DEFAULT_PROMPT_MIN_SAMPLE = 20


def is_fixture_tool(tool_name: str) -> bool:
    """True for known test-fixture tool names (never surfaced as degraded)."""
    return (tool_name or "").strip().lower() in _FIXTURE_TOOL_NAMES


def prompt_min_sample() -> int:
    """Minimum total_calls before a tool may appear in the prompt hint.

    Order: env ``MIMIR_TOOL_QUALITY_MIN_SAMPLE`` > tuned
    ``tool_quality.prompt_min_sample`` > 20.

    ✅ 盘上状态（2026-09-12 · W-① 已批并落地）：该 tuned 键**已注册**于
    ``tuned_thresholds._REGISTRY``（default 20 / min 8 / max 100 / int）——
    此前未注册使 ``get_tuned_value`` 抛 ``KeyError``（被吞）→ 中间环节成
    **死链**（R-① 收窄时实测暴露）。注册经刘哥授权（整改项 W-①，原属
    ``docs/phase0/iqevo-1c-boundary.md`` F4「不单方面扩 registry」禁项）；
    min=8 取 R3 分布数据的同解区间下界。本函数仍保留显式 KeyError 分支 +
    WARN：键被回退或 override 文件损坏时不得静默，且便于判定「生效的是
    env 值还是 tuned 值」。
    """
    raw = os.environ.get("MIMIR_TOOL_QUALITY_MIN_SAMPLE")
    if raw not in (None, ""):
        try:
            val = int(float(raw))
            if val >= 1:
                return val
        except (TypeError, ValueError):
            pass
    try:
        from agent.tuned_thresholds import get_tuned_float

        val = int(get_tuned_float("tool_quality.prompt_min_sample"))
        if val >= 1:
            return val
    except (TypeError, ValueError, OSError, ImportError, KeyError) as exc:
        # KeyError = 该键未注册于 tuned_thresholds._REGISTRY（显式、具名，非
        # 宽泛吞咽）——注册与否属 1c 边界 F4，待裁决（整改项 W-①）。
        # R-①（2026-09-12 审计裁决）：不再 `except Exception: pass` 静默兜底——
        # 只吞可预期的读取/解析失败，且留一行 WARN，便于事后判定
        # 「提示里用的是 env 值还是 tuned 值」。
        logger.warning(
            "tool_quality: tuned prompt_min_sample unreadable (%s: %s) -> default %s",
            type(exc).__name__,
            exc,
            _DEFAULT_PROMPT_MIN_SAMPLE,
        )
    return _DEFAULT_PROMPT_MIN_SAMPLE


def format_degraded_tools_guidance(
    degraded: list[tuple[str, float]],
) -> str:
    if not degraded:
        return ""
    lines = [
        "# Tool quality signals (read-only · OS-TQM-02)",
        "Production telemetry shows low success rates for these tools. "
        "Prefer alternatives or verify carefully; do not assume they are reliable:",
    ]
    for name, score in degraded:
        lines.append(f"- {name}: quality_score={score:.2f}")
    return "\n".join(lines)


def order_tool_names_by_quality(tool_names: set) -> list[str]:
    """Rank tool schemas for LLM: higher quality_score first (degraded last)."""
    if not tool_quality_enabled() or not tool_names:
        return sorted(tool_names)
    try:
        qm = ToolQualityManager(enable_persistence=True)
        scores = {name: score for name, score in qm.rank_tools()}
    except Exception:
        return sorted(tool_names)

    def sort_key(name: str) -> tuple:
        return (-scores.get(name, 1.0), name)

    return sorted(tool_names, key=sort_key)


def _get_db_path() -> Path:
    home = os.getenv("MIMIR_AETHER_HOME", os.path.expanduser("~/.mimiraether"))
    data_dir = Path(home) / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "tool_quality.db"


# ── Data types ──────────────────────────────────────────────────────────────

@dataclass
class ExecutionRecord:
    """One execution record."""
    timestamp: str
    success: bool
    duration_ms: float = 0.0
    error_message: str = ""


@dataclass
class ToolQualityRecord:
    """Per-tool quality record."""
    tool_key: str
    tool_name: str
    total_calls: int = 0
    success_count: int = 0
    total_duration_ms: float = 0.0
    recent_executions: list[ExecutionRecord] = field(default_factory=list)
    llm_flagged_count: int = 0
    failure_reasons: dict[str, int] = field(default_factory=dict)
    first_seen: str = ""
    last_updated: str = ""

    MAX_RECENT: int = 20  # Rolling window size

    def __post_init__(self):
        now = datetime.now(UTC).isoformat()
        if not self.first_seen:
            self.first_seen = now
        if not self.last_updated:
            self.last_updated = now

    @property
    def success_rate(self) -> float:
        if self.total_calls == 0:
            return 1.0
        return self.success_count / self.total_calls

    @property
    def recent_success_rate(self) -> float:
        if not self.recent_executions:
            return 1.0
        recent_success = sum(1 for r in self.recent_executions if r.success)
        return recent_success / len(self.recent_executions)

    @property
    def avg_duration_ms(self) -> float:
        if self.total_calls == 0:
            return 0.0
        return self.total_duration_ms / self.total_calls

    @property
    def quality_score(self) -> float:
        """Composite quality score (0-1), used for tool ranking.

        Weighted: 60% recent success rate + 30% overall success rate + 10% penalty
        per LLM flag (max -0.3).
        """
        base = 0.6 * self.recent_success_rate + 0.4 * self.success_rate
        penalty = min(0.3, self.llm_flagged_count * 0.05)
        return max(0.0, base - penalty)

    def add_execution(self, rec: ExecutionRecord) -> None:
        self.total_calls += 1
        self.total_duration_ms += rec.duration_ms
        if rec.success:
            self.success_count += 1
        else:
            _cls = classify_failure(rec.error_message)
            self.failure_reasons[_cls] = self.failure_reasons.get(_cls, 0) + 1
        self.recent_executions.append(rec)
        if len(self.recent_executions) > self.MAX_RECENT:
            self.recent_executions = self.recent_executions[-self.MAX_RECENT:]
        self.last_updated = datetime.now(UTC).isoformat()


# ── SQLite persistence ──────────────────────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_quality (
    tool_key   TEXT PRIMARY KEY,
    tool_name  TEXT NOT NULL,
    total_calls INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    total_duration_ms REAL DEFAULT 0.0,
    recent_executions TEXT DEFAULT '[]',
    llm_flagged_count INTEGER DEFAULT 0,
    failure_reasons TEXT DEFAULT '{}',
    first_seen  TEXT NOT NULL,
    last_updated TEXT NOT NULL
);
"""


# ===== failure-reason 留痕（P3 · 2026-11-08 BEGIN） =====
# 背景（卡2-②）：本表原本只有 success_count，失败原因无处落盘 ⇒ skill_manage
# 76 次失败（330/254）无法拆解。实测历史 76 条里只有 1 条能在 recent_executions
# 窗口内找到 error_message，其余全丢 ⇒ 本列只对**新增**失败生效，历史不可回溯。
FAILURE_REASON_CLASSES = (
    "not_found", "timeout", "blocked_by_policy", "invalid_args",
    "permission", "rate_limit", "network", "unknown", "other",
)


def classify_failure(error_message: str) -> str:
    """Map a tool error message to one failure-reason class (pure function).

    Deterministic keyword match, first hit wins. Empty message maps to
    ``unknown`` (a failure was recorded but no reason is known) — kept distinct
    from ``other`` (a reason exists but matches no class) so that silent
    failures stay visible instead of being absorbed into a catch-all.
    """
    msg = (error_message or "").strip().lower()
    if not msg:
        return "unknown"
    table = (
        ("not_found", ("not found", "no such file", "does not exist", "no such skill")),
        ("timeout", ("timeout", "timed out", "time out")),
        ("blocked_by_policy", ("blocked", "whitelist", "not allowed", "denied by")),
        ("permission", ("permission", "eacces", "read-only", "forbidden")),
        ("rate_limit", ("rate limit", "429", "too many requests")),
        ("network", ("connection", "network", "dns", "resolve", "unreachable", "ssl")),
        ("invalid_args", ("invalid", "validation", "missing required",
                          "required argument", "unknown argument",
                          "unexpected keyword", "schema")),
    )
    for cls, keys in table:
        for k in keys:
            if k in msg:
                return cls
    return "other"
# ===== failure-reason 留痕（P3）END =====


def _db_retry(max_retries: int = 5, initial_delay: float = 0.1, backoff: float = 2.0):
    """Retry decorator for transient SQLite errors (database is locked, etc.)."""
    def decorator(func):
        def wrapper(*args, **kwargs):
            delay = initial_delay
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except (sqlite3.OperationalError, sqlite3.DatabaseError) as exc:
                    if attempt == max_retries - 1:
                        raise
                    time.sleep(delay)
                    delay *= backoff
            return None
        return wrapper
    return decorator


class ToolQualityStore:
    """SQLite-backed persistent store for tool quality records."""

    def __init__(self, db_path: Path = None):
        self._db_path = db_path or _get_db_path()
        self._lock = threading.Lock()
        self._init_db()

    @_db_retry()
    def _init_db(self) -> None:
        with self._lock, sqlite3.connect(str(self._db_path)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            # 迁移（旧库无 failure_reasons 列）：ADD COLUMN 廉价且可重复执行
            _cols = {r[1] for r in conn.execute("PRAGMA table_info(tool_quality)")}
            if "failure_reasons" not in _cols:
                conn.execute(
                    "ALTER TABLE tool_quality ADD COLUMN failure_reasons TEXT DEFAULT '{}'"
                )
            conn.commit()

    @_db_retry()
    def load_all(self) -> dict[str, ToolQualityRecord]:
        records: dict[str, ToolQualityRecord] = {}
        with self._lock, sqlite3.connect(str(self._db_path)) as conn:
            # 显式列名（不用 SELECT *）：ALTER TABLE 追加的列在末尾，而新建库
            # 的列序与 dataclass 一致 —— 位置索引会在两种库之间错位。
            rows = conn.execute(
                """SELECT tool_key, tool_name, total_calls, success_count,
                          total_duration_ms, recent_executions, llm_flagged_count,
                          failure_reasons, first_seen, last_updated
                   FROM tool_quality"""
            ).fetchall()
        for row in rows:
            recent = [ExecutionRecord(**r) for r in json.loads(row[5])]
            try:
                fr = json.loads(row[7]) if row[7] else {}
            except (TypeError, ValueError):
                fr = {}
            rec = ToolQualityRecord(
                tool_key=row[0],
                tool_name=row[1],
                total_calls=row[2],
                success_count=row[3],
                total_duration_ms=row[4],
                recent_executions=recent,
                llm_flagged_count=row[6],
                failure_reasons=fr,
                first_seen=row[8],
                last_updated=row[9],
            )
            records[rec.tool_key] = rec
        return records

    @_db_retry()
    def save(self, record: ToolQualityRecord) -> None:
        recent_json = json.dumps(
            [{"timestamp": r.timestamp, "success": r.success,
              "duration_ms": r.duration_ms, "error_message": r.error_message}
             for r in record.recent_executions],
            ensure_ascii=False,
        )
        with self._lock, sqlite3.connect(str(self._db_path)) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO tool_quality
                   (tool_key, tool_name, total_calls, success_count,
                    total_duration_ms, recent_executions, llm_flagged_count,
                    failure_reasons, first_seen, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (record.tool_key, record.tool_name, record.total_calls,
                 record.success_count, record.total_duration_ms, recent_json,
                 record.llm_flagged_count,
                 json.dumps(record.failure_reasons, ensure_ascii=False),
                 record.first_seen, record.last_updated),
            )
            conn.commit()


# ── Quality Manager ─────────────────────────────────────────────────────────

_TOOL_QUALITY_LOAD_CACHE: dict = {}


class ToolQualityManager:
    """Tracks per-tool quality and provides quality-aware ranking.

    Usage::

        qm = ToolQualityManager()
        qm.record("web_search", success=True, duration_ms=120.0)
        qm.record("web_search", success=False, error="timeout", duration_ms=5000.0)

        # Get quality-aware tool ranking
        for tool_name, score in qm.rank_tools():
            print(f"{tool_name}: quality={score:.2f}")

        # Check if tools need evolution
        if qm.should_evolve():
            degraded = qm.get_degraded_tools()
    """

    def __init__(
        self,
        *,
        db_path: Path = None,
        enable_persistence: bool = True,
        evolve_interval: int = 10,
    ):
        self._records: dict[str, ToolQualityRecord] = {}
        self._global_count: int = 0
        self._evolve_interval = evolve_interval
        self._last_evolve_at: int = 0

        self._store = ToolQualityStore(db_path=db_path) if enable_persistence else None
        if self._store:
            self._records = self._load_all_cached()
            self._global_count = sum(r.total_calls for r in self._records.values())
            self._last_evolve_at = (self._global_count // evolve_interval) * evolve_interval

    @staticmethod
    def _load_all_cached() -> dict:
        """H2 性能：按 (db_path, mtime_ns, size) 缓存 load_all 结果。

        build_system_prompt 每轮都会 ToolQualityManager(enable_persistence=True)
        ⇒ 新建 SQLite 连接 + 全表读 + json.loads 100 次（实测 2001 次/20 轮）。
        只读提示路径（build_tool_quality_guidance）不需要新鲜度到毫秒级；
        db 文件一改 mtime 即变 ⇒ 缓存自动失效。
        """
        import os as _os
        try:
            dbp = _get_db_path()
            st = _os.stat(str(dbp))
            key = (str(dbp), st.st_mtime_ns, st.st_size)
        except OSError:
            key = None
        if key is not None and key in _TOOL_QUALITY_LOAD_CACHE:
            return _TOOL_QUALITY_LOAD_CACHE[key]
        store = ToolQualityStore()
        try:
            records = store.load_all()
        finally:
            pass
        if key is not None:
            if len(_TOOL_QUALITY_LOAD_CACHE) >= 8:
                _TOOL_QUALITY_LOAD_CACHE.clear()
            _TOOL_QUALITY_LOAD_CACHE[key] = records
        return records

    def _make_key(self, tool_name: str) -> str:
        return tool_name

    def record(
        self,
        tool_name: str,
        *,
        success: bool = True,
        error_message: str = "",
        duration_ms: float = 0.0,
    ) -> None:
        """Record one tool execution."""
        key = self._make_key(tool_name)
        if key not in self._records:
            self._records[key] = ToolQualityRecord(tool_key=key, tool_name=tool_name)

        rec = ExecutionRecord(
            timestamp=datetime.now(UTC).isoformat(),
            success=success,
            duration_ms=duration_ms,
            error_message=error_message[:500],
        )
        self._records[key].add_execution(rec)
        self._global_count += 1

        if self._store:
            self._store.save(self._records[key])

    def flag_llm_issue(self, tool_name: str) -> None:
        """Mark a tool as flagged by LLM analysis."""
        key = self._make_key(tool_name)
        if key in self._records:
            self._records[key].llm_flagged_count += 1
            if self._store:
                self._store.save(self._records[key])

    def should_evolve(self) -> bool:
        """Check if enough executions have passed to trigger evolution."""
        threshold = (self._global_count // self._evolve_interval) * self._evolve_interval
        if threshold > self._last_evolve_at:
            self._last_evolve_at = threshold
            return True
        return False

    def get_degraded_tools(
        self,
        threshold: float | None = None,
        min_sample: int = 3,
        exclude_fixtures: bool = False,
    ) -> list[tuple[str, float]]:
        """Return tools below the quality threshold for evolution attention.

        ``min_sample`` guards against statistically meaningless entries (a tool
        called once with a failure is not "degraded"). ``exclude_fixtures``
        drops known test-fixture names so they never surface as production
        telemetry in the system prompt.
        """
        if threshold is None:
            try:
                from agent.tuned_thresholds import get_tuned_float

                threshold = get_tuned_float("tool_quality.degraded_threshold")
            except (TypeError, ValueError, OSError, ImportError) as exc:
                # R-① 同类风险（检查单 G7 类风险扫）：同款静默兜底会掩盖真实
                # 读取失败 → 收窄 + WARN。
                logger.warning(
                    "tool_quality: tuned degraded_threshold unreadable (%s: %s) -> 0.5",
                    type(exc).__name__,
                    exc,
                )
                threshold = 0.5
        degraded = []
        for key, rec in self._records.items():
            if exclude_fixtures and is_fixture_tool(rec.tool_name):
                continue
            if rec.total_calls >= max(1, int(min_sample)) and rec.quality_score < threshold:
                degraded.append((rec.tool_name, rec.quality_score))
        return sorted(degraded, key=lambda x: x[1])

    def rank_tools(self) -> list[tuple[str, float]]:
        """Return all tools ranked by quality score (highest first)."""
        ranked = [(r.tool_name, r.quality_score) for r in self._records.values()]
        return sorted(ranked, key=lambda x: x[1], reverse=True)

    def get_report(self) -> dict[str, Any]:
        """Generate a quality report."""
        tools = []
        for rec in self._records.values():
            tools.append({
                "tool": rec.tool_name,
                "calls": rec.total_calls,
                "success_rate": round(rec.success_rate, 3),
                "recent_rate": round(rec.recent_success_rate, 3),
                "quality_score": round(rec.quality_score, 3),
                "avg_ms": round(rec.avg_duration_ms, 1),
                "llm_flags": rec.llm_flagged_count,
            })
        return {
            "total_executions": self._global_count,
            "tools_tracked": len(self._records),
            "tools": sorted(tools, key=lambda t: t["quality_score"]),
        }
