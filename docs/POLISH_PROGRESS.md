# 打磨计划进度（POLISH_PROGRESS）

> 真源计划：`docs/MIMIR_POLISH_MASTERPLAN.md`
> 本文件 = 当前进度快照（每批完成后更新）

## 批次状态

| 批 | 内容 | 状态 | 证据 |
|---|---|---|---|
| B0 | 修 R11（蒸馏零增告警） | 待查 | — |
| B1 | W0 立尺：replay harness + 基线 JSON | **已建** | `benchmarks/perf/{loc_gate.py,replay_harness.py,run_all.sh,results/}`（12-20 10:53）· `results/bench.json` + `results/loc.json` 在盘 |
| B2 | W1 测绘：依赖图 / 双胞胎 / 活体入口表 | 部分 | `benchmarks/perf/module_map_probe.py` `_twindiff.py`（12-20 12:27）· **`docs/LIVE_ENTRY_MAP.md` 不存在** |
| B5 | W2 性能第一批 | **进行中** | 见下 §W2 |

## W2 性能（已完成的四步链）

起点 B1 基线：`session_search` p50 = 102.1ms（占会话检索 94%）

| 步 | commit | 改动 | 读数 |
|---|---|---|---|
| 1 | `e538833` | trigram 影子索引（中文子串可走索引） | 141ms → 5.7ms |
| 2 | `a942a30` | 统一双库：`_default_fts5_db_path()` → `sessions_search.db` | 搜索读真源（不再读停写 44 天的旧库） |
| 3 | `2637227` | `COUNT(*)+LIMIT 1` 仍是全表扫描 → `SELECT 1 LIMIT 1` | 59.6ms → 2.2ms |
| 4 | `885fa8f` | 老 schema 库 `search()` 崩溃修复 + 日志降噪 | stderr 3 条 → 0 条 |
| 5 | `a5b9bba` | 写路径列自适应（无 content_hash/created_at/metadata/updated_at） | 读写都能在真实库跑 |

**当前读数：p50 = 2.2ms**（基线 102.1ms，**46 倍**）

### 根因（四处问题同一个根因）

`tools/fts5_search/engine.py` 的 schema 是照着 `INIT_SCRIPT` 写的，而**真实库从来不是那套 schema**。
⇒ 该模块**从未在真实库上完整跑通过**：读靠降级、写靠不调用。

### 已退役

`~/.mimiraether/data/fts5_search.db`（460.7MB，停写 44 天）→ `.archive/fts5_search.db.retired-20261221`

## 待补清单

- B0：R11 蒸馏零增告警 —— **已定位**
  - 判定源：`scripts/mimir_health_check.sh:290 check_r11()`，看 `~/.mimiraether/data/DREAM_ALARM_UNRESOLVED.md` 是否存在
  - 现状：文件在盘（12-20 23:01），**连续零增 6 晚**，首次 2026-12-15，最近 2026-12-20
  - 判据：`added==0 and removed==0`（key_decisions ∪ learned_patterns 身份集合差）
  - 自愈机制：任一次出现增/删 ⇒ 自动归档为 `DREAM_ALARM_UNRESOLVED_RESOLVED_<date>.md`
  - **下一步**：查蒸馏为何零增（告警件提示：核查 prompt 是否被自身旧输出钉住，commit 9a5e364 / 9d8e82a）

### B0 追查（进行中）

**已排除**：取数面不是空的 —— `persistent.json` 三数组有货（KD 20 / LP 30 / BC 6），输入 4358 字符 / 59 行。

**已定位的机制**：
- 调用点 `dream_memory.py:1595` 传 `_mem_block.get("distill_memory_md_state") or {}`（**不是 None** ⇒ 增量分支开启）
- `memory_md_delta()` 判定：前缀 sha 匹配且尾部无新增 ⇒ 返回 `("", state, "none")`
- ⇒ 日志 `md_delta=none` = **MEMORY.md 自上次消费后没变**，不是 bug
- 所以每晚输入都是同一份 4358 字符（三数组 + 0 增量）

**待查**：输入不变 ⇒ LLM 产出不变 ⇒ 身份集合差为 0。**这是"不动点"而非"故障"**。
真正要问的是：三数组本身为什么不自增？（写入者是夜间 dream 自己 ⇒ 闭环）
告警件提示的方向：核查 prompt 是否被自身旧输出钉住。

**根因链（已取证）**：
1. 三数组 `key_decisions`/`learned_patterns` 的**唯一写者是夜间 dream 自己**（`dream_memory.py:1431+`）
2. `cross_session_memory.add_decision/add_pattern` 只有文档示例与测试调用，**生产零调用点**
   （grep `add_decision|add_pattern` 排除 tests/.venv ⇒ 仅 `cross_session_memory.py:33,34,476,488,679` 全是示例/定义）
3. ⇒ 闭环：输入 = 三数组（4358 字符，固定）→ LLM 产出与已有条目重复 → 身份集合差 0 → 三数组不变 → 下晚输入相同
4. `md_delta=none`（MEMORY.md 自上次消费无新增）⇒ 增量分支也没注入新料

**结论**：这是**不动点**，不是崩溃。告警机制工作正常（它正是在报这个）。
- B1 完整性：`benchmarks/perf/results/` 是否有基线 JSON；mutation / typecheck 基线是否已建
- B2：双胞胎模块清单 / 活体入口表 `docs/LIVE_ENTRY_MAP.md` 是否已建
- 未跟踪文件：`data/half_drafts/`、`skills/.dormant/...`（非本次产物）
