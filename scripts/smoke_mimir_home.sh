#!/usr/bin/env bash
# smoke_mimir_home.sh — get_mimir_home 真源链 + 活体 SOUL 注入面 两向判据（T110）
#
# 真源链（本脚本实测固定下来的）:
#   活体定义件 = 仓库根 mimir_constants.py::get_mimir_home()
#     键序 MIMIR_AETHER_HOME -> MIMIRAETHER_HOME -> $HOME/.mimiraether
#     HERMES_HOME 永不作为来源（忽略且出声，见 _warn_ignored_hermes_home）
#   活体注入面 = agent/prompt_builder.py::build_context_files_prompt()（L708-714 读 $home/SOUL.md）
#   遗留双胞胎 = agent/mimir_constants.py::get_mimir_home()（只认 MIMIR_HOME -> ~/.mimir）
#     => 不得接线；§4 负控把「诱饵 MIMIR_HOME」钉死为无效
#
# 判据（两向 · 档位④）:
#   正控 rc=0 : §1 覆盖键生效 / §2 未设键回默认 / §3 活体面读到哨兵 / §4 诱饵键无效
#   负控 rc!=0: SMOKE_EXPECT_HOME_OVERRIDE=/tmp/wrong bash scripts/smoke_mimir_home.sh
#               （§2 期望值被故意改错 => 断言必红 => 证明判据会拦）
#
# 用法:
#   bash scripts/smoke_mimir_home.sh                                        # 期望 rc=0
#   SMOKE_EXPECT_HOME_OVERRIDE=/tmp/wrong bash scripts/smoke_mimir_home.sh  # 期望 rc!=0
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-$ROOT/.venv/bin/python3}"
if [ ! -x "$PYTHON_BIN" ]; then
    PYTHON_BIN="$(command -v python3)"
fi

export MIMIR_AETHER_HOME="${MIMIR_AETHER_HOME:-$ROOT}"
export HERMES_HOME="${HERMES_HOME:-$MIMIR_AETHER_HOME}"

echo "== 0. 环境 =="
echo "MIMIR_AETHER_HOME=$MIMIR_AETHER_HOME"
echo "HERMES_HOME=$HERMES_HOME"
echo "PYTHON_BIN=$PYTHON_BIN"

"$PYTHON_BIN" <<'PY'
from pathlib import Path
import os
import importlib

root = Path(os.environ["MIMIR_AETHER_HOME"]).resolve()
from mimir_constants import get_mimir_home

assert get_mimir_home().resolve() == root, (get_mimir_home(), root)
print("ok: get_mimir_home matches MIMIR_AETHER_HOME")

from mimiraether_constants import get_mimiraether_home

assert get_mimiraether_home().resolve() == root
print("ok: get_mimiraether_home matches")

from mimir_cli.model_config.model_defaults import get_model

print("ok: mimir_cli.model_config get_model ->", get_model())

import mimir_constants
import gateway.sticker_cache as sc

importlib.reload(mimir_constants)
importlib.reload(sc)
expected = root / "data" / "sticker_cache.json"
assert sc.CACHE_PATH.resolve() == expected.resolve(), (sc.CACHE_PATH, expected)
print("ok: sticker_cache path ->", sc.CACHE_PATH)
PY

# ------------------------------------------------- T110 §2 未设键（回默认）
echo "== T110 §2 未设键：回默认 \$HOME/.mimiraether =="
T110_CWD="$(mktemp -d)"
env -u MIMIR_AETHER_HOME -u MIMIRAETHER_HOME -u MIMIR_HOME \
    PYTHONPATH="$ROOT" T110_CWD="$T110_CWD" \
    SMOKE_EXPECT_HOME_OVERRIDE="${SMOKE_EXPECT_HOME_OVERRIDE:-}" \
    "$PYTHON_BIN" - <<'PY'
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ["PYTHONPATH"])
import mimir_constants
from mimir_constants import get_mimir_home

got = get_mimir_home()
default = mimir_constants._DEFAULT_MIMIR_HOME
assert default.name == ".mimiraether", default
override = os.environ.get("SMOKE_EXPECT_HOME_OVERRIDE", "")
expect = Path(override) if override else default
assert got == expect, ("未设键时必须回默认", got, expect)

from agent.prompt_builder import build_context_files_prompt

out = build_context_files_prompt(Path(os.environ["T110_CWD"])) or ""
bad = Path.home() / ".mimir" / "SOUL.md"
assert str(bad) not in out, out[:400]
print("ok: 未设键 -> home=%s；活体注入面 len=%d（未落 %s）" % (got, len(out), bad))
PY
rm -rf "$T110_CWD"

# ------------------------------------------------- T110 §3 设置键（活体面读哨兵）
echo "== T110 §3 设置键：活体面读到哨兵 SOUL.md =="
T110_HOME="$(mktemp -d)"
T110_CWD="$(mktemp -d)"
printf '# SOUL (T110 marker)\nMARKER_T110_SOUL_LIVE=1\n' > "$T110_HOME/SOUL.md"
env -u MIMIRAETHER_HOME -u MIMIR_HOME \
    MIMIR_AETHER_HOME="$T110_HOME" PYTHONPATH="$ROOT" T110_CWD="$T110_CWD" \
    "$PYTHON_BIN" - <<'PY'
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ["PYTHONPATH"])
home = Path(os.environ["MIMIR_AETHER_HOME"]).resolve()
from mimir_constants import get_mimir_home

assert get_mimir_home().resolve() == home, (get_mimir_home(), home)

from agent.prompt_builder import build_context_files_prompt, load_soul_md

out = build_context_files_prompt(Path(os.environ["T110_CWD"])) or ""
assert "MARKER_T110_SOUL_LIVE" in out, out[:400]
soul = load_soul_md() or ""
assert "MARKER_T110_SOUL_LIVE" in soul, soul[:200]
print("ok: 活体面读到哨兵；load_soul_md 同源（len=%d/%d）" % (len(out), len(soul)))
PY
rm -rf "$T110_HOME" "$T110_CWD"

# ------------------------------------------------- T110 §4 诱饵键必须无效
echo "== T110 §4 诱饵键 MIMIR_HOME 必须无效（双胞胎不得复活） =="
DECOY="$(mktemp -d)"
T110_CWD="$(mktemp -d)"
printf '# SOUL (T110 decoy)\nMARKER_T110_DECOY=1\n' > "$DECOY/SOUL.md"
env -u MIMIR_AETHER_HOME -u MIMIRAETHER_HOME \
    MIMIR_HOME="$DECOY" PYTHONPATH="$ROOT" T110_CWD="$T110_CWD" \
    "$PYTHON_BIN" - <<'PY'
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ["PYTHONPATH"])
import mimir_constants
from mimir_constants import get_mimir_home

assert get_mimir_home() == mimir_constants._DEFAULT_MIMIR_HOME, get_mimir_home()
from agent.prompt_builder import build_context_files_prompt, load_soul_md

out = build_context_files_prompt(Path(os.environ["T110_CWD"])) or ""
assert "MARKER_T110_DECOY" not in out, out[:400]
assert "MARKER_T110_DECOY" not in (load_soul_md() or "")
print("ok: MIMIR_HOME 诱饵被忽略（活体面与 load_soul_md 均未读）")
PY
rm -rf "$DECOY" "$T110_CWD"

echo "smoke_mimir_home: all checks passed"
