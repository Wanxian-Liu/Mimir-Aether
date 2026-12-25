"""阶段 1 dup 守卫（R6）：只守「不新增跨文件同名顶层 def」，不守「不减少」。

口径 = 方案卡 R1 唯一口径：git 跟踪面快照（git archive HEAD）生产面 .py，只排根 tests/。
基线 = tests/data/dupdefs_baseline.json（由 scripts/dupdefs_scan.py --emit-baseline 生成，
       @62e1c00bbdc0 = 705 文件 / 269,596 行 / 310 名 / 4,838 可合并行）。

判据：当前 dup 名集合 ⊆ 基线 ∧ 每名文件数 ≤ 基线；新增 ⇒ 测试红并打印「名 文件:行」。
两向负控（本文件同测）：造新同名 def ⇒ 必红；仅改名/合并（名字消失）⇒ 必绿；no-op ⇒ 绿。
"""
from __future__ import annotations

import importlib.util
import json
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dupdefs_scan.py"
BASELINE_PATH = ROOT / "tests" / "data" / "dupdefs_baseline.json"


def _load_scanner():
    spec = importlib.util.spec_from_file_location("dupdefs_scan", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def scanner():
    return _load_scanner()


@pytest.fixture(scope="module")
def baseline():
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def current_scan(scanner):
    dups, meta = scanner.scan_ref(str(ROOT), "HEAD")
    return dups, meta


def test_baseline_exists_and_pins_stage1_readings(baseline):
    """自洽 + 棘轮（只缩不涨）——不再钉死某一时点的读数。

    阶段 1 历史锚（仅作记录，不当断言）：
      @62e1c00bbdc0 = 705 文件 / 269,596 行 / 310 名 / 4,838 可合并行。
    现行口径（琬弦 12-25 裁）：len(dups) == meta["names"]（自洽）；
    names / mergeable_lines 只允许 <= 阶段 1 锚点（棘轮只缩不涨）；
    sha 必须是仓内真实存在的提交；excluded_entry_names 不变。
    """
    import subprocess

    meta = baseline["meta"]
    assert len(baseline["dups"]) == meta["names"], (len(baseline["dups"]), meta["names"])
    assert meta["names"] <= 310, meta["names"]
    assert meta["mergeable_lines"] <= 4838, meta["mergeable_lines"]
    checkout = subprocess.run(
        ["git", "cat-file", "-e", meta["sha"] + "^{commit}"],
        cwd=str(ROOT),
        capture_output=True,
    )
    assert checkout.returncode == 0, (meta["sha"], checkout.stderr.decode("utf-8", "replace"))
    assert meta["excluded_entry_names"] == [
        "main",
        "selftest",
        "_selftest",
        "run",
        "check",
        "scan",
        "evaluate",
        "render",
    ]


def test_no_new_dupdefs(scanner, baseline, current_scan):
    """主判据：当前 dup 名集合 ⊆ 基线 ∧ 每名文件数 ≤ 基线。"""
    current_dups, meta = current_scan
    violations = scanner.check_against_baseline(current_dups, baseline)
    if violations:
        print("\n".join(violations))
    assert not violations, (
        "新增跨文件同名顶层 def（基线=%s，当前 %d 文件/%d 名）:\n%s"
        % (meta["sha"][:12], meta["files"], meta["names"], "\n".join(violations))
    )


def test_negative_new_dupdef_is_red(scanner, baseline):
    """负控 1：造一个新同名 def（两文件）⇒ 必红，且打印「名 文件:行」。"""
    sources = {
        "pkg_a.py": "def newly_duplicated_fn():\n    return 1\n",
        "pkg_b.py": "def newly_duplicated_fn():\n    return 2\n",
    }
    cur = scanner.scan_sources(sources)
    assert "newly_duplicated_fn" in cur
    violations = scanner.check_against_baseline(cur, baseline)
    assert violations, "负控失败：新增同名 def 未判红"
    assert any(
        v.startswith("newly_duplicated_fn pkg_a.py:1") for v in violations
    ), violations


def test_negative_rename_only_is_green(scanner):
    """负控 2：基线有 dup，当前只改名不增（重复消失）⇒ 必绿。"""
    base = {
        "meta": {"sha": "synthetic"},
        "dups": {
            "dup_fn": [
                {"file": "a.py", "line": 1, "lines": 3},
                {"file": "b.py", "line": 1, "lines": 3},
            ]
        },
    }
    sources = {
        "a.py": "def dup_fn():\n    return 1\n",
        "b.py": "def dup_fn_renamed():\n    return 2\n",
    }
    cur = scanner.scan_sources(sources)
    assert cur == {}
    assert scanner.check_against_baseline(cur, base) == []


def test_noop_is_green(scanner, baseline, current_scan):
    """no-op：只守不新增——同名集不变/变少都放行（阶段 1 分辨力由 1c/1d 判据承担）。"""
    current_dups, _meta = current_scan
    subset = {
        name: locs for name, locs in current_dups.items() if name in baseline["dups"]
    }
    assert scanner.check_against_baseline(subset, baseline) == []
    assert scanner.check_against_baseline(current_dups, baseline) == []


def test_negative_more_files_same_name_is_red(scanner):
    """负控 3：同名 def 文件数 > 基线 ⇒ 必红。"""
    base = {
        "meta": {"sha": "synthetic"},
        "dups": {
            "shared_fn": [
                {"file": "a.py", "line": 1, "lines": 2},
                {"file": "b.py", "line": 1, "lines": 2},
            ]
        },
    }
    sources = {
        "a.py": "def shared_fn():\n    pass\n",
        "b.py": "def shared_fn():\n    pass\n",
        "c.py": "def shared_fn():\n    pass\n",
    }
    cur = scanner.scan_sources(sources)
    violations = scanner.check_against_baseline(cur, base)
    assert any("c.py:1" in v for v in violations), violations


def test_entry_convention_names_excluded(scanner):
    """入口惯例名 8 个不参与 dup 判定（本常量逐条列，不写「等」）。"""
    sources = {}
    for name in ("main", "selftest", "_selftest", "run", "check", "scan", "evaluate", "render"):
        sources["a_%s.py" % name] = "def %s():\n    pass\n" % name
        sources["b_%s.py" % name] = "def %s():\n    pass\n" % name
    assert scanner.scan_sources(sources) == {}
