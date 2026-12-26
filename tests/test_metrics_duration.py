"""G1 duration_ms 读侧正控 / 负控 + 写路径异常退出兜底（阶段 2d）。

正控：构造一行带 duration_ms>0 的 run_health 副本 ⇒ 必须进延迟分位（n/D/p50 取该值）。
负控三例：
  ② duration_ms=0 行 ⇒ 必须被拒（n=0）并计 zero_duration_n；status 不得为 ok
  ③ 缺键旧行（无 duration_ms 键）⇒ 必须计 unjudgeable，落「无法判定」
  ④ 异常退出（exception）⇒ ensure_exit_recorded 仍必须落行（exit_reason=exception:<类型>，
     duration_ms/has_written 齐）；已落行不重复；start 行（duration_ms 待定=null）落 start 账。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load_mod(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _mk_home(tmp_path, rows):
    home = tmp_path / "home"
    (home / "logs").mkdir(parents=True, exist_ok=True)
    (home / "data" / "ops").mkdir(parents=True, exist_ok=True)
    (home / "data" / "trajectories" / "2026-12-25").mkdir(parents=True, exist_ok=True)
    (home / "logs" / "run_health.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    (home / "logs" / "agent.log").write_text("", encoding="utf-8")
    return home


def _row(day="2026-12-25", tid="t_ok", **kw):
    rec = {"ts": day + "T10:00:00", "date": day, "exit_reason": "natural", "turns_used": 3,
           "max_turns": 90, "task_id": tid, "session_id": "s1", "content_len": 10,
           "content_len_source": "final_content", "has_written": True}
    rec.update(kw)
    return rec


def _readout(home, monkeypatch):
    mr = _load_mod("metrics_readout_g1", "metrics_readout.py")
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(home))
    rh = [json.loads(x) for x in (home / "logs" / "run_health.jsonl").read_text(encoding="utf-8").splitlines() if x]
    monkeypatch.setattr(mr, "RUN_HEALTH", home / "logs" / "run_health.jsonl")
    monkeypatch.setattr(mr, "TRAJ_DIR", home / "data" / "trajectories")
    monkeypatch.setattr(mr, "AGENT_LOG", home / "logs" / "agent.log")
    monkeypatch.setattr(mr, "load_run_health", lambda path=None: rh)
    return mr.readout(target_date="2026-12-25")


# ───────────────── 正控：duration_ms>0 行入分位 ─────────────────

def test_positive_duration_ms_row_enters_percentile(tmp_path, monkeypatch):
    home = _mk_home(tmp_path, [_row("2026-12-25", "t_ok", duration_ms=12345)])
    d = _readout(home, monkeypatch)
    w = d["latency_ms"]["windows"]["today"]
    assert w["source"] == "run_health.duration_ms"
    assert w["status"] == "ok"
    assert w["n"] == 1 and w["D"] == 1
    assert w["p50_ms"] == 12345.0 and w["p95_ms"] == 12345.0
    assert w["zero_duration_n"] == 0 and w["unjudgeable_n"] == 0
    assert d["latency_ms"]["status"] == "ok"


# ───────────────── 负控①：=0 行被拒并计数 ─────────────────

def test_negative_zero_duration_row_rejected_and_counted(tmp_path, monkeypatch):
    home = _mk_home(tmp_path, [_row("2026-12-25", "t_zero", duration_ms=0)])
    w = _readout(home, monkeypatch)["latency_ms"]["windows"]["today"]
    assert w["n"] == 0 and w["p50_ms"] is None
    assert w["zero_duration_n"] == 1
    assert w["source"] == "run_health.duration_ms"
    assert w["status"] != "ok"


def test_negative_zero_row_poisons_ok_even_with_good_rows(tmp_path, monkeypatch):
    """=0 计数必须为 0 才算 ok：好行 + 零值行 ⇒ 分位只含好行，但 status 不得 ok。"""
    rows = [_row("2026-12-25", "t_ok", duration_ms=5000),
            _row("2026-12-25", "t_z", session_id="s2", duration_ms=0)]
    w = _readout(_mk_home(tmp_path, rows), monkeypatch)["latency_ms"]["windows"]["today"]
    assert w["n"] == 1 and w["p50_ms"] == 5000.0
    assert w["zero_duration_n"] == 1 and w["status"] != "ok"


# ───────────────── 负控②：缺键旧行 ⇒ 无法判定 ─────────────────

def test_negative_missing_duration_key_counts_unjudgeable(tmp_path, monkeypatch):
    legacy = _row("2026-12-25", "t_legacy")
    legacy.pop("duration_ms", None)          # 缺键旧行
    w = _readout(_mk_home(tmp_path, [legacy]), monkeypatch)["latency_ms"]["windows"]["today"]
    assert w["unjudgeable_n"] == 1
    assert w["n"] == 0 and w["p50_ms"] is None
    assert w["status"] == "无法判定"
    assert w["source"] == "trajectory_fallback"   # 窗口无新行 ⇒ 显式回落旧轨迹口径（不冒充新口径）


# ───────────────── 负控③：异常退出仍须有行（写路径） ─────────────────

def test_negative_abnormal_exit_still_writes_row(tmp_path, monkeypatch):
    from agent import run_health as rh

    monkeypatch.setattr(rh, "_home", lambda: tmp_path / "rhhome")
    for name in ("MIMIR_RUN_HEALTH", "MIMIR_RUN_HEALTH_EMPTY_THRESHOLD",
                 "MIMIR_RUN_HEALTH_MAXTURNS_THRESHOLD", "MIMIR_RUN_HEALTH_TOTAL_THRESHOLD"):
        monkeypatch.delenv(name, raising=False)

    # run 开始行（duration_ms 待定=null）落 start 账
    s = rh.record_run_start(task_id="t_exc", session_id="s9", max_turns=90)
    assert s.get("enabled") is True
    starts = [json.loads(x) for x in (tmp_path / "rhhome" / "logs" / "run_health_start.jsonl")
              .read_text(encoding="utf-8").splitlines() if x]
    assert len(starts) == 1
    assert starts[0]["phase"] == "start" and starts[0]["duration_ms"] is None
    assert starts[0]["task_id"] == "t_exc"

    # 异常退出（finally 兜底）：主收尾路径没落行 ⇒ 必须补一行
    r = rh.ensure_exit_recorded(False, RuntimeError("boom"), task_id="t_exc", session_id="s9",
                                turns_used=7, duration_ms=4321, has_written=False)
    assert r.get("enabled") is True
    ledger = tmp_path / "rhhome" / "logs" / "run_health.jsonl"
    rows = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x]
    assert len(rows) == 1
    assert rows[0]["exit_reason"] == "exception:RuntimeError"
    assert rows[0]["duration_ms"] == 4321
    assert rows[0]["turns_used"] == 7 and rows[0]["has_written"] is False

    # 已落行（recorded=True）⇒ 不重复落行
    r2 = rh.ensure_exit_recorded(True, None, task_id="t_exc", duration_ms=1)
    assert r2.get("skipped") == "already_recorded"
    rows2 = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x]
    assert len(rows2) == 1
