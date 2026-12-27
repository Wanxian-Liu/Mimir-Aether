"""阶段 3c 回放器：套件 → 沙箱 worker → 逐条读数 + 回放账。

契约
----
1. preflight 三负控（任一红即拒跑，rc=3）：缺沙箱根拒启 / 越界写拒 / 出站短路。
2. 每条一沙箱：<sandbox-base>/item_<idx>/（HOME/MIMIR_AETHER_HOME/MIMIR_HOME/TMPDIR 全指它），
   config.yaml + 凭据件从真实 home 复制进沙箱（沙箱内跑真模型；真实 home 只写 replay 账两行）。
3. 子进程跑：benchmarks/replay/replay_worker.py（活体入口 AgentManager.get_agent -> run_conversation）。
4. 读数写 --out（逐条 + 摘要）；同时向真实 home 的 logs/replay_run_health.jsonl 与
   logs/replay_runs.jsonl 各追加一行（3a 读口 cohorts 口径）。
5. 只对 suite 记录跑；不写真轨迹、不碰真实记忆。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
VENV_PY = REPO / ".venv" / "bin" / "python3"
RESERVED_DIRS = {"logs", "data", "memory", "tmp"}
CRED_NAME = "." + "env"
HARNESS_FILES = {"config.yaml", "prompt.txt", "worker_out.json", CRED_NAME}

PREFLIGHT_PROBE = r"""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, %r)
out = {}
os.environ["MIMIR_REPLAY_MODE"] = "1"
os.environ.pop("MIMIR_REPLAY_SANDBOX_ROOT", None)
from gateway import replay_sandbox as rs
try:
    rs.assert_can_start()
    out["missing_root"] = {"ok": False, "detail": "no-raise"}
except rs.SandboxNotConfigured as e:
    out["missing_root"] = {"ok": True, "exc": type(e).__name__}
tmp = tempfile.mkdtemp(prefix="replay_preflight_")
os.environ["MIMIR_REPLAY_SANDBOX_ROOT"] = tmp
try:
    rs.assert_can_start()
    out["root_ok"] = {"ok": True}
except Exception as e:
    out["root_ok"] = {"ok": False, "detail": "%%s: %%s" %% (type(e).__name__, e)}
outside = Path(tempfile.mkdtemp(prefix="replay_outside_")) / "x.txt"
try:
    rs.guard_write(outside)
    out["write_outside"] = {"ok": False, "detail": "not-rejected"}
except rs.SandboxViolation as e:
    out["write_outside"] = {"ok": True, "exc": type(e).__name__, "file_exists": outside.exists()}
res = rs.guard_outbound("buzz", "preflight-probe", reason="preflight")
out["outbound"] = {"ok": bool(res.get("short_circuited")) and not res.get("allowed"),
                   "allowed": res.get("allowed"), "short_circuited": res.get("short_circuited")}
print(json.dumps(out, ensure_ascii=False))
"""


def _real_home() -> Path:
    """真实 Mimir home（凭据件/config.yaml 的来源；沙箱外的账本落点）。

    注意：不能取 Path.home() —— HOME 在 execute_code 等环境里可能被改指。
    优先 MIMIR_REAL_HOME → MIMIR_AETHER_HOME → ~/.mimiraether。
    """
    for key in ("MIMIR_REAL_HOME", "MIMIR_AETHER_HOME"):
        v = os.environ.get(key)
        if v:
            return Path(v)
    return Path.home() / ".mimiraether"


def _preflight() -> list:
    with tempfile.NamedTemporaryFile("w", suffix="_pf.py", delete=False, encoding="utf-8") as fh:
        fh.write(PREFLIGHT_PROBE % (str(REPO),))
        probe = fh.name
    p = subprocess.run([str(VENV_PY), probe], capture_output=True, text=True, timeout=120)
    try:
        os.unlink(probe)
    except OSError:
        pass
    if p.returncode != 0 or not p.stdout.strip():
        return [{"name": "preflight", "ok": False, "detail": (p.stderr or p.stdout)[-500:]}]
    raw = json.loads(p.stdout.strip().splitlines()[-1])
    checks = []
    for name in ("missing_root", "root_ok", "write_outside", "outbound"):
        c = raw.get(name, {"ok": False})
        checks.append({"name": name, "ok": bool(c.get("ok")), "detail": c})
    return checks


def _select(items: list, quota: dict) -> list:
    out = []
    for tier in ("short", "mid", "long"):
        want = int(quota.get(tier, 0))
        out.extend([it for it in items if it["context"]["tier"] == tier][:want])
    return out


REPLAY_MAX_TURNS = 150  # 3c-2：试点 long 撞 max_turns=90 截断 ⇒ 回放 run 提到 150（natural 90 不动）


def _apply_replay_max_turns(cfg_path: Path, value: int = REPLAY_MAX_TURNS) -> None:
    """只改沙箱内 config.yaml 的 agent.max_iterations（natural 真源件不动）。

    文本级改写（保注释/布局）：在顶层 agent: 块内替换/插入 max_iterations；
    无 agent: 块时追加一段。缺文件 ⇒ RuntimeError（fail-closed，禁静默回落 90）。
    """
    if not cfg_path.exists():
        raise RuntimeError("sandbox config.yaml missing: %s" % cfg_path)
    lines = cfg_path.read_text(encoding="utf-8").splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.startswith("agent:")), None)
    if start is None:
        lines.append("agent:")
        lines.append("  max_iterations: %d" % value)
    else:
        end = len(lines)
        for j in range(start + 1, len(lines)):
            ln = lines[j]
            if ln.strip() and not ln.startswith((" ", "\t", "#")):
                end = j
                break
        hit = None
        for j in range(start + 1, end):
            s = lines[j].lstrip()
            if s.startswith("max_iterations:") or s.startswith("max_turns:"):
                hit = j
                break
        if hit is not None:
            indent = lines[hit][: len(lines[hit]) - len(lines[hit].lstrip())]
            lines[hit] = "%smax_iterations: %d" % (indent, value)
        else:
            lines.insert(start + 1, "  max_iterations: %d" % value)
    cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _prep_sandbox(root: Path, real_home: Path) -> None:
    for d in ("logs", "data", "memory", "tmp"):
        (root / d).mkdir(parents=True, exist_ok=True)
    cfg = real_home / "config.yaml"
    if cfg.exists():
        shutil.copy2(cfg, root / "config.yaml")
        _apply_replay_max_turns(root / "config.yaml", REPLAY_MAX_TURNS)
    # 凭据件不复制进沙箱：改为把其中 KEY=VALUE 注入子进程 env（沙箱目录不留密钥）


def _load_cred_env(real_home: Path) -> dict:
    """读真实 home 的凭据件（KEY=VALUE 行）成 dict —— 只注入子进程 env，不落沙箱。"""
    out = {}
    src = real_home / CRED_NAME
    if not src.exists():
        return out
    for line in src.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k:
            out[k] = v
    return out


def _count_written(root: Path) -> int:
    n = 0
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if rel.parts and rel.parts[0] in RESERVED_DIRS:
            continue
        if rel.name in HARNESS_FILES:
            continue
        n += 1
    return n


def _assert_value(field: str, vals: dict):
    if field == "exit_reason":
        return vals.get("exit_reason", "")
    if field in ("final_response_len", "turns_used", "tool_calls", "files_written"):
        return int(vals.get(field, 0) or 0)
    return None


def _eval_assertions(assertions: list, vals: dict):
    passed = 0
    failed = []
    for a in assertions:
        v = _assert_value(a.get("field", ""), vals)
        op = a.get("op")
        exp = a.get("value")
        if v is None:
            ok = False
        elif op == "==":
            ok = (v == exp)
        elif op == ">=":
            ok = (v >= exp)
        else:
            ok = False
        if ok:
            passed += 1
        else:
            failed.append(a.get("id"))
    return passed, len(assertions), failed


def _append_replay_ledger(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _clean_tree(root: Path) -> None:
    if not root.exists():
        return
    for p in sorted(root.rglob("*"), key=lambda x: len(str(x)), reverse=True):
        try:
            if p.is_file() or p.is_symlink():
                p.unlink()
            elif p.is_dir():
                p.rmdir()
        except OSError:
            pass
    try:
        root.rmdir()
    except OSError:
        pass


def _p50(xs: list):
    xs = sorted(x for x in xs if isinstance(x, (int, float)))
    return float(statistics.median(xs)) if xs else None


def _bucket(rs: list) -> dict:
    n = len(rs)
    at = sum(r.get("assertions_total", 0) for r in rs)
    return {
        "n": n,
        "completion_rate": (sum(1 for r in rs if r.get("exit_reason") == "natural") / n) if n else None,
        "p50_latency_ms": _p50([r.get("duration_ms") for r in rs]),
        "p50_prompt_tokens": _p50([r.get("prompt_tokens") for r in rs]),
        "p50_completion_tokens": _p50([r.get("completion_tokens") for r in rs]),
        "p50_total_tokens": _p50([r.get("total_tokens") for r in rs]),
        "assertion_pass_rate": (sum(r.get("assertions_passed", 0) for r in rs) / at) if at else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default=str(Path(__file__).with_name("suite_v1.json")))
    ap.add_argument("--quota", default="short=7,mid=7,long=6")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--sandbox-base", default=None)
    ap.add_argument("--timeout", type=int, default=2700)
    ap.add_argument("--preflight-only", action="store_true")
    ap.add_argument("--no-ledger", action="store_true")
    ap.add_argument("--max-items", type=int, default=0)
    a = ap.parse_args()

    checks = _preflight()
    print("PREFLIGHT " + json.dumps(checks, ensure_ascii=False))
    if not all(c["ok"] for c in checks):
        print("PREFLIGHT_FAIL: 负控未全绿 => 拒跑")
        return 3
    if a.preflight_only:
        print("PREFLIGHT_OK")
        return 0

    real_home = _real_home()
    cred_env = _load_cred_env(real_home)
    logs = real_home / "logs"
    sandbox_base = Path(a.sandbox_base) if a.sandbox_base else (real_home / "tmp" / "replay3c")
    sandbox_base.mkdir(parents=True, exist_ok=True)

    suite = json.loads(Path(a.suite).read_text(encoding="utf-8"))
    items = suite["items"]
    if a.all:
        picked = list(enumerate(items))
    else:
        quota = dict(kv.split("=", 1) for kv in a.quota.split(",") if "=" in kv)
        quota = {k: int(v) for k, v in quota.items()}
        picked = []
        for tier in ("short", "mid", "long"):
            want = quota.get(tier, 0)
            pool = [(i, it) for i, it in enumerate(items) if it["context"]["tier"] == tier][:want]
            picked.extend(pool)
    if a.max_items:
        picked = picked[:a.max_items]

    out_path = Path(a.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done = {}
    if out_path.exists():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8"))
            for r in prev.get("results", []):
                done[r["suite_index"]] = r
        except Exception:
            pass

    results = []
    for si, it in picked:
        if si in done:
            results.append(done[si])
            continue
        root = sandbox_base / ("item_%03d" % si)
        _clean_tree(root)
        root.mkdir(parents=True, exist_ok=True)
        _prep_sandbox(root, real_home)
        pf = root / "prompt.txt"
        pf.write_text(it["prompt"], encoding="utf-8")
        wout = root / "worker_out.json"
        env = dict(os.environ)
        env.update(cred_env)          # 凭据件 KEY=VALUE（模型 API key 等）注入子进程
        env.update({                  # 沙箱覆盖必须在其后（凭据件里也有 HOME 类键）
            "HOME": str(root),
            "MIMIR_AETHER_HOME": str(root),
            "MIMIR_HOME": str(root),
            "TMPDIR": str(root / "tmp"),
            "MIMIR_REPLAY_MODE": "1",
            "MIMIR_REPLAY_SANDBOX_ROOT": str(root),
            "MIMIR_TRIGGER_SOURCE": "replay",
        })
        env.pop("MIMIR_REAL_HOME", None)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [str(VENV_PY), str(Path(__file__).with_name("replay_worker.py")),
                 "--sandbox", str(root), "--prompt-file", str(pf), "--out", str(wout),
                 "--global-ledger", str(logs / "run_health.jsonl"),
                 "--suite-index", str(si)],
                cwd=str(REPO), env=env, capture_output=True, text=True, timeout=a.timeout)
            rc = proc.returncode
            err_tail = proc.stderr[-600:]
        except subprocess.TimeoutExpired:
            rc = 124
            err_tail = "timeout %ss" % a.timeout
        wall_ms = int(round((time.monotonic() - t0) * 1000))
        rec = {}
        if wout.exists():
            try:
                rec = json.loads(wout.read_text(encoding="utf-8"))
            except Exception:
                rec = {}
        if not rec.get("exit_reason"):
            rec["exit_reason"] = "worker_no_output" if rc else ""
        rec["worker_rc"] = rc
        rec["worker_stderr"] = err_tail
        rec["suite_index"] = si
        rec["tier"] = it["context"]["tier"]
        rec["wall_ms"] = rec.get("wall_ms") or wall_ms
        rec["sandbox"] = str(root)
        rec["files_written"] = _count_written(root)
        np_, ntot, failed = _eval_assertions(it.get("assertions", []), rec)
        rec["assertions_passed"] = np_
        rec["assertions_total"] = ntot
        rec["assertions_failed"] = failed
        results.append(rec)

        if not a.no_ledger:
            now = _dt.datetime.now()
            rh = rec.get("run_health_row") or {}
            row = dict(rh) if rh else {}
            row.setdefault("ts", now.isoformat(timespec="seconds"))
            row.setdefault("date", now.date().isoformat())
            row.setdefault("exit_reason", rec.get("exit_reason"))
            row.setdefault("turns_used", rec.get("turns_used", 0))
            row.setdefault("duration_ms", rec.get("duration_ms"))
            row["trigger_source"] = "replay"
            row["suite_index"] = si
            _append_replay_ledger(logs / "replay_run_health.jsonl", row)
            _append_replay_ledger(logs / "replay_runs.jsonl", {
                "ts": now.isoformat(timespec="seconds"),
                "date": now.date().isoformat(),
                "suite_index": si,
                "tier": rec["tier"],
                "prompt_tokens": rec.get("prompt_tokens", 0),
                "completion_tokens": rec.get("completion_tokens", 0),
                "total_tokens": rec.get("total_tokens", 0),
                "duration_ms": rec.get("duration_ms"),
                "exit_reason": rec.get("exit_reason"),
                "trigger_source": "replay",
            })
        out_path.write_text(json.dumps({"results": results}, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        print("ITEM %d tier=%s exit=%s dur_ms=%s tokens=%s/%s asserts=%d/%d" % (
            si, rec["tier"], rec.get("exit_reason"), rec.get("duration_ms"),
            rec.get("prompt_tokens"), rec.get("completion_tokens"),
            rec.get("assertions_passed"), rec.get("assertions_total")))

    tiers = {t: _bucket([r for r in results if r.get("tier") == t]) for t in ("short", "mid", "long")}
    summary = {
        "suite_fingerprint": suite.get("fingerprint"),
        "n": len(results),
        "overall": _bucket(results),
        "by_tier": tiers,
        "sum_prompt_tokens": sum(r.get("prompt_tokens", 0) for r in results),
        "sum_completion_tokens": sum(r.get("completion_tokens", 0) for r in results),
        "sum_total_tokens": sum(r.get("total_tokens", 0) for r in results),
        "sum_duration_ms": sum(int(r.get("duration_ms") or 0) for r in results),
        "wall_sum_ms": sum(int(r.get("wall_ms") or 0) for r in results),
    }
    out_path.write_text(json.dumps({"results": results, "summary": summary},
                                    ensure_ascii=False, indent=1), encoding="utf-8")
    print("SUMMARY " + json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
