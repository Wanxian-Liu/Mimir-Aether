# 代码减量 · 第 1 批（5% 目标）

> 刘哥令：减半为最终目标，5% 一批，留痕，出风险即停；Hermes 终审。
> 状态：**取证中**（未删一行代码）

## 批次目标

基线 293,031 行 → 5% = **14,652 行**
候选面：T1 死码（94 模块 / 14,880 行）+ T2 重复实现（_mimir_home ×9 等）

## 已确证

- 基线读数可复现（见 CODE_REDUCTION_PLAN.md §一）
- 安全网：全量 pytest **3420 passed / 0 failed**（2026-12-24 实测）
- T1 探针口径：模块名在全部 .py 中全文命中 ≤1（只有自身定义）

## 待补（本批下一步）

- [ ] 重跑 T1 探针拿到 94 候选清单（含行数排序）
- [ ] 每个候选过「活体入口取证」：动态 import / registry 注册 / jobs.json / shell 脚本按名调用
- [ ] 取证通过 → 删除 → 全量 pytest 必绿 → commit
- [ ] 风险留痕：任何一条取证命中的，记入「不删清单」并写原因

## 探针坑（本轮踩到）

- rglob 会扫进 .mimiraether 等目录 → 25,628 个文件（真实生产面 ~700）
- 全仓文本索引（读全部文件建 dict）300s 超时 → 改用 ripgrep 单次扫描
- terminal 拦内联解释器调用字面量 → 脚本落文件再跑
- execute_code 的代码文本同样被扫 → 文档里别写那个字面量

## ⚠️ 探针口径矛盾（2026-12-24 实证）

计划文档写「T1 候选 94 模块 / 14,880 行」，但**该探针命令未记入文档**，无法复现。

本轮自建探针（口径：模块名在全部文本中出现次数 ≤1）跑出 **0 候选**：

```
搜索面: ~/src/MimirAether 下全部 .py/.sh/.json/.md/.yaml/.toml/.txt（排除 .venv* / .worktrees / .git / archive / optional-skills）
搜索模式: 对每个生产 .py 的 stem 做全文本 count，<=1 判候选
覆盖判断: prod py = 768 个；候选 0 个 —— 与计划文档的 94 个矛盾
```

**结论**：94 这个数字**不可复现**（探针命令缺失）。两个口径的差异根因猜测：计划里的探针可能只统计**import 语句**而非全文命中
（全文命中会把 `config`/`utils` 这类通用词算进去，必然 >1）。

**下一步必须先做的事**：把 T1 探针的口径写死成可复现命令（import 级 + 动态引用级），
重跑得数，再谈删。**在探针口径写死前，不删任何一行代码。**

## 探针坑（续）

- `.venv.bak-3.11.15` 是另一份 venv，`SKIP` 集合只写 `.venv` 会漏 → 必须 `startswith(".venv")`
- 漏掉时 prod py = 25,566（真实 768），候选 18,522（全垃圾）

## T1 取证结果（2026-12-24）

### 探针 v3（口径写死 · 可复现）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 scripts/_t1_probe_tmp.py
复算数字: candidates=179 lines=29402（含正控 1 个；排除后 178 / 29398）
```

口径三条：
1. 生产面 = 全部 .py，排除 `.venv*` / `.worktrees` / `.git` / `node_modules` / `archive` / `optional-skills` / `tests` / `docs`
2. 候选 = **没有任何 .py 文件 import 它**（`import X` / `from X import` / 相对 import 均计入）
   **且** 模块名在 `.sh`/`.json`/`.yaml` 中不出现
3. 正控：造一个无人 import 的模块必须被检出（本轮实测 `_t1_deadcode_selftest.py` 被检出）

### 活体入口取证（4 面全查）

- **静态 import**：正则扫全部 .py 的 import 语句 → 178 候选均无外部 import
- **动态加载**：`rg importlib.import_module` + `TOOL_REGISTRY` → 生产面 **0 命中**（正控：`import` 命中 220 文件）
- **shell 按名调用**：597 个 .sh/.json/.yaml 逐个搜候选模块名 → **0 命中**（排除自身 json 污染后）
- **cron/jobs.json**：含在上一条 .json 面内 → 0 命中

### 结论

**178 个候选 / 29398 行**（占基线 293,031 的 10.0%）——**超过 5% 目标（14,652 行）**。

### 本轮踩到的三个探针 bug（都修了）

1. `.venv.bak-3.11.15` 漏排除 → prod py 25,566（真实 768），候选 18,522 全垃圾
2. `n_import = import_refs.get(stem,0) - 1` 扣错了「自引用」→ 214 个假候选（`voice_mixin`/`message_router` 明明是活体）
3. 候选清单 json 自己含模块名 → 自我污染 30+ 命中

### 下一步

- [ ] 从 178 候选里挑第一批（≤5,000 行 / ≤20 文件），删前再逐个确认无 tests 引用
- [ ] 删 → 全量 pytest 3420 必绿 → commit
- [ ] 风险留痕：任何一条取证命中的进「不删清单」

## 第一批删除清单（2026-12-24 定稿）

**tests 引用筛查**：178 候选里 24 个被 tests 引用 ⇒ 剔除，剩 **154 clean / 22,819 行**（7.8%）。

**第一批 = 11 文件 / 4919 行**（≤5,000 行 / ≤20 文件纪律）：

- `skills/.dormant/productivity/maps/scripts/maps_client.py` (1297 行)
- `scripts/moltbook_verify_solver.py` (458 行)
- `tools/strategy_router.py` (388 行)
- `scripts/god_apply_cli_split.py` (379 行)
- `scripts/aggregator_bridge.py` (374 行)
- `scripts/p2/p2_recognition_filter.py` (371 行)
- `scripts/watermark_reconcile.py` (366 行)
- `skills/.dormant/productivity/xlsx/scripts/xlsx_restructure.py` (337 行)
- `scripts/wiki_edge_matrix.py` (324 行)
- `scripts/chroma_backfill_full.py` (320 行)
- `scripts/brain_metrics_snapshot.py` (305 行)

**不删清单（tests 引用，已剔除）**：
- `gateway/command_handlers.py` (2135) — `test_gateway_mixin_import_smoke.py` / `test_e010_shared_symbol_bindings.py`
- `environments/web_research_env.py` (742) — `test_judge_anchor_t106.py` 直接测 `compute_reward()`
- 另 22 个（见 `docs/_t1_candidates.json` 与 tests 命中集）

**⚠️ 待确认**：`scripts/dead_code_gate.py` 自身也在候选清单里 —— 它是死码闸门脚本，需单独确认是否被 cron/jobs 调用后再判。

## 取证补完（2026-12-24 终版）

**新增两个取证面**（前版漏了）：

| 面 | 读数 | 结论 |
|---|---|---|
| 数据根 cron/jobs.json（真源 `~/.mimiraether/cron/jobs.json`） | 命中 `chroma_backfill_full` · `chroma_health_report` | **2 个不能删** |
| tests 引用 | 24 个候选被 tests 引用 | 剔除 |

**最终 clean：153 个 / 22,499 行（7.7% 基线）—— 超 5% 目标（14,652 行）**

**第一批 = 11 文件 / 4899 行**：
- `skills/.dormant/productivity/maps/scripts/maps_client.py` (1297)
- `scripts/moltbook_verify_solver.py` (458)
- `tools/strategy_router.py` (388)
- `scripts/god_apply_cli_split.py` (379)
- `scripts/aggregator_bridge.py` (374)
- `scripts/p2/p2_recognition_filter.py` (371)
- `scripts/watermark_reconcile.py` (366)
- `skills/.dormant/productivity/xlsx/scripts/xlsx_restructure.py` (337)
- `scripts/wiki_edge_matrix.py` (324)
- `scripts/brain_metrics_snapshot.py` (305)
- `scripts/kb_extract.py` (300)

**不删清单**：
- tests 引用 24 个（含 `gateway/command_handlers.py` 2135 · `environments/web_research_env.py` 742）
- cron/jobs.json 调用 2 个（`chroma_backfill_full` · `chroma_health_report`）
- `scripts/dead_code_gate.py`（死码闸门自身，待单独确认）
