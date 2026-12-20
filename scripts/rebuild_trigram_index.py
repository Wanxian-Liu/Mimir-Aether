"""W2：重建 messages_fts_trigram 影子索引（中文子串检索）。

背景：unicode61 把连续中文串当单个 token ⇒ 中文子串查询命中 0，只能落 LIKE
全表扫描（141ms / 12 万行）。trigram 分词器让中文子串走索引（0.2ms）。

用法：
    ~/src/MimirAether/.venv/bin/python3 scripts/rebuild_trigram_index.py
    ~/src/MimirAether/.venv/bin/python3 scripts/rebuild_trigram_index.py --db <path>
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path


def default_db() -> Path:
    import os
    home = os.environ.get("MIMIR_AETHER_HOME") or str(Path.home() / ".mimiraether")
    return Path(home) / "data" / "sessions_search.db"


def rebuild(db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts_trigram "
            "USING fts5(content, tokenize='trigram')"
        )
        conn.execute("DELETE FROM messages_fts_trigram")
        conn.commit()

        rows = conn.execute(
            "SELECT id, content FROM messages WHERE content IS NOT NULL"
        ).fetchall()
        t0 = time.time()
        conn.executemany(
            "INSERT INTO messages_fts_trigram(rowid, content) VALUES (?, ?)",
            [(r[0], r[1]) for r in rows],
        )
        conn.commit()
        dt = time.time() - t0
        n = conn.execute("SELECT COUNT(*) FROM messages_fts_trigram").fetchone()[0]
        print(f"trigram rows={n} source_rows={len(rows)} took={dt:.2f}s")
        return 0 if n == len(rows) else 1
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    db = Path(args.db) if args.db else default_db()
    if not db.exists():
        print(f"db not found: {db}", file=sys.stderr)
        return 2
    print(f"db={db} size={db.stat().st_size}")
    return rebuild(db)


if __name__ == "__main__":
    raise SystemExit(main())
