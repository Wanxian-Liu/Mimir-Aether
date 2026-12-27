"""IEVO-04: evolution eval script and baseline compare logic."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import sys

if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from compare_memory_retrieval_baseline import compare_memory_retrieval_report
RUN_SCRIPT = ROOT / "scripts" / "run_evolution_eval.sh"
COMPARE_SCRIPT = ROOT / "scripts" / "compare_memory_retrieval_baseline.py"
BASELINE = ROOT / "docs" / "phase0" / "memory-retrieval-benchmark-20260524.json"


def test_run_evolution_eval_script_exists():
    assert RUN_SCRIPT.is_file()
    assert RUN_SCRIPT.stat().st_mode & 0o111


def test_compare_passes_when_at_baseline():
    baseline = {"like_hit_rate": 0.6, "fts_hit_rate": 0.5, "fts_db": "/x/fts5_search.db", "queries": 20}
    current = dict(baseline)
    summary = compare_memory_retrieval_report(current, baseline)
    assert summary["pass"] is True


def test_compare_fails_on_like_regression():
    baseline = {"like_hit_rate": 0.6, "fts_hit_rate": 0.5, "fts_db": "/x/fts5_search.db", "queries": 20}
    current = {"like_hit_rate": 0.4, "fts_hit_rate": 0.5, "fts_db": "/x/fts5_search.db", "queries": 20}
    summary = compare_memory_retrieval_report(current, baseline)
    assert summary["pass"] is False
    assert summary["like_hit_rate"]["ok"] is False


def test_compare_semantic_regression_when_baseline_has_rate():
    baseline = {
        "like_hit_rate": 1.0,
        "fts_hit_rate": 0.5,
        "fts_db": "/x/fts5_search.db",
        "semantic_hit_rate": 1.0,
        "queries": 20,
    }
    current = dict(baseline, semantic_hit_rate=0.8)
    summary = compare_memory_retrieval_report(current, baseline)
    assert summary["pass"] is False
    assert summary["semantic_hit_rate"]["ok"] is False
    assert summary["semantic_hit_rate"]["skipped"] is False


def test_compare_semantic_skipped_for_legacy_baseline():
    baseline = {
        "like_hit_rate": 0.6,
        "fts_hit_rate": 0.5,
        "fts_db": "/x/fts5_search.db",
        "semantic_hit_rate": None,
        "queries": 20,
    }
    current = dict(baseline, semantic_hit_rate=0.4)
    summary = compare_memory_retrieval_report(current, baseline)
    assert summary["pass"] is True
    assert summary["semantic_hit_rate"]["skipped"] is True


def test_compare_cli_against_repo_baseline(tmp_path: Path):
    assert BASELINE.is_file()
    current = json.loads(BASELINE.read_text(encoding="utf-8"))
    current_path = tmp_path / "current.json"
    current_path.write_text(json.dumps(current), encoding="utf-8")
    proc = subprocess.run(
        [
            "python3",
            str(COMPARE_SCRIPT),
            str(current_path),
            "--baseline",
            str(BASELINE),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout

# ── 议题五（2026-12-27）：python 入口必须走项目 .venv ─────────────────────────
# 根因：裸 python3 = 系统解释器（无 torch / sentence-transformers）⇒ 语义腿静默
# 降级 hash(384) vs 集合 bge-m3(1024) 维度不匹配 ⇒ semantic_hit_rate 假 0.0。
# 本闸门守两向：① 本入口不得出现裸 python3 调用 ② 已知 embed 触达入口必须 venv 优先。

def test_run_evolution_eval_uses_project_venv():
    text = RUN_SCRIPT.read_text(encoding="utf-8")
    code_lines = [
        line for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert 'PYTHON_BIN="${MIMIR_PYTHON:-${ROOT}/.venv/bin/python3}"' in text
    assert "exit 2" in text  # venv 缺失 fail-fast，不静默回落
    bare = [line for line in code_lines if re.search(r"(?<![\w./])python3(?![\w.])", line)]
    assert bare == [], bare


EMBED_TOUCHING_SH = (
    "scripts/run_evolution_eval.sh",
    "scripts/ensure_single_gateway.sh",
    "scripts/restart_gateway_hard.sh",
    "scripts/deferred_gateway_restart_smoke.sh",
    "scripts/mimir_health_check.sh",
    "scripts/start.sh",
    "watchdog.sh",
    "run_ralph_tier0.sh",
    "scripts/tool_quality_weekly.sh",  # import agent.* ⇒ 需 venv（裸 python3 实测缺 aiohttp）
)


def test_embed_touching_shell_entries_prefer_project_venv():
    missing = []
    for rel in EMBED_TOUCHING_SH:
        path = ROOT / rel
        if not path.is_file():
            missing.append(f"{rel}: missing")
            continue
        text = path.read_text(encoding="utf-8")
        has_venv = ".venv/bin/python3" in text or ".venv/bin/python" in text
        venv_first = "venv" in text and (".venv/bin/python" in text or "MIMIR_TIER0_PYTHON" in text)
        if not (has_venv and venv_first):
            missing.append(f"{rel}: no .venv interpreter")
    assert missing == [], missing
