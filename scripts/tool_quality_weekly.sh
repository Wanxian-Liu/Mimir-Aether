#!/usr/bin/env bash
# IQ-EVO-36: print top-5 tools by ok% from tool_quality.db
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export MIMIR_AETHER_HOME="${MIMIR_AETHER_HOME:-$HOME/.mimiraether}"
# 议题五（2026-12-27）：本入口 import agent.* ⇒ 必须项目 .venv。裸 python3（系统解释器）
# 实测 ModuleNotFoundError: No module named 'aiohttp'（agent/__init__ 拉依赖），缺失即 fail-fast。
PYTHON_BIN="${ROOT}/.venv/bin/python3"
if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "tool_quality_weekly: FATAL missing ${PYTHON_BIN} (project venv required)" >&2
  exit 2
fi
"${PYTHON_BIN}" - <<'PY'
from agent.tool_quality import ToolQualityManager

qm = ToolQualityManager(enable_persistence=True)
report = qm.get_report()
tools = sorted(report.get("tools", []), key=lambda t: t.get("success_rate", 0), reverse=True)[:5]
print("tool_quality top5 (success_rate):")
for t in tools:
    print(f"  {t.get('tool')}: ok%={t.get('success_rate')} calls={t.get('calls')}")
if not tools:
    print("  (no persisted tool rows — documented empty)")
PY
