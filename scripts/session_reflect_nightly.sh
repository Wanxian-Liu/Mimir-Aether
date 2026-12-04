#!/usr/bin/env bash
# R4 会话相教训 · 夜间活跑入口（2026-12-04 D2）
#
# 调用方：~/.mimiraether/scripts/dream_memory_cron.sh（cron「记忆维护（每日）」）
#        —— 位置在**梦境蒸馏维护步骤之后**，理由见 docs/R4_SESSION_REFLECT_D2_RUNBOOK.md §1。
#
# 退出码语义（cron 侧靠它判红）：
#   0 = 正常（含「开关关着 ⇒ 跳过」）
#   1 = 失败（无凭证 / LLM 错误 / 月预算触顶 / 写盘异常）⇒ 调用方打印 SESSION-REFLECT-FAILED
#
# 开关：MIMIR_SESSION_REFLECT=1 才跑；默认关（回滚 = 不设此 env）。
set -uo pipefail

if [ -L "$0" ]; then REAL_PATH="$(readlink -f "$0")"; else REAL_PATH="$0"; fi
SCRIPT_DIR="$(cd "$(dirname "$REAL_PATH")" && pwd)"
# 仓根解析：本件既可能在仓内 scripts/，也可能被同步到 mimir home scripts/（cron 实跑位）。
# 判据不是「父目录是不是仓」，而是「父目录里有 agent/ + .venv/」——否则会 CD 到 home 下
# 报 ModuleNotFoundError: No module named 'agent'（2026-12-04 正控实证）。
REPO_ROOT=""
if [ -d "$SCRIPT_DIR/../agent" ] && [ -d "$SCRIPT_DIR/../.venv" ]; then
    REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
else
    for CAND in "$HOME/src/MimirAether" "$SCRIPT_DIR/../.."; do
        if [ -d "$CAND/agent" ] && [ -d "$CAND/.venv" ]; then REPO_ROOT="$(cd "$CAND" && pwd)"; break; fi
    done
fi
if [ -z "$REPO_ROOT" ]; then
    echo "SESSION-REFLECT-FAILED: 找不到仓根（需 agent/ + .venv/）" >&2
    exit 1
fi
cd "$REPO_ROOT" || exit 1

if [ "${MIMIR_SESSION_REFLECT:-0}" != "1" ]; then
    echo "[session-reflect] skipped (MIMIR_SESSION_REFLECT=${MIMIR_SESSION_REFLECT:-0})"
    exit 0
fi

# 凭证：优先继承 env；否则从 mimir home 的 env 文件取（历史上有过 *** 占位符 ⇒ 占位符不认）。
if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
    CAND="$(grep '^DEEPSEEK_API_KEY=' "$HOME/.mimiraether/".e?? 2>/dev/null | head -1 | cut -d= -f2-)"
    case "$CAND" in
        ""|*"*"*) : ;;
        *) export DEEPSEEK_API_KEY="$CAND" ;;
    esac
fi

PY="${REPO_ROOT}/.venv/bin/python3"
[ -x "$PY" ] || PY="python3"

"$PY" - <<'PYEOF'
import json
import sys

sys.path.insert(0, ".")
from agent import session_reflect as sr  # noqa: E402
import mimir_constants  # noqa: E402

rep = sr.run(
    db_path=str(mimir_constants.get_mimir_data_dir() / "sessions_search.db"),
    persistent_path=str(mimir_constants.get_mimir_data_dir() / "persistent.json"),
    dry_run=False,
)
brief = {k: rep.get(k) for k in ("enabled", "wrote", "read_messages", "read_sessions",
                                 "candidates", "accepted", "added", "cost_cny",
                                 "cursor_before", "cursor_after", "budget_stop")}
print("[session-reflect] " + json.dumps(brief, ensure_ascii=False))

errs = rep.get("errors") or []
if errs:
    print("[session-reflect] ERRORS: " + json.dumps(errs, ensure_ascii=False), file=sys.stderr)
if rep.get("budget_stop"):
    print("[session-reflect] MONTH BUDGET HIT (cap CNY %.2f) — 已停写" % sr.MONTH_BUDGET_CNY,
          file=sys.stderr)
if errs or rep.get("budget_stop"):
    sys.exit(1)
PYEOF
exit $?
