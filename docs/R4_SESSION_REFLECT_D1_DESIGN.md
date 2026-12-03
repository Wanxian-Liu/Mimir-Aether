# R4 会话相 · D1 设计底稿（session_reflect）

> 状态: 已落地（D1 = 实现 + dry-run 读数；不挂夜间活跑，D2 待 Hermes 验收后另发）
> 依据: 刘哥 12-03 批 · 收敛卡 §3 R4 / §6 · 预演读数件 `RESULT: PASS (ok=4 NG=0)`
> 回执: `~/wiki/discussions/2026-12-04-R4会话相-D1-回执-mimir.md`

## 1. 取数面（已取证）

- 库: `~/.mimiraether/data/sessions_search.db`（**只读**打开 `mode=ro`）
- 消费位键: `memory.session_reflect_state = {cursor, last_run, sessions}`
  - **rowid 单调**：`messages.id INTEGER PRIMARY KEY AUTOINCREMENT` ⇒ `WHERE id > cursor` 天然单调不重不漏。
  - 不用 `timestamp`：时钟回拨/同秒多行会漏取或重取。
- 只取 interactive：`sessions.source` 白名单，非白名单整会话跳过。
- 剔 tool 消息：`role='tool'` 或 `tool_name` 非空的整行剔除。
- 剔 nudge 模板：命中 `【空跑闸门】` / `[MIMIR_PARALLEL_READ_NUDGE]` / `[MIMIR_SKILL_ROUTE_NUDGE]` / `[读闸]` / `[MIMIR_EMPTY_RUN` 的行剔除。

## 2. 实测回填（2026-12-04）

- `sessions.source` 分布：`Platform.FEISHU` 144 / `feishu` 1 / `unknown` 72
  ⇒ interactive 白名单 = `Platform.FEISHU` + `feishu`；`unknown` 是程序写入面，排除。
- 12-03 定点样本：294 条 → 剔噪后 126 条（tool 95 + nudge 73 条被剔），2 会话，
  map×2 + reduce×1（含 1 次截断重发），`tokens_in=9451 / tokens_out=3152`，
  估算 ¥0.0158/夜 ⇒ 月化 ≈ ¥0.47（封顶 ¥30 由 `MONTH_BUDGET_CNY` 写前拦）。
- map 片切分：单会话正文截断上限 `max_chars=12000`（≈4k tokens），实测两片各未触顶。
- 截断重发：`finish_reason == "length"` ⇒ 预算翻倍重发**一次**（实测 reduce 首轮被截断，重发后解析成功）。

## 3. 五道门（全部机器判）

| 门 | 判据 | 正控 | 负控 |
|---|---|---|---|
| G1 复现 | 主门 ≥2 不同会话；辅门 ≥2 次独立出现（去重 `(session_id,rowid)`） | 两会话同教训 ⇒ 过 | 单会话单次 / 同 rowid 列两遍 ⇒ 落 |
| G2 去重 | `memory_id()` 归一化后不复存 | 新 id ⇒ 过 | 同文不同措辞 ⇒ 落 |
| G3 证据 | `evidence={session_file, message_rowid}` 双字段必填 | 双字段齐 ⇒ 过 | 缺一 ⇒ 丢弃 |
| G4 配额 | 每夜新入 ≤3 条 | 前 3 条 ⇒ 过 | 第 4 条 ⇒ 落 |
| G5 只增 | 不得改写既有条目正文/AKL 字段 | 新条 append ⇒ 过 | 改写既有 ⇒ 拒 |

**主门取舍理由**（详见回执 §7）：跨会话 = 跨情境，是「可迁移」的最小证据；但 12-03 实测
过门 3 条全部靠辅门 ⇒ 辅门必须保留，否则单日 0 条会被误读成「这天没学到东西」。

## 4. 写回面

- 独立键 `memory.learned_from_sessions`（**不与** `key_decisions` / `learned_patterns` / `behavioral_constraints` 混）
- 注入: `agent/prompt_builder.py::_build_cross_session_context` 内**单独一段**（标签「会话相教训(N):」），限 2 条
  （env `MIMIR_CROSS_SESSION_REFLECT_MAX`，0 = 关闭该段）
- 老化: 确定性 —— `<7d` fresh(权重 1.0) / `7–28d` aging(0.6) / `>28d` stale(0.3，不注入)
- 开关: env `MIMIR_SESSION_REFLECT`（默认 `0` = 关；D2 才开）
- 失败: 复用 `agent/dream_memory.py::_alarm_file_path()`（**append**，不覆盖 dream 告警）
- 预算: `MONTH_BUDGET_CNY = 30`，写前判「本月已花 + 本次估算 ⇒ 超则停 + 落回执」

## 5. 落地状态（D1 完成）

- 测试用例：`tests/test_session_reflect.py` 26 用例（先写用例后写实现）
- 实现：`agent/session_reflect.py`
- 注入消费位：`agent/prompt_builder.py::_build_cross_session_context`（单独一段，限 2）
- dry-run 读数：回执卡 §4
- runbook 一行口径：
  `~/src/MimirAether/.venv/bin/python3 ~/src/MimirAether/scripts/session_reflect_dryrun.py --only-day <YYYY-MM-DD>`
- D2（未做）：挂到记忆维护 job + 首夜活跑 + 月费读数；等 Hermes 验收 D1 后另发。

## 6. 已知边界

- 只覆盖 `sessions_search.db` 里已入库的消息；未入库会话（`sessions` 有记录但 `messages` 空）不计。
- 费率为估算口径（¥1/¥2 每百万 token），真实账单以 provider 后台为准。
- 注入读路径**不写盘**（不更新 `last_access`）；龄期只用 `created_at` 算，故同一数据同一输出。
