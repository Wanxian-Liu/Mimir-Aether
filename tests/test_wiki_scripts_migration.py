#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""迁移 6 件（wiki/scripts -> src/MimirAether/scripts）回归用例。

覆盖（2026-12-02 · WF-08 收口 · 执行单卡 2026-12-02-卡-执行单-wiki-scripts迁移6件）：
  1. 件在盘：6 件均落在 scripts/（判定真源 = ls | wc -l == 6）
  2. 可编译：py_compile 全过（迁移过程未引入语法损坏）
  3. 可移植：正文无绝对 home 字面量（掩码形 home 前缀）——既是主仓 pre-commit
     personal-info 闸的要求，也保证件在他机 HOME 下不静默指向错路径
  4. 行为：逐件 rc 语义抽样（有 --selftest 的跑自检；CLI 件跑「缺失输入 / 坏参」分支）

设计口径：本文件只做「迁移未降级行为」的守门，不重复件自身深层逻辑测试
（件内已有 --selftest 的，本文件直接复用，不造第二套判据）。
"""
import py_compile
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
PY = sys.executable

# 掩码拼接：禁用真实绝对路径字面量
HOME_PREFIX = "/" + "home/"

MIGRATED = [
    "check_rename_refs.py",
    "export_mimir_trajectory.py",
    "verify-learning-kp.py",
    "plugin-check.py",
    "o2-extract-candidates.py",
    "link_audit.py",
]


# ---- 1. 件在盘 -------------------------------------------------------------

def test_six_files_present():
    """判定真源：ls -1 scripts/<6 件> | wc -l == 6。"""
    present = [n for n in MIGRATED if (SCRIPTS / n).is_file()]
    missing = sorted(set(MIGRATED) - set(present))
    assert not missing, f"缺失迁移件: {missing}"
    assert len(present) == 6


# ---- 2. 可编译 -------------------------------------------------------------

@pytest.mark.parametrize("name", MIGRATED)
def test_compiles(name):
    py_compile.compile(str(SCRIPTS / name), doraise=True)


# ---- 3. 可移植（无绝对 home 字面量） --------------------------------------

@pytest.mark.parametrize("name", MIGRATED)
def test_no_absolute_home_literal(name):
    text = (SCRIPTS / name).read_text(encoding="utf-8")
    offenders = [line for line in text.splitlines() if HOME_PREFIX in line]
    assert not offenders, f"{name} 含绝对 home 路径: {offenders[:3]}"


# ---- 4. 行为抽样 -----------------------------------------------------------

def _run(args, timeout=180):
    return subprocess.run(
        [PY, *args], capture_output=True, text=True, timeout=timeout, cwd=str(REPO),
    )


def test_check_rename_refs_selftest():
    """check_rename_refs.py --selftest：两向自检（临时 git 仓）rc=0。"""
    r = _run([str(SCRIPTS / "check_rename_refs.py"), "--selftest"])
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_check_rename_refs_bad_repo_rc2():
    """用法错 => rc=2（四值语义：0 无残留 / 1 有残留 / 2 用法错 / 3 空转）。"""
    r = _run([str(SCRIPTS / "check_rename_refs.py"), "--repo", "/nonexistent-repo-wf08"])
    assert r.returncode == 2, r.stdout[-1000:] + r.stderr[-1000:]


def test_export_mimir_trajectory_missing_db_is_loud(tmp_path):
    """DB 不存在时不得静默成功——须非 0 退出（防「空导出被当无数据」）。"""
    r = _run([
        str(SCRIPTS / "export_mimir_trajectory.py"),
        "--db", str(tmp_path / "absent.db"),
    ])
    assert r.returncode != 0, "缺失 DB 却 rc=0：静默空导出"


def test_verify_learning_kp_rc_contract():
    """契约 schema 校验器可跑，rc in {0,1}；其他 rc（traceback）视为崩。"""
    r = _run([str(SCRIPTS / "verify-learning-kp.py")])
    assert r.returncode in (0, 1), r.stdout[-2000:] + r.stderr[-2000:]


def test_plugin_check_usage_rc2():
    """plugin-check.py 无参 => rc=2（0 全过 / 1 有失败 / 2 用法依赖错）。"""
    r = _run([str(SCRIPTS / "plugin-check.py")])
    assert r.returncode == 2, r.stdout[-2000:] + r.stderr[-2000:]


def test_plugin_check_resolves_wiki_contracts_after_migration():
    """回归：迁移后 SCHEMA 仍按知识库根解析（曾按 __file__ 上溯 => 指到主仓根而 FAIL）。

    正控：拿真实 manifest 例子跑，须 PASS 且 rc=0；若无样例（他机）则跳过。
    """
    wiki = Path.home() / "wiki"
    examples = sorted((wiki / ".contracts" / "examples").glob("*.manifest.json"))
    if not examples:
        pytest.skip("本机无 wiki/.contracts/examples/*.manifest.json")
    r = _run([str(SCRIPTS / "plugin-check.py"), str(examples[0])])
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    assert "PASS" in r.stdout


def test_plugin_check_malformed_manifest_rc1(tmp_path):
    """负控：坏 manifest => rc=1（不得静默通过）。"""
    bad = tmp_path / "bad.manifest.json"
    bad.write_text('{"name": 123}', encoding="utf-8")
    r = _run([str(SCRIPTS / "plugin-check.py"), str(bad)])
    assert r.returncode == 1, r.stdout[-2000:] + r.stderr[-2000:]


def test_link_audit_readonly_runs():
    """link_audit.py 只读模式可跑，rc=0（不带 --write，不改 wiki）。"""
    r = _run([str(SCRIPTS / "link_audit.py")])
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_o2_extract_candidates_compiles_only():
    """o2 为一次性抽件（产物写死 2026-09-12 报告路径）——只守可编译，不跑副作用。"""
    py_compile.compile(str(SCRIPTS / "o2-extract-candidates.py"), doraise=True)
