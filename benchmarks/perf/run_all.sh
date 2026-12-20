# run_all.sh — B1 立尺：一条命令出全部基线读数
# 用法: bash benchmarks/perf/run_all.sh [iters]

set -u
ITERS="${1:-10}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$ROOT/benchmarks/perf/results"
mkdir -p "$OUT"
PY="$ROOT/.venv/bin/python3"

echo "=== B1 立尺 · iters=$ITERS ==="
echo "root=$ROOT"
echo

echo "--- loc_gate (源行数) ---"
"$PY" "$ROOT/benchmarks/perf/loc_gate.py" --root "$ROOT" --json > "$OUT/loc.json"
echo "rc=$? -> $OUT/loc.json"
head -3 "$OUT/loc.json"

echo
echo "--- replay_harness (非 LLM 开销) ---"
"$PY" "$ROOT/benchmarks/perf/replay_harness.py" --iters "$ITERS" --json "$OUT/bench.json" > /dev/null
echo "rc=$? -> $OUT/bench.json"
"$PY" - "$OUT/bench.json" <<'PYEOF'
import json, sys
d = json.load(open(sys.argv[1]))
for k, v in d.get("handlers", {}).items():
    if "error" in v:
        print("  %-28s ERROR %s" % (k, v["error"][:60]))
    else:
        print("  %-28s p50=%8.3fms  p99=%8.3fms" % (k, v["p50"], v["p99"]))
PYEOF

echo
echo "=== done ==="
