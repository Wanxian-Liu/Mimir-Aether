# B3 基线 → 下一步建议（自我复核后修订版）

## 0. 修订说明（本轮自我复核推翻上一轮建议）

上一轮我建议「跳过 B4 直接做 B5 性能」。**重读盘后推翻**——我把两条线搞混了：

- **我的 B3**（ruff/mypy 基线）= 我自己起的自检线，产物 `docs/B3_LINT_BASELINE.md`（commit `cbae787`）
- **`docs/B4_WORK_PLAN.md`** = **四方派单的 B4**（run 级空跑计数出声 + 启动钩子接 `resume_pending_indexes()`），**已完成**（`agent/run_health.py` 229 行 + 52 passed）

两者编号撞车但**不是同一条队列**。我上一轮说的「B4 golden replay」是我自己臆想的编号，盘上没有这个件。

## 1. 已确证读数

| 读数 | 命令 | 实测 |
|---|---|---|
| B3 基线已落盘 | `ls docs/B3_LINT_BASELINE.md` | 存在（commit `cbae787`） |
| ruff 全仓 | `ruff check --output-format concise . \| wc -l` | 15022 |
| 其中可自动修 | `ruff check --fix --diff` 计数 | 9178（61%） |
| mypy（agent/tools/gateway） | `mypy --explicit-package-bases` | 2234 |
| B4（四方派单）状态 | `docs/B4_WORK_PLAN.md` §4 | 已完成 · 52 passed |

## 2. 修订后的判断

**B3 的「修前 50」不该做**——理由不变（无回归网），但**替代方案要换**：不是去做臆想的 B4 golden replay，而是：

**先跑全量测试拿绿基线**（`pytest tests/ -q`），确认当前 0 failed，再决定动不动 ruff。

理由：`ruff --fix` 动 import 顺序，而 B2 测绘出 **12 组循环依赖 SCC**（最大 27 个 gateway 模块）——没有绿基线就改 9178 条，出问题分不清是谁的锅。

## 3. 待补清单

- [ ] 全量测试绿基线读数（`pytest tests/ -q` 的 passed/failed 数）
- [ ] 若绿 ⇒ 分批 `ruff --fix`（排除 `scripts/migrations/*/pre/` 309 条 · 排除 BLE001 1993 条语义类）
- [ ] 若红 ⇒ 先修红，不动 lint

## 4. 边界

- 本文件只记录判断与读数，未改任何代码。
- 未动：`agent/**`、`tests/**`、`cron/jobs.json`、`data/persistent.json`。
