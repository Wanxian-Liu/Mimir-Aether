"""T104-G2 回归：活体模块 CLI 的 rc 语义（0 放行 / 1 拦截 / 2 输入错误）+ 两向自检。

为什么要有它：T104 的自证缺口正是「模块无 CLI ⇒ 跑不跑都 rc=0 ⇒ 恒绿假读数」。
本用例把 rc 语义钉在测试里 —— 谁把 `__main__` 删了/改成恒 0，这里必红。
"""

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_MODULE = "agent.verify_before_report_guard"

_WRITE_TURN = {
    "user": "把这份报告写到 data/reports/today.md",
    "messages": [
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function",
             "function": {"name": "write_file",
                          "arguments": '{"path": "data/reports/today.md", "content": "ok"}'}}]},
        {"role": "assistant", "content": "已完成，全部通过。"},
    ],
}

_CLAIM_NO_ACTION_TURN = {
    "user": "把这份报告写到 data/reports/today.md",
    "messages": [{"role": "assistant", "content": "已完成，全部通过。"}],
}


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", _MODULE, *args],
                          cwd=str(REPO), capture_output=True, text=True, timeout=180)


def test_selftest_two_way_green():
    r = _run("--selftest")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "6/6 ok" in r.stdout


def test_rc1_claim_without_write_action():
    r = _run("--text", "已完成，全部通过。", "--user", "把报告写到 data/reports/x.md")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "BLOCK" in r.stdout


def test_rc0_write_action_present(tmp_path):
    f = tmp_path / "turn.json"
    f.write_text(json.dumps(_WRITE_TURN, ensure_ascii=False), encoding="utf-8")
    r = _run("--json", str(f))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PASS" in r.stdout


def test_rc1_json_claim_no_action(tmp_path):
    f = tmp_path / "turn.json"
    f.write_text(json.dumps(_CLAIM_NO_ACTION_TURN, ensure_ascii=False), encoding="utf-8")
    r = _run("--json", str(f))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "BLOCK" in r.stdout


def test_rc2_missing_text():
    assert _run().returncode == 2


def test_rc2_bad_json(tmp_path):
    f = tmp_path / "bad.json"
    f.write_text("not json", encoding="utf-8")
    assert _run("--json", str(f)).returncode == 2
