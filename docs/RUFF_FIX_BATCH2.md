# RUFF_FIX_BATCH2 — 类型注解类修复（第二批）

## 口径（修正后）

- 规则白名单：`UP006,UP045,UP017,UP037,UP041,F541,RUF010,UP024`（**纯类型注解类**）
- **显式排除** `F401` / `I001` / `UP035`（import 相关 —— 第一批踩过坑，见 `RUFF_FIX_BATCH1.md`）
- 范围：`agent/` `tools/` `gateway/` 三目录（不动 `scripts/` `benchmarks/` `skills/`）
- `--no-unsafe-fixes`

## 基线（第二批开始前）

全量 import 冒烟（`scripts/import_smoke_all.py`，commit `c1ff9e0`）：

```
total=310 ok=306 fail=4
```

4 个**既有**失败（非本批引入，改动前即存在）：

| 模块 | 原因 |
|---|---|
| `tools.image_generation_tool` | 缺 `fal_client` |
| `tools.mcp_tool` | `_select_utility_schemas` 定义缺失（HC-12 schema split 漏搬，定义在 `.worktrees/p2-long-indep-night1/tools/mcp_tool.py:1761`） |
| `gateway.platforms.wecom_callback` | 缺 `cryptography` |
| `gateway.platforms.wecom_crypto` | 缺 `cryptography` |

## 本批执行

- 目标：问题数最多的 **前 50 个文件**（`/tmp/batch2_files.txt`）
- ruff 报告：`Found 2576 errors (2576 fixed, 0 remaining)`
- 规则分布（全 246 文件 4415 条）：UP006 2627 · UP045 1581 · UP017 73 · UP037 46 · UP041 30 · F541 23 · RUF010 18 · UP024 17

## 中途发现并修掉的一个误伤

`tools/delegate_tool.py:219`：

```python
- def _build_child_progress_callback(...) -> Optional[callable]:
+ def _build_child_progress_callback(...) -> callable | None:
```

`callable` 是**内建函数**不是类型 ⇒ `callable | None` 在运行时 `TypeError: unsupported operand type(s) for |: 'builtin_function_or_method' and 'NoneType'`。

**修法**：`Callable | None` + `from typing import ... Callable ...`。

**教训**：UP045 的 `Optional[X] → X | None` 在 X 不是类型时会炸。原代码 `Optional[callable]` 本来也是错的（只是 `Optional` 不立即求值，不炸）。这类要在 import 冒烟里才抓得到 —— 单元测试抓不到。

## 验证

| 判据 | 结果 |
|---|---|
| import 冒烟 | `total=310 ok=306 fail=4` —— **与基线一致** |
| 新增失败 | **0** |
| 测试 | `10 failed, 3396 passed, 95 skipped in 347s` |
| 新增失败 | **0**（10 = 基线 9 + `test_config_single_source` 污染项，单跑 `5 passed`） |

## 边界

- 改了：50 个 `.py`（agent/tools/gateway 三目录）
- **未动**：`scripts/` `benchmarks/` `skills/` `tests/` `scripts/migrations/`
- **未动**他席未提交件：`benchmarks/perf/results/{bench,loc}.json`、两个 `capsule.md`（`git diff` 里出现的 capsule.md 改动是 cron/他席写的沉寂时间戳，非本批所为）
- 提交走 `git commit -- <pathspec>` 定向，不用 `git add -A`

## 待补

- [x] 测试结果回填：`10 failed, 3396 passed, 95 skipped`（347s，`-p no:randomly`）
- [ ] 剩余 196 文件 1839 条（第三批）
- [x] 全仓复查 `Optional[callable]` / `callable | None` / `any | None` 类误伤：**0 处**（仅 `delegate_tool.py:219` 一处，已修）
- [ ] 剩余 196 文件 1839 条（第三批）
