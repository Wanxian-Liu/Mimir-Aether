"""W2 回归：中文子串检索走 trigram 影子表（不再落 LIKE 全表扫描）。

背景（B1 实测）：messages_fts 用 unicode61 分词器，把连续中文串当单个 token
⇒ `MATCH '记忆提纯'` 命中 0 行 ⇒ 中文查询全部降级 LIKE（141ms / 12 万行）。
修法：trigram 影子表 + 按 CJK 分流。

两向（§9 档位 ④）：
  正控 —— 中文子串能命中（trigram 命中数 > 0）
  负控 —— 英文查询不走 trigram（contains_cjk 为 False）
"""
from __future__ import annotations

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def _engine(db_path):
    from tools.fts5_search.engine import FTS5SearchEngine
    return FTS5SearchEngine(db_path=db_path)


def test_contains_cjk_detects_chinese():
    """正控：中文查询被判定为 CJK。"""
    from tools.fts5_search.schema import contains_cjk

    assert contains_cjk("记忆提纯") is True
    assert contains_cjk("空跑闸门") is True


def test_contains_cjk_rejects_english():
    """负控：英文查询不被判定为 CJK（走原 unicode61 表）。"""
    from tools.fts5_search.schema import contains_cjk

    assert contains_cjk("memory") is False
    assert contains_cjk("session_search") is False


def test_trigram_table_created_on_init():
    """trigram 影子表在引擎初始化时按需建立。"""
    from tools.fts5_search.schema import TRIGRAM_TABLE_NAME

    with tempfile.TemporaryDirectory() as d:
        eng = _engine(os.path.join(d, "t.db"))
        try:
            row = eng._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (TRIGRAM_TABLE_NAME,),
            ).fetchone()
            assert row is not None
            assert eng._trigram_available() is True
        finally:
            eng.close()


def test_cjk_substring_search_hits_trigram():
    """正控：中文子串查询能命中（unicode61 下命中 0）。"""
    from tools.fts5_search.engine import SearchOptions

    with tempfile.TemporaryDirectory() as d:
        eng = _engine(os.path.join(d, "t.db"))
        try:
            eng.index_batch([
                {"session_id": "s1", "role": "user", "content": "今天做了记忆提纯，从 7948 降到 6000"},
                {"session_id": "s1", "role": "assistant", "content": "好的，记忆提纯已完成"},
                {"session_id": "s2", "role": "user", "content": "unrelated english content"},
            ])
            resp = eng.search(SearchOptions(query="记忆提纯", limit=10, use_cache=False))
            assert resp.total_matches >= 1
            assert any(res.session_id == "s1" for res in resp.results)
        finally:
            eng.close()


def test_trigram_syncs_on_index_write():
    """写入路径同步更新 trigram 表（不留下 stale）。"""
    from tools.fts5_search.schema import TRIGRAM_TABLE_NAME

    with tempfile.TemporaryDirectory() as d:
        eng = _engine(os.path.join(d, "t.db"))
        try:
            eng.index_batch([
                {"session_id": "s1", "role": "user", "content": "记忆提纯测试一"},
                {"session_id": "s1", "role": "user", "content": "记忆提纯测试二"},
            ])
            n_tri = eng._conn.execute(
                f"SELECT COUNT(*) FROM {TRIGRAM_TABLE_NAME}"
            ).fetchone()[0]
            n_msg = eng._conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            assert n_tri == n_msg == 2
        finally:
            eng.close()


def test_legacy_schema_detected_and_searchable():
    """老 schema 库（sessions_search.db 形态）能开、能查 —— 旧实现必然抛错。"""
    import sqlite3

    from tools.fts5_search.engine import SearchOptions

    with tempfile.TemporaryDirectory() as d:
        db = os.path.join(d, "legacy.db")
        conn = sqlite3.connect(db)
        conn.executescript("""
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, source TEXT, started_at REAL,
                ended_at REAL, title TEXT, message_count INTEGER DEFAULT 0
            );
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,
                role TEXT, content TEXT, tool_name TEXT, timestamp REAL, seq INTEGER
            );
            INSERT INTO sessions VALUES ('s1','cli',1.0,NULL,'t',1);
            INSERT INTO messages (session_id,role,content,timestamp,seq)
                VALUES ('s1','user','记忆提纯老库测试',1.0,1);
        """)
        conn.commit()
        conn.close()

        eng = _engine(db)
        try:
            assert eng._is_legacy_schema() is True
            resp = eng.search(SearchOptions(query="记忆提纯", limit=10, use_cache=False))
            assert resp.total_matches >= 1
        finally:
            eng.close()

# ---------------------------------------------------------------------------
# H5-②（2026-12-22）：老 schema 兼容 —— sessions 无 started_at，
# messages 无 tool_name / timestamp。SessionSearchDB.search 必须按实际列名兜底。
# ---------------------------------------------------------------------------

def test_session_search_db_legacy_schema_no_started_at(tmp_path):
    """老 schema（fts5_search.db 形态）不再抛 no such column: s.started_at。"""
    import sqlite3
    from tools.session_search_tool import SessionSearchDB

    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE sessions (session_id TEXT PRIMARY KEY, source TEXT, title TEXT,
          created_at REAL, updated_at REAL, message_count INTEGER,
          is_archived INTEGER, metadata TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,
          role TEXT, content TEXT, content_hash TEXT, token_count INTEGER,
          created_at REAL, metadata TEXT);
        INSERT INTO sessions VALUES ('s1','cli','t',1700000000,1700000000,1,0,NULL);
        INSERT INTO messages (session_id,role,content,created_at)
          VALUES ('s1','user','记忆提纯 测试',1700000000);
        """
    )
    conn.commit()
    conn.close()

    rows = SessionSearchDB(str(db)).search("记忆提纯", limit=5, session_limit=3)
    assert len(rows) == 1
    assert rows[0]["session_id"] == "s1"


def test_session_search_db_modern_schema_still_works(tmp_path):
    """正控：现代 schema（有 started_at / tool_name / timestamp）行为不变。"""
    import sqlite3
    from tools.session_search_tool import SessionSearchDB

    db = tmp_path / "modern.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE sessions (session_id TEXT PRIMARY KEY, source TEXT,
          started_at REAL, ended_at REAL, title TEXT, message_count INTEGER);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,
          role TEXT, content TEXT, tool_name TEXT, timestamp REAL, seq INTEGER);
        INSERT INTO sessions VALUES ('s2','cli',1700000000,1700000000,'t',1);
        INSERT INTO messages (session_id,role,content,tool_name,timestamp,seq)
          VALUES ('s2','user','记忆提纯 测试',NULL,1700000000,1);
        """
    )
    conn.commit()
    conn.close()

    rows = SessionSearchDB(str(db)).search("记忆提纯", limit=5, session_limit=3)
    assert len(rows) == 1
    assert rows[0]["session_id"] == "s2"


# ============================================================================
# 2026-12-24：H5 收口时发现的两个真 bug（英文 0 命中 / 2 字中文 0 命中）
# ============================================================================

def _make_engine_db(tmp_path, rows):
    """造一个带 trigram 表的最小库（unicode61 表留空，复现 12-22 切换后的形态）。"""
    import sqlite3
    db = tmp_path / "h5.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE sessions (session_id TEXT PRIMARY KEY, source TEXT,
          started_at REAL, ended_at REAL, title TEXT, message_count INTEGER);
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,
          role TEXT, content TEXT, tool_name TEXT, timestamp REAL, seq INTEGER);
        CREATE VIRTUAL TABLE messages_fts USING fts5(content, tokenize='unicode61');
        CREATE VIRTUAL TABLE messages_fts_trigram USING fts5(content, tokenize='trigram');
        INSERT INTO sessions VALUES ('s1','cli',1700000000,1700000000,'t',3);
        """
    )
    for i, txt in enumerate(rows, start=1):
        conn.execute(
            "INSERT INTO messages (session_id,role,content,timestamp,seq) VALUES (?,?,?,?,?)",
            ("s1", "user", txt, 1700000000 + i, i),
        )
        conn.execute("INSERT INTO messages_fts_trigram(rowid, content) VALUES (?,?)", (i, txt))
    conn.commit()
    conn.close()
    return db


def test_non_cjk_query_uses_trigram_not_empty_unicode61(tmp_path):
    """bug A 正控：unicode61 表空、trigram 有数据 ⇒ 英文查询必须命中。

    修前 engine.py:802 硬编码 table="messages_fts"，只有 CJK 才切 trigram
    ⇒ 'memory' 恒返回 0（实测活体库 0 vs 10323）。
    """
    from tools.fts5_search.engine import FTS5SearchEngine, SearchOptions

    db = _make_engine_db(tmp_path, ["memory leak in gateway", "config loader fix"])
    eng = FTS5SearchEngine(str(db))
    resp = eng.search(SearchOptions(query="memory", limit=5))
    assert resp.total_matches >= 1, "英文查询走空 unicode61 表 -> 0 命中（bug A 回归）"


def test_two_char_cjk_query_falls_back_to_like(tmp_path):
    """bug B 正控：trigram 要求 >=3 字符 ⇒ 2 字中文必须回退 LIKE 而非静默 0。

    修前 '记忆' 走 trigram 恒 0（实测 LIKE 有 9171 命中）。
    """
    from tools.fts5_search.engine import FTS5SearchEngine, SearchOptions

    db = _make_engine_db(tmp_path, ["记忆提纯 方案", "会话记忆 归档"])
    eng = FTS5SearchEngine(str(db))
    resp = eng.search(SearchOptions(query="记忆", limit=5))
    assert resp.total_matches >= 1, "2 字中文走 trigram 恒 0 且无兜底（bug B 回归）"


def test_three_char_cjk_query_still_uses_trigram(tmp_path):
    """负控：>=3 字中文仍走 trigram（不能被 LIKE 兜底抢走）。"""
    from tools.fts5_search.engine import FTS5SearchEngine, SearchOptions

    db = _make_engine_db(tmp_path, ["记忆提纯 方案", "无关内容"])
    eng = FTS5SearchEngine(str(db))
    resp = eng.search(SearchOptions(query="记忆提纯", limit=5))
    assert resp.total_matches >= 1
