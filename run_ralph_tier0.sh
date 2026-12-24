#!/usr/bin/env bash
set -euo pipefail

# If user-site .pth hooks hang startup (e.g. coverage auto-start under COVERAGE_*),
# run: MIMIR_TIER0_PYTHONNOUSERSITE=1 ./run_ralph_tier0.sh
# (skips ~/.local/.../site-packages; use a venv with deps if imports then fail.)
if [[ "${MIMIR_TIER0_PYTHONNOUSERSITE:-}" == "1" ]]; then
  export PYTHONNOUSERSITE=1
fi

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

# --- 自我隔离（2026-09-27 OOM 治本）------------------------------------------------
# 为什么：本脚本 Gate2 跑整仓 pytest（1365 例 / 872s / 内存峰值 4.0G）。若调用方位于
#   gateway 自己的 cgroup（MemoryMax=4G）内 ⇒ cgroup OOM ⇒ **主进程被 SIGKILL**
#   （2026-09-27 22:49:50 实证：journal `Failed with result 'oom-kill'`）。
# 做法：检测到在 gateway cgroup 内且尚未隔离 ⇒ 移交 scripts/pytest_isolated.sh --tier0，
#   由后者经 systemd-run --user --scope 在独立 cgroup 内运行。
#   MIMIR_PYTEST_ISOLATED=1 由包装设置，用于防递归（本守卫随即短路）。
if [[ "${MIMIR_PYTEST_ISOLATED:-}" != "1" && -x "${ROOT_DIR}/scripts/pytest_isolated.sh" ]]; then
  _tier0_cg="$(cut -d: -f3 /proc/self/cgroup 2>/dev/null || echo "")"
  if [[ "$_tier0_cg" == *mimiraether.service* ]]; then
    echo "[tier0] 在 gateway cgroup 内 ⇒ 移交 scripts/pytest_isolated.sh --tier0（防 OOM）"
    exec bash "${ROOT_DIR}/scripts/pytest_isolated.sh" --tier0 "$@"
  fi
fi

# --- 解释器单一真源（2026-09-12 F2）-------------------------------------------------
# 为什么：裸 python3（/usr/bin/python3）没有 torch / sentence-transformers，导致
#   ① chroma 嵌入解析失败 → 语义检索熔断（circuit OPEN）；
#   ② Gate2 的裸 python3 直写生产索引（2026-09-12 审计：805 夹具行 / 704 夹具向量）。
# 做法：默认优先项目 venv（与 gateway 运行时一致），可用 MIMIR_TIER0_PYTHON 覆盖。
if [[ -z "${MIMIR_TIER0_PYTHON:-}" ]]; then
  if [[ -x "${ROOT_DIR}/.venv/bin/python3" ]]; then
    MIMIR_TIER0_PYTHON="${ROOT_DIR}/.venv/bin/python3"
  else
    MIMIR_TIER0_PYTHON="$(command -v python3 || echo python3)"
  fi
fi
export MIMIR_TIER0_PYTHON
export PATH="$(dirname "${MIMIR_TIER0_PYTHON}"):${PATH}"
echo "[tier0] interpreter → ${MIMIR_TIER0_PYTHON}"

# --retry=N: Ralph Wiggum Loop — retry failing gates up to N times
RETRY_COUNT=0  # default: no retry
if [[ "${1:-}" =~ ^--retry=([0-9]+)$ ]]; then
  RETRY_COUNT="${BASH_REMATCH[1]}"
  echo "=== Ralph Wiggum Loop: --retry=${RETRY_COUNT}, ${RETRY_COUNT} consecutive fail(s) to abort ==="
elif [[ "${2:-}" =~ ^--retry=([0-9]+)$ ]]; then
  RETRY_COUNT="${BASH_REMATCH[1]}"
  echo "=== Ralph Wiggum Loop: --retry=${RETRY_COUNT}, ${RETRY_COUNT} consecutive fail(s) to abort ==="
fi

# --changed-only: incremental mode (git diff HEAD → test subset)
INCREMENTAL=false
ARG_POS=1
for arg in "$@"; do
  if [[ "$arg" == "--changed-only" ]]; then
    INCREMENTAL=true
  fi
done

if [ "$INCREMENTAL" = true ]; then
  CHANGED_FILES=$(git diff HEAD --name-only 2>/dev/null || echo "")
  CHANGED_COUNT=$(echo "$CHANGED_FILES" | grep -c . 2>/dev/null || echo "0")
  echo "=== --changed-only: ${CHANGED_COUNT} file(s) changed ==="
  if [ "${CHANGED_COUNT}" -gt 15 ] 2>/dev/null; then
    echo "*** >15 files changed, falling back to full run ***"
    INCREMENTAL=false
  fi
  # Audit log with audit hash
  mkdir -p "$ROOT_DIR/logs"
  AUDIT_HASH=$(echo "$CHANGED_FILES" | sha256sum | head -c 16)
  {
    echo "[$(date -Iseconds)] incremental-run | hash=${AUDIT_HASH} | files=${CHANGED_COUNT}"
    echo "$CHANGED_FILES"
    echo "---"
  } >> "$ROOT_DIR/logs/incremental-run.log"
fi

# --fidelity-gate: Change2Task 保真度门禁 (files/hunks/lines 比率 + 阈值报警)
FIDELITY=false
for arg in "$@"; do
  if [[ "$arg" == "--fidelity-gate" ]]; then
    FIDELITY=true
  fi
done

if [ "$FIDELITY" = true ]; then
  echo "=== --fidelity-gate: Change2Task 保真度检测 ==="
  cd "$ROOT_DIR"
  # 变更文件数 / hunks / lines 统计（git diff 默认 HEAD）
  DIFF_STAT=$(git diff HEAD --stat 2>/dev/null | tail -1 || echo "0 files changed")
  FILE_COUNT=$(echo "$DIFF_STAT" | grep -oP '^\s*\d+' || echo 0)
  FILES_CHANGED=$(git diff HEAD --name-only 2>/dev/null | grep -c . || echo 0)
  HUNK_COUNT=$(git diff HEAD 2>/dev/null | grep -c '^@@' || echo 0)
  LINE_ADD=$(git diff HEAD 2>/dev/null | grep -c '^+' || echo 0)
  LINE_DEL=$(git diff HEAD 2>/dev/null | grep -c '^-' || echo 0)
  TOTAL_LINES=$((LINE_ADD + LINE_DEL))
  echo "files=${FILES_CHANGED} | hunks=${HUNK_COUNT} | +${LINE_ADD} -${LINE_DEL}"

  # 结构漂移检测：跨文件重构/import变更 → 降级全量（OpenClaw 推论）
  STRUCTURAL=false
  if [ "${FILES_CHANGED}" -ge 3 ] 2>/dev/null; then
    IMPORT_CHANGES=$(git diff HEAD --name-only 2>/dev/null | grep -cE 'import|__init__|package|requirements|\.proto$|\.sql$' || echo 0)
    if [ "${IMPORT_CHANGES}" -gt 0 ] 2>/dev/null; then
      STRUCTURAL=true
      echo "*** 结构漂移检测：import/package/架构文件变更 → 建议全量测试 ***"
    fi
  fi

  # 保真度聚合分（Change2Task 权重：files 0.18 + hunks 0.20 + lines 0.28）
  if [ "${FILES_CHANGED}" -gt 0 ] 2>/dev/null && [ "${TOTAL_LINES}" -gt 0 ] 2>/dev/null; then
    # line/hunk 比率（Change2Task：≥0.50 且 ≤2.50）
    RATIO_LH=$(python3 -c "print(f'{(TOTAL_LINES / max(HUNK_COUNT,1)):.2f}')" 2>/dev/null || echo "0.00")
    # 简化保真度分：line覆盖率 vs file 数（>1 file = 上下文扩散）
    FIDELITY_SCORE=$(python3 -c "
fc=$FILES_CHANGED; tl=$TOTAL_LINES
# files 0.18: 1 file=1.0, 每多1文件-0.1；lines 0.28: 200±100行=1.0
f = max(0.0, 1.0 - (fc-1)*0.1)
l = min(1.0, tl/300)
score = 0.18*f + 0.28*l
print(f'{score:.2f}')
" 2>/dev/null || echo "0.00")
    echo "fidelity_score=${FIDELITY_SCORE} (基准 0.894) | line/hunk_ratio=${RATIO_LH}"

    # 阈值报警：<0.85 报警（OpenClaw 补丁：Change2Task 实测 0.894 是基线）
    if python3 -c "exit(0 if float('${FIDELITY_SCORE}') < 0.85 else 1)" 2>/dev/null; then
      echo "*** FIDELITY ALERT: score ${FIDELITY_SCORE} < 0.85 — 增量扫描可能在为测而测，考虑全量 ***"
      echo "[$(date -Iseconds)] fidelity-gate | score=${FIDELITY_SCORE} | files=${FILES_CHANGED} | hunks=${HUNK_COUNT} | lines=${TOTAL_LINES} | structural=${STRUCTURAL}" >> "$ROOT_DIR/logs/incremental-run.log"
    fi
  else
    echo "无变更或变更为空 — fidelity-gate 跳过"
  fi
fi

# --tool-quality: dump per-tool stats from tool_quality.db → JSON
TOOL_QUALITY=false
for arg in "$@"; do
  if [[ "$arg" == "--tool-quality" ]]; then
    TOOL_QUALITY=true
  fi
done

if [ "$TOOL_QUALITY" = true ]; then
  echo "=== --tool-quality: dumping tool quality stats ==="
  mkdir -p "$ROOT_DIR/docs/eval"
  cd "$ROOT_DIR"
  python3 -c '
import json, os, sys
sys.path.insert(0, ".")
from agent.tool_quality import ToolQualityManager
from datetime import datetime

qm = ToolQualityManager(enable_persistence=True)
report = qm.get_report()

report["generated"] = datetime.now().isoformat()
report["source"] = "tool_quality.db (via MIMIR_AETHER_HOME/data/)"

out_path = os.path.join(os.getcwd(), "docs", "eval", "tool-quality-20260730.json")
with open(out_path, "w") as f:
    json.dump(report, f, indent=2, ensure_ascii=False)
    print("Wrote {} tools / {} executions to {}".format(report["tools_tracked"], report["total_executions"], out_path))
'
  echo "=== --tool-quality: done ==="
  exit 0
fi

# --- Ralph Wiggum Loop helpers ---
ralph_retry_gate() {
  local gate_name="$1"
  local attempt=1
  local max_attempts=1
  [ "$RETRY_COUNT" -gt 0 ] && max_attempts=$((RETRY_COUNT + 1))
  local exit_code=0

  while [ "$attempt" -le "$max_attempts" ]; do
    if [ "$attempt" -gt 1 ]; then
      echo "=== Ralph Wiggum Loop: ${gate_name} attempt ${attempt}/${max_attempts} ==="
    fi
    # Run the gate body (passed as remaining args)
    shift
    set +e
    eval "$@"
    exit_code=$?
    set -e
    if [ "$exit_code" -eq 0 ]; then
      return 0
    fi
    if [ "$attempt" -lt "$max_attempts" ]; then
      echo "=== Gate ${gate_name} failed (exit ${exit_code}), saving error diff ==="
      # Save diff of failure context for debugging
      mkdir -p "$ROOT_DIR/logs"
      {
        echo "[$(date -Iseconds)] ralph-retry | gate=${gate_name} | attempt=${attempt} | exit=${exit_code}"
        echo "---"
      } >> "$ROOT_DIR/logs/ralph-wiggum.log"
      attempt=$((attempt + 1))
    else
      attempt=$((attempt + 1))
    fi
  done
  echo "*** Ralph Wiggum Loop: ${gate_name} failed after ${max_attempts} attempt(s) ***"
  return "$exit_code"
}

TARGET_FILES=(
  "cli.py"
  "api_service.py"
  "agent/core_loop.py"
  "agent/turn_loop.py"
  "agent/skill_funcs.py"
  "agent/delegate_subagent.py"
  "agent/llm_port.py"
  "agent/tool_port.py"
  "agent/session_port.py"
  "agent/checkpoint_port.py"
  "agent/kernel_overrides.py"
  "gateway/run.py"
  "gateway/session.py"
  "tools/code_execution_tool.py"
)

echo "=== Ralph Tier-0: Gate1 Syntax/Import ==="
_GATE1_OK=false
for _attempt in $(seq 1 $((RETRY_COUNT > 0 ? RETRY_COUNT + 1 : 1))); do
  if [ "$_attempt" -gt 1 ]; then
    echo "=== Ralph Wiggum Loop: Gate1 attempt ${_attempt}/$((RETRY_COUNT + 1)) ==="
  fi
  set +e
  (
    # --- A8/批4（2026-09-18 Mimir）: 全仓语法闸 + 归档域闸 ----------------------------
    # 批4（2026-09-18）：① `--root` 默认由 scripts/ 改为**本仓根**（补「空转绿盲区」：
    #   旧默认只扫 93 个文件，仓内 800+ .py 在视野外 —— 批4 首次真全仓扫即抓到
    #   agent/auto_retrospective.py 的孤儿三引号语法死）；
    #   ② 新增归档域 import 闸（清单单一真源 .mimir-archived-domains.txt，加行不改码）。
    # 为什么：Gate1 此前只 py_compile TARGET_FILES（cli.py / agent/*），scripts/ 整树
    #   在门禁视野外 ⇒ 提交级语法死不可见。实证：scripts/signal-deliver.py 第 28 行把
    #   行内注释写进 os.environ.get(...) 调用内（引入者 6b762b2），该文件任何调用立即
    #   SyntaxError: '(' was never closed —— 而同一 commit 的 tier0 仍报 PASS。
    # 做法：ast.parse 全树（不执行、不 import；任一坏文件 ⇒ 本闸 rc≠0 ⇒ Gate1 失败）。
    # 负控：tests/scripts/test_scripts_syntax_gate.py（坏样本必须被拒 + 孪生对照不误拦）。
    if ! "${MIMIR_TIER0_PYTHON:-python3}" scripts/check_scripts_syntax.py; then
      echo "*** Gate1 语法/归档域闸 FAILED: 见上方 SYNTAX-FAIL / ARCHIVED-IMPORT-FAIL 行 ***"
      exit 1
    fi

    # --- F2（2026-10-07 Mimir · 全清任务清单 #2 / 第 8 单）: run_health 告警读口 -------
    # 为什么：agent/run_health.py 越线时 append data/ops/run_health_alerts.jsonl，但
    #   **无外部消费者** ⇒ 「只写字段、无人被告知」：告警躺在 jsonl 里，发现它必须人工开文件。
    #   （接入前读数：grep -rln run_health_alerts --include=*.py . 只命中生产端 + 其单测。）
    # 做法：scripts/check_run_health_alerts.py 作独立读口，此处以 --gate 接进 Gate1。
    #   **--gate 的 rc 语义**：只对「出声通路故障」（台账缺失 / 不可读 / 坏行）非 0；
    #   「有告警」照常打印在本闸输出里（跨通道出声）但不判死 —— 否则一条告警会让
    #   本闸永久红（红久了就被绕过，等于没闸）。
    #   非 Mimir 主机（无 ~/.mimiraether）⇒ 脚本自查为 SKIP(0)，不假红。
    #   台账缺失再三分辨（既防假红也防假绿）：SKIP / NO_ALERTS_YET / MISSING。
    # 负控：--selftest（5 坏病例 + 4 孪生对照 + 1 非静默），再加
    #   tests/scripts/test_check_run_health_alerts.py（16 例，含 gate 模式两臂）。
    # 守卫式 if ! …; then exit 1; fi（防 `set +e` 吞码 —— 与上一条同族）。
    if ! "${MIMIR_TIER0_PYTHON:-python3}" scripts/check_run_health_alerts.py --selftest; then
      echo "*** Gate1 告警读口自证 FAILED（坏病例/孪生对照不成立，闸本身不可信）***"
      exit 1
    fi
    if ! "${MIMIR_TIER0_PYTHON:-python3}" scripts/check_run_health_alerts.py --gate; then
      echo "*** Gate1 告警读口 FAILED: 见上方 RUN_HEALTH_ALERTS 行（出声通路故障）***"
      exit 1
    fi
    # 位次说明（F2 第8单）：本段**前置于 cron 卫生闸**——Gate1 是 fail-fast，
    #   若前面有红灯（实测 cron 闸当前 fail=3），本读口的输出会被整段遮住，
    #   等于「接了闸但永远不响」⇒ 出声面不成立。前移只改报告次序，不改任何闸的判据。
    # --- B1/B3（2026-09-19 Mimir · 刘哥批）: cron 记账卫生闸 ------------------------
    # 为什么：jobs.json 里「停用无理由 / 启用但 deliver=local / next_run_at 冻结」三种形态
    #   都是「判据在盘上但没人读」——本轮自查实测 16/21 命中（含 1 条**启用中却静默**）。
    # 做法：只读 jobs.json 判 R1/R2/R3；CI 上无 ~/.mimiraether ⇒ 脚本自行 SKIP(0)，不假红。
    # 负控：--selftest 先跑（三坏病例 + 三孪生对照），再加 tests/scripts/test_check_cron_hygiene.py。
    # 守卫式 if ! …; then exit 1; fi（防 `set +e` 吞码 —— A8 自曝同族）。
    if ! "${MIMIR_TIER0_PYTHON:-python3}" scripts/check_cron_hygiene.py --selftest; then
      echo "*** Gate1 cron 卫生闸自证 FAILED（负控/孪生对照不成立，闸本身不可信）***"
      exit 1
    fi
    if ! "${MIMIR_TIER0_PYTHON:-python3}" scripts/check_cron_hygiene.py; then
      echo "*** Gate1 cron 记账卫生闸 FAILED: 见上方 [cron-hygiene] FAIL 行 ***"
      exit 1
    fi
    if [ "$INCREMENTAL" = true ]; then
      CHANGED_TARGETS=()
      for f in "${TARGET_FILES[@]}"; do
        if echo "$CHANGED_FILES" | grep -qxF "$f"; then
          CHANGED_TARGETS+=("$f")
        fi
      done
      if [ ${#CHANGED_TARGETS[@]} -gt 0 ]; then
        python3 -m py_compile "${CHANGED_TARGETS[@]}"
        python3 -c "print('incremental_ok')"
      else
        echo "(incremental: no changed TARGET_FILES, skipping)"
      fi
    else
      python3 -m py_compile "${TARGET_FILES[@]}"
      python3 <<'PY'
import importlib
mods = [
    "cli",
    "api_service",
    "agent.core_loop",
    "agent.turn_loop",
    "agent.skill_funcs",
    "agent.delegate_subagent",
    "agent.llm_port",
    "agent.tool_port",
    "agent.session_port",
    "agent.checkpoint_port",
    "agent.kernel_overrides",
    "agent.config_mixin",
    "agent.callers_mixin",
    "agent.exec_mixin",
    "agent.recovery_mixin",
    "gateway._shared",
    "gateway.run",
    "tools.code_execution_tool",
]
for m in mods:
    importlib.import_module(m)
print("import_ok")
PY
    fi
  )
  _GATE1_EXIT=$?
  set -e
  if [ "$_GATE1_EXIT" -eq 0 ]; then
    _GATE1_OK=true
    break
  fi
  if [ "$_attempt" -lt $((RETRY_COUNT > 0 ? RETRY_COUNT + 1 : 1)) ]; then
    echo "=== Gate1 failed (exit ${_GATE1_EXIT}), retry ==="
    mkdir -p "$ROOT_DIR/logs"
    echo "[$(date -Iseconds)] ralph-retry | gate=Gate1 | attempt=${_attempt} | exit=${_GATE1_EXIT}" >> "$ROOT_DIR/logs/ralph-wiggum.log"
  fi
done
if [ "$_GATE1_OK" != true ]; then
  echo "*** Ralph Wiggum Loop: Gate1 failed after $((RETRY_COUNT + 1)) attempt(s) ***"
  exit "$_GATE1_EXIT"
fi

echo "=== Ralph Tier-0: Gate2 Parity Tests ==="
_GATE2_OK=false

# --- N11（2026-09-18 Mimir）: Gate2 失败名单必须留痕 ---------------------------------
# 为什么：偶发红（同一条命令多次跑命中 1 次失败）此前只留在 stdout —— 名字抓不到 ⇒ 等于没发生。
# 做法：Gate2 三处 pytest 统一走本函数：显式 -rf（强制打印 FAILED 名单，避免 pytest 默认 -r 版本漂移）
#       + 全文追加到 logs/ralph-gate2-failures.txt（logs/ 已在 .gitignore；只追加不覆盖）。
# 退出码语义不变：脚本顶部 set -o pipefail ⇒ 管道取 pytest 的退出码，用 PIPESTATUS[0] 取真值。
# --- 2026-12-24 Mimir: flaky 捕获（跑两遍，第二遍仍红才算真红）--------------------
# 为什么：2026-12-24 自我审计发现全量 pytest 有 3 条**不可复现**的失败
#   （test_b3r1_impl_contract 2 条 + test_t110_soul_injector_truth_source 1 条）。
#   单文件连跑 3 次 13 passed · `pytest --lf` 重跑 none · 161 文件全 prefix 不复现。
#   根因不是源码缺陷，是**测试面不可信**：红时分不清「真缺陷」还是「偶发」，
#   绿时同样分不清 => 测试信号本身失去判据价值（详见 docs/TEST_FLAKY_CAPTURE.md）。
# 做法：首次跑红时，用 `--lf`（lastfailed）**只重跑失败的那些**：
#   - 第二遍全绿 => 判 flaky，记入 logs/ralph-flaky.txt，**返回 0**（不阻断门禁）
#   - 第二遍仍红 => 真失败，返回原退出码（门禁照常判红）
# 为什么用 --lf 而不是整条命令重跑：只重跑失败子集，成本 ≈ 失败条数而非全量 3418 条。
# 可关：MIMIR_FLAKY_CAPTURE=0（回退到旧行为：一遍定生死）
# 台账：logs/ralph-flaky.txt（只追加不覆盖；logs/ 已在 .gitignore）
_gate2_pytest() {
  mkdir -p "$ROOT_DIR/logs"
  local _ledger="$ROOT_DIR/logs/ralph-gate2-failures.txt"
  echo "[$(date -Iseconds)] === Gate2 pytest: $*" >> "$_ledger"
  python3 -m pytest -q -rf --tb=line "$@" 2>&1 | tee -a "$_ledger"
  local _rc="${PIPESTATUS[0]}"
  if [ "$_rc" -eq 0 ] || [ "${MIMIR_FLAKY_CAPTURE:-1}" != "1" ]; then
    return "$_rc"
  fi
  # 首次红 => 用 --lf 只重跑失败子集
  local _flaky_ledger="$ROOT_DIR/logs/ralph-flaky.txt"
  echo "[$(date -Iseconds)] === flaky-capture retry(--lf): $* (first rc=$_rc)" >> "$_flaky_ledger"
  python3 -m pytest -q -rf --tb=line --lf "$@" 2>&1 | tee -a "$_flaky_ledger"
  local _rc2="${PIPESTATUS[0]}"
  if [ "$_rc2" -eq 0 ]; then
    echo "[$(date -Iseconds)] FLAKY(判为偶发，不阻断门禁): $*" >> "$_flaky_ledger"
    echo "(flaky-capture: first rc=$_rc -> --lf retry rc=0 => 判 flaky，不阻断；详见 logs/ralph-flaky.txt)"
    return 0
  fi
  echo "[$(date -Iseconds)] REAL-FAIL(两遍均红): $* (rc1=$_rc rc2=$_rc2)" >> "$_flaky_ledger"
  echo "(flaky-capture: first rc=$_rc -> --lf retry rc=$_rc2 => 两遍均红，判真失败)"
  return "$_rc"
}
for _attempt in $(seq 1 $((RETRY_COUNT > 0 ? RETRY_COUNT + 1 : 1))); do
  if [ "$_attempt" -gt 1 ]; then
    echo "=== Ralph Wiggum Loop: Gate2 attempt ${_attempt}/$((RETRY_COUNT + 1)) ==="
  fi
  set +e
  (
    if [ "$INCREMENTAL" = true ]; then
      CHANGED_TEST_FILES=$(echo "$CHANGED_FILES" | grep -E '^(tests/agent/test_|tests/).*\.py$' | tr '\n' ' ')
      if [ -n "$CHANGED_TEST_FILES" ]; then
        echo "(incremental: running ${CHANGED_COUNT} changed test file(s))"
        _gate2_pytest $CHANGED_TEST_FILES
      else
        echo "(incremental: no test files changed, skipping)"
      fi
    else
_gate2_pytest \
  tests/agent/test_agent_loop.py \
  tests/agent/test_agent_loop_edge.py \
  tests/agent/test_code_execution_tool_env.py \
  tests/agent/test_code_execution_remote_mock.py \
  tests/agent/test_code_execution_tool_schema.py \
  tests/agent/test_delegate_subagent_semantics.py \
  tests/agent/test_delegate_subagent_integration.py \
  tests/agent/test_skill_funcs.py \
  tests/agent/test_security_fencer_and_paths.py \
  tests/agent/test_turn_loop_budget.py \
  tests/agent/test_write_file_arg_repair.py \
  tests/agent/test_hermes_tool_name_align.py \
  tests/agent/test_cli_arg_boundaries.py \
  agent/test_m3_cli_quick_task_slice.py \
  agent/test_m3_api_chat_slice.py \
  tests/agent/test_e006_health_endpoint.py \
  agent/test_m4_auxiliary_http_slice.py \
  agent/test_m5_kernel_replaceability_slice.py \
  agent/test_m5_entry_llm_injection_slice.py \
  agent/test_m5_tool_port_slice.py \
  agent/test_m5_entry_tool_injection_slice.py \
  agent/test_m5_session_restore_port_slice.py \
  agent/test_m5_entry_session_injection_slice.py \
  agent/test_m5_session_db_factory_slice.py \
  agent/test_m5_checkpoint_port_slice.py \
  agent/test_m5_entry_checkpoint_injection_slice.py \
  agent/test_m5_kernel_bundle_slice.py \
  agent/test_m5_gateway_session_db_slice.py \
  tests/agent/test_mimir_paths_resolution.py \
  tests/agent/test_recovery_mixin_code_errors.py \
  tests/agent/test_gateway_mixin_import_smoke.py \
  tests/agent/test_exec_mixin_imports.py \
  tests/agent/test_agent_loop_integration.py \
  tests/agent/test_agent_loop_edge.py \
  tests/agent/test_skill_evolution.py \
  tests/agent/test_self_evolution_jepa.py \
  tests/agent/test_skill_evolution_smoke.py \
  tests/agent/test_self_evolution_smoke.py \
  tests/agent/test_e007_evolution_security.py \
  tests/test_mimir_cli_smoke.py \
  tests/test_e008_task_runner_compat.py \
  tests/test_mimir_cli_chat_decouple.py \
  tests/agent/test_skill_evolution_e009.py \
  tests/agent/test_conversation_nudges.py \
  tests/agent/test_wm_voe_learning.py \
  tests/agent/test_evolution_loop_integration.py \
  tests/agent/test_e012_jepa_session_hook.py \
  tests/agent/test_intent_action_guard.py \
  tests/agent/test_rate_limit_tracker_lock.py \
  tests/agent/test_e006_tool_call_sql.py \
  tests/agent/test_e006_monitor.py \
  tests/agent/test_e011_monitor_duration.py \
  tests/gateway/test_e010_shared_symbol_bindings.py \
  tests/gateway/test_e011_session_hygiene_bindings.py \
  tests/agent/test_e011_agent_import_bindings.py \
  tests/agent/test_async_bridge_stab02.py \
  tests/test_feishu_ws_dispatch.py \
  tests/test_run_agent_activity.py \
  tests/agent/test_tool_guard_paths.py \
  tests/agent/test_skills_qa_ghost_scope.py \
  tests/security/test_deny_fragment_boundaries.py \
  tests/agent/test_evolution_rollback_stab05.py \
  tests/contract/test_runtime_path_independence_ind02.py \
  tests/contract/test_mimir_session_db_ind03.py \
  tests/contract/test_mimicore_openclaw_boundary_ind04.py \
  tests/contract/test_no_simulated_evolution_ievo01.py \
  tests/contract/test_evolution_tier0_manifest_ievo02.py \
  tests/contract/test_observability_sot_ievo03.py \
  tests/contract/test_evolution_eval_ievo04.py \
  tests/agent/test_ievo05_monitor_insights_regression.py \
  tests/contract/test_monitor_insights_ievo05.py \
  tests/contract/test_ievo06_wave_e_closeout.py \
  tests/contract/test_d5_adr_evolution_canonical.py \
  tests/contract/test_clearance_done.py \
  tests/contract/test_horizon_sem_sem01.py \
  tests/contract/test_horizon_sem_sem02.py \
  tests/contract/test_horizon_sem_sem03.py \
  tests/tools/test_chroma_session_indexer.py \
  tests/tools/test_session_search_semantic.py \
  tests/tools/test_memory_retrieval_benchmark_semantic.py \
  tests/contract/test_horizon_sem_sem04.py \
  tests/contract/test_horizon_sem_sem05.py \
  tests/contract/test_horizon_sem_sem06.py \
  tests/contract/test_horizon_sem_sem07.py \
  tests/tools/test_sem05_smoke.py \
  tests/contract/test_iqevo06_closeout.py \
  tests/contract/test_horizon_iqevo_wave2.py \
  tests/contract/test_horizon_iqevo_wave3.py \
  tests/contract/test_horizon_obs_b1_01.py \
  tests/contract/test_horizon_obs_b1_02.py \
  tests/contract/test_horizon_obs_b1_03.py \
  tests/contract/test_horizon_aut_autonomy.py \
  tests/contract/test_horizon_iqevo_wave4.py \
  tests/contract/test_horizon_iqevo_wave5.py \
  tests/contract/test_horizon_iqevo_wave6.py \
  tests/contract/test_horizon_iqevo_wave7_1c.py \
  tests/contract/test_horizon_iqevo_wave7_intent.py \
  tests/agent/test_cross_session_grain_b.py \
  tests/contract/test_horizon_iqevo_wave8_grain_b.py \
  tests/agent/test_bridge_wave9.py \
  tests/contract/test_horizon_bridge_wave9.py \
  tests/tools/test_wave6_evidence.py \
  tests/tools/test_search_first_audit.py \
  tests/tools/test_session_search_usage_baseline.py \
  tests/tools/test_label_intent_offline.py \
  tests/agent/test_analysis_artifact_guidance.py \
  tests/agent/test_feedback_collector.py \
  tests/agent/test_auto_tuner_wave5.py \
  tests/tools/test_chroma_incremental.py \
  tests/gateway/test_skip_db_index_contract.py \
  tests/agent/test_post_close_analysis.py \
  tests/agent/test_tool_outcome.py \
  tests/agent/test_skill_curator_lifecycle.py \
  tests/contract/test_horizon_herm_cur_02.py \
  tests/agent/test_tool_call_cache_metrics.py \
  tests/contract/test_horizon_herm_tgr_02.py \
  tests/agent/test_subdirectory_hints_prompt.py \
  tests/contract/test_horizon_herm_sdh_02.py \
  tests/agent/test_agent_loop_reasoning_backfill.py \
  tests/agent/test_tool_quality_wiring.py \
  tests/agent/test_tool_quality_prompt_filter.py \
  tests/contract/test_horizon_os_tqm_02.py \
  tests/tools/test_session_search_fusion_rank.py \
  tests/contract/test_horizon_os_sch_02.py \
  tests/agent/test_think_scrubber.py \
  tests/contract/test_horizon_herm_scr_01.py \
  tests/agent/test_redact_rules.py \
  tests/contract/test_horizon_herm_red_02.py \
  tests/agent/test_context_references_feishu.py \
  tests/contract/test_horizon_herm_ctx_02.py \
  tests/agent/test_skill_description_reviewer.py \
  tests/contract/test_horizon_os_rev_01.py \
  tests/agent/test_tool_ranker.py \
  tests/contract/test_horizon_os_tool_srch_01.py \
  tests/contract/test_horizon_p3_xsr_01.py \
  tests/agent/test_cross_session_retrieval_l2.py \
  tests/contract/test_horizon_p3_xsr_02.py \
  tests/agent/test_cross_session_retrieval_l3.py \
  tests/contract/test_horizon_p3_xsr_03.py \
  tests/contract/test_horizon_engine_ws_01.py \
  tests/contract/test_horizon_engine_rollback_01.py \
  tests/agent/test_cross_session_retrieval_feishu.py \
  tests/contract/test_horizon_ops_l2_feishu_01.py \
  tests/agent/test_memory_write_facade_p3w.py \
  tests/contract/test_horizon_engine_p3w_01.py \
  tests/contract/test_horizon_engine_gw_01.py \
  tests/agent/test_conversation_nudges.py \
  tests/agent/test_persistent_single_writer_ind05.py \
  tests/agent/test_world_model_spike.py \
  tests/agent/test_wm_voe_learning.py \
  tests/agent/test_wm_voe_learning_p11.py \
  tests/agent/test_search_first_guard.py \
  tests/agent/test_verify_before_report_guard.py \
  tests/agent/test_persistent_store_akl.py \
  tests/agent/test_context_compressor_await.py \
  tests/agent/test_compress_threshold_source.py \
  tests/agent/test_run_context.py \
  tests/agent/test_run_context_x_series.py \
  tests/test_env_loader_injection_precedence.py \
  tests/contract/test_no_forced_dotenv_override.py \
  tests/scripts/test_install_git_hooks_chain.py \
  tests/scripts/test_attribution_trailer.py \
  tests/scripts/test_who_did.py \
  tests/scripts/test_pre_push_guard.py \
  tests/scripts/test_b9_weekly_metrics.py \
  tests/scripts/test_mech_checks_runner.py \
  tests/gateway/test_foreign_amend_guard.py \
  tests/gateway/test_hygiene_compress_observability.py \
  tests/agent/test_next_session_latest_section.py \
  tests/agent/test_compress_unified_caliber.py \
  tests/agent/test_tuned_clamp_observability.py \
  tests/gateway/test_wake_gate_wiring.py \
  tests/gateway/test_wake_gate_observability.py \
  tests/gateway/test_buzz_watcher_ledger.py \
  tests/contract/test_compressor_bounds_enforced.py \
  tests/agent/test_execution_recorder_session_identity.py \
  tests/agent/test_summary_llm_model_name.py \
  tests/agent/test_rs14_entity_carryover.py \
  tests/agent/test_probe_attest.py \
  tests/agent/test_compress_cooldown.py \
  tests/agent/test_compress_attribution.py
      # --- U10（2026-09-12 刘哥批「门禁扩 tests/ 整树」）---
      # 显式清单维护不了：69/187 个 tests/ 文件既不在 Gate2 也不在 CI ⇒「假绿区间」
      # （修复有测试、门禁不执行——8/12 tool_quality 过滤器、9/12 skip_db 契约均踩过）。
      # 2026-09-23（Mimir）：**注释行也算「已覆盖」** ⇒ 两个文件被注释里的路径名永久豁免：
      #   tests/scripts/test_check_cron_hygiene.py（含 33 条闸臂）、
      #   tests/scripts/test_scripts_syntax_gate.py
      #   实测：含注释判 124 gap / 剔除注释判 126 gap（差集即被掩盖的 2 件；两件均绿 44 passed）。
      #   修法 = 先 grep -v '^\s*#' 再抽路径（量具修正，非放宽）：注释提及 ≠ 门禁执行。
      # 自维护做法：每次跑时用 find 对比本脚本内嵌清单，只补跑「清单外的 tests/ 文件」，
      # 新加测试文件自动纳入 → 结构性消除假绿，且不产生重复收集（清单内文件不重跑）。
      _GATE2_EXPLICIT_EXIT=$?
      _GATE2_TREE_GAP=$(comm -23 \
        <(find "$ROOT_DIR/tests" -name 'test_*.py' | sed "s|^$ROOT_DIR/||" | sort) \
        <(grep -vE '^[[:space:]]*#' "$ROOT_DIR/run_ralph_tier0.sh" \
          | grep -oE 'tests/[A-Za-z0-9_/]+\.py' | sort -u) \
        | tr '\n' ' ')
      _GATE2_SWEEP_EXIT=0
      if [ -n "${_GATE2_TREE_GAP// /}" ]; then
        echo "(U10 full-tree sweep: $(echo $_GATE2_TREE_GAP | wc -w) tests/ file(s) absent from explicit list)"
        _gate2_pytest $_GATE2_TREE_GAP
        _GATE2_SWEEP_EXIT=$?
      else
        echo "(U10 full-tree sweep: no gap — explicit list already covers tests/ tree)"
      fi
      # --- N11（2026-09-18 Mimir）: 子模块测试整树在门禁视野外（advisory，默认不改变门禁结论）---
      # 实测（2026-09-18）：mimicore/tests 共 14 个 test 文件 / 390 例，在本脚本与 .github/workflows 中
      #   **被引用 0 次** ⇒ 与 U10 修掉的「假绿区间」同族，只是发生在子模块里（U10 的 find 只扫 $ROOT_DIR/tests）。
      # 实测红（2026-09-18）：13 failed / 368 passed / 9 skipped ——
      #   11 例 = mimicore/cli/commands.py 缺 import（hashlib L68 / argparse L525；引入 2026-04-06 da3b131）；
      #   2 例 = mimicore/tests/test_gateway.py 语义漂移（delete 返回 False / fence {"allowed": False}）。
      # 为什么不直接阻断：会让 CI 立刻变红并卡住所有人 push —— 那是子模块 owner 的修复决定，不是门禁的单方改动。
      # 转阻断：MIMIR_TIER0_SUBMODULE_STRICT=1
      if [ -d "$ROOT_DIR/mimicore/tests" ]; then
        echo "(N11 submodule sweep: mimicore/tests — advisory, 不参与门禁判定)"
        mkdir -p "$ROOT_DIR/logs"
        _N11_EXIT=0
        python3 -m pytest -q -rf --tb=no "$ROOT_DIR/mimicore/tests" 2>&1 \
          | tee -a "$ROOT_DIR/logs/ralph-gate2-failures.txt" || _N11_EXIT=$?
        if [ "$_N11_EXIT" -ne 0 ]; then
          echo "(N11 submodule sweep: rc=$_N11_EXIT — 子模块测试红，详见 logs/ralph-gate2-failures.txt)"
          if [ "${MIMIR_TIER0_SUBMODULE_STRICT:-0}" = "1" ]; then
            exit "$_N11_EXIT"
          fi
        fi
      else
        # 批4b（2026-09-18）：归档后此分支**沉默跳过** —— 而「沉默跳过」与「跑过且 0 例」
        # 在日志上不可区分（同族：扫描面缺失被读成真值）。故显式打一行。
        echo "(N11 submodule sweep: mimicore/tests 不在主树（已归档）—— 本档跳过，非「跑过且 0 例」)"
      fi
      # 退出码合并：只看最后一条命令会把显式清单的失败吞掉
      if [ "$_GATE2_EXPLICIT_EXIT" -ne 0 ]; then
        exit "$_GATE2_EXPLICIT_EXIT"
      fi
      exit "$_GATE2_SWEEP_EXIT"
    fi
  )
  _GATE2_EXIT=$?
  set -e
  if [ "$_GATE2_EXIT" -eq 0 ]; then
    _GATE2_OK=true
    break
  fi
  if [ "$_attempt" -lt $((RETRY_COUNT > 0 ? RETRY_COUNT + 1 : 1)) ]; then
    echo "=== Gate2 failed (exit ${_GATE2_EXIT}), retry ==="
    mkdir -p "$ROOT_DIR/logs"
    echo "[$(date -Iseconds)] ralph-retry | gate=Gate2 | attempt=${_attempt} | exit=${_GATE2_EXIT}" >> "$ROOT_DIR/logs/ralph-wiggum.log"
  fi
done
if [ "$_GATE2_OK" != true ]; then
  echo "*** Ralph Wiggum Loop: Gate2 failed after $((RETRY_COUNT + 1)) attempt(s) ***"
  exit "$_GATE2_EXIT"
fi

echo "=== Ralph Tier-1: Gate3 Core E2E (mocked LLM) ==="
# A5（2026-09-18 · 刘哥批）: Gate3 失败名单同样留痕 —— 与 Gate2/N11 同一台账纪律：
# -rf 强制打印 FAILED 名单 + 全文追加 logs/ralph-gate2-failures.txt（此前裸跑 pytest，偶发红名字丢失 = 等于没发生）。
# 退出码经 _gate2_pytest 的 PIPESTATUS[0] 取真值，语义不变。
_gate2_pytest tests/agent/test_tier1_e2e_agent.py

echo "=== Advisory: .openclaw literals (non-blocking) ==="
python3 scripts/warn_openclaw_literals.py || true

echo "=== Ralph Tier-0/1: PASS ==="
