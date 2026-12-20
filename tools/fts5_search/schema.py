"""
MimirAether FTS5 数据库Schema定义

版本: 1.0.0
日期: 2026-04-20
"""

from __future__ import annotations

# ============================================================================
# SQL Schema 版本号
# ============================================================================

# RS20（§29 Q16 · 2026-09-14）起为 5：新增 (session_id, content_hash) 唯一索引。
SCHEMA_VERSION = 5

# ============================================================================
# 主表Schema
# ============================================================================

SESSIONS_TABLE = """
-- 会话元数据表
-- 存储会话的基本信息
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'cli',
    title TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    message_count INTEGER DEFAULT 0,
    is_archived INTEGER DEFAULT 0,
    metadata TEXT
);
"""

SESSIONS_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_sessions_created ON sessions(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_source ON sessions(source);
CREATE INDEX IF NOT EXISTS idx_sessions_archived ON sessions(is_archived);
"""

MESSAGES_TABLE = """
-- 消息主表
-- 存储所有会话消息
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT,
    content_hash TEXT,
    token_count INTEGER,
    created_at REAL NOT NULL,
    metadata TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
);
"""

MESSAGES_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_role ON messages(role);
CREATE INDEX IF NOT EXISTS idx_messages_hash ON messages(content_hash);
"""

# ============================================================================
# RS20（§29 Q16 · 2026-09-14）：回填幂等的**机制**层 —— (session_id, content_hash)
# 唯一约束。
#
# 背景（取证）：`backfill_sessions` → `index_message` 时 `created_at` 取 `now()`，
# 每次重跑全量重插；09-11 16:08 档2 回填把同一条消息插了 1,213 份。盘上实测
# rows=60,288 / distinct(session_id, content_hash)=54,188 ⇒ 6,100 行同批超额，
# 且 1,771 个重复组的 created_at 跨度全部 ≤2s（同一批插入，非真实重复消息）。
#
# ⚠️ 刻意**不放进 INIT_SCRIPT**：`INIT_SCRIPT` 每次 open 都执行，而历史库若已含
# 重复行，`CREATE UNIQUE INDEX` 会抛 IntegrityError ⇒ 整个引擎初始化打挂
# （session_search 本体不可用）。改由 `FTS5SearchEngine._ensure_unique_index()`
# 尽力创建 + 失败落 `index_status` 留痕（降级可见，非静默）。
# ============================================================================
UNIQUE_INDEX_STATUS_KEY = "uniq_messages_session_hash"

MESSAGES_UNIQUE_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS uniq_messages_session_hash
    ON messages(session_id, content_hash);
"""

# ============================================================================
# FTS5虚拟表Schema
# ============================================================================

# 简化的FTS5配置，不使用外部内容表
FTS5_SCHEMA = """
-- FTS5全文索引虚拟表
-- 直接在FTS5表中存储内容，由FTS5自动管理
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content,
    tokenize='unicode61 remove_diacritics 2',
    prefix='2'
);
"""

# ============================================================================
# W2（2026-12-21）：中文子串检索 —— trigram 分词器 FTS5 表
#
# 背景（B1 实测）：`messages_fts` 用 unicode61 分词器，把**连续中文串当单个
# token** ⇒ `MATCH '记忆提纯'` 命中 0 行（前缀 `记忆提纯*` 也只 8 行，且与
# LIKE 的 103 行不等价）。中文查询因此全部落到 LIKE 全表扫描：141ms / 12 万行。
#
# 修法：加一张 trigram 表的影子索引。trigram 对任意 >=3 字符的子串可索引，
# 中文子串查询 0.2ms（对比 141ms，~700x）。
#
# 代价：索引体积 ~214MB（原库 113MB）。故**不放进 INIT_SCRIPT** —— 由
# `FTS5SearchEngine._ensure_trigram_table()` 按需建（与 UNIQUE_INDEX 同款
# 「尽力创建 + 失败留痕」模式），避免每次 open 都跑建表。
# ============================================================================
TRIGRAM_TABLE_NAME = "messages_fts_trigram"

FTS5_TRIGRAM_SCHEMA = """
-- trigram 分词器 FTS5 表（中文子串检索）
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts_trigram USING fts5(
    content,
    tokenize='trigram'
);
"""

# 中文（CJK）判定：查询含任一 CJK 字符 ⇒ 走 trigram 表
CJK_RANGES = (
    (0x4E00, 0x9FFF),    # CJK Unified Ideographs
    (0x3400, 0x4DBF),    # CJK Extension A
    (0x3040, 0x30FF),    # Hiragana + Katakana
    (0xAC00, 0xD7AF),    # Hangul
    (0xF900, 0xFAFF),    # CJK Compatibility Ideographs
)


def contains_cjk(text: str) -> bool:
    """查询是否含 CJK 字符（决定走 trigram 还是 unicode61 表）。"""
    for ch in text or "":
        cp = ord(ch)
        for lo, hi in CJK_RANGES:
            if lo <= cp <= hi:
                return True
    return False


# ============================================================================
# 搜索历史与缓存Schema
# ============================================================================

SEARCH_HISTORY_TABLE = """
-- 搜索历史表
CREATE TABLE IF NOT EXISTS search_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL,
    query_normalized TEXT NOT NULL,
    result_count INTEGER DEFAULT 0,
    took_ms REAL,
    searched_at REAL NOT NULL,
    session_id TEXT,
    user_id TEXT
);
"""

SEARCH_HISTORY_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_search_history_query ON search_history(query_normalized);
CREATE INDEX IF NOT EXISTS idx_search_history_time ON search_history(searched_at DESC);
"""

QUERY_CACHE_TABLE = """
-- 高频查询缓存表
CREATE TABLE IF NOT EXISTS query_cache (
    query_hash TEXT PRIMARY KEY,
    query_text TEXT NOT NULL,
    results_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    hit_count INTEGER DEFAULT 0,
    last_accessed REAL
);
"""

QUERY_CACHE_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_cache_expires ON query_cache(expires_at);
CREATE INDEX IF NOT EXISTS idx_cache_hits ON query_cache(hit_count DESC);
"""

# ============================================================================
# Schema版本管理
# ============================================================================

INDEX_STATUS_TABLE = """
-- 索引状态跟踪表
CREATE TABLE IF NOT EXISTS index_status (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""

SCHEMA_VERSION_TABLE = """
-- Schema版本记录表
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at REAL NOT NULL,
    description TEXT
);
"""

# ============================================================================
# 完整初始化脚本
# ============================================================================

INIT_SCRIPT = f"""
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA cache_size=10000;
PRAGMA temp_store=MEMORY;

{SESSIONS_TABLE}
{SESSIONS_INDEXES}
{MESSAGES_TABLE}
{MESSAGES_INDEXES}
{SEARCH_HISTORY_TABLE}
{SEARCH_HISTORY_INDEXES}
{QUERY_CACHE_TABLE}
{QUERY_CACHE_INDEXES}
{INDEX_STATUS_TABLE}
{SCHEMA_VERSION_TABLE}

INSERT OR REPLACE INTO schema_version (version, applied_at, description)
VALUES ({SCHEMA_VERSION}, unixepoch(), 'FTS5 cross-session search schema');
"""

# ============================================================================
# 触发器定义（用于自动同步FTS5）
# 注意：当前实现不使用触发器，采用手动索引方式
# ============================================================================

TRIGGERS = {}

# ============================================================================
# 重建索引脚本
# ============================================================================

REBUILD_SCRIPT = """
INSERT INTO messages_fts(messages_fts) VALUES('rebuild');
"""

# ============================================================================
# 优化索引脚本
# ============================================================================

OPTIMIZE_SCRIPT = """
INSERT INTO messages_fts(messages_fts) VALUES('optimize');
"""
