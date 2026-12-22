"""
MimirAether Session Search Tool - 会话历史搜索

学习自Hermes session_search_tool.py设计。

核心功能：
- 全文搜索：默认 **hybrid**（FTS5→LIKE）；`SESSION_SEARCH_BACKEND=like|fts5|semantic|semantic_hybrid`
- 会话分组和截断
- 摘要生成
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

logger = logging.getLogger(__name__)

# ============================================================================
# 常量
# ============================================================================

MAX_SESSION_CHARS = 100_000
MAX_SUMMARY_TOKENS = 10000


def _search_terms(query: str) -> list[str]:
    """Split query into terms; multi-word queries require all terms to match."""
    q = query.strip()
    if not q:
        return []
    parts = [p for p in q.split() if p]
    return parts if len(parts) > 1 else [q]


def _like_and_clause(column: str, terms: list[str]) -> tuple[str, list[str]]:
    clause = " AND ".join(f"{column} LIKE ?" for _ in terms)
    params = [f"%{t}%" for t in terms]
    return clause, params


# ============================================================================
# 时间戳格式化
# ============================================================================

def _format_timestamp(ts: Union[int, float, str, None]) -> str:
    """Convert a Unix timestamp or ISO string to a human-readable date."""
    if ts is None:
        return "unknown"
    try:
        if isinstance(ts, (int, float)):
            dt = datetime.fromtimestamp(ts)
            return dt.strftime("%B %d, %Y at %I:%M %p")
        if isinstance(ts, str):
            if ts.replace(".", "").replace("-", "").isdigit():
                dt = datetime.fromtimestamp(float(ts))
                return dt.strftime("%B %d, %Y at %I:%M %p")
            return ts
    except (ValueError, OSError, OverflowError) as e:
        logger.debug("Failed to format timestamp %s: %s", ts, e)
    except Exception as e:
        logger.debug("Unexpected error formatting timestamp %s: %s", ts, e)
    return str(ts)


# ============================================================================
# 会话格式化
# ============================================================================

def _format_conversation(messages: list[dict[str, Any]]) -> str:
    """Format session messages into a readable transcript."""
    parts = []
    for msg in messages:
        role = msg.get("role", "unknown").upper()
        content = msg.get("content") or ""
        tool_name = msg.get("tool_name")

        if role == "TOOL" and tool_name:
            if len(content) > 500:
                content = content[:250] + "\n...[truncated]...\n" + content[-250:]
            parts.append(f"[TOOL:{tool_name}]: {content}")
        elif role == "ASSISTANT":
            tool_calls = msg.get("tool_calls")
            if tool_calls and isinstance(tool_calls, list):
                tc_names = []
                for tc in tool_calls:
                    if isinstance(tc, dict):
                        name = tc.get("name") or tc.get("function", {}).get("name", "?")
                        tc_names.append(name)
                if tc_names:
                    parts.append(f"[ASSISTANT]: [Called: {', '.join(tc_names)}]")
                if content:
                    parts.append(f"[ASSISTANT]: {content}")
            else:
                parts.append(f"[ASSISTANT]: {content}")
        else:
            parts.append(f"[{role}]: {content}")

    return "\n\n".join(parts)


# ============================================================================
# 截断策略
# ============================================================================

def _truncate_around_matches(
    full_text: str, query: str, max_chars: int = MAX_SESSION_CHARS
) -> str:
    """
    Truncate a conversation to *max_chars*, maximizing coverage of query matches.
    """
    if len(full_text) <= max_chars:
        return full_text

    text_lower = full_text.lower()
    query_lower = query.lower().strip()
    match_positions: list[int] = []

    # 1. Full phrase search
    phrase_pat = re.compile(re.escape(query_lower))
    match_positions = [m.start() for m in phrase_pat.finditer(text_lower)]

    # 2. Proximity co-occurrence
    if not match_positions:
        terms = query_lower.split()
        if len(terms) > 1:
            term_positions: dict[str, list[int]] = {}
            for t in terms:
                term_positions[t] = [
                    m.start() for m in re.finditer(re.escape(t), text_lower)
                ]
            if term_positions:
                rarest = min(terms, key=lambda t: len(term_positions.get(t, [])))
                for pos in term_positions.get(rarest, []):
                    if all(
                        any(abs(p - pos) < 200 for p in term_positions.get(t, []))
                        for t in terms
                        if t != rarest
                    ):
                        match_positions.append(pos)

    # 3. Individual term positions
    if not match_positions:
        terms = query_lower.split()
        for t in terms:
            for m in re.finditer(re.escape(t), text_lower):
                match_positions.append(m.start())

    if not match_positions:
        truncated = full_text[:max_chars]
        suffix = "\n\n...[later conversation truncated]..." if max_chars < len(full_text) else ""
        return truncated + suffix

    match_positions.sort()

    best_start = 0
    best_count = 0
    for candidate in match_positions:
        ws = max(0, candidate - max_chars // 4)
        we = ws + max_chars
        if we > len(full_text):
            ws = max(0, len(full_text) - max_chars)
            we = len(full_text)
        count = sum(1 for p in match_positions if ws <= p < we)
        if count > best_count:
            best_count = count
            best_start = ws

    start = best_start
    end = min(len(full_text), start + max_chars)

    truncated = full_text[start:end]
    prefix = "...[earlier conversation truncated]...\n\n" if start > 0 else ""
    suffix = "\n\n...[later conversation truncated]..." if end < len(full_text) else ""
    return prefix + truncated + suffix


# ============================================================================
# 简单摘要生成（不依赖LLM）
# ============================================================================

def simple_summarize(conversation_text: str, query: str) -> str:
    """
    简单摘要：提取与查询相关的内容片段

    当没有LLM可用时使用。
    """
    lines = conversation_text.split("\n")
    relevant_lines = []

    query_terms = query.lower().split()

    for line in lines:
        line_lower = line.lower()
        if any(term in line_lower for term in query_terms):
            relevant_lines.append(line)

    if not relevant_lines:
        # 没有匹配，返回开头部分
        return conversation_text[:500] + "..."

    # 合并相关行
    summary_parts = []
    current_block = []
    for line in relevant_lines[:20]:  # 最多20行
        if line.startswith("[") and not current_block:
            summary_parts.append(line)
        elif current_block and line.startswith("[ASSISTANT]"):
            summary_parts.append("\n".join(current_block))
            summary_parts.append(line)
            current_block = []
        else:
            current_block.append(line)

    if current_block:
        summary_parts.append("\n".join(current_block))

    return "\n\n".join(summary_parts[:30])


# ============================================================================
# 会话数据库接口
# ============================================================================

class SessionSearchDB:
    """
    会话搜索数据库接口

    管理会话消息的存储和搜索
    """

    def __init__(self, db_path: str | None = None):
        if db_path is None:
            from mimir_constants import get_mimir_session_search_db_path

            db_path = str(get_mimir_session_search_db_path())
        self.db_path = db_path
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        """确保数据库schema存在"""
        if not Path(self.db_path).exists():
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    source TEXT,
                    started_at REAL,
                    ended_at REAL,
                    title TEXT,
                    message_count INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    role TEXT,
                    content TEXT,
                    tool_name TEXT,
                    timestamp REAL,
                    seq INTEGER,
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id)
                );

                CREATE INDEX IF NOT EXISTS idx_messages_session
                    ON messages(session_id);
            """)
            # 2026-10-20 迁移：老库补 seq 列 + 唯一索引（写入端靠它防重复回填）
            cols = [r[1] for r in conn.execute("PRAGMA table_info(messages)")]
            if "seq" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN seq INTEGER")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_session_seq ON messages(session_id, seq)"
            )
            conn.commit()
        finally:
            conn.close()

    def search(
        self,
        query: str,
        limit: int = 5,
        session_limit: int = 3,
    ) -> list[dict[str, Any]]:
        """
        搜索会话消息

        Args:
            query: 搜索查询
            limit: 最多返回的消息数
            session_limit: 最多返回的唯一会话数

        Returns:
            搜索结果列表
        """
        conn = sqlite3.connect(self.db_path)
        try:
            terms = _search_terms(query)
            if not terms:
                return []

            where_clause, term_params = _like_and_clause("m.content", terms)
            # 2026-12-22 H5-②：老 schema（fts5_search.db 形态）的 sessions 表
            # 没有 started_at，只有 created_at ⇒ 按实际列名选排序/取值列。
            _sess_cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}
            _time_col = "s.started_at" if "started_at" in _sess_cols else "s.created_at"
            cursor = conn.execute(
                f"""
                SELECT DISTINCT m.session_id, s.source, {_time_col}, s.title
                FROM messages m
                JOIN sessions s ON m.session_id = s.session_id
                WHERE {where_clause}
                ORDER BY {_time_col} DESC
                LIMIT ?
                """,
                (*term_params, session_limit),
            )

            results = []
            for row in cursor.fetchall():
                session_id, source, started_at, title = row

                msg_where, msg_params = _like_and_clause("content", terms)
                # 2026-12-22 H5-②：老 schema 的 messages 表无 tool_name / timestamp
                # （有 content_hash / token_count / created_at）⇒ 按实际列名兜底。
                _msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
                _tool_col = "tool_name" if "tool_name" in _msg_cols else "NULL"
                _ts_col = "timestamp" if "timestamp" in _msg_cols else (
                    "created_at" if "created_at" in _msg_cols else "NULL"
                )
                msg_cursor = conn.execute(
                    f"""
                    SELECT role, content, {_tool_col}, {_ts_col}
                    FROM messages
                    WHERE session_id = ? AND {msg_where}
                    ORDER BY {_ts_col}
                    LIMIT ?
                    """,
                    (session_id, *msg_params, limit),
                )

                messages = []
                for msg_row in msg_cursor.fetchall():
                    role, content, tool_name, timestamp = msg_row
                    if content:
                        messages.append({
                            "role": role,
                            "content": content[:500],  # 截断
                            "tool_name": tool_name,
                            "timestamp": timestamp,
                        })

                if messages:
                    results.append({
                        "session_id": session_id,
                        "source": source or "unknown",
                        "started_at": _format_timestamp(started_at),
                        "title": title or "Untitled",
                        "messages": messages,
                    })

            return results
        finally:
            conn.close()

    def add_session(
        self,
        session_id: str,
        source: str = "cli",
        title: str = "",
    ) -> None:
        """添加新会话"""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("""
                INSERT OR REPLACE INTO sessions (session_id, source, started_at, title)
                VALUES (?, ?, ?, ?)
            """, (session_id, source, datetime.now().timestamp(), title))
            conn.commit()
        finally:
            conn.close()

    def clear_session_messages(self, session_id: str, keep_first: int = 0) -> None:
        """Remove indexed messages for a session (session row kept for metadata).

        ``keep_first`` keeps the oldest N rows, so a rewritten transcript can
        re-index only its tail (incremental watermark, 2026-10-06) instead of
        re-embedding the whole session on every hygiene compression.
        """
        conn = sqlite3.connect(self.db_path)
        try:
            if keep_first and int(keep_first) > 0:
                conn.execute(
                    "DELETE FROM messages WHERE session_id = ? AND id NOT IN ("
                    "SELECT id FROM messages WHERE session_id = ? ORDER BY id LIMIT ?)",
                    (session_id, session_id, int(keep_first)),
                )
            else:
                conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            remaining = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)
            ).fetchone()[0]
            conn.execute(
                "UPDATE sessions SET message_count = ? WHERE session_id = ?",
                (int(remaining), session_id),
            )
            conn.commit()
        finally:
            conn.close()

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        tool_name: str | None = None,
        seq: int | None = None,
    ) -> int:
        """添加消息到会话；返回 sqlite messages.id（供 Chroma 增量索引）。

        ``seq``（2026-10-20 P0-b）：会话内序号。
        - 不传（实时追加路径）⇒ ``MAX(seq)+1``，行为与旧版一致。
        - 显式传入（重放/回填路径）⇒ 用调用方给的序号；撞 ``UNIQUE(session_id, seq)``
          时**返回 0** 表示「已索引、未插入」。

        为什么必须支持显式 seq：旧实现恒用 ``MAX(seq)+1``，**永远不撞 UNIQUE**
        ⇒ 「UNIQUE 防重复回填」是假保护。实测同一会话重放两次得到 ``delta=30``
        而非 0；10-20 01:09 的 +49,469 行膨胀即此机制（继承副本被整段重放）。
        """
        conn = sqlite3.connect(self.db_path)
        try:
            ts = datetime.now().timestamp()
            conn.execute("BEGIN IMMEDIATE")
            if seq is None:
                row = conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                next_seq = int(row[0] or 1)
            else:
                next_seq = int(seq)
            try:
                cur = conn.execute(
                    """
                    INSERT INTO messages (session_id, role, content, tool_name, timestamp, seq)
                    VALUES (?, ?, ?, ?, ?, ?)
                """,
                    (session_id, role, content, tool_name, ts, next_seq),
                )
            except sqlite3.IntegrityError:
                # 该 (session_id, seq) 已存在 ⇒ 已索引，不重复插入
                conn.rollback()
                return 0
            message_id = int(cur.lastrowid or 0)

            conn.execute("""
                UPDATE sessions
                SET message_count = message_count + 1
                WHERE session_id = ?
            """, (session_id,))
            conn.commit()
            return message_id
        finally:
            conn.close()

    def get_session_info(self, session_id: str) -> dict[str, Any] | None:
        """Return session metadata row or None."""
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute(
                """
                SELECT source, started_at, title
                FROM sessions
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
            if not row:
                return None
            source, started_at, title = row
            return {
                "source": source or "unknown",
                "started_at": started_at,
                "title": title or "Untitled",
            }
        finally:
            conn.close()


# ============================================================================
# Backend selection (P1-M04)
# ============================================================================

_DEFAULT_SESSION_SEARCH_BACKEND = "hybrid"
_DEFAULT_FUSION_RRF_K = 60


def session_search_fusion_enabled() -> bool:
    """RRF merge of lexical (FTS5/LIKE) + semantic ranks for ``semantic_hybrid``."""
    raw = os.environ.get("MIMIR_SESSION_SEARCH_FUSION", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def rank_fusion_rrf(
    rank_lists: Mapping[str, Sequence[str]],
    *,
    k: int = _DEFAULT_FUSION_RRF_K,
) -> list[tuple[str, float]]:
    """
    Reciprocal Rank Fusion across named rankers (lexical BM25/FTS + semantic).

    Each list is session_ids best-first. Score(session) = sum 1/(k+rank).
    """
    scores: dict[str, float] = {}
    for ranked_ids in rank_lists.values():
        if not ranked_ids:
            continue
        for rank, session_id in enumerate(ranked_ids, start=1):
            if not session_id:
                continue
            scores[session_id] = scores.get(session_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def get_session_search_backend() -> str:
    """``hybrid`` (default), ``like``, ``fts5``, ``semantic``, or ``semantic_hybrid``."""
    raw = os.environ.get(
        "SESSION_SEARCH_BACKEND", _DEFAULT_SESSION_SEARCH_BACKEND
    ).strip().lower()
    if raw in ("like", "fts5", "hybrid", "semantic", "semantic_hybrid"):
        return raw
    return _DEFAULT_SESSION_SEARCH_BACKEND


def _semantic_index_ready() -> bool:
    from tools.chroma_session_indexer import chroma_available, get_mimir_chroma_dir

    return chroma_available() and get_mimir_chroma_dir().is_dir()



# ============================================================================
# R4 保险丝：语义检索 warmup + 单查询超时降级（2026-09-21 · 刘哥批 A+B）
# 背景：evolution_eval 实测 semantic_p50 = 13.6s（2026-09-19），命中率 1.0 但延迟不可用；
#       热态复测 0.5-2.8s ⇒ 冷加载/尖峰形态。慢查询不得拖垮调用方。
# 语义超时 ⇒ 关键词兜底（FTS5，缺则 LIKE）+ 结果打显式降级标记（禁止静默空返回）。
# 关断：MIMIR_SEMANTIC_QUERY_TIMEOUT_S <= 0。
# ============================================================================
_SEMANTIC_TIMEOUT_ENV = "MIMIR_SEMANTIC_QUERY_TIMEOUT_S"
_SEMANTIC_TIMEOUT_DEFAULT_S = 10.0
# 2026-10-24（刘哥批 · 执行令④）：5.0 → 10.0。依据：chroma_session_indexer.py:708
# 实测真实语义延迟 ≈13.9s，5s 门让「每条查询必降级」；单飞闸（超时即复位）已
# 在 5144c5c 落地，抬高门是配合它、不是替代它。
_DEGRADED_STATE: dict[str, Any] = {"count": 0, "last_reason": None, "last_ts": None}
# R4 v2 单飞闸：同一时刻最多 1 个语义 worker 在飞。
# 为什么必须有界：Python 杀不掉线程 ⇒ 超时只能「遗弃」；而语义查询是 CPU 密集
# （bge-m3 编码）⇒ 无界遗弃会堆成 worker 舰队，抢 CPU / 抢 chroma 句柄，
# 实测把同一 benchmark 从 141s 拖到 498s 仍未跑完（3.5× wall time）。
_SEMANTIC_INFLIGHT_LOCK = threading.Lock()
_SEMANTIC_INFLIGHT: dict[str, Any] = {"running": False, "skipped": 0}
# 单飞闸的「代」计数器：被超时遗弃的旧 worker 结束时**不得**清掉新一代的闸。
# 单独一个模块级变量（不进 _SEMANTIC_INFLIGHT）⇒ semantic_inflight_stats 形状不变。
_SEMANTIC_INFLIGHT_GEN = 0


def semantic_query_timeout_s() -> float:
    """Per-query semantic timeout in seconds (``<= 0`` disables the fuse)."""
    raw = os.environ.get(_SEMANTIC_TIMEOUT_ENV, "").strip()
    if not raw:
        return _SEMANTIC_TIMEOUT_DEFAULT_S
    try:
        return float(raw)
    except ValueError:
        logger.warning(
            "[SEMANTIC-FUSE] invalid %s=%r, using %.1fs",
            _SEMANTIC_TIMEOUT_ENV,
            raw,
            _SEMANTIC_TIMEOUT_DEFAULT_S,
        )
        return _SEMANTIC_TIMEOUT_DEFAULT_S


def semantic_degradation_total() -> int:
    """Degraded-query count for this process (consumer surface, not a log line)."""
    return int(_DEGRADED_STATE["count"])


def semantic_degradation_stats() -> dict[str, Any]:
    """Snapshot of the fuse counters (benchmarks / tests / dashboards)."""
    return dict(_DEGRADED_STATE)


def semantic_inflight_stats() -> dict[str, Any]:
    """``{"running": n, "skipped": m}`` — the bounded-abandonment ledger."""
    with _SEMANTIC_INFLIGHT_LOCK:
        return dict(_SEMANTIC_INFLIGHT)


def _call_with_timeout(fn, timeout_s: float):
    """Run ``fn`` in a daemon thread; return ``(ok, value)``.

    On timeout return ``(False, None)`` and **abandon** the worker (Python cannot
    kill threads) — same trade-off as the gateway watchdog's abandoned-worker
    policy: blocking the caller is the worse failure. The abandoned query still
    finishes in the background and its result is discarded.
    """
    import threading as _threading

    box: dict[str, Any] = {}

    def _runner() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller thread
            box["error"] = exc

    worker = _threading.Thread(target=_runner, daemon=True, name="semantic-query")
    worker.start()
    worker.join(timeout_s)
    if worker.is_alive():
        return False, None
    if "error" in box:
        raise box["error"]
    return True, box.get("value")


def _mark_degraded(rows, *, reason: str, fallback: str):
    """Stamp degradation markers on keyword-fallback rows.

    Nobody may read a bare empty/partial result as "no match" — the marker is the
    contract that says "semantic was unavailable; this is a keyword fallback".
    """
    _DEGRADED_STATE["count"] = int(_DEGRADED_STATE["count"]) + 1
    _DEGRADED_STATE["last_reason"] = reason
    _DEGRADED_STATE["last_ts"] = time.time()
    logger.warning(
        "[SEMANTIC-DEGRADE] reason=%s fallback=%s rows=%d", reason, fallback, len(rows)
    )
    stamped = []
    for row in rows:
        merged = dict(row)
        merged["degraded"] = True
        merged["degraded_reason"] = reason
        merged["degraded_fallback"] = fallback
        stamped.append(merged)
    return stamped


def _semantic_search_with_fuse(
    query: str,
    *,
    db_path: str | None,
    limit: int,
    session_limit: int,
    timeout_s: float,
):
    """``(status, rows)`` with status in ``ok`` / ``timeout``."""
    if timeout_s <= 0:
        return "ok", _session_search_via_semantic(
            query, db_path=db_path, limit=limit, session_limit=session_limit
        )

    # 单飞闸（fail-fast）：上一个查询还在飞 ⇒ 不叠加第二个 worker。
    global _SEMANTIC_INFLIGHT_GEN
    with _SEMANTIC_INFLIGHT_LOCK:
        if _SEMANTIC_INFLIGHT["running"]:
            _SEMANTIC_INFLIGHT["skipped"] += 1
            logger.warning("[SEMANTIC-DEGRADE] reason=semantic_inflight_busy")
            return "busy", []
        _SEMANTIC_INFLIGHT_GEN += 1
        my_gen = _SEMANTIC_INFLIGHT_GEN
        _SEMANTIC_INFLIGHT["running"] = True

    def _worker():
        try:
            return _session_search_via_semantic(
                query, db_path=db_path, limit=limit, session_limit=session_limit
            )
        finally:
            with _SEMANTIC_INFLIGHT_LOCK:
                # 只有本代有权复位：被超时遗弃的旧 worker 结束时不得清掉新一代的闸。
                if _SEMANTIC_INFLIGHT_GEN == my_gen:
                    _SEMANTIC_INFLIGHT["running"] = False

    ok, rows = _call_with_timeout(_worker, timeout_s)
    if not ok:
        # 超时返回的那一刻就复位闸门：旧 worker 可能还在跑，但它不得让本进程
        # 后续查询永久降级成 semantic_inflight_busy（单飞闸不复位 = 永久降级）。
        with _SEMANTIC_INFLIGHT_LOCK:
            if _SEMANTIC_INFLIGHT_GEN == my_gen:
                _SEMANTIC_INFLIGHT_GEN += 1  # 作废旧代的复位权（防误清新一代）
                _SEMANTIC_INFLIGHT["running"] = False
        logger.warning(
            "[SEMANTIC-INFLIGHT-RESET] gen=%d abandoned_worker=1 reason=timeout>%.3fs",
            my_gen,
            timeout_s,
        )
        return "timeout", []
    return "ok", rows or []


def warmup_semantic_search(*, query: str = "mimir semantic warmup") -> bool:
    """Preheat the embedding model so the first real semantic query isn't cold.

    R4: 13.6s p50 was cold-load shaped (heat re-measure 0.5-2.8s). Never raises —
    an optional accelerator must not be able to block caller startup.
    """
    try:
        from tools.chroma_session_indexer import query_session_messages
    except Exception as exc:  # pragma: no cover - import guard
        logger.info("[SEMANTIC-WARMUP] skipped (import): %s", exc)
        return False
    t0 = time.perf_counter()
    try:
        query_session_messages(query, limit=1)
    except Exception as exc:
        logger.warning("[SEMANTIC-WARMUP] failed: %s", exc)
        return False
    logger.info("[SEMANTIC-WARMUP] ok elapsed=%.2fs", time.perf_counter() - t0)
    return True


def _default_fts5_db_path() -> str:
    from mimir_constants import get_mimir_data_dir

    return os.environ.get(
        "OPENCLAW_FTS5_DB",
        str(get_mimir_data_dir() / "sessions_search.db"),
    )


def _session_search_via_fts5(
    query: str,
    *,
    fts_db_path: str,
    limit: int,
    session_limit: int,
) -> list[dict[str, Any]]:
    from tools.fts5_search.engine import FTS5SearchEngine, SearchOptions

    if not Path(fts_db_path).exists():
        return []

    engine = FTS5SearchEngine(fts_db_path)
    try:
        resp = engine.search(
            SearchOptions(
                query=query,
                limit=session_limit,
                use_cache=False,
                highlight=False,
            )
        )
    finally:
        engine.close()

    processed: list[dict[str, Any]] = []
    for sr in resp.results[:session_limit]:
        messages: list[dict[str, Any]] = []
        for seg in sr.matches[:limit]:
            if not seg.content:
                continue
            messages.append(
                {
                    "role": seg.role or "unknown",
                    "content": (seg.content or "")[:500],
                    "tool_name": None,
                    "timestamp": seg.created_at,
                }
            )
        if not messages:
            continue

        conversation = _format_conversation(messages)
        truncated = _truncate_around_matches(conversation, query)
        summary = simple_summarize(truncated, query)
        processed.append(
            {
                "session_id": sr.session_id,
                "source": sr.source or "unknown",
                "started_at": _format_timestamp(sr.created_at),
                "title": sr.session_title or "Untitled",
                "summary": summary,
                "message_count": len(messages),
            }
        )
    return processed


def _session_search_via_semantic(
    query: str,
    *,
    db_path: str | None,
    limit: int,
    session_limit: int,
) -> list[dict[str, Any]]:
    """Chroma vector search grouped by session (SEM-03)."""
    try:
        from tools.chroma_session_indexer import query_session_messages
    except ImportError:
        return []

    try:
        hits = query_session_messages(
            query,
            limit=max(limit * session_limit, session_limit),
        )
    except ImportError:
        logger.debug("Chroma semantic search unavailable")
        return []
    except Exception as exc:
        logger.warning("Chroma semantic search failed: %s", exc)
        return []

    if not hits:
        return []

    db = SessionSearchDB(db_path)
    sessions: dict[str, list[dict[str, Any]]] = {}
    session_order: list[str] = []

    for hit in hits:
        meta = hit.get("metadata") or {}
        sid = str(meta.get("session_id") or "")
        if not sid:
            continue
        if sid not in sessions:
            if len(session_order) >= session_limit:
                continue
            session_order.append(sid)
            sessions[sid] = []
        if len(sessions[sid]) >= limit:
            continue
        sessions[sid].append(
            {
                "role": meta.get("role") or "unknown",
                "content": (hit.get("content") or "")[:500],
                "tool_name": meta.get("tool_name"),
                "timestamp": meta.get("timestamp"),
            }
        )

    processed: list[dict[str, Any]] = []
    for sid in session_order:
        messages = sessions.get(sid) or []
        if not messages:
            continue
        info = db.get_session_info(sid) or {}
        conversation = _format_conversation(messages)
        truncated = _truncate_around_matches(conversation, query)
        summary = simple_summarize(truncated, query)
        processed.append(
            {
                "session_id": sid,
                "source": info.get("source") or "unknown",
                "started_at": _format_timestamp(info.get("started_at")),
                "title": info.get("title") or "Untitled",
                "summary": summary,
                "message_count": len(messages),
            }
        )
    return processed


def _session_result_from_messages(
    session_id: str,
    messages: list[dict[str, Any]],
    query: str,
    *,
    source: str = "unknown",
    started_at: Any = None,
    title: str = "Untitled",
) -> dict[str, Any] | None:
    if not messages:
        return None
    conversation = _format_conversation(messages)
    truncated = _truncate_around_matches(conversation, query)
    summary = simple_summarize(truncated, query)
    return {
        "session_id": session_id,
        "source": source,
        "started_at": _format_timestamp(started_at),
        "title": title,
        "summary": summary,
        "message_count": len(messages),
    }


def _lexical_ranked_session_ids(
    query: str,
    *,
    fts_db_path: str,
    db_path: str | None,
    cap: int,
) -> list[str]:
    """FTS5 BM25 session order when available; else LIKE session order."""
    if Path(fts_db_path).exists():
        from tools.fts5_search.engine import FTS5SearchEngine, SearchOptions

        engine = FTS5SearchEngine(fts_db_path)
        try:
            resp = engine.search(
                SearchOptions(
                    query=query,
                    limit=cap,
                    use_cache=False,
                    highlight=False,
                )
            )
        finally:
            engine.close()
        ranked = sorted(resp.results, key=lambda r: r.score, reverse=True)
        return [r.session_id for r in ranked[:cap] if r.session_id]

    db = SessionSearchDB(db_path)
    like_rows = db.search(query, limit=5, session_limit=cap)
    return [row["session_id"] for row in like_rows if row.get("session_id")]


def _semantic_ranked_session_ids(query: str, *, cap: int) -> list[str]:
    try:
        from tools.chroma_session_indexer import query_session_messages
    except ImportError:
        return []

    try:
        hits = query_session_messages(query, limit=max(cap * 5, cap))
    except Exception as exc:
        logger.warning("Chroma semantic rank failed: %s", exc)
        return []

    ordered: list[str] = []
    seen: set[str] = set()
    for hit in sorted(hits, key=lambda h: float(h.get("distance") or 1.0)):
        meta = hit.get("metadata") or {}
        sid = str(meta.get("session_id") or "")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        ordered.append(sid)
        if len(ordered) >= cap:
            break
    return ordered


def _group_chroma_hits_by_session(
    hits: list[dict[str, Any]],
    *,
    per_session_limit: int,
) -> dict[str, list[dict[str, Any]]]:
    sessions: dict[str, list[dict[str, Any]]] = {}
    for hit in hits:
        meta = hit.get("metadata") or {}
        sid = str(meta.get("session_id") or "")
        if not sid:
            continue
        bucket = sessions.setdefault(sid, [])
        if len(bucket) >= per_session_limit:
            continue
        bucket.append(
            {
                "role": meta.get("role") or "unknown",
                "content": (hit.get("content") or "")[:500],
                "tool_name": meta.get("tool_name"),
                "timestamp": meta.get("timestamp"),
            }
        )
    return sessions


def _messages_for_session_from_db(
    db: SessionSearchDB,
    session_id: str,
    query: str,
    limit: int,
) -> list[dict[str, Any]]:
    terms = _search_terms(query)
    conn = sqlite3.connect(db.db_path)
    try:
        if terms:
            msg_where, msg_params = _like_and_clause("content", terms)
            sql = f"""
                SELECT role, content, tool_name, timestamp
                FROM messages
                WHERE session_id = ? AND {msg_where}
                ORDER BY timestamp
                LIMIT ?
            """
            params: tuple[Any, ...] = (session_id, *msg_params, limit)
        else:
            sql = """
                SELECT role, content, tool_name, timestamp
                FROM messages
                WHERE session_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
            """
            params = (session_id, limit)
        cursor = conn.execute(sql, params)
        messages: list[dict[str, Any]] = []
        for role, content, tool_name, timestamp in cursor.fetchall():
            if content:
                messages.append(
                    {
                        "role": role,
                        "content": content[:500],
                        "tool_name": tool_name,
                        "timestamp": timestamp,
                    }
                )
        return messages
    finally:
        conn.close()


def _session_search_via_fusion(
    query: str,
    *,
    db_path: str | None,
    fts_db_path: str,
    limit: int,
    session_limit: int,
) -> list[dict[str, Any]]:
    """BM25/FTS lexical rank + Chroma semantic rank merged with RRF (OS-SCH-02)."""
    cap = max(session_limit * 3, session_limit)
    lexical = _lexical_ranked_session_ids(
        query, fts_db_path=fts_db_path, db_path=db_path, cap=cap
    )
    semantic: list[str] = []
    chroma_by_session: dict[str, list[dict[str, Any]]] = {}
    if _semantic_index_ready():
        semantic = _semantic_ranked_session_ids(query, cap=cap)
        try:
            from tools.chroma_session_indexer import query_session_messages

            chroma_hits = query_session_messages(
                query, limit=max(limit * session_limit, session_limit)
            )
            chroma_by_session = _group_chroma_hits_by_session(
                chroma_hits, per_session_limit=limit
            )
        except Exception as exc:
            logger.warning("Chroma message fetch for fusion failed: %s", exc)

    if not lexical and not semantic:
        return []

    if lexical and semantic:
        fused = rank_fusion_rrf({"lexical": lexical, "semantic": semantic})
        session_order = [sid for sid, _score in fused]
    else:
        session_order = semantic or lexical

    db = SessionSearchDB(db_path)
    processed: list[dict[str, Any]] = []
    for sid in session_order[:session_limit]:
        messages = chroma_by_session.get(sid) or _messages_for_session_from_db(
            db, sid, query, limit
        )
        info = db.get_session_info(sid) or {}
        row = _session_result_from_messages(
            sid,
            messages,
            query,
            source=str(info.get("source") or "unknown"),
            started_at=info.get("started_at"),
            title=str(info.get("title") or "Untitled"),
        )
        if row:
            processed.append(row)
    return processed


def _session_search_via_like(
    query: str,
    *,
    db_path: str | None,
    limit: int,
    session_limit: int,
) -> list[dict[str, Any]]:
    db = SessionSearchDB(db_path)
    results = db.search(query, limit=limit, session_limit=session_limit)

    processed: list[dict[str, Any]] = []
    for result in results:
        messages = result.get("messages", [])
        if not messages:
            continue

        conversation = _format_conversation(messages)
        truncated = _truncate_around_matches(conversation, query)
        summary = simple_summarize(truncated, query)

        processed.append(
            {
                "session_id": result["session_id"],
                "source": result["source"],
                "started_at": result["started_at"],
                "title": result["title"],
                "summary": summary,
                "message_count": len(messages),
            }
        )

    return processed


# ============================================================================
# 主搜索函数
# ============================================================================

def session_search_prefetch(
    query: str,
    db_path: str | None = None,
    limit: int = 5,
    session_limit: int = 3,
    *,
    use_rag: bool = False,
) -> list[dict[str, Any]]:
    """
    Cross-session L2/L3 prefetch (P3-XSR-02/03).

    When ``use_rag`` is True, try OS-SCH-02 RRF fusion over Chroma + lexical ranks
    without changing ``SESSION_SEARCH_BACKEND`` for normal ``session_search`` calls.
    """
    fts_path = _default_fts5_db_path()
    if (
        use_rag
        and session_search_fusion_enabled()
        and _semantic_index_ready()
    ):
        try:
            fusion_results = _session_search_via_fusion(
                query,
                db_path=db_path,
                fts_db_path=fts_path,
                limit=limit,
                session_limit=session_limit,
            )
            if fusion_results:
                return fusion_results
        except Exception as exc:
            logger.debug("session_search_prefetch fusion skipped: %s", exc)

    return session_search(
        query,
        db_path=db_path,
        limit=limit,
        session_limit=session_limit,
        use_llm=False,
    )


def session_search(
    query: str,
    db_path: str | None = None,
    limit: int = 5,
    session_limit: int = 3,
    use_llm: bool = False,
) -> list[dict[str, Any]]:
    """
    搜索会话历史

    Args:
        query: 搜索查询
        db_path: 数据库路径
        limit: 每个会话最多消息数
        session_limit: 最多会话数
        use_llm: 是否使用LLM生成摘要

    Returns:
        搜索结果列表
    """
    backend = get_session_search_backend()
    fts_path = _default_fts5_db_path()

    if (
        backend == "semantic_hybrid"
        and session_search_fusion_enabled()
        and (_semantic_index_ready() or Path(fts_path).exists())
    ):
        fusion_results = _session_search_via_fusion(
            query,
            db_path=db_path,
            fts_db_path=fts_path,
            limit=limit,
            session_limit=session_limit,
        )
        if fusion_results:
            return fusion_results

    if backend in ("semantic", "semantic_hybrid") and _semantic_index_ready():
        status, semantic_results = _semantic_search_with_fuse(
            query,
            db_path=db_path,
            limit=limit,
            session_limit=session_limit,
            timeout_s=semantic_query_timeout_s(),
        )
        if status != "ok":
            # R4: 降级而不是干等 —— 关键词兜底 + 显式降级标记（禁止静默 0/空）。
            # status == "busy" 亦走此路（单飞闸拒绝叠加第二个 worker）。
            reason = (
                f"semantic_timeout>{semantic_query_timeout_s():g}s"
                if status == "timeout"
                else "semantic_inflight_busy"
            )
            if Path(fts_path).exists():
                degraded_rows = _session_search_via_fts5(
                    query,
                    fts_db_path=fts_path,
                    limit=limit,
                    session_limit=session_limit,
                )
                return _mark_degraded(degraded_rows, reason=reason, fallback="fts5")
            degraded_rows = _session_search_via_like(
                query,
                db_path=db_path,
                limit=limit,
                session_limit=session_limit,
            )
            return _mark_degraded(degraded_rows, reason=reason, fallback="like")
        if semantic_results:
            return semantic_results
        if backend == "semantic":
            return []

    if backend in ("fts5", "hybrid", "semantic_hybrid") and Path(fts_path).exists():
        fts_results = _session_search_via_fts5(
            query,
            fts_db_path=fts_path,
            limit=limit,
            session_limit=session_limit,
        )
        if fts_results or backend == "fts5":
            return fts_results

    return _session_search_via_like(
        query,
        db_path=db_path,
        limit=limit,
        session_limit=session_limit,
    )


# ============================================================================
# Registry (Hermes-parity tool name ``session_search``)
# ============================================================================

from tools.registry import registry, tool_error, tool_result


def check_session_search_requirements() -> bool:
    try:
        from mimir_constants import get_mimir_home

        return get_mimir_home().is_dir()
    except Exception:
        return True


SESSION_SEARCH_SCHEMA = {
    "name": "session_search",
    "description": (
        "Search stored session messages (local SQLite / optional Chroma semantic index). "
        "Set SESSION_SEARCH_BACKEND=fts5|hybrid|semantic|semantic_hybrid "
        "(semantic_hybrid uses RRF fusion when MIMIR_SESSION_SEARCH_FUSION=1). "
        "Use when the user refers to past work across sessions."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Keywords to match in message content.",
            },
            "db_path": {
                "type": "string",
                "description": "Optional override path to sessions SQLite DB.",
            },
            "limit": {
                "type": "integer",
                "description": "Max messages sampled per session (default 5).",
            },
            "session_limit": {
                "type": "integer",
                "description": "Max sessions to return (default 3).",
            },
        },
        "required": [],
    },
}


def _session_search_handler(args, **kw):
    q = args.get("query")
    if q is None:
        q = ""
    if not isinstance(q, str):
        return tool_error("query must be a string", success=False)
    try:
        lim = int(args.get("limit", 5))
        sess_lim = int(args.get("session_limit", 3))
    except (TypeError, ValueError):
        return tool_error("limit and session_limit must be integers", success=False)
    db_path = args.get("db_path")
    if db_path is not None and not isinstance(db_path, str):
        return tool_error("db_path must be a string", success=False)
    results = session_search(
        query=q,
        db_path=db_path,
        limit=max(1, min(lim, 50)),
        session_limit=max(1, min(sess_lim, 20)),
    )
    return tool_result(success=True, query=q, results=results, count=len(results))


registry.register(
    name="session_search",
    toolset="session_search",
    schema=SESSION_SEARCH_SCHEMA,
    handler=lambda args, **kw: _session_search_handler(args, **kw),
    check_fn=check_session_search_requirements,
    emoji="🔍",
)


# ============================================================================
# 测试
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("Session Search Tool 测试")
    print("=" * 60)

    import tempfile

    # 测试1: _format_timestamp
    print("\n[测试1] _format_timestamp")
    ts = datetime.now().timestamp()
    formatted = _format_timestamp(ts)
    assert "at" in formatted
    print(f"  格式化: {formatted}")
    print("  ✅ 通过")

    # 测试2: _format_conversation
    print("\n[测试2] _format_conversation")
    messages = [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi there!"},
        {"role": "tool", "tool_name": "search", "content": "Result 1"},
    ]
    formatted = _format_conversation(messages)
    assert "USER" in formatted
    assert "ASSISTANT" in formatted
    assert "TOOL:search" in formatted
    print(f"  格式化: {formatted[:100]}...")
    print("  ✅ 通过")

    # 测试3: _truncate_around_matches
    print("\n[测试3] _truncate_around_matches")
    long_text = "A" * 200 + " python is great " + "B" * 200
    truncated = _truncate_around_matches(long_text, "python", max_chars=100)
    assert "python" in truncated
    assert len(truncated) <= 200  # 包含前缀/后缀
    print(f"  截断后: {truncated[:80]}...")
    print("  ✅ 通过")

    # 测试4: SessionSearchDB
    print("\n[测试4] SessionSearchDB")
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        db = SessionSearchDB(db_path)

        # 添加会话
        db.add_session("test-1", "cli", "Test Session")

        # 添加消息
        db.add_message("test-1", "user", "Hello world")
        db.add_message("test-1", "assistant", "Hi there!")
        db.add_message("test-1", "user", "Tell me about Python")

        # 搜索
        results = db.search("Python", session_limit=5)
        assert len(results) >= 1
        print(f"  搜索到{len(results)}个会话")
        print("  ✅ 通过")

    # 测试5: simple_summarize
    print("\n[测试5] simple_summarize")
    text = "[USER]: Tell me about Python\n[ASSISTANT]: Python is a programming language"
    summary = simple_summarize(text, "Python")
    assert "Python" in summary
    print(f"  摘要: {summary[:80]}...")
    print("  ✅ 通过")

    # 测试6: session_search
    print("\n[测试6] session_search")
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test.db")
        db = SessionSearchDB(db_path)
        db.add_session("sess-1", "cli", "Python Help")
        db.add_message("sess-1", "user", "How to use Python dictionaries?")
        db.add_message("sess-1", "assistant", "Dictionaries in Python are...")

        results = session_search("Python", db_path=db_path, session_limit=3)
        assert len(results) >= 1
        assert "summary" in results[0]
        print(f"  结果数: {len(results)}, 摘要长度: {len(results[0]['summary'])}")
        print("  ✅ 通过")

    print("\n" + "=" * 60)
    print("所有测试通过!")
    print("=" * 60)