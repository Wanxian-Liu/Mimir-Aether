"""T110 · 活体 SOUL 注入器真源（get_mimir_home 真源链）回归用例。

真源链（本轮盘清结论，脚本 `scripts/smoke_mimir_home.sh` 同步固化）:

  活体定义件 = 仓库根 `mimir_constants.py::get_mimir_home()`
      键序 `MIMIR_AETHER_HOME` -> `MIMIRAETHER_HOME` -> `$HOME/.mimiraether`
      `HERMES_HOME` 永不作为来源（忽略且出声）
  活体 SOUL 注入面 = `agent/prompt_builder.py::build_context_files_prompt()`
      （L708-714 读 `$home/SOUL.md`）
  遗留双胞胎 = `agent/mimir_constants.py::get_mimir_home()`
      只认 `MIMIR_HOME` -> `~/.mimir`；**不得接线**（曾用于 `load_soul_md()`，本轮改回根件）

判据（可跑）:
  ~/src/MimirAether/.venv/bin/python3 -m pytest tests/test_t110_soul_injector_truth_source.py -q
  -> 期望 7 passed
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SMOKE = ROOT / "scripts" / "smoke_mimir_home.sh"
SENTINEL = "MARKER_T110_SOUL_LIVE"
DECOY = "MARKER_T110_DECOY"


def _clean_env(home=None, **over):
    """最小环境：清掉所有 home 键，只留 HOME/PATH/PYTHONPATH。

    home=None 时沿用真实 Path.home()（旧行为）；传 tmp_path 可把 HOME 隔离到
    临时目录——§2「未设键回默认」断言的是 Path.home()/.mimiraether，
    读真实 HOME 会让用例依赖 ~/.mimiraether 的现场状态（全量并发下的外部依赖）。
    """
    env = {
        "HOME": str(home) if home is not None else str(Path.home()),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(ROOT),
    }
    for key in ("MIMIR_AETHER_HOME", "MIMIRAETHER_HOME", "MIMIR_HOME", "HERMES_HOME"):
        env.pop(key, None)
    env.update(over)
    return env


def _py(code: str, **over):
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, cwd=str(ROOT), env=_clean_env(**over),
    )


def test_live_loader_reads_own_key(tmp_path):
    """ARM-1 设置键：活体注入面读到 MIMIR_AETHER_HOME 下的 SOUL.md。"""
    home = tmp_path / "home"
    home.mkdir()
    (home / "SOUL.md").write_text("# SOUL\n%s=1\n" % SENTINEL, encoding="utf-8")
    work = tmp_path / "cwd"
    work.mkdir()
    r = _py(
        "import os\n"
        "from pathlib import Path\n"
        "from mimir_constants import get_mimir_home\n"
        "assert get_mimir_home().resolve() == Path(os.environ['MIMIR_AETHER_HOME']).resolve()\n"
        "from agent.prompt_builder import build_context_files_prompt\n"
        "out = build_context_files_prompt(Path(os.environ['WORK'])) or ''\n"
        "print('SENTINEL', %r in out)\n" % SENTINEL,
        MIMIR_AETHER_HOME=str(home), WORK=str(work),
    )
    assert r.returncode == 0, r.stderr
    assert "SENTINEL True" in r.stdout, r.stdout


def test_unset_key_falls_back_to_default(tmp_path):
    """ARM-2 未设键：回默认 `$HOME/.mimiraether`，且不落 `~/.mimir`。"""
    work = tmp_path / "cwd"
    work.mkdir()
    r = _py(
        "import os\n"
        "from pathlib import Path\n"
        "import mimir_constants\n"
        "got = mimir_constants.get_mimir_home()\n"
        "assert got == mimir_constants._DEFAULT_MIMIR_HOME, got\n"
        "assert got.name == '.mimiraether', got\n"
        "from agent.prompt_builder import build_context_files_prompt\n"
        "out = build_context_files_prompt(Path(os.environ['WORK'])) or ''\n"
        "print('NO_MIMIR_DIR', str(Path.home() / '.mimir' / 'SOUL.md') not in out)\n",
        WORK=str(work),
    )
    assert r.returncode == 0, r.stderr
    assert "NO_MIMIR_DIR True" in r.stdout, r.stdout


def test_decoy_mimir_home_is_ignored(tmp_path):
    """负控：只设 `MIMIR_HOME`（双胞胎的键）不得改变任何 SOUL 加载面。"""
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "SOUL.md").write_text("# SOUL decoy\n%s=1\n" % DECOY, encoding="utf-8")
    work = tmp_path / "cwd"
    work.mkdir()
    r = _py(
        "import os\n"
        "from pathlib import Path\n"
        "import mimir_constants\n"
        "assert mimir_constants.get_mimir_home() == mimir_constants._DEFAULT_MIMIR_HOME\n"
        "from agent.prompt_builder import build_context_files_prompt, load_soul_md\n"
        "out = build_context_files_prompt(Path(os.environ['WORK'])) or ''\n"
        "soul = load_soul_md() or ''\n"
        "print('DECOY_ABSENT', (%r not in out) and (%r not in soul))\n" % (DECOY, DECOY),
        MIMIR_HOME=str(decoy), WORK=str(work),
    )
    assert r.returncode == 0, r.stderr
    assert "DECOY_ABSENT True" in r.stdout, r.stdout


def test_load_soul_md_is_single_sourced():
    """`load_soul_md()` 不得接双胞胎解析器（本轮修点：L1751 import 改回根件）。"""
    src = (ROOT / "agent" / "prompt_builder.py").read_text(encoding="utf-8")
    assert "from agent.mimir_constants import get_mimir_home" not in src
    assert "from mimir_constants import get_mimir_home" in src


def test_twin_resolver_is_legacy_and_diverges():
    """双胞胎默认家 = `~/.mimir`，与活体默认 `.mimiraether` 不同 —— 钉死差异，防再接线。"""
    import mimir_constants

    assert mimir_constants._DEFAULT_MIMIR_HOME.name == ".mimiraether"
    code = (
        "from pathlib import Path\n"
        "import os\n"
        "os.environ.pop('MIMIR_HOME', None)\n"
        "from agent.mimir_constants import get_mimir_home as twin\n"
        "print('TWIN', twin().name)\n"
    )
    r = _py(code)
    assert r.returncode == 0, r.stderr
    assert "TWIN .mimir" in r.stdout, r.stdout


def test_smoke_script_positive_control(tmp_path):
    """档位④ 正控：脚本该绿则绿（rc=0）。

    HOME 隔离到 tmp_path：§2 断言 got == Path.home()/.mimiraether，
    用真实 HOME 会读 ~/.mimiraether 现场状态 = 外部依赖（全量并发下会偶发红）。
    """
    home = tmp_path / "home"
    home.mkdir()
    r = subprocess.run(["bash", str(SMOKE)], capture_output=True, text=True,
                       cwd=str(ROOT), env=_clean_env(home=home))
    assert r.returncode == 0, (r.stdout[-1500:], r.stderr[-1500:])
    assert "all checks passed" in r.stdout, r.stdout[-500:]


def test_smoke_script_negative_control(tmp_path):
    """档位④ 负控：期望值故意改错 => 必须拦住（rc!=0）。"""
    home = tmp_path / "home"
    home.mkdir()
    r = subprocess.run(["bash", str(SMOKE)], capture_output=True, text=True,
                       cwd=str(ROOT),
                       env=_clean_env(home=home,
                                      SMOKE_EXPECT_HOME_OVERRIDE="/tmp/t110_wrong_home"))
    assert r.returncode != 0, r.stdout[-1500:]
    assert "未设键时必须回默认" in r.stderr, r.stderr[-800:]
