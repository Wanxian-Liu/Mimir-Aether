# 代码减量 · 第 3 批

> 状态: 待复核（L1 自证完成）
> 基线: 344,900 行（含 archive，排除 .worktrees）· 5% = 17,245 行
> 已减: 第1批 4,899 + 第2批 3,997 + 第3批 4,185 = **13,081 行**（3.8%）

## 本批删除：43 个文件 / 4,185 行

全部为 `scripts/` 下一次性脚本 + 少量 `scripts/probes/`。

## 取证（4 面 + 2 项新检查）

| 面 | 命中 | 处置 |
|---|---|---|
| 全仓文本引用（排除 docs/.worktrees/.venv） | 151 文件 | 逐候选判「非自身引用」→ 65 个 used 剔除 |
| tests 引用 | 0 行 | 无 |
| 数据根 scripts + cron | 1 | `scripts/check_dir_perms.py` 被 `~/.mimiraether/scripts/slo_dashboard.sh:76` 调用 ⇒ 剔除 |
| pytest 收集 | 1 | `agent/self_evolution/test_voe.py` 被收集 5 tests ⇒ 剔除 |
| `skills/.dormant/**` | 37 个 / 5,306 行 | **活体胶囊机制，整体剔除** |
| docs 引用 | `scripts/dead_code_gate.py` | 活体（死件纪念堂当闸门用）⇒ 剔除 |

## 候选池收敛路径

179（初始）→ 147（前两批已删）→ 82（clean）→ 45（剔 .dormant）→ 44（剔 slo_dashboard 调用）→ 43（剔 pytest 收集）

## 新增教训（前批踩坑的机制化）

第 2 批删 `distill_direct.py` 导致 `test_dead_distill_scripts.py` 失败（该测试用 subprocess 断言文件**存在**）。
本批起新增两道检查：**pytest 收集面** + **数据根调用面**。

## 已知不删面（累计）

- `skills/.dormant/**` 92 py / 20,869 行 —— skill_curator 胶囊化 + skill_funcs 复活 = 活体机制
- `gateway/command_handlers.py`（2135 行）—— tests 引用
- `environments/web_research_env.py`（742 行）—— tests 直接测 compute_reward()
- `chroma_backfill_full.py` —— cron jobs.json 调用
- `scripts/check_dir_perms.py` —— 数据根 slo_dashboard.sh 调用
- `agent/self_evolution/test_voe.py` —— pytest 收集 5 tests
- `scripts/dead_code_gate.py` —— 死件纪念堂活件三问闸门

重跑命令: ~/src/MimirAether/.venv/bin/python3 -m pytest -q --tb=line 2>&1 | tail -3
复算数字: 3503 passed / 0 failed（第2批基线；本批删除后须持平）
