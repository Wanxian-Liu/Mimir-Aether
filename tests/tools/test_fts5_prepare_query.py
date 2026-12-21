"""FTS5 MATCH query preparation (hyphen / dotted tokens)."""

from tools.fts5_search.engine import (
    FTS5SearchEngine,
    prepare_fts5_match_query,
    fts_token_needs_quoting,
)


def test_fts_token_needs_quoting_hyphen_and_dot():
    assert fts_token_needs_quoting("IR-20260520")
    assert fts_token_needs_quoting("E-008")
    assert fts_token_needs_quoting("persistent.json")
    assert not fts_token_needs_quoting("JEPA")
    assert not fts_token_needs_quoting("AND")


def test_prepare_query_quotes_hyphenated_id():
    assert prepare_fts5_match_query("IR-20260520") == '"IR-20260520"'


def test_prepare_query_multi_term_hyphen():
    assert prepare_fts5_match_query("E-008 cli shim") == (
        '"E-008" AND cli AND shim'
    )


def test_fts_match_hyphen_query_no_operational_error(tmp_path):
    db_path = tmp_path / "fts.db"
    engine = FTS5SearchEngine(str(db_path))
    try:
        engine._ensure_session("s1", source="test", title="t")
        engine.index_message(
            "s1",
            "user",
            "See IR-20260520 incident checklist",
        )
        prepared = prepare_fts5_match_query("IR-20260520")
        cursor = engine._conn.execute(
            "SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH ?",
            (prepared,),
        )
        assert cursor.fetchone()[0] >= 1
    finally:
        engine.close()


def test_session_search_backend_env(monkeypatch):
    from tools.session_search_tool import get_session_search_backend

    monkeypatch.delenv("SESSION_SEARCH_BACKEND", raising=False)
    assert get_session_search_backend() == "hybrid"
    monkeypatch.setenv("SESSION_SEARCH_BACKEND", "hybrid")
    assert get_session_search_backend() == "hybrid"
    monkeypatch.setenv("SESSION_SEARCH_BACKEND", "FTS5")
    assert get_session_search_backend() == "fts5"
    monkeypatch.setenv("SESSION_SEARCH_BACKEND", "semantic")
    assert get_session_search_backend() == "semantic"
    monkeypatch.setenv("SESSION_SEARCH_BACKEND", "semantic_hybrid")
    assert get_session_search_backend() == "semantic_hybrid"
    monkeypatch.setenv("SESSION_SEARCH_BACKEND", "bogus")
    assert get_session_search_backend() == "hybrid"


def test_legacy_schema_search_does_not_raise(tmp_path):
    """老 schema 库（无 query_cache / search_history / content_hash 列）上
    engine.search() 不得抛错——sessions_search.db 就是这种库。

    2026-12-21 实证：_get_cached 无 try 保护 ⇒ no such table: query_cache
    ⇒ 整条 search() 崩（RC 1）。
    """
    import sqlite3

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE sessions (
            session_id TEXT PRIMARY KEY, source TEXT, started_at REAL,
            ended_at REAL, title TEXT, message_count INTEGER DEFAULT 0
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT,
            content TEXT, tool_name TEXT, timestamp REAL, seq INTEGER
        );
        """
    )
    conn.execute("INSERT INTO sessions (session_id, source) VALUES ('s1','test')")
    conn.execute(
        "INSERT INTO messages (session_id, role, content) VALUES ('s1','user','记忆提纯 test')"
    )
    conn.commit()
    conn.close()

    engine = FTS5SearchEngine(str(db_path))
    try:
        from tools.fts5_search.engine import SearchOptions

        resp = engine.search(SearchOptions(query="记忆提纯", limit=5))
        assert resp is not None
    finally:
        engine.close()
