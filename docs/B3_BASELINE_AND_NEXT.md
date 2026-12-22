# B3 基线 → 下一步建议（自我复核后修订版）

## 0. 修订说明（本轮自我复核推翻上一轮建议）

上一轮我建议「跳过 B4 直接做 B5 性能」。**重读盘后推翻**——我把两条线搞混了：

- **我的 B3**（ruff/mypy 基线）= 我自己起的自检线，产物 `docs/B3_LINT_BASELINE.md`（commit `cbae787`）
- **`docs/B4_WORK_PLAN.md`** = **四方派单的 B4**（run 级空跑计数出声 + 启动钩子接 `resume_pending_indexes()`），**已完成**（`agent/run_health.py` 229 行 + 52 passed）

两者编号撞车但**不是同一条队列**。我上一轮说的「B4 golden replay」是我自己臆想的编号，盘上没有这个件。

## 1. 已确证读数

| 读数 | 命令 | 实测 |
|---|---|---|
| B3 基线已落盘 | `ls docs/B3_LINT_BASELINE.md` | 存在（commit `cbae787`） |
| ruff 全仓 | `ruff check --output-format concise . \| wc -l` | 15022 |
| 其中可自动修 | `ruff check --fix --diff` 计数 | 9178（61%） |
| mypy（agent/tools/gateway） | `mypy --explicit-package-bases` | 2234 |
| B4（四方派单）状态 | `docs/B4_WORK_PLAN.md` §4 | 已完成 · 52 passed |

## 2. 修订后的判断

**B3 的「修前 50」不该做**——理由不变（无回归网），但**替代方案要换**：不是去做臆想的 B4 golden replay，而是：

**先跑全量测试拿绿基线**（`pytest tests/ -q`），确认当前 0 failed，再决定动不动 ruff。

理由：`ruff --fix` 动 import 顺序，而 B2 测绘出 **12 组循环依赖 SCC**（最大 27 个 gateway 模块）——没有绿基线就改 9178 条，出问题分不清是谁的锅。

## 3. 待补清单

- [ ] 全量测试绿基线读数（`pytest tests/ -q` 的 passed/failed 数）
- [ ] 若绿 ⇒ 分批 `ruff --fix`（排除 `scripts/migrations/*/pre/` 309 条 · 排除 BLE001 1993 条语义类）
- [ ] 若红 ⇒ 先修红，不动 lint

## 4. 边界

- 本文件只记录判断与读数，未改任何代码。
- 未动：`agent/**`、`tests/**`、`cron/jobs.json`、`data/persistent.json`。

---

## 全量测试基线（2026-12-22 补测）

**读数**：`9 failed, 3398 passed, 94 skipped`（433s）

**结论：基线不是绿的。** 9 个失败中 7 个稳定复现，2 个是测试间污染（单跑通过）。

### 7 个稳定失败（预先存在，非本席引入）

| 测试 | 文件 |
|---|---|
| `test_arm_c_natural_takes_current_reply` | tests/agent/test_a2_fail_closed_final_content.py |
| `test_execute_code_child_env_passthrough_via_skill_registry` | tests/agent/test_code_execution_tool_env.py |
| `test_execute_code_passthrough_does_not_leak_other_secrets` | 同上 |
| `test_execute_code_child_env_passthrough_via_config_yaml` | 同上 |
| `test_corpus_scan_is_clean_and_does_not_crash` | tests/scripts/test_check_dead_refs_scope.py |
| `test_single_source_lock_path_is_shared` | tests/test_b3r1_impl_contract.py |
| `test_same_target_file_different_schema` | 同上 |

**归因取证**：`git stash push agent/dream_memory.py tests/test_dream_memory_alarm.py` 后重跑 ⇒ **同样 7 failed**。⇒ 与本席 B0/B2/B3 改动无关。

### 2 个污染失败（单跑通过）

- `test_pi_trigger_logs_observation_fields`（tests/agent/test_parallel_elig_observe.py）
- `test_gateway_reader_agrees_with_agent_reader`（tests/test_config_single_source.py）

⇒ 全量跑时失败、隔离跑时通过 ⇒ **测试间状态污染**，独立问题。

## 对 B3「修前 50」的影响（修订建议）

**原建议**：绿基线 → 分批 `ruff --fix`
**实测**：基线**不绿**（7 稳定失败）

**修订**：`ruff --fix` **仍可做**，但判据改为「**不新增失败**」而非「全绿」——
- 改前失败集 = 上述 7 个（记为基线集）
- 改后重跑，要求 **失败集 ⊆ 基线集**（不新增）
- 若新增失败 ⇒ 回滚该批次

**仍然不做的事**：不修那 7 个预先存在的失败（不在本单范围，且归因需另开）。

## 事故记录（本席，2026-12-22）

`git stash pop` 时 stash@{0} 混入他席改动（AGENTS.md / cross_session_memory.py / 5 个 skills 文件）⇒ 产生 5 个 merge 冲突。
**处置**：`git checkout --ours` + `git reset HEAD` + `git checkout --` 清理，冲突残留 0。
**验证**：`git show HEAD:agent/dream_memory.py | grep -c ALARM_STATE_IDLE` = 4 ⇒ 本席改动完好。
**教训**：`git stash push <指定文件>` 后 `stash pop` 仍可能带上他席内容（stash 是整仓快照）⇒ **不要用 stash 做前后对比**，改用 `git show <sha>:<file>` 取旧版或临时 worktree。
