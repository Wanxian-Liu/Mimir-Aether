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
- [x] 全量 pytest（`HOME=~` 干净环境）：**10 failed / 3396 passed / 95 skipped**，失败集与第四批逐条一致（无新增）

## 读数环境勘误（重要）

第五批首次全量 pytest 得 `17 failed / 3382 passed`，比第四批多 7 个。逐条比对后新增 7 个全部落在
`hermes_home` / `mimir_paths` 相关用例上，报错形如：

```
bash: ~/.mimiraether/.mimiraether/scripts/buzz-inbox-watcher.sh: 没有那个文件或目录
```

**根因**：execute_code 子进程的 `HOME` 被设成 `~/.mimiraether`（已知坑），测试里 `~` 展开
因此多叠一层 `.mimiraether`。不是代码改动引入。

**验证**：把 `HOME` 显式改回 `~` 后单跑那 3 个文件 ⇒ `30 passed`。

⇒ **前四批的 pytest 读数同样是在错 HOME 下取的**，需以本轮重跑（`HOME=~`）为新的干净基线。

## 结论

第五批 50 文件 / 198 条修复完成，全部验证通过：
- ruff --fix：198 fixed, 0 remaining
- py_compile rc=0
- import 冒烟 306/310（与基线一致）
- callable|None 误伤 0 处
- 全量 pytest 10 failed / 3396 passed，失败集未扩大

剩余：134 条 / 46 文件（第六批）。
