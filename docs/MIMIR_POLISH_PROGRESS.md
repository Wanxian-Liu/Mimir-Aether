# Mimir 自检收尾 · 进度台账

## B0 · R11 蒸馏零增告警（进行中）

### 已确证（读盘）
- 告警件: `~/.mimiraether/data/DREAM_ALARM_UNRESOLVED.md` 存在
  - 连续零增 6 晚 · 首次 2026-12-15 · 最近 2026-12-20 · 升级阈值 3 晚
- 判据（告警件原文）: `added==0 and removed==0`（key_decisions ∪ learned_patterns **身份集合差**）
- 三数组真实位置: `persistent.json` → `memory`（**不是** `cross_session_memory`，该键不存在）
- 三数组当前长度（实测）:
  - key_decisions = **20** / 上限 `_MAX_DECISIONS = 20`（满）
  - learned_patterns = **30** / 上限 `_MAX_PATTERNS = 30`（满）
  - behavioral_constraints = **6** / 上限 `_MAX_CONSTRAINTS = 6`（满）
- 上限常量真源: `agent/dream_memory.py:35-37`

### 关键推理
- 判据含 `removed==0`。满额时新条目会挤掉旧条目（`new_decisions_items[_MAX_DECISIONS:]` → evicted），
  **removed 必然 >0**。
- 实测 removed==0 ⇒ **蒸馏连「被挤出的条目」都没有产出** ⇒ LLM 产出与现有条目**完全重复**。
- ⇒ 不是「满了所以没地方放」，是「**没新东西可放**」。

### 根因链（已确证 · 读盘）
1. **告警判据** = `added==0 and removed==0`（`dream_memory.py:1763`），delta 在**截断前**算
   （`_delta_before_truncate`，1463 行）⇒ added==0 意味着 LLM 产出与旧条目**完全同集合**，
   不是「被截断丢掉」。
2. **三数组全满**（20/20、30/30、6/6）⇒ 但 12-06/08/11/14 仍有 `added==removed` 的 merge
   ⇒ **饱和假设不成立**（饱和不会还有 merge）。
3. **真因 = MEMORY.md 增量分支断供**：
   - 12-11 / 12-14：`md_delta=rewrite`，输入 **11255 / 11049 字符**（126/125 行）⇒ 当晚有产出
   - 12-15 起：`md_delta=none`，输入回落 **4358 字符**（59 行）⇒ 零增
   - `distill_memory_md_state.cursor = 6661` = MEMORY.md 当前全文长度（6661 字符 / 66 行）
     ⇒ **游标已追平，增量恒为空**
4. **MEMORY.md 断供时点 = 2026-12-14 02:53**（mtime）——正是最后一次有产出的那晚。
5. 历史佐证：11-16→11-21 也曾连续 6 晚零增，11-22 自愈（added=2）⇒ 零增**不是永久不动点**，
   历史上自愈过（当时是靠 A 方案补上 MEMORY.md 增量面）。

### 结论
**不是「蒸馏坏了」，是「上游 MEMORY.md 从 12-14 起没再增长」** ⇒ 增量分支无料可喂
⇒ 输入退化为纯三数组 ⇒ LLM 产出与旧条目重复 ⇒ 零增。

### 断供原因（已确证）
- MEMORY.md 唯一写者 = `tools/memory_tool.py`（**对话中由我调用**）
- MEMORY.md mtime = **2026-12-14 02:53**；`.lock` 同 mtime
- `agent.log` 中 memory 工具调用记录 = **0**（grep 计数）⇒ 12-14 后我没调用过 memory 工具
- ⇒ **上游断供 = 我 6 天没往 MEMORY.md 写东西**（不是代码故障）

### 三问审计（执行前）
- **Q-a 谁在等它**：R11 是健康检查 FAIL 项之一，每天报红 ⇒ 要么修要么判它不成立。
  真受益方 = 健康检查的可信度（一个永远红的项会让整体读数失焦）。
- **Q-b 不做的最坏结果**：R11 继续每天 FAIL ⇒ 告警疲劳 ⇒ 真故障来时会与这条噪音混在一起被忽略。
- **Q-c 方案选型**：
  - A（恢复写入）：**不可控**——靠我主动调 memory 工具，不是机制（自觉 ≠ 机制）
  - B（改判据）：**治标**——把「上游无料」与「蒸馏坏」区分开，但告警依然在，只是语义更准
  - C（承认静止）：**过度**——上游断供是事实不是健康态
  - ⇒ **选 B**：判据应区分「蒸馏跑了但上游无增量」vs「蒸馏坏了」。
    上游无增量（md_delta=none 且三数组满）时，零增是**预期行为**，不该报 FAIL。
    但**必须保留**「上游有增量却零增」的 FAIL 路径——那才是真故障。

### 待办（执行）
- [ ] 改 `record_alert_night` / `_delta_alert`：加「上游无料」豁免条件
- [ ] 补回归测试（两向：有料零增=FAIL · 无料零增=不 FAIL）
- [ ] 归档现有告警件
