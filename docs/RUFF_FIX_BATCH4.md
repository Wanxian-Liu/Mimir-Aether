# B3-3 · ruff 类型注解类修复 · 第四批

## 已确证读数

- 待修总量：855 条 / 146 文件（UP006 434 · UP045 379 · UP017 19 · UP037 8 · UP041 7 · RUF010 4 · F541 3 · UP024 1）
- 本批取前 50 文件，与工作区脏文件（bench.json / loc.json / 2 capsule.md）**无重叠**（已核）
- 规则集不变：只修类型注解类，**不碰** F401 / I001 / UP035（import 相关，会动 re-export 枢纽）
- 修复结果：**523 条**（`Found 523 errors (523 fixed, 0 remaining)`）
- import 冒烟：**306/310**，与基线一致（4 个既有失败：缺 fal_client · 缺 cryptography ×2 · `_select_utility_schemas` 定义缺失）
- `callable | None` 类误伤复查：**0 处**
- 提交：`edc8912`（51 files changed）

- 全量 pytest：**10 failed / 3396 passed / 95 skipped**（289.64s）
- 失败集与第三批 `diff` **IDENTICAL**（10 条逐条一致，无新增）

## 结论

第四批通过。失败集无新增，import 冒烟与基线一致，无误伤。
