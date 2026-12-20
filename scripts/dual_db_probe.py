"""双库探针：报告 sessions_search.db 与 fts5_search.db 的体量/行数/最新时间。

用法: ~/src/MimirAether/.venv/bin/python3 scripts/dual_db_probe.py
"""
import os
import sqlite3
import datetime

BASE = os.path.expanduser("~/.mimiraether/data/")


def _ts(v):
    try:
        return datetime.datetime.fromtimestamp(float(v)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(v)


def probe(name, time_col):
    path = BASE + name
    if not os.path.exists(path):
        print(f"{name}: MISSING")
        return
    con = sqlite3.connect(path)
    n_msg = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    n_ses = con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    latest = con.execute(f"SELECT MAX({time_col}) FROM messages").fetchone()[0]
    con.close()
    mb = os.path.getsize(path) // 10**6
    print(f"{name}: {mb}MB messages={n_msg} sessions={n_ses} latest={_ts(latest)}")


if __name__ == "__main__":
    probe("sessions_search.db", "timestamp")
    probe("fts5_search.db", "created_at")
