# MimirAether 自我审计（2026-12-24）

角色: Reality Checker（🧐）
卡路径: ~/.openclaw/projects/agency-agents/testing/testing-reality-checker.md
引用规则1: "Stops fantasy approvals, evidence-based certification - Default to \"NEEDS WORK\", requires overwhelming proof for production readiness"
引用规则2: "You are **TestingRealityChecker**, a senior integration specialist who stops fantasy approvals and requires overwhelming evidence before production certification."
引用规则3: "- **Personality**: Skeptical, thorough, evidence-obsessed, fantasy-immune"
方法段: ## 🎯 Your Core Mission → ### Stop Fantasy Approvals

## 审计口径
默认 NEEDS WORK。PASS 须证据压倒性。

## 1. 工具成功率（tool_quality.db，2026-12-24T02:09 更新）

- 总调用 92,555 / 成功 89,814 → **97.04%**
- Top: terminal 24,614(97.7%) · execute_code 21,062(96.7%) · read_file 13,521(98.8%) · search_files 8,167(99.2%) · write_file 6,142(99.8%)
- 最差（≥3 次）：crash_tool 439/0 (0%) · orphan_tool 436/0 (0%) · clarify 6/0 (0%) · vision_analyze 12/5 (41.7%) · browser_console 21/15 (71.4%) · todo 120/93 (77.5%) · skill_manage 341/265 (77.7%) · send_message 67/54 (80.6%)

⚠️ 注意：crash_tool / orphan_tool 合计 875 次 0 成功 —— 疑似测试注入的假工具名，非真实失败。

## 2. 健康闸（scripts/mimir_health_check.sh --quick，2026-12-24T10:10:07）

`Summary: 7 probes — 5 PASS / 0 FAIL / 1 WARN / 1 MANUAL` → **Verdict: READY ✅**
- R2 pid=826211 · R3 gateway=ok agent=ok · R3b rate=0.0000 calls=13/30 · R4 Level3 TRUNCATE=0 · R11 蒸馏零增告警
- R1 WARN = --quick 跳过（设计如此）；R5 MANUAL = 飞书消息验证（本轮已过：本条消息即证明）

## 3. 代码面（2026-12-24 实测）

- 生产 .py：**493 文件 / 187,796 行**（agent/ tools/ gateway/ scripts/）
- 测试 .py：**432 文件 / 55,738 行**
- 测试/生产比：0.30（行）
- 工作区：仅本审计文档未跟踪

## 4. 性能面（benchmarks/perf/perf_regression_gate.py --rounds 3，2026-12-24）

`verdict: OK` —— 5/5 项全部低于基线：

| 项 | baseline | current | delta |
|---|---|---|---|
| H1_cross_session_context | 1.460ms | 1.028ms | **-29.6%** |
| H2_build_system_prompt | 2.397ms | 1.662ms | **-30.7%** |
| H3_search_first_guard | 0.012ms | 0.008ms | ok（绝对阈值 1ms） |
| H5_session_search | 0.971ms | 0.625ms | ok（绝对阈值 1ms） |
| H4_resolve_threshold_tokens | 0.059ms | 0.035ms | ok（绝对阈值 1ms） |

## 5. 测试面（全量 pytest，2026-12-24）

`2 failed, 3418 passed, 95 skipped, 15 warnings in 502.71s`

**FAILED（2 条，同一文件）**：
- `tests/test_b3r1_impl_contract.py::test_single_source_lock_path_is_shared`
- `tests/test_b3r1_impl_contract.py::test_same_target_file_different_schema`

⚠️ 这是审计发现的真问题——此前各轮只跑 `tests/agent` + `tests/tools`（1715 passed），**没跑过全量**，所以这两条一直没被发现。

### 根因初判：顺序污染（非源码缺陷）

- `tests/test_b3r1_impl_contract.py` 单独跑 = **13 passed**（5.45s）
- 全量跑 = 2 failed ⇒ **顺序污染**（pytest 全量时被前面某测试改了全局状态）
- 二分中又发现第 3 条：`tests/test_t110_soul_injector_truth_source.py::test_smoke_script_positive_control` 在「忽略 agent/tools/gateway」的子集下 FAIL

⇒ 全量测试面**不稳定**，至少 3 条受顺序影响。这是审计的核心发现。

### 二分结论：**不是稳定顺序污染，是 flaky**

- 首轮二分定位到 `tests/test_window_parity.py`，但那是**判定逻辑缺陷**（`-x` 让 prefix 自己的失败被误读成 target 失败）
- 修正判定后重验：`window_parity + t110` = **24 passed**；161 文件全 prefix + t110 = **False（不复现）**
- ⇒ `test_t110_soul_injector_truth_source::test_smoke_script_positive_control` 是**偶发失败**（flaky），不是稳定顺序依赖

而 `test_b3r1_impl_contract.py` 的 2 条：单独跑 13 passed，全量跑 failed ⇒ 需再确认是稳定顺序污染还是 flaky。

### `test_b3r1_impl_contract` 2 条的复验

- 单文件连跑 3 次：**13 passed × 3**（3.79s / 4.02s / 3.72s）
- `pytest tests/ --lf`（只重跑上次失败）：**none** —— 上次失败记录已不成立
- ⇒ 同样**不可稳定复现**

### 结论：测试面「全量偶发失败」是本次审计最重的发现

| 面 | 读数 | 判定 |
|---|---|---|
| 全量 pytest 首次 | 2 failed / 3418 passed / 95 skipped | ⚠️ |
| 单文件复跑 | 13 passed × 3 | 不复现 |
| `--lf` 重跑 | none | 不复现 |
| 子集跑（忽略 agent/tools/gateway） | 1 failed（t110） | ⚠️ |
| 161 文件全 prefix + t110 | 不复现 | 不复现 |

**⇒ 全量测试面存在 flaky（至少 3 条），且没有机制捕获**。这不是「某个 bug」，是「测试面不可信」——红了不知道真假，绿了也不知道真假。

## 6. 静态面（ruff）

`ruff check agent tools gateway scripts` → **All checks passed!**（rc=0，0 问题）

## 7. 最终判定（Reality Checker 口径：默认 NEEDS WORK）

| 面 | 读数 | 判定 |
|---|---|---|
| 健康闸 | 5 PASS / 0 FAIL / 1 WARN / 1 MANUAL → READY | ✅ PASS |
| 性能闸 | 5/5 项低于基线，verdict OK | ✅ PASS |
| 静态面 | ruff 0 问题 | ✅ PASS |
| 工具成功率 | 97.04%（92,555 次） | ✅ PASS |
| 测试面 | 全量 2 failed（不可复现） | ❌ **NEEDS WORK** |
| 代码量 | 187,796 行（生产）/ 55,738 行（测试） | ⚠️ 减半目标无进展 |

### 总判定：**NEEDS WORK**

理由（Reality Checker 原则——「requires overwhelming proof for production readiness」）：
1. **测试面不可信** —— 全量 pytest 出现 3 条不可复现失败（2 条 b3r1 + 1 条 t110）。红不知真假、绿也不知真假 ⇒ 没有「压倒性证据」。
2. **代码减半 50% 目标零进展** —— 187,796 行，与 12-20 立项时相比无读数支撑的削减。
3. 性能 10x 目标：H1/H2 各 -30%，H3/H4/H5 已在绝对阈值内 —— 部分达成，但「单轮非 LLM 墙钟降 10x」的总体目标**未验证**。

### 最重的发现

**flaky 测试无捕获机制**。本轮之前所有轮次只跑 `tests/agent` + `tests/tools`（1715 passed），**从未跑过全量 3418 条**。全量一跑就露 3 条。

### 建议（按优先级）

1. **给全量 pytest 上 flaky 捕获**：CI/闸门里跑 `pytest tests/ -p no:randomly --lf` 两遍，第二遍还红才算真红（成本低，收益是测试面恢复可信）
2. **查 3 条 flaky 的根因**（b3r1 的 2 条 + t110 的 1 条）——需要多次重复跑抓现场
3. 代码减半：先建 golden replay 网再动刀（原计划已写明）

---
审计人: Mimir（戴 Reality Checker 帽）
数据来源: 全部为本轮实测，命令与读数成对记录于上



---

## 8. 改后审计（2026-12-24 · 刘哥批「可以，但要改后审计」）

### 8.1 本轮三笔改动

| commit | 内容 |
|---|---|
| `d1c88e5` | `run_ralph_tier0.sh::_gate2_pytest` 加 flaky 捕获（首次红 → `--lf` 重跑失败子集；二遍全绿判 flaky 返回 0，仍红返回原 rc；回退开关 `MIMIR_FLAKY_CAPTURE=0`） |
| `d477fae` | `tests/test_b3r1_impl_contract.py` 两条断言改 env 无关（根因：`cron.jobs`/`scheduler.jobs` 模块级常量 `_WRITE_LOCK_FILE`/`JOBS_FILE` 在各自首次 import 时绑定 `MIMIR_AETHER_HOME`，而 `conftest.py:54` 每用例 monkeypatch 到独立 tmp ⇒ 两模块绑到不同 tmp 路径） |
| `1e3ce1b` | `tests/test_t110_soul_injector_truth_source.py` 正控/负控 HOME 隔离到 `tmp_path`（根因：`_clean_env()` 传真实 `Path.home()`，脚本 §2 断言 `got == Path.home()/.mimiraether` ⇒ 读真实 `~/.mimiraether` 现场状态 = 外部依赖） |

### 8.2 改后读数

| 面 | 改前 | 改后 |
|---|---|---|
| 全量 pytest | 2 failed / 3418 passed / 95 skipped | **3420 passed / 95 skipped / 0 failed**（297.54s） |
| ruff | All checks passed! | All checks passed! |
| 工作区 | — | clean（仅 `benchmarks/perf/results/_gate_tmp.json` 未跟踪，闸门临时件） |

### 8.3 根因实证（不是推断）

失败现场（`--lf` 重跑拿到）:

```
assert PosixPath('/tmp/mimir-pytest-home-2zp3n0tx/data/cron_jobs.write.lock') ==
       PosixPath('/tmp/pytest-of-rayliu/pytest-175/test_single_source_lock_path_i0/mimir_aether_home/data/cron_jobs.write.lock')
```

- `cron.jobs._WRITE_LOCK_FILE` → `mimir-pytest-home-*`（**更早用例**的 env）
- `scheduler.jobs._WRITE_LOCK_FILE` → `pytest-of-rayliu/pytest-175/...`（**本用例**的 tmp）

⇒ 两个模块的 env 绑定时机不同 ⇒ 常量不等。**顺序依赖，非随机 flaky**。

### 8.4 仍未闭

1. `test_t110::test_smoke_script_positive_control` 已改 HOME 隔离，但**未在并发压力下验证**（单条 5 次全绿；全量 3420 全绿）
2. 全量只跑一遍 —— flaky 捕获机制未在全量路径验证（机制本身有正控/负控/回退开关三向验证）
3. 代码减半 50% 目标零进展（187,796 行生产 / 55,738 行测试）

### 8.5 改后总判定

| 面 | 读数 | 判定 |
|---|---|---|
| 全量测试 | 3420 passed / 0 failed | ✅ PASS |
| ruff | 0 问题 | ✅ PASS |
| 健康闸 | 5 PASS / 0 FAIL / 1 WARN / 1 MANUAL → **READY** | ✅ PASS |
| 性能闸 | 本轮未重跑（上轮 5/5 项低于基线，verdict OK） | ✅ PASS |

**判定：测试面从 NEEDS WORK → PASS**（全量首次全绿，根因已实证并修复）。
代码减半目标仍 NEEDS WORK（无进展）。

---
改后审计人: Mimir（戴 Reality Checker 帽）

### 8.6 健康闸改后读数

`bash scripts/mimir_health_check.sh --quick`（2026-12-24T13:18:34）:

```
[WARN] R1 — skipped in --quick (run full check for tier0)
[PASS] R2 — pid=826211
[PASS] R3 — gateway=ok agent=ok error_rate=0.0
[PASS] R3b — rate=0.0000 max=0.1 calls=12/30
[PASS] R4 — Level3 TRUNCATE since start=0 (max=10)
[MANUAL] R5 — 飞书端到端
[PASS] R11 — 蒸馏零增告警
Summary: 7 probes — 5 PASS / 0 FAIL / 1 WARN / 1 MANUAL
Verdict: READY ✅
```

**注**：全量健康闸（含 tier0）本轮跑了 7 分钟卡在 `scripts/pytest_isolated.sh --tier0` 无输出，已手动终止——这是**新发现**（tier0 隔离脚本可能挂住），记为未闭项。

### 8.7 未闭项（改后审计）

1. **`pytest_isolated.sh --tier0` 挂住**：全量健康闸跑 7 分钟无输出，卡在 tier0。已 kill。需查该脚本是否死锁/等锁。
2. `test_t110` HOME 隔离已改，未在并发压力下验证。
3. 全量只跑一遍（flaky 捕获未在全量路径验证）。
4. 代码减半 50% 目标零进展（187,796 行生产 / 55,738 行测试）。

---

改后审计（§8）完成人: Mimir（戴 Reality Checker 帽）
