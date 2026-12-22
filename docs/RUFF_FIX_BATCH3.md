# B3-3 · ruff 类型注解类修复第三批

## 范围

- 目录：`agent/` `tools/` `gateway/`（不动 `scripts/` `benchmarks/` `skills/`）
- 规则：`UP006,UP045,UP017,UP037,UP041,F541,RUF010,UP024`（**纯类型注解/字面量类**）
- 显式排除：`F401 / I001 / UP035`（import 相关，会动 re-export 枢纽——第一批踩过）
- 批次：按错误数降序取前 50 个文件（196 个文件 / 1839 条中的前 50）

## 读数

| 项 | 值 |
|---|---|
| 本批修复 | **984 条**（50 个文件） |
| 修复前剩余 | 1839 条 / 196 文件 |
| 修复后剩余 | 855 条 / 146 文件（待第四批） |
| 改动文件数 | 50 个 `.py`（`git diff --stat` 54 含他席 4 件） |
| import 冒烟 | **306/310**（与基线一致 · 4 个既有失败） |
| 语法编译 | 通过 |
| 测试 | **10 failed / 3396 passed / 95 skipped**（294s）——失败集与第二批**逐条一致**，无新增 |

## 既有 4 个失败（非本批引入）

1. `tools.image_generation_tool` — `ModuleNotFoundError: fal_client`
2. `tools.mcp_tool` — `ImportError: cannot import name '_select_utility_schemas' from 'tools.mcp_schema'`（HC-12 schema split 漏搬，主分支从未有过）
3. `gateway.platforms.wecom_callback` — `ModuleNotFoundError: cryptography`
4. `gateway.platforms.wecom_crypto` — `ModuleNotFoundError: cryptography`

## 误伤复查

`callable | None` 类（第一批在 `tools/delegate_tool.py:219` 踩过）：**0 处**。
`str | None` / `dict | None` 等均为合法类型注解，不构成误伤。

## 边界

改了：上述 50 个 `.py` 文件 + 本文件。
未动：其他席位未提交的 4 个文件（`benchmarks/perf/results/bench.json`、`loc.json`、两个 `capsule.md`）；`scripts/` `benchmarks/` `skills/` 目录；`F401/I001/UP035` 规则。

## 失败集（10 条 = 基线 7 + 既有污染 3，本批无新增）

```
tests/agent/test_a1_max_turns_abnormal_exit.py::test_armD_interrupted_not_overridden_by_notice
tests/agent/test_a2_fail_closed_final_content.py::test_arm_c_natural_takes_current_reply
tests/agent/test_code_execution_tool_env.py::test_execute_code_child_env_passthrough_via_skill_registry
tests/agent/test_code_execution_tool_env.py::test_execute_code_passthrough_does_not_leak_other_secrets
tests/agent/test_code_execution_tool_env.py::test_execute_code_child_env_passthrough_via_config_yaml
tests/agent/test_parallel_elig_observe.py::test_pi_trigger_logs_observation_fields
tests/scripts/test_check_dead_refs_scope.py::test_corpus_scan_is_clean_and_does_not_crash
tests/test_b3r1_impl_contract.py::test_single_source_lock_path_is_shared
tests/test_b3r1_impl_contract.py::test_same_target_file_different_schema
tests/test_config_single_source.py::test_gateway_reader_agrees_with_agent_reader
```

## 待补

- 第四批：剩余 146 文件 / 855 条
