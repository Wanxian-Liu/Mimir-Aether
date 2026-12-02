#!/usr/bin/env python3
"""export_mimir_trajectory.py — Mimir 侧轨迹导出接口（T3 约定 · 2026-08-26）

给评分器（trajectory_jsonl.py --source trajectory）一个稳定可 grep 的轨迹接口。
真源：~/.mimiraether/data/sessions/sessions.db 的 tool_calls 表（session_tracker.py 每轮写入）。
等价 OpenClaw/Loki 的 sqlite transcript_events 表；Mimir 侧表名为 tool_calls。

用法：
  # 全量导出（JSONL 到 stdout）
  python3 export_mimir_trajectory.py
  # 时间窗 + 工具过滤（ISO 8601，UTC）
  python3 export_mimir_trajectory.py --since 2026-08-01T00:00:00Z --until 2026-08-26T00:00:00Z --tool search_files
  # 按状态过滤 + 输出到文件
  python3 export_mimir_trajectory.py --status error --out /tmp/mimir_traj_errors.jsonl
  # 按 session_id 过滤
  python3 export_mimir_trajectory.py --session 6874ce8a20ecc911

输出行格式（每行一个 JSON 对象，对齐 T1 约定 [{ts, tool, args_summary}] 的扩展）：
  {"ts": "<ISO8601 UTC>", "tool": "<tool_name>", "status": "ok|error",
   "args_summary": "<空串——表无参数列，见下>", "duration_ms": <float>,
   "error_msg": "<仅 error 时有>", "session_id": "<16hex>"}

字段约定：
  ts           : 事件时间戳。格式 ISO 8601 UTC 带时区，如 2026-08-26T04:37:39.823923+00:00。
                 字典序 == 时间序（同格式同偏移），可直接字符串比较做时间窗过滤。
  tool         : 工具名（terminal/read_file/search_files/execute_code/patch/...）。
  status       : ok | error（表内实测 37355 ok / 1823 error）。
  args_summary : 恒为空串——session_tracker 未落参数列（设计如此，仅记名+成败+耗时）。
                 如需参数级轨迹，需扩展 session_tracker.py 加 args 列（列为未来项，不在 T3 范围）。
  duration_ms  : 工具执行耗时（毫秒，float）。
  error_msg    : 失败时的错误/异常摘要（status=ok 时为空串）。
  session_id   : 会话标识（16 位 hex，agent.log 方括号内同款）。

过滤键（--since/--until/--tool/--status/--session）均对应 tool_calls 表列，
SQL 为参数化查询，只读打开（mode=ro，G5 同款约束，绝不写库）。

退出码：0 正常；2 参数错误。
"""
import argparse
import json
import os
import sqlite3
import sys

DEFAULT_DB = os.path.expanduser("~/.mimiraether/data/sessions/sessions.db")


def main() -> int:
    ap = argparse.ArgumentParser(description="Mimir 轨迹导出（tool_calls 表只读）")
    ap.add_argument("--db", default=DEFAULT_DB, help="sqlite 路径（默认 %(default)s）")
    ap.add_argument("--since", default=None, help="起始时间（ISO 8601 UTC，含）")
    ap.add_argument("--until", default=None, help="结束时间（ISO 8601 UTC，含）")
    ap.add_argument("--tool", default=None, help="工具名精确过滤")
    ap.add_argument("--status", default=None, choices=["ok", "error"], help="状态过滤")
    ap.add_argument("--session", default=None, help="session_id 精确过滤")
    ap.add_argument("--limit", type=int, default=None, help="行数上限")
    ap.add_argument("--out", default=None, help="输出文件（默认 stdout）")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"FATAL: db not found: {args.db}", file=sys.stderr)
        return 2

    where, params = [], []
    if args.since:
        where.append("recorded_at >= ?")
        params.append(args.since)
    if args.until:
        where.append("recorded_at <= ?")
        params.append(args.until)
    if args.tool:
        where.append("tool_name = ?")
        params.append(args.tool)
    if args.status:
        where.append("status = ?")
        params.append(args.status)
    if args.session:
        where.append("session_id = ?")
        params.append(args.session)
    sql = "SELECT session_id, tool_name, status, duration_ms, error_msg, recorded_at FROM tool_calls"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY recorded_at ASC"
    if args.limit:
        sql += f" LIMIT {int(args.limit)}"

    try:
        con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
        rows = con.execute(sql, params).fetchall()
        con.close()
    except sqlite3.Error as e:
        print(f"FATAL: sqlite error: {e}", file=sys.stderr)
        return 2

    out = open(args.out, "w") if args.out else sys.stdout
    try:
        for sid, tool, status, dur, err, ts in rows:
            rec = {
                "ts": ts,
                "tool": tool,
                "status": status,
                "args_summary": "",
                "duration_ms": dur,
                "error_msg": err or "",
                "session_id": sid,
            }
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
    finally:
        if args.out:
            out.close()

    print(f"# exported {len(rows)} trajectory events -> "
          f"{args.out if args.out else 'stdout'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
