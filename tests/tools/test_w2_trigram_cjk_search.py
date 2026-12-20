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
