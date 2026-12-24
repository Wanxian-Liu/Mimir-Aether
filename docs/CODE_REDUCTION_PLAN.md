# 代码减量计划（提案 · 待刘哥批准）

> 触发：刘哥令——代码按 10 个月前（模型能力较低时）的设计长起来，现在应做技术层面的优化与减量。
> 状态：**设计阶段（未批准，禁写代码）**。门控：mimiraether-brainstorming 四阶段。

## 一、基线读数（可复现）

```
重跑命令: cd ~/src/MimirAether && find . -name '*.py' -not -path './.venv/*' -not -path './.venv.bak*' -not -path './.worktrees/*' -not -path './tests/*' -not -path './docs/*' -print0 | xargs -0 wc -l | tail -1
复算数字: 293031（生产面：含根目录零散脚本 ~8k、archive 9,740、optional-skills 8,329；不含 tests/docs/.venv）
```

| 目录 | 行数 | 占比 | 文件数 |
|---|---|---|---|
| agent | 59,570 | 20.9% | 149 |
| tools | 48,065 | 16.9% | 89 |
| gateway | 42,369 | 14.9% | 72 |
| mimir_cli | 40,447 | 14.2% | 61 |
| scripts | 37,805 | 13.3% | 183 |
| skills | 23,871 | 8.4% | 99 |
| archive | 9,740 | 3.4% | 45 |

安全网：**全量 pytest 3420 passed / 0 failed**（今日刚修到全绿）+ ruff 0 问题。

## 二、候选面（四档，按「减量/风险比」排序）

### T1 死码（候选 94 个模块 / 14,880 行）⚠️ 需先取证
探针：模块名在全部 .py 中全文命中 <=1（只有自身定义）。最大候选：
`tools/rl_training_tool.py` 1434 · `mimir_cli/plugins_cmd.py` 1130 · `tools/homeassistant_tool.py` 513 ·
`cron/cron_check.py` 458 · `tools/strategy_router.py` 388 · `scheduler/tasks/auto_self_evolution.py` 233

**探针不可信的一面**（必须先补）：动态 import、registry/插件表、cron/jobs.json、shell 脚本按文件名字符串调用
—— 这类引用静态命中查不到，按「无引用」直接删 = 假阴性误删。删除前每个模块必须过「活体入口取证」
（谁 import / registry 里有没有 / jobs.json 与 scripts 里有没有按名字调）。

### T2 重复实现（合并收益约 2,000-3,000 行）
| 重复符号 | 文件数 | 例 |
|---|---|---|
| `_mimir_home` | 9 | agent/dream_memory.py · scripts/* |
| `_parse_ts` | 5 | agent/persistent_store.py · scripts/* |
| `_load_config` | 5 | agent/auxiliary_client.py · tools/browser_*.py |
| `ledger_path` | 4 | agent/run_health.py · agent/verification_ledger.py |
| `_reset_agent_manager` | 6 | agent/test_m*_slice.py x6 |
| `selftest` | 27 | scripts/*（语义各异，只做模板统一，不硬并） |

另：`agent/` 下遗留 `test_*.py` 15 个 / 1,498 行（应迁 `tests/` 或删）。

### T3 巨型文件（>800 行 79 个 · >1500 行 31 个）
top：`mimir_cli/config.py` 3324 · `mimir_cli/setup.py` 3139 · `mimir_cli/gateway.py` 3047 ·
`agent/auxiliary_client.py` 2639 · `agent/dream_memory.py` 2511 · `tools/browser_tool.py` 2460
—— 拆分不等于减量，只在「先减后拆」的顺序里做。

### T4 归档面
`archive/` 9,740 行 · `optional-skills/` 8,331 行 —— 判定不在活体路径则可移出主仓统计。

## 三、三个方案

| 方案 | 做法 | 优点 | 风险 |
|---|---|---|---|
| A（推荐）**逐批死码 + 去重** | 每批 2-5k 行，先取证后删，全量 pytest 必绿再 commit | 收益快、每批可逆、git 留史 | 需活体入口取证，单批耗一轮取证 |
| B 先拆巨型文件 | 拆 config/setup/gateway 等 3k 行文件 | 可读性升 | 不减行数，纯搬移，回归面大 |
| C 先建 golden replay 网 | 录真实会话回放做行为基线 | 后续大改有底线 | 建网 ~2-3 轮且不减一行 |

**建议：A 起步（第一批只做 T2 里最安全的 `_mimir_home` 9 处合并 + agent/ 遗留 test 迁走）**，
T1 并行做取证，取证通过的模块进第二批。

## 四、批次纪律

1. 一批一 commit，批前批后各跑一次全量 pytest（3420 基线），红了不提交。
2. 每批 <=5,000 行改动、<=20 文件，可逆（git revert）。
3. 负结论（「无人引用」）必须带搜索面 + 探针自证（AGENTS §11）。
4. 不为减行数删可观测性字段/错误语义/审计留痕（AGENTS §5.5 第 0 级）。

## 五、未闭 / 待刘哥定

- 减量目标：减多少算达标？（提议：先做 3 批，看实测曲线再定终点）
- T1 取证方式：每批先出取证表再删，还是取证+删同批出？
- 减半是否作硬指标（285k->140k 需 30+ 批，跨度大）
