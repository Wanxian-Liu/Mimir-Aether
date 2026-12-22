# RUFF_FIX_BATCH5 — 第五批（进行中）

## 范围
- 目录：agent / tools / gateway
- 规则：UP006,UP045,UP017,UP037,UP041,F541,RUF010,UP024（**不碰 import 语句**）
- 显式排除：F401 / I001 / UP035（第一批教训：动 re-export 枢纽 ⇒ import 断链）
- 批次：50 文件 / 198 条

## 已确证
- 剩余总量 332 条 / 96 文件（与第四批收尾读数一致）
- 与 dirty 文件重叠 = 空（他席 4 件 bench.json / loc.json / 2×capsule.md 未碰）

## 待补
- [x] ruff --fix 执行读数：198 errors (198 fixed, 0 remaining)，rc=0
- [x] 语法编译：py_compile rc=0（50 文件）
- [x] import 冒烟：total=310 ok=306 fail=4（与基线一致：缺 fal_client / 缺 cryptography ×2 / `_select_utility_schemas` 定义缺失）
- [x] callable|None 误伤复查：0 处
- [ ] 全量 pytest 失败集 vs 第四批 IDENTICAL
