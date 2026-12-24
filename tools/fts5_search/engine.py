"""
MimirAether FTS5 Search Engine - 核心搜索引擎实现

核心功能：
- FTS5全文索引管理
- BM25相关性评分
- 跨会话搜索
- 结果高亮和分页

版本: 1.0.0
日期: 2026-04-20
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Callable

logger = logging.getLogger(__name__)

# ============================================================================
# 配置常量
# ============================================================================

# BM25参数
BM25_K1 = 1.2  # 词频饱和参数
BM25_B = 0.75  # 文档长度归一化参数

# 缓存配置
CACHE_TTL_SECONDS = 3600  # 1小时
CACHE_MAX_SIZE = 1000

# 批量索引配置
BATCH_SIZE = 100

# 搜索配置
DEFAULT_LIMIT = 10
MAX_LIMIT = 100

# FTS5 MATCH treats hyphen as NOT; dot/plus as syntax — quote these tokens.
_FTS_BOOL_WORDS = frozenset({"AND", "OR", "NOT", "NEAR"})


def fts_token_needs_quoting(term: str) -> bool:
    """True when an unquoted FTS5 token would be parsed as operators/syntax."""
    if not term or term.upper() in _FTS_BOOL_WORDS:
        return False
    return any(ch in term for ch in "-.+:/")


def prepare_fts5_match_query(query: str) -> str:
    """Build a safe FTS5 MATCH string for agent session_search queries."""
    query = query.strip()
    if not query:
        return query

    padded = f" {query.upper()} "
    has_bool = any(f" {op} " in padded for op in _FTS_BOOL_WORDS)

    def quote_term(term: str) -> str:
        return f'"{term.replace(chr(34), chr(34) * 2)}"'

    if has_bool:
        return query.replace('"', '""')

    terms = query.split()
    if len(terms) > 1:
        parts = []
        for t in terms:
            if not t:
                continue
            parts.append(quote_term(t) if fts_token_needs_quoting(t) else t.replace('"', '""'))
        return " AND ".join(parts)

    if fts_token_needs_quoting(query):
        return quote_term(query)
    return query.replace('"', '""')


# ============================================================================
# 数据类定义
# ============================================================================

@dataclass
class SearchOptions:
    """搜索选项"""
    query: str
    session_ids: list[str] | None = None
    limit: int = DEFAULT_LIMIT
    offset: int = 0
    sort_by: str = "relevance"  # relevance | created | session
    highlight: bool = True
    use_cache: bool = True
    include_metadata: bool = False

@dataclass
class MatchSegment:
    """匹配片段"""
    rowid: int
    session_id: str
    role: str
    content: str
    highlight: str = ""
    score: float = 0.0
    created_at: float = 0.0

@dataclass
class SearchResult:
    """搜索结果"""
    session_id: str
    session_title: str = ""
    score: float = 0.0
    matches: list[MatchSegment] = field(default_factory=list)
    created_at: float = 0.0
    message_count: int = 0
    source: str = "cli"

@dataclass 
class SearchResponse:
    """搜索响应"""
    query: str
    results: list[SearchResult]
    total_matches: int
    took_ms: float
    cached: bool = False
    offset: int = 0
    limit: int = DEFAULT_LIMIT

# ============================================================================
# BM25评分器
# ============================================================================

class BM25Scorer:
    """BM25相关性评分器
    
    BM25 (Best Matching 25) 是一种经典的信息检索评分函数，
    用于评估文档与查询的相关性。
    """
    
    def __init__(self, k1: float = BM25_K1, b: float = BM25_B):
        self.k1 = k1
        self.b = b
        self._avgdl = 0.0
        self._doc_lengths: dict[int, int] = {}
        self._doc_freqs: dict[str, int] = {}
        self._doc_term_counts: dict[int, dict[str, int]] = {}
        self._N = 0  # 文档总数
    
    def index(self, doc_id: int, terms: list[str], doc_length: int) -> None:
        """索引文档
        
        Args:
            doc_id: 文档ID
            terms: 文档分词列表
            doc_length: 文档长度（词数）
        """
        self._doc_lengths[doc_id] = doc_length
        self._N += 1
        self._avgdl = (self._avgdl * (self._N - 1) + doc_length) / self._N
        
        # 统计词频和文档频率
        term_counts: dict[str, int] = {}
        for term in terms:
            term_counts[term] = term_counts.get(term, 0) + 1
        
        # 保存文档内的词频
        self._doc_term_counts[doc_id] = term_counts
        
        # 统计文档频率（多少文档包含该词）
        for term in term_counts:
            self._doc_freqs[term] = self._doc_freqs.get(term, 0) + 1
    
    def score(self, doc_id: int, query_terms: list[str]) -> float:
        """计算文档的BM25评分
        
        Args:
            doc_id: 文档ID
            query_terms: 查询分词列表
            
        Returns:
            BM25评分
        """
        if doc_id not in self._doc_lengths:
            return 0.0
        
        doc_len = self._doc_lengths[doc_id]
        score = 0.0
        
        # 获取该文档的词频
        doc_term_counts = self._doc_term_counts.get(doc_id, {})
        
        for term in query_terms:
            df = self._doc_freqs.get(term, 0)
            if df == 0:
                continue
            
            # IDF计算
            idf = math.log((self._N - df + 0.5) / (df + 0.5) + 1)
            
            # TF计算
            tf = doc_term_counts.get(term, 0)
            if tf == 0:
                continue
            
            # BM25公式
            numerator = tf * (self.k1 + 1)
            denominator = tf + self.k1 * (1 - self.b + self.b * doc_len / max(self._avgdl, 1))
            
            score += idf * numerator / denominator
        
        return score
    
    def get_idf(self, term: str) -> float:
        """获取词的IDF值"""
        df = self._doc_freqs.get(term, 0)
        if df == 0:
            return 0.0
        return math.log((self._N - df + 0.5) / (df + 0.5) + 1)

# ============================================================================
# FTS5搜索引擎
# ============================================================================

class FTS5SearchEngine:
    """
    FTS5全文搜索引擎
    
    提供高性能的跨会话全文搜索能力。
    支持：
    - FTS5全文索引
    - BM25相关性评分
    - 结果高亮
    - 查询缓存
    - 增量索引
    """
    
    def __init__(
        self,
        db_path: str | None = None,
        wal_mode: bool = True,
        cache_ttl: int = CACHE_TTL_SECONDS,
    ):
        """初始化搜索引擎
        
        Args:
            db_path: 数据库路径
            wal_mode: 是否启用WAL模式
            cache_ttl: 缓存生存时间（秒）
        """
        if db_path is None:
            from mimir_constants import get_mimir_data_dir

            db_path = str(get_mimir_data_dir() / "fts5_search.db")
        
        self.db_path = db_path
        self.cache_ttl = cache_ttl
        self._bm25 = BM25Scorer()
        self._conn: sqlite3.Connection | None = None
        self._init_database(wal_mode)
    
    def _init_database(self, wal_mode: bool) -> None:
        """初始化数据库"""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        
        self._conn = sqlite3.connect(
            self.db_path,
            timeout=30.0,
            isolation_level=None,
        )
        
        # 配置SQLite
        self._conn.execute("PRAGMA journal_mode=WAL" if wal_mode else "PRAGMA journal_mode=DELETE")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA cache_size=10000")
        self._conn.execute("PRAGMA temp_store=MEMORY")
        self._conn.execute("PRAGMA foreign_keys=ON")
        
        # 初始化schema
        self._init_schema()

        # RS20（§29 Q16 · 2026-09-14）：回填幂等的**机制**层 —— 唯一约束，
        # 而不是"记得别重跑"的意志。历史库有重复时降级但留痕（见方法注释）。
        self._ensure_unique_index()
    
    def _is_legacy_schema(self) -> bool:
        """库是否已是老 schema（sessions_search.db 的形态）。

        判据：messages 表存在但**没有** created_at 列（而 sessions 有 started_at）。
        """
        try:
            cols = {
                r[1] for r in self._conn.execute("PRAGMA table_info(messages)")
            }
        except sqlite3.OperationalError:
            return False
        if not cols:
            return False  # 空库 ⇒ 走正常建表
        return "created_at" not in cols and "timestamp" in cols

    def _init_schema(self) -> None:
        """初始化数据库schema。

        W2：真实库（sessions_search.db）用的是**老 schema**——
        `sessions(session_id, source, started_at, ended_at, title, message_count)`
        / `messages(id, session_id, role, content, tool_name, timestamp, seq)`，
        没有 `created_at` / `content_hash` 列。旧实现无条件跑 INIT_SCRIPT ⇒ 每次
        open 都抛 `no such column: created_at` ⇒ fts5 路径**从未成功过**，
        全部静默降级到 LIKE（141ms）。

        这里先探测既有表结构：若已是老 schema ⇒ 跳过 INIT_SCRIPT（只补建
        FTS5 表），避免把库改坏。
        """
        from .schema import INIT_SCRIPT, TRIGGERS

        legacy = self._is_legacy_schema()
        if legacy:
            logger.info("[W2] 检测到老 schema 库，跳过 INIT_SCRIPT（只补建 FTS 表）")
        else:
            # 执行初始化脚本
            self._conn.executescript(INIT_SCRIPT)
        
        # 创建FTS5虚拟表
        self._create_fts5_table()

        # W2：trigram 影子表（中文子串检索）—— 尽力创建，失败留痕不阻断
        self._ensure_trigram_table()
        
        # 创建触发器
        for trigger_name, trigger_sql in TRIGGERS.items():
            try:
                self._conn.executescript(trigger_sql)
            except sqlite3.OperationalError as e:
                if "already exists" not in str(e):
                    raise
                logger.debug("Trigger %s already exists", trigger_name)
    
    def _create_fts5_table(self) -> None:
        """创建FTS5虚拟表"""
        from .schema import FTS5_SCHEMA
        
        # 检查FTS5表是否存在
        cursor = self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='messages_fts'"
        )
        if cursor.fetchone():
            return  # 已存在
        
        # 分离单个CREATE语句并执行
        for statement in FTS5_SCHEMA.split(';'):
            statement = statement.strip()
            if statement:
                self._conn.execute(statement)
    
    def _invalidate_trigram_cache(self) -> None:
        self._trigram_ok = None

    def _insert_trigram_row(self, rowid: int, content: str) -> None:
        """W2：往 trigram 影子表写一行（表不存在时静默跳过）。"""
        from .schema import TRIGRAM_TABLE_NAME

        try:
            self._conn.execute(
                f"INSERT INTO {TRIGRAM_TABLE_NAME}(rowid, content) VALUES (?, ?)",
                (rowid, content),
            )
        except sqlite3.OperationalError:
            pass  # 表未建（旧库/旧 sqlite）⇒ 不影响主路径

    def _trigram_available(self) -> bool:
        """trigram 影子表是否可用（表存在即可 —— 不 COUNT，见上）。"""
        cached = getattr(self, "_trigram_ok", None)
        if cached is not None:
            return cached

        from .schema import TRIGRAM_TABLE_NAME

        try:
            cur = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (TRIGRAM_TABLE_NAME,),
            )
            self._trigram_ok = cur.fetchone() is not None
        except sqlite3.OperationalError:
            self._trigram_ok = False
        return self._trigram_ok

    def _backfill_trigram_table(self) -> int:
        """把 messages 全量灌进 trigram 影子表（表空时调用）。

        返回灌入行数。失败不抛（降级回 LIKE）。
        """
        from .schema import TRIGRAM_TABLE_NAME

        try:
            rows = self._conn.execute(
                "SELECT id, content FROM messages WHERE content IS NOT NULL"
            ).fetchall()
            if not rows:
                return 0
            self._conn.executemany(
                f"INSERT INTO {TRIGRAM_TABLE_NAME}(rowid, content) VALUES (?, ?)",
                [(r[0], r[1]) for r in rows],
            )
            self._conn.commit()
            logger.info("[W2] trigram 回填 %d 行", len(rows))
            return len(rows)
        except sqlite3.OperationalError as exc:
            logger.warning("[W2] trigram 回填失败：%s", exc)
            return 0

    def _ensure_trigram_table(self) -> None:
        """W2：建立 trigram 影子表（中文子串检索）。

        unicode61 把连续中文串当单个 token ⇒ 中文子串查询命中 0，只能落 LIKE
        全表扫描（141ms）。trigram 表让中文子串走索引（~2ms）。

        建表**不在 INIT_SCRIPT** 里（索引 ~214MB）：这里按需建 + 失败留痕。

        ⚠️ **不做 COUNT 校验**：12 万行 COUNT(*) 要 57ms，而本方法每次 open
        都跑 ⇒ 会把 2ms 的查询拖回 60ms（实测）。行数一致性由
        `scripts/rebuild_trigram_index.py` 显式校验并打印，不放在热路径。
        """
        from .schema import FTS5_TRIGRAM_SCHEMA, TRIGRAM_TABLE_NAME

        try:
            cur = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (TRIGRAM_TABLE_NAME,),
            )
            created = cur.fetchone() is None
            if created:
                self._conn.executescript(FTS5_TRIGRAM_SCHEMA)
                self._conn.commit()

            # 空表 + 库里有消息 ⇒ 自动回填（否则老库永远查不到中文）
            # ⚠️ **用 LIMIT 1 探测，不用 COUNT(*)**：`COUNT(*) ... LIMIT 1`
            # 仍是全表聚合（LIMIT 只裁结果行，不裁扫描）——12 万行实测 48.5ms，
            # 而 `SELECT 1 ... LIMIT 1` 是 0.1ms（500x）。每次 open 都跑 ⇒
            # 会把 2ms 的查询拖回 60ms。
            row = self._conn.execute(
                f"SELECT 1 FROM {TRIGRAM_TABLE_NAME} LIMIT 1"
            ).fetchone()
            if row is None:
                self._backfill_trigram_table()

            self._record_index_status(
                "trigram_table", "created" if created else "ok"
            )
        except sqlite3.OperationalError as exc:
            # trigram 分词器不可用（旧 sqlite）⇒ 降级回 unicode61 + LIKE
            self._record_index_status("trigram_table", f"unavailable:{exc}")
            logger.warning("[W2] trigram 表不可用，中文查询仍走 LIKE：%s", exc)

    def _ensure_unique_index(self) -> None:
        """RS20：建立 (session_id, content_hash) 唯一约束，让重复插入自己暴露。

        历史库若已含重复行，``CREATE UNIQUE INDEX`` 抛 IntegrityError。这里**不吞**：
        往 ``index_status`` 写一条 ``missing:dup_groups=..:dup_rows=..`` 留痕，引擎继续
        可用 ⇒ **降级可见**，而不是静默失效。去重脚本
        ``scripts/dedupe_fts_messages.py --apply`` 跑完后再开引擎即自动建立。
        """
        from .schema import MESSAGES_UNIQUE_INDEX, UNIQUE_INDEX_STATUS_KEY

        try:
            self._conn.execute(MESSAGES_UNIQUE_INDEX)
        except sqlite3.IntegrityError:
            groups, excess = self._duplicate_counts()
            self._record_index_status(
                UNIQUE_INDEX_STATUS_KEY,
                f"missing:dup_groups={groups}:dup_rows={excess}",
            )
            logger.warning(
                "[RS20] %s 未建立：库内已有 %d 组重复（超额 %d 行）⇒ 回填仍非幂等；"
                "跑 scripts/dedupe_fts_messages.py --apply 后重启即自动生效",
                UNIQUE_INDEX_STATUS_KEY, groups, excess,
            )
        except sqlite3.OperationalError as exc:  # pragma: no cover - 表缺失等
            logger.debug("[RS20] 唯一索引创建跳过（老 schema 已知）：%s", exc)
        else:
            self._record_index_status(UNIQUE_INDEX_STATUS_KEY, "ok")

    def _duplicate_counts(self) -> tuple[int, int]:
        """(重复组数, 超额行数)，口径 = GROUP BY session_id, content_hash 且 n>1。"""
        row = self._conn.execute(
            """SELECT COUNT(*), COALESCE(SUM(n - 1), 0) FROM (
                   SELECT COUNT(*) AS n FROM messages
                   GROUP BY session_id, content_hash HAVING COUNT(*) > 1
               )"""
        ).fetchone()
        if not row:
            return (0, 0)
        return (int(row[0] or 0), int(row[1] or 0))

    def _record_index_status(self, key: str, value: str) -> None:
        """写 ``index_status``（RS19 统一检查清单的读点）。自身失败只记 debug。"""
        try:
            self._conn.execute(
                """INSERT INTO index_status (key, value, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                                  updated_at = excluded.updated_at""",
                (key, value, datetime.now().timestamp()),
            )
        except sqlite3.Error as exc:  # pragma: no cover - 留痕失败不得影响索引
            logger.debug("index_status 写入失败 %s: %s", key, exc)

    def _table_columns(self, table: str) -> frozenset:
        """返回表的列名集合（PRAGMA table_info）——列自适应用。

        真实库（sessions_search.db）与 INIT_SCRIPT 的 schema 不同：
        messages 无 content_hash/created_at/metadata，sessions 无 created_at/updated_at。
        写路径按实际列集拼 INSERT，避免 no such column 抛错。
        """
        cached = getattr(self, "_col_cache", None)
        if cached is None:
            cached = {}
            self._col_cache = cached
        if table not in cached:
            try:
                cached[table] = frozenset(
                    r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")
                )
            except sqlite3.Error:
                cached[table] = frozenset()
        return cached[table]

    def _ensure_session(self, session_id: str, source: str = "cli", title: str = "") -> None:
        """确保会话存在"""
        now = datetime.now().timestamp()
        cols = self._table_columns("sessions")
        if "created_at" in cols:
            self._conn.execute("""
                INSERT OR IGNORE INTO sessions (session_id, source, title, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
            """, (session_id, source, title, now, now))
        else:
            # 真实库 schema：sessions(session_id, source, started_at, ended_at, title, message_count)
            self._conn.execute("""
                INSERT OR IGNORE INTO sessions (session_id, source, title, started_at)
                VALUES (?, ?, ?, ?)
            """, (session_id, source, title, now))
    
    def index_message(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: dict | None = None,
        content_hash: str | None = None,
        created_at: float | None = None,
    ) -> int:
        """索引单条消息
        
        Args:
            session_id: 会话ID
            role: 角色 (user/assistant/tool)
            content: 消息内容
            metadata: 额外元数据
            content_hash: 内容哈希（用于去重）
            created_at: 消息**真实**时间戳（缺省 = 当前时间）。RS20：回填路径必须
                传 transcript 时间，否则重跑时同一消息拿到不同 created_at，
                "重复"就只能靠唯一约束兜，而丢了真时间。
            
        Returns:
            消息ID；**0 = 同 (session_id, content_hash) 已存在，本次跳过**；
            -1 = 内容为空
        """
        if not content or not content.strip():
            return -1
        
        # 计算内容哈希
        if content_hash is None:
            content_hash = hashlib.sha256(content.encode()).hexdigest()[:32]
        
        # 确保会话存在
        self._ensure_session(session_id)
        
        now = datetime.now().timestamp()
        ts = float(created_at) if created_at is not None else now

        # 插入消息 —— RS20：OR IGNORE + `uniq_messages_session_hash` 唯一约束
        # ⇒ 幂等。无唯一索引（历史库未去重）时退化为原行为，不改变可用性。
        mcols = self._table_columns("messages")
        if "content_hash" in mcols:
            cursor = self._conn.execute("""
                INSERT OR IGNORE INTO messages (session_id, role, content, content_hash, created_at, metadata)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (session_id, role, content, content_hash, ts, json.dumps(metadata) if metadata else None))
        else:
            # 真实库 schema：messages(id, session_id, role, content, tool_name, timestamp, seq)
            cursor = self._conn.execute("""
                INSERT INTO messages (session_id, role, content, timestamp)
                VALUES (?, ?, ?, ?)
            """, (session_id, role, content, ts))

        if cursor.rowcount == 0:
            # 已存在同 (session_id, content_hash)：不重复写 FTS 行、不重复计数
            return 0

        msg_id = cursor.lastrowid
        
        # 索引到FTS5 (使用标准FTS5插入)
        self._conn.execute("""
            INSERT INTO messages_fts(rowid, content) VALUES (?, ?)
        """, (msg_id, content))

        # W2：同步写 trigram 影子表（表存在时）
        self._insert_trigram_row(msg_id, content)
        
        # 更新会话消息数
        if "updated_at" in self._table_columns("sessions"):
            self._conn.execute("""
                UPDATE sessions
                SET message_count = message_count + 1, updated_at = ?
                WHERE session_id = ?
            """, (now, session_id))
        else:
            self._conn.execute("""
                UPDATE sessions SET message_count = message_count + 1 WHERE session_id = ?
            """, (session_id,))
        
        return msg_id
    
    def index_batch(self, messages: list[dict[str, Any]]) -> int:
        """批量索引消息
        
        Args:
            messages: 消息列表，每条消息包含session_id, role, content
            
        Returns:
            索引的消息数
        """
        if not messages:
            return 0
        
        indexed = 0
        now = datetime.now().timestamp()
        # RS20：每个 session **实际插入**的行数（被唯一约束挡下的不计）
        inserted_per_session: dict[str, int] = {}
        
        # 收集所有会话ID
        session_ids = set(m.get("session_id") for m in messages if m.get("session_id"))
        
        # 确保所有会话存在
        for session_id in session_ids:
            self._ensure_session(session_id)
        
        # 批量插入
        self._conn.execute("BEGIN TRANSACTION")
        try:
            for msg in messages:
                session_id = msg.get("session_id")
                role = msg.get("role", "user")
                content = msg.get("content", "")
                metadata = msg.get("metadata")
                
                if not content or not session_id:
                    continue
                
                content_hash = msg.get("content_hash") or hashlib.sha256(content.encode()).hexdigest()[:32]
                
                # RS20：同 index_message —— OR IGNORE + 唯一约束 = 幂等
                if "content_hash" in self._table_columns("messages"):
                    cursor = self._conn.execute("""
                        INSERT OR IGNORE INTO messages (session_id, role, content, content_hash, created_at, metadata)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (session_id, role, content, content_hash, msg.get("created_at", now),
                          json.dumps(metadata) if metadata else None))
                else:
                    cursor = self._conn.execute("""
                        INSERT INTO messages (session_id, role, content, timestamp)
                        VALUES (?, ?, ?, ?)
                    """, (session_id, role, content, msg.get("created_at", now)))
                
                if cursor.rowcount == 0:
                    continue  # 重复行：不写 FTS、不计数

                msg_id = cursor.lastrowid
                
                # 索引到FTS5 (使用标准FTS5插入)
                self._conn.execute("""
                    INSERT INTO messages_fts(rowid, content) VALUES (?, ?)
                """, (msg_id, content))

                # W2：同步写 trigram 影子表
                self._insert_trigram_row(msg_id, content)

                indexed += 1
                inserted_per_session[session_id] = inserted_per_session.get(session_id, 0) + 1
            
            # 批量更新会话消息数 —— RS20：只统计真正插入的行
            for session_id in session_ids:
                count = inserted_per_session.get(session_id, 0)
                if not count:
                    continue
                if "updated_at" in self._table_columns("sessions"):
                    self._conn.execute("""
                        UPDATE sessions
                        SET message_count = message_count + ?, updated_at = ?
                        WHERE session_id = ?
                    """, (count, now, session_id))
                else:
                    self._conn.execute("""
                        UPDATE sessions SET message_count = message_count + ? WHERE session_id = ?
                    """, (count, session_id))
            
            self._conn.execute("COMMIT")
        except Exception as e:
            self._conn.execute("ROLLBACK")
            raise e
        
        return indexed
    
    def search(self, options: SearchOptions) -> SearchResponse:
        """执行搜索
        
        Args:
            options: 搜索选项
            
        Returns:
            搜索响应
        """
        start_time = time.time()
        
        # 检查缓存
        cached = False
        if options.use_cache:
            cached_result = self._get_cached(options)
            if cached_result is not None:
                cached_result.cached = True
                return cached_result
        
        # 构建查询
        query = self._prepare_query(options.query)
        
        # 执行FTS5搜索
        results = self._execute_fts_search(query, options)
        
        # 应用BM25评分
        results = self._score_results(results, options.query)
        
        # 排序
        results = self._sort_results(results, options.sort_by)
        
        # 高亮
        if options.highlight:
            results = self._highlight_results(results, options.query)
        
        # 分页
        total = len(results)
        results = results[options.offset:options.offset + options.limit]
        
        took_ms = (time.time() - start_time) * 1000
        
        # 缓存结果
        if options.use_cache and total > 0:
            self._cache_results(options, SearchResponse(
                query=options.query,
                results=results,
                total_matches=total,
                took_ms=took_ms,
                offset=options.offset,
                limit=options.limit,
            ))
        
        # 记录搜索历史
        self._record_search(options.query, total, took_ms)
        
        return SearchResponse(
            query=options.query,
            results=results,
            total_matches=total,
            took_ms=took_ms,
            offset=options.offset,
            limit=options.limit,
        )
    
    def _prepare_query(self, query: str) -> str:
        """准备FTS5查询（quote hyphen/dot tokens so IR-20260520 does not become NOT)."""
        return prepare_fts5_match_query(query)

    def _execute_fts_search(
        self,
        query: str,
        options: SearchOptions,
    ) -> list[SearchResult]:
        """执行FTS5搜索。

        W2：查询含 CJK ⇒ 走 trigram 影子表（中文子串可索引）；
        否则走原 unicode61 表。trigram 表不可用时自动回落。
        """
        from .schema import TRIGRAM_TABLE_NAME, contains_cjk

        # 2026-12-24：trigram 表是活体索引（unicode61 表在 12-22 切换后是空壳，
        # 实测 COUNT(messages_fts)=0 而 messages_fts_trigram=121007）。
        # 旧逻辑只在 CJK 查询时切 trigram ⇒ 英文/数字查询走空表恒返回 0。
        # 现在：trigram 可用就优先用它（对英文同样有效），不可用才回落 unicode61。
        table = "messages_fts"
        if self._trigram_available():
            table = TRIGRAM_TABLE_NAME
        results: dict[str, SearchResult] = {}

        # W2：老 schema 的列名不同（timestamp / started_at）
        legacy = self._is_legacy_schema()
        msg_ts = "m.timestamp" if legacy else "m.created_at"
        sess_ts = "s.started_at" if legacy else "s.created_at"

        # 构建SQL
        sql = f"""
            SELECT 
                m.session_id,
                m.id as rowid,
                m.role,
                m.content,
                {msg_ts},
                s.title,
                s.source,
                {sess_ts} as session_created_at,
                bm25({table})
            FROM {table}
            JOIN messages m ON {table}.rowid = m.id
            JOIN sessions s ON m.session_id = s.session_id
            WHERE {table} MATCH ?
        """
        params: list[Any] = [query]
        
        if options.session_ids:
            placeholders = ','.join('?' * len(options.session_ids))
            sql += f" AND m.session_id IN ({placeholders})"
            params.extend(options.session_ids)
        
        sql += f" ORDER BY bm25({table}) DESC LIMIT 1000"
        
        try:
            cursor = self._conn.execute(sql, params)
            for row in cursor.fetchall():
                (session_id, rowid, role, content, created_at, 
                 title, source, session_created_at, bm25_score) = row
                
                if session_id not in results:
                    results[session_id] = SearchResult(
                        session_id=session_id,
                        session_title=title or "",
                        score=0.0,
                        created_at=session_created_at or 0,
                        source=source or "cli",
                    )
                
                # 添加匹配片段
                segment = MatchSegment(
                    rowid=rowid,
                    session_id=session_id,
                    role=role or "unknown",
                    content=content or "",
                    score=bm25_score or 0.0,
                    created_at=created_at or 0,
                )
                results[session_id].matches.append(segment)
                results[session_id].score += abs(bm25_score or 0)
        except sqlite3.OperationalError as e:
            logger.error("FTS5 search error: %s", e)
            # 降级为LIKE搜索
            return self._fallback_search(options)

        # 2026-12-24 bug B：trigram 分词器要求子串 >= 3 字符，2 字中文词
        # （如「记忆」「会话」）走 trigram 恒返回 0（实测 LIKE 有 9171 命中）。
        # 表选中 trigram 且查询过短且 0 命中 ⇒ 回退 LIKE，避免静默空结果。
        if not results and table == TRIGRAM_TABLE_NAME and len(options.query.strip()) < 3:
            logger.debug(
                "trigram query too short (%d chars) -> LIKE fallback", len(options.query.strip())
            )
            return self._fallback_search(options)

        return list(results.values())
    
    def _fallback_search(self, options: SearchOptions) -> list[SearchResult]:
        """降级搜索（当FTS5不可用时）"""
        results: dict[str, SearchResult] = {}

        # 2026-12-24：老 schema 兜底（与 _execute_fts_search 同源）。
        # 实测活体库 messages 列为 id/session_id/role/content/tool_name/timestamp/seq
        # —— 无 created_at；sessions 有 started_at 无 created_at。
        # 不兜底则 LIKE 回退路径直接 OperationalError（bug B 修复后暴露）。
        legacy = self._is_legacy_schema()
        msg_ts = "m.timestamp" if legacy else "m.created_at"
        sess_ts = "s.started_at" if legacy else "s.created_at"

        sql = f"""
            SELECT 
                m.session_id,
                m.id,
                m.role,
                m.content,
                {msg_ts},
                s.title,
                s.source,
                {sess_ts}
            FROM messages m
            JOIN sessions s ON m.session_id = s.session_id
            WHERE m.content LIKE ?
        """
        params: list[Any] = [f"%{options.query}%"]
        
        if options.session_ids:
            placeholders = ','.join('?' * len(options.session_ids))
            sql += f" AND m.session_id IN ({placeholders})"
            params.extend(options.session_ids)
        
        sql += f" ORDER BY {msg_ts} DESC LIMIT 1000"
        
        cursor = self._conn.execute(sql, params)
        for row in cursor.fetchall():
            (session_id, rowid, role, content, created_at, 
             title, source, session_created_at) = row
            
            if session_id not in results:
                results[session_id] = SearchResult(
                    session_id=session_id,
                    session_title=title or "",
                    score=1.0,
                    created_at=session_created_at or 0,
                    source=source or "cli",
                )
            
            results[session_id].matches.append(MatchSegment(
                rowid=rowid,
                session_id=session_id,
                role=role or "unknown",
                content=content or "",
                score=1.0,
                created_at=created_at or 0,
            ))
        
        return list(results.values())
    
    def _score_results(
        self,
        results: list[SearchResult],
        query: str,
    ) -> list[SearchResult]:
        """对结果进行评分"""
        # BM25评分已在查询时计算
        # 这里可以添加额外的评分逻辑
        return results
    
    def _sort_results(
        self,
        results: list[SearchResult],
        sort_by: str,
    ) -> list[SearchResult]:
        """排序结果"""
        if sort_by == "relevance":
            return sorted(results, key=lambda r: r.score, reverse=True)
        elif sort_by == "created":
            return sorted(results, key=lambda r: r.created_at, reverse=True)
        elif sort_by == "session":
            return sorted(results, key=lambda r: r.session_id)
        return results
    
    def _highlight_results(
        self,
        results: list[SearchResult],
        query: str,
    ) -> list[SearchResult]:
        """高亮匹配片段"""
        # 提取查询词
        terms = query.lower().split()
        
        for result in results:
            for match in result.matches:
                highlighted = match.content
                
                # 简单的词高亮
                for term in terms:
                    if len(term) < 2:
                        continue
                    pattern = re.compile(re.escape(term), re.IGNORECASE)
                    highlighted = pattern.sub(
                        lambda m: f"**{m.group()}**",
                        highlighted
                    )
                
                # 截断到合理长度
                if len(highlighted) > 300:
                    # 找到第一个高亮位置
                    first_bold = highlighted.find("**")
                    if first_bold > 100:
                        start = max(0, first_bold - 50)
                        highlighted = "..." + highlighted[start:]
                    if len(highlighted) > 300:
                        highlighted = highlighted[:300] + "..."
                
                match.highlight = highlighted
        
        return results
    
    def _get_cached(self, options: SearchOptions) -> SearchResponse | None:
        """获取缓存的搜索结果"""
        query_hash = self._compute_query_hash(options)
        
        # 老 schema 库（sessions_search.db）没有 query_cache 表 ⇒ 无缓存可读，
        # 不是异常。无 try 时这里抛 OperationalError 会让整条 search() 崩。
        try:
            cursor = self._conn.execute("""
                SELECT results_json, expires_at FROM query_cache
                WHERE query_hash = ?
            """, (query_hash,))
        except sqlite3.Error:
            return None
        
        row = cursor.fetchone()
        if row is None:
            return None
        
        results_json, expires_at = row
        
        # 检查是否过期
        if datetime.now().timestamp() > expires_at:
            self._conn.execute("DELETE FROM query_cache WHERE query_hash = ?", (query_hash,))
            return None
        
        # 更新访问统计
        self._conn.execute("""
            UPDATE query_cache 
            SET hit_count = hit_count + 1, last_accessed = ?
            WHERE query_hash = ?
        """, (datetime.now().timestamp(), query_hash))
        
        # 反序列化结果
        data = json.loads(results_json)
        return SearchResponse(
            query=data["query"],
            results=[SearchResult(**r) for r in data["results"]],
            total_matches=data["total_matches"],
            took_ms=data["took_ms"],
            cached=True,
            offset=data["offset"],
            limit=data["limit"],
        )
    
    def _cache_results(self, options: SearchOptions, response: SearchResponse) -> None:
        """缓存搜索结果"""
        query_hash = self._compute_query_hash(options)
        now = datetime.now().timestamp()
        
        # 准备缓存数据
        results_json = json.dumps({
            "query": response.query,
            "results": [
                {
                    **r.__dict__,
                    "matches": [m.__dict__ for m in r.matches],
                }
                for r in response.results
            ],
            "total_matches": response.total_matches,
            "took_ms": response.took_ms,
            "offset": response.offset,
            "limit": response.limit,
        })
        
        try:
            self._conn.execute("""
                INSERT OR REPLACE INTO query_cache 
                (query_hash, query_text, results_json, created_at, expires_at, hit_count, last_accessed)
                VALUES (?, ?, ?, ?, ?, 1, ?)
            """, (query_hash, options.query, results_json, now, now + self.cache_ttl, now))
            
            # 清理过期缓存
            self._conn.execute("DELETE FROM query_cache WHERE expires_at < ?", (now,))
            
            # 限制缓存大小
            cursor = self._conn.execute("SELECT COUNT(*) FROM query_cache")
            count = cursor.fetchone()[0]
            if count > CACHE_MAX_SIZE:
                self._conn.execute("""
                    DELETE FROM query_cache 
                    WHERE query_hash IN (
                        SELECT query_hash FROM query_cache 
                        ORDER BY hit_count ASC, last_accessed ASC 
                        LIMIT ?
                    )
                """, (count - CACHE_MAX_SIZE,))
        except sqlite3.Error as e:
            logger.debug("Failed to cache search results (老 schema 无 query_cache 表): %s", e)
    
    def _compute_query_hash(self, options: SearchOptions) -> str:
        """计算查询哈希"""
        key = f"{options.query}:{options.session_ids}:{options.offset}:{options.limit}"
        return hashlib.sha256(key.encode()).hexdigest()
    
    def _record_search(self, query: str, result_count: int, took_ms: float) -> None:
        """记录搜索历史"""
        now = datetime.now().timestamp()
        normalized = query.lower().strip()
        
        try:
            self._conn.execute("""
                INSERT INTO search_history (query, query_normalized, result_count, took_ms, searched_at)
                VALUES (?, ?, ?, ?, ?)
            """, (query, normalized, result_count, took_ms, now))
        except sqlite3.Error as e:
            logger.debug("Failed to record search history (老 schema 无 search_history 表): %s", e)
    
    def rebuild_index(self) -> None:
        """重建FTS5索引"""
        logger.info("Rebuilding FTS5 index...")
        
        # 清空FTS5表（W2：trigram 影子表一并清）
        self._conn.execute("DELETE FROM messages_fts")
        try:
            self._conn.execute("DELETE FROM messages_fts_trigram")
        except sqlite3.OperationalError:
            pass
        
        # 收集所有消息进行重新索引
        cursor = self._conn.execute("""
            SELECT id, content FROM messages ORDER BY id
        """)
        
        # 重新索引
        for row in cursor.fetchall():
            msg_id, content = row
            if content:
                self._conn.execute("""
                    INSERT INTO messages_fts(rowid, content) VALUES (?, ?)
                """, (msg_id, content))
                # W2：trigram 影子表同步重建
                self._insert_trigram_row(msg_id, content)
        
        logger.info("FTS5 index rebuild complete")
    
    def optimize_index(self) -> None:
        """优化FTS5索引"""
        self._conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('optimize')")
    
    def get_stats(self) -> dict[str, Any]:
        """获取索引统计"""
        stats = {}
        
        # 会话数
        cursor = self._conn.execute("SELECT COUNT(*) FROM sessions")
        stats["session_count"] = cursor.fetchone()[0]
        
        # 消息数
        cursor = self._conn.execute("SELECT COUNT(*) FROM messages")
        stats["message_count"] = cursor.fetchone()[0]
        
        # 索引大小
        cursor = self._conn.execute("SELECT COUNT(*) FROM messages_fts")
        stats["fts_count"] = cursor.fetchone()[0]
        
        # 缓存命中率
        cursor = self._conn.execute("""
            SELECT SUM(hit_count), COUNT(*) FROM query_cache
        """)
        row = cursor.fetchone()
        stats["cache_hits"] = row[0] or 0
        stats["cache_entries"] = row[1] or 0
        
        # 搜索历史数
        cursor = self._conn.execute("SELECT COUNT(*) FROM search_history")
        stats["search_count"] = cursor.fetchone()[0]
        
        return stats
    
    def close(self) -> None:
        """关闭数据库连接"""
        if self._conn:
            self._conn.close()
            self._conn = None
    
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False


# ============================================================================
# 便捷函数
# ============================================================================

def create_engine(db_path: str | None = None) -> FTS5SearchEngine:
    """创建FTS5搜索引擎实例"""
    return FTS5SearchEngine(db_path=db_path)


def quick_search(
    query: str,
    db_path: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> SearchResponse:
    """快速搜索（便捷函数）"""
    engine = FTS5SearchEngine(db_path=db_path)
    try:
        return engine.search(SearchOptions(query=query, limit=limit))
    finally:
        engine.close()
