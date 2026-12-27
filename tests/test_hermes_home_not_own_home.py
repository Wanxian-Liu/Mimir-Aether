"""回归用例（第 20 单 · 跨环境假红族）：
`HERMES_HOME` 存在时**不得**改变 Mimir 自家解析。

判据（可跑）：
  .venv/bin/python3 -m pytest tests/test_hermes_home_not_own_home.py -q
  -> 期望 12 passed, 0 skipped（无 skip/xfail）

第 20 单残余（2026-12-27）：同一根缺陷在**其余读口**上的残余 ——
  · mimir_constants.get_default_hermes_root()：曾把 HERMES_HOME 排在自家键之前
  · mimir_constants.get_subprocess_home()：曾只读 HERMES_HOME（profile 模式例外仍认自家树内）
  · 4 个 shell 脚本：`${MIMIR_AETHER_HOME:-${HERMES_HOME:-$HOME/.mimiraether}}`
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mimir_constants  # noqa: E402


def _resolve(monkeypatch, **env):
    for key in ("MIMIR_AETHER_HOME", "MIMIRAETHER_HOME", "HERMES_HOME"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return mimir_constants.get_mimir_home()


def test_hermes_home_alone_does_not_change_own_home(monkeypatch):
    """HERMES_HOME 单独存在 ⇒ 自家仍是默认 ~/.mimiraether（不是 ~/.hermes）。"""
    got = _resolve(monkeypatch, HERMES_HOME=str(Path.home() / ".hermes"))
    assert got == mimir_constants._DEFAULT_MIMIR_HOME, got
    assert got.name == ".mimiraether", got


def test_own_key_wins_over_hermes_home(monkeypatch):
    """两个键同时存在 ⇒ 自家键赢（MIMIR_AETHER_HOME 优先）。"""
    got = _resolve(
        monkeypatch,
        MIMIR_AETHER_HOME="/tmp/own_home",
        HERMES_HOME=str(Path.home() / ".hermes"),
    )
    assert got == Path("/tmp/own_home"), got


def test_legacy_own_key_wins_over_hermes_home(monkeypatch):
    """旧自家键 MIMIRAETHER_HOME 也赢过 HERMES_HOME。"""
    got = _resolve(
        monkeypatch,
        MIMIRAETHER_HOME="/tmp/legacy_own",
        HERMES_HOME=str(Path.home() / ".hermes"),
    )
    assert got == Path("/tmp/legacy_own"), got


def test_hermes_home_is_ignored_loudly(monkeypatch, capsys):
    """忽略必须出声（stderr 一行），且**只警告不改行为**。"""
    monkeypatch.setattr(mimir_constants, "_HERMES_HOME_WARNED", False)
    got = _resolve(monkeypatch, HERMES_HOME=str(Path.home() / ".hermes"))
    err = capsys.readouterr().err
    assert "[mimir-home]" in err, err
    assert "HERMES_HOME=%s" % (Path.home() / ".hermes") in err, err
    assert got == mimir_constants._DEFAULT_MIMIR_HOME, got


def test_hermes_home_pointing_at_own_home_is_silent(monkeypatch, capsys):
    """HERMES_HOME 恰指向自家 ⇒ 无歧义，不吵（防噪音）。"""
    monkeypatch.setattr(mimir_constants, "_HERMES_HOME_WARNED", False)
    got = _resolve(monkeypatch, HERMES_HOME=str(mimir_constants._DEFAULT_MIMIR_HOME))
    assert "[mimir-home]" not in capsys.readouterr().err
    assert got == mimir_constants._DEFAULT_MIMIR_HOME, got


def test_read_gates_agree_with_hermes_home_set():
    """端到端：HERMES_HOME 指到别处时，两个读口仍读自家（子进程，真环境）。"""
    fake = "/tmp/fake_hermes_home_regression"
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        # 2026-10-08 修（CI Only-Red 根因）：此前写死开发机家目录，
        # 与本进程真实 HOME 不一致 ⇒ 子进程解析到别的家目录、断言必败。
        "HOME": str(Path.home()),
        "HERMES_HOME": fake,
        "PYTHONPATH": str(ROOT),
    }
    own = str(mimir_constants._DEFAULT_MIMIR_HOME)

    r2 = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_run_health_alerts.py")],
        capture_output=True, text=True, env=env, cwd=str(ROOT),
    )
    assert fake not in r2.stdout, r2.stdout
    assert own in r2.stdout, r2.stdout

    r4 = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_memory_hygiene.py")],
        capture_output=True, text=True, env=env, cwd=str(ROOT),
    )
    assert "entries=" in r4.stdout, r4.stdout
    assert fake not in r4.stdout, r4.stdout
    assert "VERDICT:" in r4.stdout, r4.stdout


# ── 第 20 单残余（2026-12-27）：其余读口 + shell 脚本同族回归 ──────────────────

SHELL_HOME_SCRIPTS = (
    "scripts/ensure_single_gateway.sh",
    "scripts/restart_gateway_hard.sh",
    "scripts/list_analysis_artifacts.sh",
    "scripts/deferred_gateway_restart_smoke.sh",
)


def _clear_home_env(monkeypatch):
    for key in ("MIMIR_AETHER_HOME", "MIMIRAETHER_HOME", "MIMIR_HOME", "HERMES_HOME"):
        monkeypatch.delenv(key, raising=False)


def test_default_hermes_root_ignores_hermes_home(monkeypatch):
    """HERMES_HOME 指到 Hermes 家 ⇒ profile root 仍是自家（不是 ~/.hermes）。"""
    _clear_home_env(monkeypatch)
    monkeypatch.setenv("HERMES_HOME", str(Path.home() / ".hermes"))
    got = mimir_constants.get_default_hermes_root()
    assert got == mimir_constants._DEFAULT_MIMIR_HOME, got


def test_default_hermes_root_own_env_wins_and_legacy_ignored(monkeypatch, tmp_path):
    """自家键 (MIMIR_AETHER_HOME) 赢过 HERMES_HOME；Docker 形（家外路径）仍认。"""
    own = tmp_path / "opt_data"
    _clear_home_env(monkeypatch)
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(own))
    monkeypatch.setenv("HERMES_HOME", str(Path.home() / ".hermes"))
    assert mimir_constants.get_default_hermes_root() == own


def test_subprocess_home_ignores_foreign_hermes_home(monkeypatch, tmp_path):
    """Hermes 家的 {HERMES_HOME}/home 存在 ⇒ 也不得成为 Mimir subprocess HOME。"""
    fake = tmp_path / "hermes"
    (fake / "home").mkdir(parents=True)
    _clear_home_env(monkeypatch)
    monkeypatch.setenv("HERMES_HOME", str(fake))
    assert mimir_constants.get_subprocess_home() is None


def test_subprocess_home_accepts_profile_scoped_hermes_home(monkeypatch, tmp_path):
    """正控：profile 模式把 HERMES_HOME 指到**自家树内** profiles/<name> ⇒ 仍认。"""
    own = tmp_path / "own"
    prof = own / "profiles" / "coder"
    (prof / "home").mkdir(parents=True)
    _clear_home_env(monkeypatch)
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(own))
    monkeypatch.setenv("HERMES_HOME", str(prof))
    assert mimir_constants.get_subprocess_home() == str(prof / "home")


OWN_HOME_ASSIGN_PREFIXES = ("HOME_DIR=", "MIMIR_AETHER_HOME=")


def test_shell_scripts_never_fall_back_to_hermes_home():
    """静态：自家 HOME 赋值行不得以 HERMES_HOME 为来源（负控）。"""
    for rel in SHELL_HOME_SCRIPTS:
        text = (ROOT / rel).read_text(encoding="utf-8")
        own_lines = [ln for ln in text.splitlines()
                     if ln.startswith(OWN_HOME_ASSIGN_PREFIXES)]
        assert own_lines, rel
        for ln in own_lines:
            assert "HERMES_HOME" not in ln, (rel, ln)
            assert "$HOME/.mimiraether" in ln, (rel, ln)


def test_shell_scripts_align_hermes_home_to_own_home():
    """静态（正控）：出站方向写成「vendored hermes_cli 也读自家」，不继承 Hermes 家的键。"""
    for rel in ("scripts/start.sh", "scripts/ensure_single_gateway.sh",
                "scripts/restart_gateway_hard.sh", "scripts/smoke_mimir_home.sh"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert 'export HERMES_HOME="$MIMIR_AETHER_HOME"' in text, rel
        assert 'export HERMES_HOME="${HERMES_HOME:-' not in text, rel


def test_shell_home_assignment_ignores_hermes_home(tmp_path):
    """行为：抽脚本里真实的 HOME 赋值行跑一遍，HERMES_HOME 不得影响结果。"""
    fake = tmp_path / "hermes_home"
    fake.mkdir()
    own_home = tmp_path / "user_home"
    own_home.mkdir()
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(own_home),
           "HERMES_HOME": str(fake)}
    want = str(own_home / ".mimiraether")
    for rel in SHELL_HOME_SCRIPTS:
        line = next(
            ln for ln in (ROOT / rel).read_text(encoding="utf-8").splitlines()
            if ln.startswith("HOME_DIR=") or ln.startswith("MIMIR_AETHER_HOME=")
        )
        var = "HOME_DIR" if line.startswith("HOME_DIR=") else "MIMIR_AETHER_HOME"
        r = subprocess.run(["bash", "-c", line + '\necho "${%s}"' % var],
                           capture_output=True, text=True, env=env)
        assert r.returncode == 0, (rel, r.stderr)
        assert r.stdout.strip() == want, (rel, r.stdout, r.stderr)


# ── 第 20 单 · A 档残余 #1（三处 L2 实证）：毒家 HERMES_HOME 下三个读口都不假红 ────
# ① check_run_health_alerts：曾 MISSING n=0 / rc=3 ⇒ tier0 硬红
# ② check_water_level      ：曾读出 Hermes 家的记忆水位（memory 7522/8000 = 混家读数）
# ③ check_memory_hygiene   ：曾 entries=35 chars=7522 (94.0%) ⇒ rc=1 假红


def _build_two_homes(tmp_path):
    """自家（干净）+ 毒家（HERMES_HOME 指它：94% 记忆 + 无告警 state）。"""
    own_root = tmp_path / "home"
    own = own_root / ".mimiraether"
    (own / "memories").mkdir(parents=True)
    (own / "data" / "ops").mkdir(parents=True)
    (own / "memories" / "MEMORY.md").write_text("small entry\n", encoding="utf-8")
    (own / "memories" / "USER.md").write_text("small user\n", encoding="utf-8")
    (own / "data" / "ops" / "run_health_state.json").write_text(
        '{"alerted": {}}', encoding="utf-8")

    decoy = tmp_path / "hermes"
    (decoy / "memories").mkdir(parents=True)
    # 每条唯一（同文会被 store 去重）· 6 条×约 1200 = 约 7200 chars / 90%
    poison = "\n§\n".join("%03d " % i + "x" * 1190 for i in range(6))
    (decoy / "memories" / "MEMORY.md").write_text(poison, encoding="utf-8")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(own_root),
        "HERMES_HOME": str(decoy),
        "PYTHONPATH": str(ROOT),
    }
    return own, decoy, env


def _run_gate(script, env, *args):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script), *args],
        capture_output=True, text=True, env=env, cwd=str(ROOT),
    )


def test_three_read_gates_ignore_poisoned_hermes_home(tmp_path):
    """正控：三个读口在毒家 HERMES_HOME 下都读自家 ⇒ 无假红。"""
    own, decoy, env = _build_two_homes(tmp_path)

    r1 = _run_gate("check_run_health_alerts.py", env, "--gate")
    assert r1.returncode == 0, (r1.returncode, r1.stdout, r1.stderr)
    assert "NO_ALERTS_YET" in r1.stdout, r1.stdout
    assert str(own) in r1.stdout and str(decoy) not in r1.stdout, r1.stdout

    r2 = _run_gate("check_water_level.py", env, "--no-ledger")
    assert r2.returncode == 0, (r2.returncode, r2.stdout, r2.stderr)
    assert "WATER_LEVEL: OK" in r2.stdout, r2.stdout
    assert "memory.memory: 11/8000" in r2.stdout, r2.stdout
    assert "7522" not in r2.stdout, r2.stdout

    r3 = _run_gate("check_memory_hygiene.py", env)
    assert r3.returncode == 0, (r3.returncode, r3.stdout, r3.stderr)
    assert "VERDICT: PASS" in r3.stdout, r3.stdout
    assert "7522" not in r3.stdout, r3.stdout


def test_three_read_gates_red_when_own_home_is_poisoned(tmp_path):
    """负控（两向）：毒家若真是自家 ⇒ 三口读数必须变红 —— 证明上面的绿不是恒绿。"""
    _, decoy, env = _build_two_homes(tmp_path)
    env = dict(env)
    env.pop("HERMES_HOME", None)
    env["MIMIR_AETHER_HOME"] = str(decoy)

    r1 = _run_gate("check_run_health_alerts.py", env, "--gate")
    assert r1.returncode == 3, (r1.returncode, r1.stdout, r1.stderr)
    assert "MISSING" in r1.stdout, r1.stdout

    r2 = _run_gate("check_water_level.py", env, "--no-ledger")
    assert r2.returncode != 0, (r2.returncode, r2.stdout, r2.stderr)
    assert "OVER" in r2.stdout, r2.stdout

    r3 = _run_gate("check_memory_hygiene.py", env)
    assert r3.returncode == 1, (r3.returncode, r3.stdout, r3.stderr)
    assert "VERDICT: FAIL" in r3.stdout, r3.stdout
