# R4 会话相 · D2 挂载与运维 runbook（2026-12-04）

> 关联：[[四方任务总台账]] · D1 设计 `docs/R4_SESSION_REFLECT_D1_DESIGN.md` · 实现 `agent/session_reflect.py`
> 回执：`~/wiki/discussions/2026-12-04-R4会话相-D2-回执-mimir.md`

## §1 挂载点（在「记忆维护（每日）」的蒸馏步骤之后）

| 件 | 位 | 作用 |
|---|---|---|
| `scripts/dream_memory_cron.sh` | 仓内 + 同步副本 `~/.mimiraether/scripts/`（**cron 实跑位**） | 每日 23:00 先跑梦境蒸馏（维护），**之后**调用下一行 |
| `scripts/session_reflect_nightly.sh` | 同上 | 会话相夜间入口：开关判定 → 凭证解析 → `session_reflect.run(dry_run=False)` |

**为什么在「之后」而不是「之前」**（派单要求的判断件）：

1. 蒸馏是记忆面**主路径**（写 `key_decisions` / `learned_patterns` / `behavioral_constraints` 与 MEMORY.md）；会话相只读会话库、只写**独立键** `memory.learned_from_sessions`。放之后 ⇒ 主路径先落盘，会话相失败（无凭证 / LLM 超时 / 预算触顶）**不会**让主路径产物半途而废。
2. 两者**无数据依赖**（会话相读已归档会话库，不读蒸馏产物）⇒ 顺序只影响故障隔离，不影响正确性。
3. 硬约束只有一条：**不得改变 cron 脚本退出码**。挂载行写成 `cmd || echo SESSION-REFLECT-FAILED >&2`，在 `set -e` 下失败不传播；告警件由 `session_reflect.notify_failure()` 写。

## §2 开关与回滚（两步）

1. **关开关**（改 cron job 的环境，不是交互 shell）：在 job 环境里显式置 `MIMIR_SESSION_REFLECT=0`，或把 `scripts/dream_memory_cron.sh` 里的会话相挂载行注释掉 ⇒ 夜间入口打印 `skipped`，零写入零费用。
   - **为什么不是 `export`**（2026-12-04 收尾整改 P2）：挂载行默认是**开**（`MIMIR_SESSION_REFLECT="${MIMIR_SESSION_REFLECT:-1}"`），而 cron 执行的是它自己的 job 环境 —— 交互 shell 里 `export` 的值传不进 job，写了也照跑。
2. **回滚代码**：`git revert <D2 commit>`（改动 = `agent/session_reflect.py` 幂等门、`scripts/session_reflect_nightly.sh`、`scripts/dream_memory_cron.sh` 挂载行、本 runbook、测试两例）。

数据侧回滚（仅在需要清空时，**不在常规回滚路径**）：从 `~/.mimiraether/data/persistent.json` 删 `memory.learned_from_sessions` 与 `memory.session_reflect_state` 两个键，**删完必须重启一次** `systemctl --user restart mimiraether.service`；三数组（kd/lp/bc）从未被本模块写过。
   - **为什么必须重启**（2026-12-04 收尾整改 P2）：agent 进程内存里还留着**会话开始时**的快照，删键后不重启，下一次会话结束 `save()` 就按 §8 那条合并规则把两个键写回来（删了等于没删）。重启只需一次。

## §3 每晚读数（看什么）

```
grep '\[session-reflect\]' ~/.mimiraether/logs/cron*.log | tail -5
```

字段口径：`read_messages` 取数 / `read_sessions` 会话数 / `candidates` 模型产出 / `accepted` 过门 / `added` 实际入账 / `cost_cny` 估算费用（非账单）/ `cursor_before→cursor_after` 消费位 / `budget_stop` 月预算触顶标记。

告警件：`~/.mimiraether/data/DREAM_ALARM_UNRESOLVED.md`（失败时追加；成功不写）。

## §4 月预算闸

`MONTH_BUDGET_CNY = 30.0`（刘哥 12-03 批 ¥15–30/月封顶）。本月已花 + 本次估算 > 30 ⇒ `budget_stop=True`、**中止写入**并回执；累计口径落在 `memory.session_reflect_state.month_spend`（跨月自动归零）。单价按 `PRICE_IN_PER_M=1.0` / `PRICE_OUT_PER_M=2.0`（元/百万 token）估算。

单测（正控 + 负控）：`test_budget_stop_blocks_write`（触顶 ⇒ `wrote=False`、`persistent.json` 字节不变）/ `test_budget_allows_under_cap`。

## §5 幂等（D2 修的那一处）

`memory_id` 是**文本哈希**：重跑同一批数据时模型换句表述即得新 id ⇒ 旧版 G2 只拦逐字重复，实测 12-03 数据重跑又入账 3 条（3→6）。

修法：新增 **G2b 证据位去重**（`_consumed_rowids`）——候选证据里 ≥50% 的 `message_rowid` 已被既有教训引用 ⇒ 判重。阈值 0.5 的理由：同一夜不同教训共享少量证据是正常（首夜 3 条互相重叠 1–2 个 rowid），而重跑同一批数据时候选证据几乎全被覆盖。G4 配额同时改为按**每夜**计（`_added_same_day`），此前 `already` 参数从未传入 ⇒ 配额实为「每次运行 3 条」。

复跑判据（同一批数据连跑两次）：第二次 `accepted=0 / added=0`，`learned_from_sessions` 条数不变。

## §6 复现命令（复核方原样粘贴即得读数）

```
# 干跑（零写入）：看会在某日提炼出什么
~/src/MimirAether/.venv/bin/python3 ~/src/MimirAether/scripts/session_reflect_dryrun.py --only-day 2026-12-03

# 夜间入口自检（开关关 ⇒ skipped / rc=0）
env -u MIMIR_SESSION_REFLECT bash ~/.mimiraether/scripts/session_reflect_nightly.sh; echo rc=$?

# 回归（含幂等两例 + 预算闸三例）
cd ~/src/MimirAether && ./.venv/bin/python3 -m pytest tests/test_session_reflect.py -q
```

## §7 已知偏差（写下来而不是让它静默）

1. **两副本**：`scripts/dream_memory_cron.sh` 与 `session_reflect_nightly.sh` 在仓内与 `~/.mimiraether/scripts/` 各有一份，**cron 跑的是后者**。改仓内件后必须 `cp` 同步，否则「改了不生效」。
2. **`session_reflect_state.sessions`** 是累计计数器，重复运行会累加；D2 收尾已按证据里的 distinct session_id 复算回真值（2）。它只作统计，不参与任何门。
3. **凭证来源**：夜间入口优先继承 env `DEEPSEEK_API_KEY`；无 env 时从 mimir home 的 env 文件取（占位符 `***` 不采用）。缺凭证 ⇒ `stage=map / error=no_credentials`，rc=1 且写告警件——**不会**静默成功。

## §8 打回续单修复：会话结束保存不得吞掉脚本独占键（2026-12-04）

**事故**：09:45:43 夜间脚本把 `memory.learned_from_sessions`(n=3) / `memory.session_reflect_state`(cursor=164623) 活写进 `persistent.json`；09:47:26 agent 会话结束 `CrossSessionMemory.save()` 用**会话开始时**的进程内快照回写 ⇒ 两键被静默丢弃（104181 B），注入面「会话相教训」段随之消失。

**根因**（`agent/cross_session_memory.py`）：`merge_disk_into_memory()` 对顶层键与 `progress` 子键都有 fallthrough，唯独 `memory` 段只做白名单合并（ap/lp/kd/bc）⇒ 脚本独占的 `memory` 子键不在白名单即被吞。同类事故已在上游发生过一次（`progress.milestone_relations`，L418-422 注释）。

**修法（为什么不是哨兵、不是独立文件）**：选「在缺口处补合并」——① `_SCRIPT_OWNED_MEMORY_KEYS = ("learned_from_sessions", "session_reflect_state")`，脚本是唯一写者 ⇒ **磁盘侧胜**（只补缺不够：进程内旧值仍会把新条目压回）；② `memory` 段通用 fallthrough（磁盘有而内存无的子键一律保留），与顶层 / `progress` 同构，杜绝本类事故第三次发生。
- 否决哨兵（a）：把一次读盘升格成靠哨兵协议维持，哨兵遗留/竞态会退化为偶发丢失，且解决不了「内存有旧值压回新值」。
- 否决独立文件（c）：第二真源 + 文件生命周期 + 注入面改造，成本与回归面都更大，且与 D1 设计（独立键落在 `persistent.json`）决裂。
- 删除语义：agent 侧无删除 `memory` 子键的写路径（`save_context` 只 setdefault/append）⇒ 不引入 tombstone；未来若要删，须走显式 tombstone。

**两向复现（复核方原样粘贴）**：

> **今日复核请以修前备份副本作 `--live`**（2026-12-04 收尾整改 P3）：`~/.hermes/plans/2026-12-04-R4-D2-验收取证-persistent.json.bak-094726.json`。活文件已被后续收尾改动写过，直接对活文件跑不再是 09:47 那一刻的事故现场；`--snapshot` 仍取同一份备份（旧代码丢键与否只取决于 `memory` 段白名单，不依赖两文件差异）。

```
# 修前正控（期望 lost）—— 需先把 agent/cross_session_memory.py 回退到 dd7c192
cd ~/src/MimirAether && ~/src/MimirAether/.venv/bin/python3 scripts/repro_session_reflect_overwrite.py --home /tmp/r4d2_sandbox_pre --live ~/.mimiraether/data/persistent.json --snapshot ~/.hermes/plans/2026-12-04-R4-D2-验收取证-persistent.json.bak-094726.json --expect lost

# 修后负控（期望 alive）
cd ~/src/MimirAether && ~/src/MimirAether/.venv/bin/python3 scripts/repro_session_reflect_overwrite.py --home /tmp/r4d2_sandbox_post --live ~/.mimiraether/data/persistent.json --snapshot ~/.hermes/plans/2026-12-04-R4-D2-验收取证-persistent.json.bak-094726.json --expect alive
```

读数：修前 `n=None evidence=None cursor=None bytes=104181` / 修后 `n=3 evidence=[4, 7, 3] cursor=164623 bytes=108407`。

**回滚（一步）**：`git revert <本单 commit>` —— 改动面 = `agent/cross_session_memory.py`（合并两段）+ `scripts/repro_session_reflect_overwrite.py` + `tests/test_cross_session_merge.py` + 本 runbook + `docs/R4_SESSION_REFLECT_D2_FIX_DESIGN.md`；数据面无需回滚（修复只让键存活，不写新内容）。

**已知边界（写下来而不是让它静默）**：cursor 若再次归零，夜间入口从**最旧** 4000 行（rowid 889–21616）取数，≈1,050,752 tokens_in ≈¥1.10/夜，且 cursor 只推进到 21616（离 164623 差 143007 行）⇒ 要连烧多夜才追平，期间产出的是陈旧教训。是否加「cursor 缺失即拒跑」入口硬闸属新机制，未批不动（读数见回执卡 §6.5）。

## §9 cursor 缺省行为（缺键 = 首跑基线）+ 修复上线编排（2026-12-04 二次打回）

### §9.1 改了什么

`agent/session_reflect.py`：

- 新增 `has_state(data)` —— 单独判「`memory.session_reflect_state` 键在不在」，**不改** `get_state()` 返回值（缺键仍回 0，既有调用方语义不变）。
- 新增 `max_rowid(conn)` —— `SELECT COALESCE(MAX(id), 0) FROM messages`。
- `run()`：**非 only_day 且缺键**时 `fetch_cursor = max_rowid(conn)`，并把 `cursor_baseline` / `cursor_baseline_reason="state_key_absent"` 写进报告；`cursor_after = next_cursor(raw, max(fetch_cursor, 旧 cursor))` 保持单调。

### §9.2 为什么选「缺省取当前最大 rowid」而不是「缺失即拒跑」

| 判据 | 取最大 rowid（采纳） | 缺失即拒跑+告警（否决） |
|---|---|---|
| 首跑后果 | 只学此后的新消息，零 LLM 调用、零花费、cursor 立即落基线 | 会话相教训永久不产出，直到人手工写 cursor —— 等于把功能默认关死 |
| 新机制成本 | 一条 `SELECT MAX(id)`（同连接，已有只读 conn），无新文件/新开关/新告警通道 | 要新增告警通道 + 人工处置流程（建前两问 Q-a：谁在等它 —— 答不出具体受益人） |
| 事故面 | 无：基线跑不花一分钱，最坏是「首夜没有教训」 | 拒跑静默 ⇒ 与「开关关着」不可区分，下一个人只会看到「没产出」 |
| 回滚 | 删分支即回旧行为（旧行为可复现：`git revert <本单>`) | 需要再造一套「如何解除拒跑」的运维动作 |

一句话：**首夜该做的不是「补历史」，是「上基线」**；历史陈旧会话的教训价值低，钱花在上面是负收益（卡 §6.5 实测 ≈¥1.10/夜 × 多夜）。显式 `cursor=0`（键存在）**照常从最旧取** —— 那是有人主动重置，必须尊重；两种态由 `has_state()` 分开判，单测两向都钉住。

### §9.3 上线编排（为什么必须「先重启、再回填」）

旧进程（02:06:04 启动）跑的是修前代码，**在它里面的任何会话结束保存都会再把两键吞掉** ⇒ 回填必须发生在**新进程**里，且回填后还要有一次**真实的会话结束保存**才算活体验收：

1. buzz 回 hermes「即将重启」；
2. `systemctl --user restart mimiraether.service`（**仅一次**，起不来不重试）；
3. 新进程内由一个真实会话（一次性 cron）做回填 —— 该会话开始时快照里**没有**两键，回填发生在会话中途，恰好复现事故时序；
4. 该会话结束 ⇒ 新代码 `save()` 合并磁盘侧 ⇒ 两键存活；
5. 第二个一次性任务（数分钟后）读活文件：两键在、`n=3`、`evidence [4,7,3]`、`cursor=164623`、注入段「会话相教训(2):」N=2、三数组 sha 不变。

### §9.4 回滚（两条，分开）

- **代码**：`git revert <本单 commit>`（`agent/session_reflect.py` 的 `has_state`/`max_rowid`/`run()` 三处 + 两个单测 + 本 runbook 节）。
- **重启**：重启本身无「回滚」动作 —— 旧进程已不存在；若要回到修前行为，revert 后再 `systemctl --user restart mimiraether.service` 一次（仍只一次）。
- **数据**：无需回滚（本单只给 `session_reflect_state` 落基线，不改教训内容）。
