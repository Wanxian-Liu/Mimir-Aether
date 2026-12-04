# R4 会话相 D2 · 打回续单修复设计

> 触发：Hermes 验收 `status: needs-work`（2026-12-04 09:49）——②活写结果与③注入段在 Mimir 会话结束保存（09:47:26）时被覆盖丢失。
> 关联：`docs/R4_SESSION_REFLECT_D2_RUNBOOK.md`（运维/回滚面）· `agent/cross_session_memory.py` · `agent/session_reflect.py`

## 1 根因（读码定位）

| 位置 | 事实 |
|---|---|
| `agent/cross_session_memory.py` `save()` L237-281 | 只有 `.distilled` 哨兵存在时才把磁盘数据重载进 `self._data`；否则写入体 = 会话开始时加载的进程内快照 |
| 同文件 `merge_disk_into_memory()` L326-430 | 顶层键有 fallthrough（L412-416）· `progress` 子键有 fallthrough（L418-428，注释已写明「禁止白名单式吞字段」）· 但 `memory` 段只有白名单（active_projects / learned_patterns / key_decisions / behavioral_constraints） |
| `agent/session_reflect.py` `apply_accepted()` L347 / `set_state()` L392 | 会话相写的两个键 `memory.learned_from_sessions`、`memory.session_reflect_state` 不在白名单内 |

⇒ 缺口不是「会话相没写」，而是「agent 收尾回写把脚本独占的 memory 子键静默吃掉」。同类事故在 `progress.milestone_relations` 上已发生过一次（L418-422 注释即该次教训），本次是它在 `memory` 段的复现。

附带风险（同一缺口）：即使内存快照里有这两个键（进程启动时磁盘已有），脚本今晚追加的新条目也会被更旧的进程内副本压回 ⇒ 只做「磁盘有而内存无」的补齐不够。

## 2 候选方案与选型

| 候选 | 做法 | 判 |
|---|---|---|
| a | 会话相写盘后落哨兵，`save()` 见哨兵先重载磁盘 | 否决：把「一次读盘」升格为靠哨兵协议维持；哨兵遗留/竞态（脚本在 agent save 之后写、哨兵已被 unlink）会退化成偶发丢失；且只解决「内存无此键」，不解决「内存有旧值压回新值」 |
| b | `merge_disk_into_memory` 并入 `memory` 下「磁盘有而内存无」的键 | 采纳（加强）：缺口就在这个函数，改在缺口处，一处生效；无新增 I/O、无新增协议、无第二真源。加强点：脚本独占键按「磁盘胜」合并，而非只补缺 |
| c | 两键改存独立文件、注入面改读它 | 否决：第二真源 + 新增文件生命周期（轮转/备份/ignore）+ 注入面改造，成本与回归面都大于 b；与 D1 设计（persistent.json 独立键）决裂 |

选定 b（加强版）：`merge_disk_into_memory` 末尾补两段
1. 脚本独占键方向：`SCRIPT_OWNED_MEMORY_KEYS = ("learned_from_sessions", "session_reflect_state")` —— 磁盘有则以磁盘为准（脚本是唯一写者，agent 从不写这两键）；磁盘无则保留内存侧。
2. 通用 fallthrough：其余 `memory` 子键「磁盘有而内存无」一律补上（与顶层/`progress` 同构，杜绝本类事故第三次发生）。

删除语义（防 fallthrough 复活「有意删除」）：agent 侧没有删除 `memory` 子键的写路径（`save_context` 只 setdefault/append），故不引入 tombstone；未来若出现删除需求，须走显式 tombstone（写进本节作约束）。

## 3 判据（正负控）

- 正控（修前，沙箱副本）：`session_reflect` 活写两键 → `CrossSessionMemory.save()` → 两键丢失。
- 负控（修后，同脚本同副本）：两键存活，`learned_from_sessions` n=3、evidence 指针数 [4,7,3]、`session_reflect_state.cursor` = 164623。
- 回归：`pytest tests/ -q` 全套亲跑；三数组（kd/lp/bc）sha 前后不变。

## 4 回滚

`git revert <本单 commit>` 一步回代码；数据面无需回滚（修复只让键存活，不写新内容）。
