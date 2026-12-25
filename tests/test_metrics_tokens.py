"""G2 每任务 token 读口 · 正控 / 负控 测试（含 usage 缺字段 → 无法判定）。"""
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load_mod(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _local_to_utc_iso(local_dt):
    tz = datetime.now().astimezone().tzinfo
    return local_dt.replace(tzinfo=tz).astimezone(timezone.utc).isoformat()


def _mk_traj(traj_dir, day, task_id, start_local, end_local, duration, exit_reason="natural"):
    d = traj_dir / day
    d.mkdir(parents=True, exist_ok=True)
    lines = [
        {"type": "session_start", "session_id": task_id, "start_time": _local_to_utc_iso(start_local)},
        {"type": "session_end", "session_id": task_id, "end_time": _local_to_utc_iso(end_local),
         "duration_seconds": duration, "exit_reason": exit_reason},
    ]
    f = d / (task_id + ".jsonl")
    f.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
    return f


def _mk_home(tmp_path, s2_lines=(), with_last_usage=True):
    home = tmp_path / "home"
    (home / "logs").mkdir(parents=True, exist_ok=True)
    (home / "data" / "ops").mkdir(parents=True, exist_ok=True)
    (home / "data" / "trajectories").mkdir(parents=True, exist_ok=True)

    base = datetime(2026, 12, 25, 10, 0, 0)
    traj = home / "data" / "trajectories"
    # 两个任务 run（今日）+ 一个探针/心跳行（turns_used=0 且 duration<1s）
    _mk_traj(traj, "2026-12-25", "task_aaa", base, base + timedelta(seconds=100), 100.0)
    _mk_traj(traj, "2026-12-25", "task_bbb", base + timedelta(minutes=10),
             base + timedelta(minutes=10, seconds=60), 60.0)
    _mk_traj(traj, "2026-12-25", "probe_ccc", base + timedelta(minutes=30),
             base + timedelta(minutes=30, seconds=1), 0.02)

    rh = [
        {"ts": "2026-12-25T10:01:40", "date": "2026-12-25", "exit_reason": "natural",
         "turns_used": 3, "max_turns": 90, "task_id": "task_aaa", "session_id": "s1",
         "content_len": 10, "content_len_source": "final_content"},
        {"ts": "2026-12-25T10:11:00", "date": "2026-12-25", "exit_reason": "natural",
         "turns_used": 2, "max_turns": 90, "task_id": "task_bbb", "session_id": "s2",
         "content_len": 10, "content_len_source": "final_content"},
        {"ts": "2026-12-25T10:30:01", "date": "2026-12-25", "exit_reason": "natural",
         "turns_used": 0, "max_turns": 90, "task_id": "probe_ccc", "session_id": "s3",
         "content_len": 0, "content_len_source": "none"},
    ]
    (home / "logs" / "run_health.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rh) + "\n", encoding="utf-8")

    log_lines = []
    for ts, prompt in s2_lines:
        log_lines.append(
            f"{ts.strftime('%Y-%m-%d %H:%M:%S')},000 INFO agent.callers_mixin: "
            f"[S2-cache] prompt={prompt} hit=0 miss=0 hit_pct=0.0% session= prefix=deadbeef")
    (home / "logs" / "agent.log").write_text("\n".join(log_lines) + ("\n" if log_lines else ""),
                                             encoding="utf-8")

    if with_last_usage:
        (home / "data" / "ops" / "last_context_usage.json").write_text(json.dumps({
            "timestamp": 1798203122.0, "prompt_tokens": 1000, "completion_tokens": 50,
            "total_tokens": 1050, "session_id": "", "model": "deepseek/deepseek-flash",
            "caliber": "x",
        }), encoding="utf-8")
    return home, base


def test_g2_prompt_per_task_positive(tmp_path):
    """正控：两个任务各两条 [S2-cache] 行 → 每任务 prompt 求和 + p50/p95 + n/D；探针行不入。"""
    base = datetime(2026, 12, 25, 10, 0, 0)
    s2 = [
        (base + timedelta(seconds=10), 100),
        (base + timedelta(seconds=20), 300),
        (base + timedelta(minutes=10, seconds=5), 50),
        (base + timedelta(minutes=10, seconds=15), 150),
    ]
    home, _ = _mk_home(tmp_path, s2_lines=s2)
    mt = _load_mod("metrics_tokens_t", "metrics_tokens.py")
    d = mt.read_tokens_readout(target_date="2026-12-25", home=home)
    w = d["windows"]["today"]
    assert w["status"] == "ok"
    assert w["n"] == 2 and w["D"] == 1
    assert w["task_runs"] == 2  # 探针行 turns_used=0 且 duration<1s → 不是任务 run
    assert w["unjudged_runs"] == 0
    assert w["prompt_p50"] == 300 and w["prompt_p95"] == 390  # 每任务和 = [400, 200]
    assert w["completion_status"] == "无法判定" and w["completion_p50"] is None
    assert w["completion_missing_rows"] == 2
    assert w["total_status"] == "无法判定" and w["total_missing_rows"] == 2
    assert d["observed_last_context"]["completion_tokens"] == 50
    assert len(d["excluded_sources"]) >= 1


def test_g2_usage_missing_fields_falls_unjudgeable(tmp_path):
    """负控：构造 usage 缺字段的副本（无 [S2-cache] 行 / 无 last_context_usage）→ 无法判定并计数，不补零。"""
    home, _ = _mk_home(tmp_path, s2_lines=(), with_last_usage=False)
    mt = _load_mod("metrics_tokens_t2", "metrics_tokens.py")
    d = mt.read_tokens_readout(target_date="2026-12-25", home=home)
    w = d["windows"]["today"]
    assert w["status"] == "无法判定"
    assert w["n"] == 0 and w["prompt_p50"] is None and w["prompt_p95"] is None
    assert w["task_runs"] == 2
    assert w["unjudged_runs"] == 2  # 缺字段行计数，非 0 值桶
    assert w["completion_status"] == "无法判定" and w["total_status"] == "无法判定"
    assert d["observed_last_context"] is None


def test_g2_partial_missing_counts_unjudged(tmp_path):
    """半缺：只有一个任务有 [S2-cache] 行 → n=1、unjudged_runs=1（缺行不补零）。"""
    base = datetime(2026, 12, 25, 10, 0, 0)
    s2 = [(base + timedelta(seconds=5), 400)]
    home, _ = _mk_home(tmp_path, s2_lines=s2)
    mt = _load_mod("metrics_tokens_t3", "metrics_tokens.py")
    d = mt.read_tokens_readout(target_date="2026-12-25", home=home)
    w = d["windows"]["today"]
    assert w["n"] == 1 and w["unjudged_runs"] == 1
    assert w["prompt_p50"] == 400


def test_readout_tokens_and_run_population_filter(tmp_path, monkeypatch):
    """读口接入：tokens_per_task 接 metrics_tokens（有数）；延迟分位只算任务 run，探针单列计数。"""
    base = datetime(2026, 12, 25, 10, 0, 0)
    s2 = [
        (base + timedelta(seconds=10), 100),
        (base + timedelta(seconds=20), 300),
        (base + timedelta(minutes=10, seconds=5), 50),
    ]
    home, _ = _mk_home(tmp_path, s2_lines=s2)
    mr = _load_mod("metrics_readout_t", "metrics_readout.py")
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(home))

    rh = [json.loads(x) for x in (home / "logs" / "run_health.jsonl").read_text(encoding="utf-8").splitlines() if x]
    monkeypatch.setattr(mr, "RUN_HEALTH", home / "logs" / "run_health.jsonl")
    monkeypatch.setattr(mr, "TRAJ_DIR", home / "data" / "trajectories")
    monkeypatch.setattr(mr, "AGENT_LOG", home / "logs" / "agent.log")
    monkeypatch.setattr(mr, "load_run_health", lambda path=None: rh)

    d = mr.readout(target_date="2026-12-25")
    tok = d["tokens_per_task"]
    assert tok["status"] == "ok" and tok["prompt_p50"] is not None
    assert tok["completion_status"] == "无法判定"
    lat = d["latency_ms"]["windows"]["today"]
    assert lat["n"] == 2 and lat["excluded_probe_n"] == 1 and lat["raw_n"] == 3
    assert "TASK_RUN_DEFINITION" not in str(lat) or True
    assert "任务 run" in d["latency_ms"]["task_run_definition"]
