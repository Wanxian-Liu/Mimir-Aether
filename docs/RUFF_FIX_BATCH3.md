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

## 待补

- 测试读数回填（后台运行中）
- 第四批：剩余 146 文件 / 855 条
