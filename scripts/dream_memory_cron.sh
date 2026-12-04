#!/usr/bin/env bash
# 梦境记忆蒸馏 — 每日 cron 入口
# 注意：不 source .env（该文件中的 DEEPSEEK_API_KEY 常为 *** 占位符）。
#      真实 key 通过 provider_registry.credential_pool 解析，与 Gateway 同源。
set -euo pipefail

# 尝试从 symlink 解析真源路径，找不到则硬编码回退
if [ -L "$0" ]; then
    REAL_PATH="$(readlink -f "$0")"
else
    REAL_PATH="$0"
fi
SCRIPT_DIR="$(cd "$(dirname "$REAL_PATH")" && pwd)"

# MimirAether 源码根目录
if [ -d "$SCRIPT_DIR/../agent" ] && [ -d "$SCRIPT_DIR/../.venv" ]; then
    REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
else
    # 回退：cron 执行时 $0 可能是 ~/.mimiraether/scripts/ 下的副本
    # 尝试从已知路径解析
    for CANDIDATE in \
        "/home/$(id -un)/src/MimirAether" \
        "$HOME/src/MimirAether" \
        "$(dirname "$SCRIPT_DIR")/.." \
    ; do
        if [ -d "$CANDIDATE/agent" ] && [ -d "$CANDIDATE/.venv" ]; then
            REPO_ROOT="$CANDIDATE"
            break
        fi
    done
fi

if [ -z "${REPO_ROOT:-}" ]; then
    echo "ERROR: Cannot find MimirAether source root (agent/ + .venv/ required)" >&2
    exit 1
fi

cd "$REPO_ROOT"

# 激活虚拟环境
if [ -d ".venv" ]; then
    source .venv/bin/activate
fi

# 3 (2026-10-06): 走 cli_main ⇒ 退出码即结论（失败 rc=1）。
# 旧版直调 sync_run_dream_cycle 只打印报告、永远 rc=0 ⇒ gateway 侧
# cron_mixin.py:930 判的是 rc ⇒ 永远记 ok ⇒ 失败静默（违规矩 4）。
# 失败时 stderr 带 DREAM-DISTILL-FAILED 标记，gateway 把 stdout+stderr
# 一起投递给 job 的 deliver 目标（feishu）⇒ 真有人被告知。
python3 -c "
import sys
sys.path.insert(0, '.')
from agent.dream_memory import cli_main
sys.exit(cli_main())
"

# ── R4 会话相教训（D2 · 2026-12-04）─────────────────────────────────────────
# 位置 = 蒸馏维护步骤之「后」，理由（写进 commit 正文的判断件）：
#   1) 蒸馏是记忆面主路径（写 kd/lp/bc 三数组 + MEMORY.md），会话相只读会话库、只写
#      独立键 memory.learned_from_sessions；放在之后 ⇒ 主路径先落盘，会话相即使失败
#      （无凭证 / LLM 超时 / 预算触顶）也不会让主路径产物半途而废。
#   2) 两者无数据依赖（会话相读已归档会话库，不读蒸馏的产物），故顺序只影响故障隔离，
#      不影响正确性——唯一硬约束是「不得改变本脚本退出码」。
# 失败隔离：子脚本失败 ⇒ stderr 打标记 + 子脚本内写告警件；本脚本 rc 不变（维护已成功）。
# 回滚：export MIMIR_SESSION_REFLECT=0（子脚本读到非 1 即跳过，零写入）。
MIMIR_SESSION_REFLECT="${MIMIR_SESSION_REFLECT:-1}" \
bash "$REPO_ROOT/scripts/session_reflect_nightly.sh" || \
    echo "SESSION-REFLECT-FAILED（梦境维护已完成；会话相失败见告警件）" >&2
