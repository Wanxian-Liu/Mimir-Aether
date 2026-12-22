# Ruff 类型注解类修复 · 第六批（全量收尾）

## 范围
- **扫描面：全仓**（含 tests/ scripts/ skills/ .dormant/ environments/ optional-skills/ mimir_cli/ memory/ 等）——
  batch2-5 只扫 `agent/ tools/ gateway/` 三目录，故 batch5 的「剩余 134 条」是三目录口径，本批 2537 条是全仓口径，两者都对
- 规则集：UP006 / UP045 / UP017 / UP037 / UP041 / F541 / RUF010 / UP024
- 显式排除：F401 / I001 / UP035（import 相关，会动 re-export 枢纽）
- 起点：2537 条 / 235 文件

## 结果
- `ruff --fix` 分 5 段跑完：50 + 50 + 50 + 50 + 35 文件
- 各段 fixed：686 / 612 / 783 / 134（首段 307）
- 全仓复查该规则集：**0 remaining**
- `py_compile` 235 文件 rc=0
- import 冒烟 306/310（4 个既有失败未变：fal_client / cryptography ×2 / _select_utility_schemas）
- `callable | None` 误伤：项目代码 0 处

## 验证读数（收尾）
- 全量 pytest（`HOME=/home/rayliu .venv/bin/python3 -m pytest -q`）：**10 failed / 3396 passed / 95 skipped**
- 失败集与 batch4 逐条一致（diff 无新增）
- 规则集全仓复查：**0 remaining**（`All checks passed!` rc=0）
