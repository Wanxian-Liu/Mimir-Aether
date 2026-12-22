# Ruff 类型注解类修复 · 第六批（全量收尾）

## 范围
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

## 待补
- 全量 pytest 读数（HOME=/home/rayliu）
