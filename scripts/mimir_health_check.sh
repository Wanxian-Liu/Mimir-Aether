#!/usr/bin/env bash
# ============================================================
# mimir_health_check.sh — MimirAether 就绪探针 R1-R10
# 对标: docs/MIMIR_EV_L_INDUSTRIAL_LEARNING.md §10
# 用法: bash scripts/mimir_health_check.sh [--json] [--quick]
#   --json  机器可读 JSON 输出
#   --quick 仅 R1-R5（必须 5 条）
# ============================================================
set -uo pipefail
# 注意：不用 set -e — 健康检查应跑完全部探针，不因单条失败而退出

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

PASS=0; FAIL=0; WARN=0; MANUAL=0
JSON_MODE=false; QUICK_MODE=false
RESULTS=()

# --- 参数解析 ---
for arg in "$@"; do
  case "$arg" in
    --json) JSON_MODE=true ;;
    --quick) QUICK_MODE=true ;;
  esac
done

# --- 路径解析 ---
# Resolution order, double-nesting-safe (2026-09-26): $HOME is already the
# runtime root inside agent sandboxes, so ``$HOME/.mimiraether`` would become
# <root>/.mimiraether and the probes would silently miss their logs.
if [ -n "${MIMIR_AETHER_HOME:-}" ]; then
  MIMIR_HOME="$MIMIR_AETHER_HOME"
elif [ -n "${MIMIR_HOME:-}" ]; then
  :  # provided by the caller (RS19 runner exports it)
elif [ "$(basename "$HOME")" = ".mimiraether" ]; then
  MIMIR_HOME="$HOME"
else
  MIMIR_HOME="$HOME/.mimiraether"
fi
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AGENT_LOG="${MIMIR_HOME}/logs/agent.log"
TRUNCATE_BASELINE=19  # legacy full-log snapshot (2026-05-20); R4 uses since-gateway-start
TRUNCATE_SINCE_START_MAX="${MIMIR_TRUNCATE_SINCE_START_MAX:-10}"  # Level 3 TRUNCATE since last "Gateway running" line
MONITOR_ERROR_RATE_MAX="${MIMIR_MONITOR_ERROR_RATE_THRESHOLD:-0.10}"

# --- 辅助函数 ---
now() { date '+%Y-%m-%dT%H:%M:%S'; }

log_result() {
  local id="$1" status="$2" detail="$3"
  RESULTS+=("{\"id\":\"$id\",\"status\":\"$status\",\"detail\":\"$detail\"}")
  case "$status" in
    PASS) ((PASS++))
          $JSON_MODE || echo -e "  ${GREEN}[PASS]${NC} $id — $detail" ;;
    FAIL) ((FAIL++))
          $JSON_MODE || echo -e "  ${RED}[FAIL]${NC} $id — $detail" ;;
    WARN) ((WARN++))
          $JSON_MODE || echo -e "  ${YELLOW}[WARN]${NC} $id — $detail" ;;
    MANUAL) ((MANUAL++))
          $JSON_MODE || echo -e "  ${YELLOW}[MANUAL]${NC} $id — $detail" ;;
  esac
}

# --- R1: tier0 全绿 ---
check_r1() {
  local tier0_out
  if [ -f "$REPO_ROOT/run_ralph_tier0.sh" ]; then
    # 2026-09-27 OOM 定因：tier0 会在 gateway 自己的 4G cgroup 内跑整仓 pytest
    # （1365 例 / 872s / 峰值 4.0G）⇒ cgroup OOM ⇒ 主进程被 SIGKILL。
    # 改走隔离包装（独立 scope）；包装缺失时退化为旧行为（不静默）。
    if [ -x "$REPO_ROOT/scripts/pytest_isolated.sh" ]; then
      tier0_out=$(cd "$REPO_ROOT" && bash scripts/pytest_isolated.sh --tier0 2>&1) && rc=0 || rc=$?
    else
      tier0_out=$(cd "$REPO_ROOT" && bash run_ralph_tier0.sh 2>&1) && rc=0 || rc=$?
    fi
    if [ "$rc" -eq 0 ]; then
      log_result "R1" "PASS" "tier0 exit 0"
    else
      # 提取最后几行失败信息
      local tail_info
      tail_info=$(echo "$tier0_out" | tail -5 | tr '\n' ' ')
      log_result "R1" "FAIL" "tier0 exit $rc — $tail_info"
    fi
  else
    log_result "R1" "FAIL" "run_ralph_tier0.sh not found at $REPO_ROOT"
  fi
}

# --- R2: Gateway 进程存活 ---
check_r2() {
  local procs
  procs=$(pgrep -af 'gateway/run.py' 2>/dev/null || true)
  if [ -n "$procs" ]; then
    local pid
    pid=$(echo "$procs" | head -1 | awk '{print $1}')
    log_result "R2" "PASS" "pid=$pid"
  else
    log_result "R2" "FAIL" "no gateway/run.py process found"
  fi
}

# --- R3: Health 端点 ---
check_r3() {
  local health_port="${MIMIR_PORT:-18999}"
  local health attempt
  health=""
  for attempt in 1 2 3; do
    health=$(curl -s --max-time 5 "http://127.0.0.1:${health_port}/health" 2>/dev/null || true)
    if echo "$health" | grep -q '"status"' 2>/dev/null; then
      log_result "R3" "PASS" "$health"
      return
    fi
    [ "$attempt" -lt 3 ] && sleep 2
  done
  log_result "R3" "FAIL" "health endpoint unreachable or no status field — got: ${health:-timeout/empty}"
}

# --- R3b: Monitor fields on /health (OBS-B1-02) ---
check_r3b() {
  local health_port="${MIMIR_PORT:-18999}"
  local health detail rc
  health=$(curl -s --max-time 5 "http://127.0.0.1:${health_port}/health" 2>/dev/null || true)
  if ! echo "$health" | grep -q '"status"' 2>/dev/null; then
    log_result "R3b" "WARN" "skipped — health unavailable"
    return
  fi
  # three-state passthrough (2026-09-27): /health's `agent` already carries a
  # third state, `insufficient_samples` (explicit design in
  # monitor.get_agent_error_rate_detail - over threshold but samples too few).
  # The old form collapsed it into FAIL together with `degraded`, so
  # small-sample jitter impersonated a real incident.
  # Mapping: 0=ok / 2=insufficient_samples(WARN) / 1=degraded(FAIL).
  detail=$(printf '%s' "$health" | MIMIR_MONITOR_ERROR_RATE_THRESHOLD="$MONITOR_ERROR_RATE_MAX" python3 -c '
import json, os, sys
h = json.load(sys.stdin)
rate = float(h.get("agent_error_rate") or 0)
thresh = float(os.environ.get("MIMIR_MONITOR_ERROR_RATE_THRESHOLD", "0.10"))
agent = h.get("agent", "ok")
reason = h.get("agent_error_reason", "?")
calls = h.get("agent_error_calls", "?")
need = h.get("agent_error_min_samples", "?")
p95 = h.get("agent_tool_p95_ms", 0)
print(f"agent={agent} reason={reason} rate={rate:.4f} max={thresh} calls={calls}/{need} p95_ms={p95}")
if agent == "degraded":
    sys.exit(1)
if agent == "insufficient_samples":
    sys.exit(2)
' 2>/dev/null) && rc=0 || rc=$?
  if [ "$rc" -eq 0 ]; then
    log_result "R3b" "PASS" "$detail"
  elif [ "$rc" -eq 2 ]; then
    log_result "R3b" "WARN" "insufficient samples (not a failure) - $detail"
  else
    log_result "R3b" "FAIL" "${detail:-monitor check failed}"
  fi
}

# --- R4: TRUNCATE 基线（since last gateway start） ---
check_r4() {
  if [ -f "$AGENT_LOG" ]; then
    local count start_line
    start_line=$(grep -n 'Gateway running with' "$AGENT_LOG" 2>/dev/null | tail -1 | cut -d: -f1 || true)
    if [ -n "$start_line" ]; then
      count=$(tail -n +"$start_line" "$AGENT_LOG" 2>/dev/null | grep -c 'Level 3 TRUNCATE' 2>/dev/null || true)
    else
      count=$(grep -c 'Level 3 TRUNCATE' "$AGENT_LOG" 2>/dev/null || true)
    fi
    count=${count:-0}
    if [ "$count" -le "$TRUNCATE_SINCE_START_MAX" ]; then
      log_result "R4" "PASS" "Level3 TRUNCATE since start=$count (max=$TRUNCATE_SINCE_START_MAX)"
    else
      log_result "R4" "FAIL" "Level3 TRUNCATE since start=$count (max=$TRUNCATE_SINCE_START_MAX; legacy baseline=$TRUNCATE_BASELINE)"
    fi
  else
    log_result "R4" "WARN" "agent.log not found at $AGENT_LOG — cannot check TRUNCATE"
  fi
}

# --- R5: 飞书往返（需人工） ---
check_r5() {
  log_result "R5" "MANUAL" "发飞书消息让 Mimir 用 read_file 回复，确认 30s 内工具调用成功"
}

# --- R6: Mixin import 烟测 ---
check_r6() {
  # R6 通过 tier0 Gate1 体现；这里独立 grep 补充
  local mixin_tests
  # 2026-12-22: 测试文件已迁到 tests/ 下（agent/ 下已无测试）⇒ 判据路径补 tests/agent + tests/gateway
  mixin_tests=$(find "$REPO_ROOT/tests" -name 'test_*mixin*.py' -not -path '*__pycache__*' 2>/dev/null | wc -l)
  if [ "$mixin_tests" -ge 3 ]; then
    log_result "R6" "PASS" "found $mixin_tests mixin import test files"
  else
    log_result "R6" "FAIL" "only $mixin_tests mixin test files found (expect ≥3)"
  fi
}

# --- R7: Recovery 护栏在线 ---
check_r7() {
  if [ -f "$AGENT_LOG" ]; then
    local code_errors recovered
    code_errors=$(grep -cE 'NOT recovered.*(NameError|ImportError|AttributeError|ModuleNotFoundError)' "$AGENT_LOG" 2>/dev/null || true)
    recovered=$(grep -cE 'TRUNCATE.*(NameError|ImportError|AttributeError|ModuleNotFoundError)' "$AGENT_LOG" 2>/dev/null || true)
    code_errors=${code_errors:-0}; recovered=${recovered:-0}
    if [ "$recovered" -eq 0 ]; then
      log_result "R7" "PASS" "code_errors_in_NOT_recovered=$code_errors, code_errors_in_TRUNCATE=$recovered"
    else
      log_result "R7" "FAIL" "code_errors_in_TRUNCATE=$recovered (should be 0) — code_errors_in_NOT_recovered=$code_errors"
    fi
  else
    log_result "R7" "WARN" "agent.log missing — skip"
  fi
}

# --- R8: 跨会话上下文 + 双写一致性 ---
check_r8() {
  local persistent="$MIMIR_HOME/data/persistent.json"
  local mirror="$MIMIR_HOME/memory/persistent.json"
  if [ -f "$persistent" ]; then
    local size
    size=$(wc -c < "$persistent" 2>/dev/null || echo 0)
    if [ "$size" -gt 100 ]; then
      log_result "R8" "PASS" "persistent.json size=$size bytes (>100)"
    else
      log_result "R8" "FAIL" "persistent.json size=$size bytes (≤100, may be truncated)"
    fi
    # 约束第3条双写一致性：memory/ 镜像必须存在且与 data/ 侧内容一致
    if [ -f "$mirror" ]; then
      if cmp -s "$persistent" "$mirror"; then
        log_result "R8" "PASS" "dual-write consistent (memory/persistent.json == data/persistent.json)"
      else
        log_result "R8" "FAIL" "dual-write DRIFT: memory/persistent.json differs from data/persistent.json"
      fi
    else
      log_result "R8" "FAIL" "dual-write MISSING: memory/persistent.json not found"
    fi
  else
    log_result "R8" "WARN" "persistent.json not found at $persistent"
  fi
}

# --- R9: Agent 错误率 ---
check_r9() {
  if [ -f "$AGENT_LOG" ]; then
    local recent_errors
    recent_errors=$(grep -c 'Agent error' "$AGENT_LOG" 2>/dev/null || true)
    recent_errors=${recent_errors:-0}
    # NOTE: 简化版检查总量；精确版需按时间窗口过滤
    if [ "$recent_errors" -le 30 ]; then
      log_result "R9" "PASS" "Agent error total=$recent_errors (≤30)"
    else
      log_result "R9" "WARN" "Agent error total=$recent_errors (>30, 需检查最近5分钟增量)"
    fi
  else
    log_result "R9" "WARN" "agent.log missing — skip"
  fi
}

# --- R10: DeepSeek tool call 格式 ---
check_r10() {
  if [ -f "$AGENT_LOG" ]; then
    local orphans
    orphans=$(grep -c 'tool must be a response' "$AGENT_LOG" 2>/dev/null || true)
    orphans=${orphans:-0}
    if [ "$orphans" -eq 0 ]; then
      log_result "R10" "PASS" "orphan tool_call count=$orphans"
    else
      log_result "R10" "FAIL" "orphan tool_call count=$orphans (should be 0)"
    fi
  else
    log_result "R10" "WARN" "agent.log missing — skip"
  fi
}

# --- R12: 性能回归闸（B5 · 把尺变成闸） ---
# 为什么进巡检面：B1 立的尺只能手跑 ⇒ 改坏了没人知道（2026-12-22 建）。
# 判据：p50 退化 >20% ⇒ FAIL。基线在 benchmarks/perf/baseline.json。
check_r12() {
  local gate="$REPO_ROOT/benchmarks/perf/perf_regression_gate.py"
  if [ ! -f "$gate" ]; then
    log_result "R12" "WARN" "perf_regression_gate.py not found — skip"
    return
  fi
  local py="$REPO_ROOT/.venv/bin/python3"
  [ -x "$py" ] || py="python3"
  local out rc
  out=$(cd "$REPO_ROOT" && "$py" "$gate" --iters 5 2>&1) && rc=0 || rc=$?
  if [ "$rc" -eq 0 ]; then
    log_result "R12" "PASS" "性能回归闸: 无退化 ($(echo "$out" | tail -1))"
  elif [ "$rc" -eq 1 ]; then
    log_result "R12" "FAIL" "性能回归: $(echo "$out" | grep REGRESS | tr '\n' ' ' | cut -c1-140)"
  else
    log_result "R12" "WARN" "性能回归闸 rc=$rc — $(echo "$out" | tail -1 | cut -c1-100)"
  fi
}

# --- R13: import 冒烟闸（B5-follow · 把手工冒烟变成闸） ---
# 为什么进巡检面：import 冒烟 306/310 一直是手工跑的 ⇒ 谁改坏了 import 没人知道
# （2026-12-22 建，与 R12 同源：有尺不挂闸 = 尺白立）。
# 判据：fail 数 > 基线 fail 数（4，均为环境缺包）⇒ FAIL；≤ 基线 ⇒ PASS。
# 基线在 benchmarks/perf/import_smoke_baseline.json。
check_r13() {
  local smoke="$REPO_ROOT/scripts/import_smoke_all.py"
  local basef="$REPO_ROOT/benchmarks/perf/import_smoke_baseline.json"
  if [ ! -f "$smoke" ]; then
    log_result "R13" "WARN" "import_smoke_all.py not found — skip"
    return
  fi
  local py="$REPO_ROOT/.venv/bin/python3"
  [ -x "$py" ] || py="python3"
  local out rc
  out=$(cd "$REPO_ROOT" && timeout 300 "$py" "$smoke" 2>&1) && rc=0 || rc=$?
  local nfail
  nfail=$(echo "$out" | sed -n 's/.*fail=\([0-9]*\).*/\1/p' | head -1)
  nfail=${nfail:-999}
  local nbase=4
  if [ -f "$basef" ]; then
    local b
    b=$(grep -o '"fail_count"[[:space:]]*:[[:space:]]*[0-9]*' "$basef" | grep -o '[0-9]*$' | head -1)
    [ -n "$b" ] && nbase=$b
  fi
  if [ "$nfail" -le "$nbase" ]; then
    log_result "R13" "PASS" "import 冒烟: fail=$nfail (基线 $nbase)"
  else
    log_result "R13" "FAIL" "import 冒烟退化: fail=$nfail > 基线 $nbase — $(echo "$out" | grep 'FAIL ' | head -3 | tr '\n' ' ' | cut -c1-140)"
  fi
}

# ========================
# 主流程
# ========================

if ! $JSON_MODE; then
  echo "============================================"
  echo " MimirAether Health Check — $(now)"
  echo " Repo: $REPO_ROOT | Home: $MIMIR_HOME"
  echo "============================================"
  echo ""
fi

# --- R11: 蒸馏零增告警（未解决件存在 ⇒ FAIL） ---
# 为什么进巡检面：日报横幅混在 ~15 行里可被略过（实证 22 天无人察觉）。
# 告警件存在 = 真状态未解决 ⇒ health_check 必须红，不能靠读者注意力。
check_r11() {
  local alarm="$MIMIR_HOME/data/DREAM_ALARM_UNRESOLVED.md"
  local state="$MIMIR_HOME/data/dream_alert_state.json"
  if [ -f "$alarm" ]; then
    local n first
    n=$(grep -m1 '连续零增晚数' "$alarm" 2>/dev/null | sed 's/.*: *//')
    first=$(grep -m1 '首次零增' "$alarm" 2>/dev/null | sed 's/.*: *//')
    log_result "R11" "FAIL" "蒸馏零增告警未解决（连续 ${n:-?} 晚，首次 ${first:-?}）— 见 $alarm"
    return
  fi
  if [ -f "$state" ]; then
    local cz
    cz=$(grep -o '"consecutive_zero": *[0-9]*' "$state" 2>/dev/null | grep -o '[0-9]*$' | head -1)
    if [ -n "$cz" ] && [ "$cz" -ge 2 ] 2>/dev/null; then
      log_result "R11" "WARN" "蒸馏零增连续 ${cz} 晚（阈值 3，尚未升级）"
      return
    fi
  fi
  log_result "R11" "PASS" "蒸馏零增告警: 无未解决件"
}

if $QUICK_MODE; then
  log_result "R1" "WARN" "skipped in --quick (run full check for tier0)"
  check_r2
  check_r3
  check_r3b
  check_r4
  check_r5
  check_r11
else
  check_r1
  check_r2
  check_r3
  check_r3b
  check_r4
  check_r5
  check_r6
  check_r7
  check_r8
  check_r9
  check_r10
  check_r11
  check_r12
  check_r13
fi

# --- 汇总 ---
TOTAL=$((PASS + FAIL + WARN + MANUAL))
if $JSON_MODE; then
  # JSON 输出
  joined=$(IFS=,; echo "${RESULTS[*]}")
  cat <<JSON_OUT
{
  "timestamp": "$(now)",
  "repo_root": "$REPO_ROOT",
  "mimir_home": "$MIMIR_HOME",
  "mode": "$([ "$QUICK_MODE" = true ] && echo 'quick' || echo 'full')",
  "summary": {
    "total": $TOTAL,
    "pass": $PASS,
    "fail": $FAIL,
    "warn": $WARN,
    "manual": $MANUAL,
    "ready": $([ "$FAIL" -eq 0 ] && echo 'true' || echo 'false')
  },
  "results": [$joined]
}
JSON_OUT
else
  echo ""
  echo "============================================"
  echo " Summary: $TOTAL probes — ${GREEN}$PASS PASS${NC} / ${RED}$FAIL FAIL${NC} / ${YELLOW}$WARN WARN / $MANUAL MANUAL"
  if [ "$FAIL" -eq 0 ]; then
    echo -e " Verdict: ${GREEN}READY${NC} ✅"
  else
    echo -e " Verdict: ${RED}NOT READY${NC} ❌ — $FAIL probe(s) failed"
  fi
  echo "============================================"
fi

# 退出码：FAIL>0 → 1；否则 0
[ "$FAIL" -eq 0 ] && exit 0 || exit 1
