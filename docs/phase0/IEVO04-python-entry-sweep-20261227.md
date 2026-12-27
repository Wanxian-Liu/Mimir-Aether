# 议题五 · 评测/监控脚本 python 入口：扫描 + 实测（交付件）

> 关联：[[IEVO-04]] · [[议题六]] · `docs/phase0/IEVO04-ievo04-fix-comparison.md`（修复本体对比）

## 1 · 修复本体（已在史 · 本轮零重造）

`scripts/run_evolution_eval.sh`：

```
PYTHON_BIN="${ROOT}/.venv/bin/python3"          # L23
if [[ ! -x "${PYTHON_BIN}" ]]; then exit 2; fi  # L24-27 fail-fast
"${PYTHON_BIN}" "${ROOT}/scripts/run_memory_retrieval_benchmark.py" …   # L83
"${PYTHON_BIN}" "${ROOT}/scripts/compare_memory_retrieval_baseline.py" … # L94
```

- commit：`ed9891d fix(ievo04): eval scripts must run under .venv - kill fake semantic 0.0`（is-ancestor of HEAD = YES）
- 根因：裸 `python3`（系统解释器，无 torch/sentence-transformers）→ `resolve_embedding_function` 静默降级 hash(384) vs bge-m3(1024) 集合 → 维度不匹配 → 语义查询 0 命中 → `semantic_hit_rate` 假 0.0
- 实测（`grep -cE '(^|[^/._a-zA-Z])python3 ' scripts/run_evolution_eval.sh`）：**仅命中 1 行 = L19 注释**，无裸 python3 调用

## 2 · 全仓同型扫描（63 个 `.sh`）

扫法：`.sh` → 其调用的 `.py` 是否 `import chromadb|sentence_transformers|torch` 或 `tools.chroma_session_indexer|session_search_tool`（脚本 `.sweep_venv_gate.py`），得 **7 个 embed 触达入口**：

| 入口 | venv | 判定 |
|---|---|---|
| `scripts/run_evolution_eval.sh` | Y | ✅ 本轮实测通过 |
| `run_ralph_tier0.sh` | Y | ✅ L30-45 解释器单一真源 + PATH 前置 venv ⇒ 裸 python3 解析到 venv |
| `scripts/ensure_single_gateway.sh` · `restart_gateway_hard.sh` · `deferred_gateway_restart_smoke.sh` | Y | ✅ venv 优先，仅缺失时回退 |
| `scripts/mimir_health_check.sh` | Y | ✅ L135 裸 `python3 -c` 是纯 stdlib JSON 解析；L285/310 venv 优先 |
| `scripts/check_feishu_channel.sh` | N | ✅ 仅 `pgrep -f gateway/run.py`，不启 python |

裸 python3 残留（28 个 `.sh`）逐个判，结论三类：
- **已在 venv 内 / venv 优先**：`scripts/{dream_memory_cron,coverage_baseline,iq55_search_weekly,run_evolution,smoke_basics,start,pytest_isolated,record_m6_evolution,refresh_m4_http_fixtures,session_reflect_nightly}.sh`、`install.sh`
- **纯 stdlib，不碰 embed**：`heartbeat/beat.sh`、`heartbeat/hard_beat.sh`、`benchmarks/run_benchmark.sh`(scorer.py)、`deploy/data-surface/buzz-inbox-watcher.sh`、`scripts/check_data_store.sh`、`scripts/tool_quality_weekly.sh`、`scripts/wm-kpi-verify.sh`
- **遗留 · 无调用方**（不改）：`run_task.sh`、`run_self_iteration.sh`、`run_mimicore.sh`、`_run_capsule.sh`（`git log -1` 均为 2026-05-16；`cli.py` 头部已标 Legacy entry shim）
- **本轮唯一真改**：`watchdog.sh`

### 2.1 `watchdog.sh`（监控入口 · 本轮修）

- 症状（复现）：`python3 cli.py --help` → `rc=1`，`mimir_cli/env_loader.py` 起即 ImportError（系统解释器缺依赖）⇒ watchdog 的「gateway 挂了自动拉起」那一支**永远不会成功**
- 改法：加 `PYTHON_BIN="${REPO_ROOT}/.venv/bin/python3"`（缺失回退 `command -v python3`），L41 调用改 `"$PYTHON_BIN" cli.py gateway start`
- 正控：`.venv/bin/python3 cli.py --help` → `rc=0`
- `bash -n watchdog.sh` → 语法 OK

## 3 · 实测读数（沙箱内拷贝生产数据副本：sessions_search.db 370M + chroma_sessions 1.2G + fts5_search.db）

| 场景 | semantic_hit_rate | 其它 |
|---|---|---|
| 正控 `bash scripts/run_evolution_eval.sh`（`MIMIR_SEMANTIC_QUERY_TIMEOUT_S=0`） | **1.0** | p50 168.93ms · degraded 0 · 每查询 3–10 命中 |
| 正控（默认 timeout=10） | 0.95 | p50 179.32ms · 1 条降级 |
| 负控（系统 `python3` 直接跑 benchmark） | **null** | compare 判 semantic `ok=false` → **rc=1** |

旁支观察（非本单）：`fts_hit_rate=0.0` —— `fts5_search.db` 的 `messages` 表 0 行（12-25 重建后为空）；生产 `memory-retrieval-latest.json`(12-19) 当时是 1.0。与 python 入口无关。

## 4 · 复算

```
重跑命令: cd ~/src/MimirAether && MIMIR_SEMANTIC_QUERY_TIMEOUT_S=0 bash scripts/run_evolution_eval.sh; grep -E '"semantic_hit_rate"|"semantic_p50_ms"' "$MIMIR_AETHER_HOME/data/evolution_eval/memory-retrieval-latest.json"
复算数字: semantic_hit_rate=1.0 · semantic_p50_ms≈1.7e2 · 脚本 rc=1（唯一红项 fts_hit_rate=0.0）
重跑命令: cd ~/src/MimirAether && python3 cli.py --help >/dev/null 2>&1; echo sys_rc=$?; .venv/bin/python3 cli.py --help >/dev/null 2>&1; echo venv_rc=$?
复算数字: sys_rc=1 · venv_rc=0（watchdog 改前用前者，改后用后者）
```
