"""G3 双证对拍器 · 正负控（scripts/metrics_g3_reconcile.py）。

正控: 两源一致的合成 run 必须报 不一致=0、pairs/consistent 计对。
负控: 篡改 run_health 副本一行（content_len 改 0 但保留 content_len_source）必须报出
      不一致 1 条（run id · 字段 · 两源值），CLI rc=1。
边界: 未对齐（缺轨迹 / 时刻差 >2s）单列计数，**不计入不一致**。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import metrics_g3_reconcile as g3  # noqa: E402

SCRIPT = ROOT / "scripts" / "metrics_g3_reconcile.py"


def _local_naive(dt_utc):
    return dt_utc.astimezone(datetime.now().astimezone().tzinfo).replace(tzinfo=None)


def _spec(rid, *, exit_reason="natural", content_len=50, source="final_content",
          end=None, ts_shift=0.0, wrote_tool=True, summary="done", make_traj=True,
          traj_exit=None, traj_summary=None):
    end = end or datetime(2026, 12, 25, 10, 0, 0, tzinfo=timezone.utc)
    return {
        "rid": rid, "exit_reason": exit_reason, "content_len": content_len, "source": source,
        "end": end, "ts_shift": ts_shift, "wrote_tool": wrote_tool, "summary": summary,
        "make_traj": make_traj, "traj_exit": exit_reason if traj_exit is None else traj_exit,
        "traj_summary": summary if traj_summary is None else traj_summary,
    }


def _make_tree(tmp_path, specs):
    home = tmp_path / "home"
    (home / "logs").mkdir(parents=True, exist_ok=True)
    traj = home / "data" / "trajectories"
    rh = home / "logs" / "run_health.jsonl"
    lines = []
    for s in specs:
        end = s["end"]
        ts_local = _local_naive(end + timedelta(seconds=s["ts_shift"]))
        lines.append(json.dumps({
            "ts": ts_local.isoformat(timespec="seconds"),
            "date": ts_local.date().isoformat(),
            "exit_reason": s["exit_reason"],
            "turns_used": 3, "max_turns": 90,
            "task_id": s["rid"], "session_id": "sess-" + s["rid"],
            "content_len": s["content_len"], "content_len_source": s["source"],
        }, ensure_ascii=False))
        if s["make_traj"]:
            d = traj / end.date().isoformat()
            d.mkdir(parents=True, exist_ok=True)
            rows = [json.dumps({"type": "session_start", "session_id": s["rid"],
                                "start_time": (end - timedelta(seconds=60)).isoformat(),
                                "trace_id": "run_" + s["rid"]}, ensure_ascii=False)]
            if s["wrote_tool"]:
                rows.append(json.dumps({"type": "tool_call", "step": 1, "tool_name": "write_file",
                                        "arguments": {"raw_args": "{}"}}, ensure_ascii=False))
            rows.append(json.dumps({
                "type": "session_end", "session_id": s["rid"], "total_steps": 5,
                "duration_seconds": 60.0, "end_time": end.isoformat(),
                "exit_reason": s["traj_exit"],
                "final_response_summary": s["traj_summary"],
            }, ensure_ascii=False))
            (d / f"{s['rid']}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    rh.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rh, traj


def _cli(rh, traj):
    env = dict(os.environ)
    env["HOME"] = env.get("HOME") or os.path.expanduser("~")
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--run-health", str(rh), "--traj-dir", str(traj), "--json-only"],
        capture_output=True, text=True, env=env, cwd=str(ROOT),
    )


def test_good_pairs_zero_mismatch(tmp_path):
    rh, traj = _make_tree(tmp_path, [_spec("aaaa0001"), _spec("aaaa0002", end=datetime(2026, 12, 25, 11, 0, tzinfo=timezone.utc))])
    d = g3.reconcile(rh, traj)
    assert d["pairs_compared"] == 2
    assert d["consistent"] == 2
    assert d["mismatch_count"] == 0 and d["mismatch_runs"] == 0
    assert d["fields"]["exit_reason"] == {"compared": 2, "mismatch": 0}
    assert d["fields"]["has_written"]["compared"] == 2
    assert d["fields"]["has_written"]["mismatch"] == 0
    assert d["fields"]["end_time"]["compared"] == 2
    assert d["rc"] == 0
    assert not any(d["unaligned"]["counts"].values())


def test_cli_json_only_rc0_on_good_fixture(tmp_path):
    rh, traj = _make_tree(tmp_path, [_spec("bbbb0001")])
    r = _cli(rh, traj)
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout.strip().splitlines()[-1])
    assert d["mismatch_count"] == 0 and d["pairs_compared"] == 1


def test_negative_control_tampered_run_health_reports_one_mismatch(tmp_path):
    """负控（令要求）: 篡改 run_health 副本一行 ⇒ 必须报出不一致 1 条。"""
    rh, traj = _make_tree(tmp_path, [_spec("cccc0001", content_len=50), _spec("cccc0002")])
    rows = [json.loads(x) for x in rh.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert rows[0]["task_id"] == "cccc0001"
    rows[0]["content_len"] = 0  # 篡改：保留 content_len_source=final_content
    rh.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    d = g3.reconcile(rh, traj)
    assert d["mismatch_count"] == 1, d["mismatches"]
    assert d["mismatch_runs"] == 1
    m = d["mismatches"][0]
    assert m["run_id"] == "cccc0001"
    assert m["field"] == "has_written"
    assert m["run_health"] is False and m["trajectory"] is True
    assert d["consistent"] == 1
    assert d["rc"] == 1

    r = _cli(rh, traj)
    assert r.returncode == 1
    d2 = json.loads(r.stdout.strip().splitlines()[-1])
    assert d2["mismatch_count"] == 1


def test_negative_control_tampered_exit_reason_flags_exit_and_completed(tmp_path):
    rh, traj = _make_tree(tmp_path, [_spec("dddd0001", exit_reason="natural", content_len=50)])
    rows = [json.loads(x) for x in rh.read_text(encoding="utf-8").splitlines() if x.strip()]
    rows[0]["exit_reason"] = "max_turns"
    rh.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    d = g3.reconcile(rh, traj)
    assert d["mismatch_count"] == 2  # exit_reason + completed（同源派生）
    assert d["mismatch_runs"] == 1
    assert {m["field"] for m in d["mismatches"]} == {"exit_reason", "completed"}
    assert d["rc"] == 1


def test_missing_trajectory_is_unaligned_not_mismatch(tmp_path):
    rh, traj = _make_tree(tmp_path, [_spec("eeee0001"), _spec("eeee0002", make_traj=False)])
    d = g3.reconcile(rh, traj)
    assert d["pairs_compared"] == 1
    assert d["mismatch_count"] == 0
    assert d["unaligned"]["counts"].get("no_trajectory") == 1
    assert d["rc"] == 0


def test_time_gap_beyond_tolerance_is_unaligned_not_mismatch(tmp_path):
    rh, traj = _make_tree(tmp_path, [_spec("ffff0001", ts_shift=5.0)])
    d = g3.reconcile(rh, traj)
    assert d["pairs_compared"] == 0
    assert d["mismatch_count"] == 0
    assert d["unaligned"]["counts"].get("time_gap_gt_tolerance") == 1
    assert d["unaligned"]["samples"]["time_gap_gt_tolerance"][0]["run_id"] == "ffff0001"


def test_start_time_unjudgeable_reported(tmp_path):
    rh, traj = _make_tree(tmp_path, [_spec("99990001")])
    d = g3.reconcile(rh, traj)
    assert d["fields"]["start_time"]["unjudgeable"] == 1
    assert d["fields"]["start_time"]["compared"] == 0
