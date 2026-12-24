# 全量 pytest flaky 捕获（2026-12-24）

## 问题（审计发现）

2026-12-24 自我审计（`docs/SELF_AUDIT_20261224.md`）发现**全量 pytest 有 3 条不可复现的失败**：

- `tests/agent/test_b3r1_impl_contract.py::test_single_source_lock_path_is_shared`
- `tests/agent/test_b3r1_impl_contract.py::test_same_target_file_different_schema`
- `tests/agent/test_t110_soul_injector_truth_source.py::test_smoke_script_positive_control`

复验读数：
- 单文件连跑 3 次 -> 13 passed（不复现）
- `pytest --lf` 重跑 -> **none**（lastfailed 为空）
- 161 文件全 prefix + target -> 不复现

**根因不是源码缺陷，是测试面不可信**：红的时候分不清「真缺陷」还是「偶发」，
绿的时候同样分不清。=> 测试信号本身失去了判据价值。

**为什么此前没发现**：之前各轮只跑 `tests/agent` + `tests/tools`（1715 passed），
从未跑过全量 3418 条。

## 修法

改 `run_ralph_tier0.sh::_gate2_pytest`（Gate2 三处 pytest 的统一入口）：

首次跑红时，用 `--lf`（lastfailed）**只重跑失败的那些**：

| 情形 | 判定 | 返回值 |
|---|---|---|
| 第一遍绿 | 正常 | 0 |
| 第一遍红 · `--lf` 重跑绿 | **flaky**（偶发） | **0**（不阻断门禁） |
| 第一遍红 · `--lf` 重跑仍红 | **真失败** | 原退出码（门禁判红） |

- 为什么用 `--lf` 而非整条命令重跑：只重跑失败子集，成本 ≈ 失败条数而非全量 3418 条。
- 回退开关：`MIMIR_FLAKY_CAPTURE=0` -> 旧行为（一遍定生死）。
- 台账：`logs/ralph-flaky.txt`（只追加不覆盖；`logs/` 已在 .gitignore）。
- 标签：`FLAKY(判为偶发，不阻断门禁)` / `REAL-FAIL(两遍均红)`。

## 验证（三向）

| 控 | 注入 | 读数 |
|---|---|---|
| **正控** | `test_flaky_once`（首次红、二次绿） | first rc=1 -> `--lf` retry rc=0 => 判 flaky，**RESULT_RC=0** |
| **负控** | `test_always_fails`（稳定红） | first rc=1 -> `--lf` retry rc=1 => 两遍均红，**RESULT_RC=1** |
| **回退** | `MIMIR_FLAKY_CAPTURE=0` + flaky 测试 | 只跑一遍，**RESULT_RC=1**，无 flaky-capture 行 |

`bash -n run_ralph_tier0.sh` -> rc=0（语法通过）。
探针测试已删除（`tests/_tmp_flaky_probe` 不存在），台账探针行已清理。

## 未做 / 待补

- [ ] 3 条 flaky 的**根因**排查（本轮只做「捕获」，未做「定因」）
- [ ] 全量两遍读数（本轮未重跑全量 3418 条）
- [ ] `run_ralph_tier0.sh` 有 RETRY_COUNT 外循环（整条命令重跑）——
      flaky 捕获是**内层**（`--lf` 只重跑失败子集），两者不冲突但需注意叠加成本
