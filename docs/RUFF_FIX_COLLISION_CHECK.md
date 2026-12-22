# ruff --fix 影响面核查（B3 前置闸）

> 问题：执行 `ruff --fix` 会不会影响别人（他席未提交件 / 活体运行中的代码 / 共享文件）？
> 结论：**会影响，但可控**——需分两批，且必须先确认 4 个未提交件归属。

## 1. 口径确认（先纠一个数）

| 命令 | 结果 |
|---|---|
| `ruff check --statistics .` | **15020** 条 / **9177** 可自动修 |
| `ruff check --statistics agent tools gateway` | **8389** 条 / **5487** 可自动修 |
| `ruff check --statistics .venv` | 0（ruff 默认跳过 venv） |

- 首次跑出 150 条是 `.ruff_cache` 冷启动假象（复跑稳定 15020）——**不可信，已弃用**。
- 仓内**无** `pyproject.toml` / `ruff.toml` / `.ruff.toml` ⇒ 无 exclude 配置，全仓裸扫。
- 可自动修文件数：**288 个**（agent/tools/gateway 三目录内）。

## 2. 会不会撞他席未提交件

当前 `git status --porcelain` 有 4 个 `M`（非本席改动）：

```
M benchmarks/perf/results/bench.json
M benchmarks/perf/results/loc.json
M skills/.dormant/infrastructure/mimiraether-autonomous-daemon/capsule.md
M skills/.dormant/mimiraether/mimir-backup/capsule.md
```

- 4 个都是 `.json` / `.md` ⇒ **ruff 只扫 `.py`，不会碰**。
- 但它们的存在说明**有他席/cron 正在写工作区** ⇒ 我 `ruff --fix` 后若 `git add -A` 会顺走它们。
- **对策**：定向提交 `git commit -m … -- <pathspec>`，禁 `git add -A`（MEMORY 已记：裸 add 会顺走他席暂存件）。

## 3. 会不会撞活体运行

- `agent/dream_memory.py` 在可自动修清单内（158 条）——**这是本席刚改过的文件**，且属活体（蒸馏 cron 每晚读）。
- `gateway/run.py`（76 条）、`gateway/platforms/*`（多个）——**gateway 正在运行**，改其源码属「提交≠生效」窗口：改了不重启不生效，但**旧进程仍在跑旧代码**，行为不冲突；风险在重启后。
- **对策**：① 分批小步（每批 ≤50 文件）② 每批后跑相关测试 ③ 判据 = 失败集 ⊆ 基线 7 个失败（不新增）④ 不重启 gateway（改的是 lint，非行为）。

## 4. 基线失败集（判据锚）

全量测试：**9 failed / 3398 passed**；单文件复跑 **7 failed**（2 个是测试间污染）。

7 个稳定失败**在改动前即存在**（stash 对比实证）⇒ 判据 = 「改后失败集 ⊆ 这 7 个」。

## 5. 建议执行序

1. 先修 **agent/tools/gateway 三目录**（8389 条 / 5487 可自动修），不动 `scripts/`、`benchmarks/`、`skills/`
2. 每批：`ruff check --fix <批路径>` → `pytest <相关测试>` → 失败集对比 → 定向 commit
3. 遇 `BLE001`（盲 catch 1993 条）**跳过**——属 AGENTS §5.5 不可裁剪清单，须逐处判断，不机械改
4. 遇 `scripts/migrations/*/pre/` **跳过**——历史证据快照，改它等于改证据

## 6. 未决

- 4 个未提交件归属未知（他席？cron？）——**未清点前不动它们**，定向提交规避。
- `ruff --fix` 会动 import 顺序，B2 测出 12 组循环依赖 SCC（最大 27 个 gateway 模块）⇒ 首批应避开 gateway 最大 SCC，或先跑一次 import 冒烟。
