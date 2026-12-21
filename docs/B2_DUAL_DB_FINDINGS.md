# B2 追查 · 双库问题（2026-12-20）

## 结论

**`fts5_search.db` 是停写的旧库，`sessions_search.db` 才是活体。**

| 库 | 大小 | messages | sessions | 最后写入 | 状态 |
|---|---|---|---|---|---|
| `sessions_search.db` | 385MB | 121,129 | 226 | 2026-12-20 17:07 | **活体** |
| `fts5_search.db` | 461MB | 92,134 | 201 | 2026-11-06 13:39 | **停写 44 天** |

## 证据

1. **时间**：`sessions_search.db` 最新消息 17:07（今天）；`fts5_search.db` 最新 11-06 13:39。
2. **会话集合**：A⊇B（226 vs 201，共有 201，仅 A 有 25 个，仅 B 有 0 个）——B 是 A 的真子集。
3. **消息数**：共有会话中 174/200 条消息数不一致，**A 全部多于 B**（例：390 vs 336、1404 vs 1263）。
4. **schema**：B 有 `content_hash`/`token_count`/`created_at`/`metadata`（FTS5SearchEngine 的 schema）；A 是 `timestamp`/`seq`（gateway 写入的 schema）。

## 影响

- 我 W2 的 trigram 修复**同时建了两个库**，但只有 A 会被查询命中。
- B 占 461MB 磁盘，且是**过期数据**——若哪个调用方还指向它，会读到 11-06 之前的陈旧结果。
- 需要查清：还有没有活体调用方指向 `fts5_search.db`。

## 活体读路径（已查清）

**`fts5_search.db` 仍是活体读路径**，不是可删的废弃件：

- `tools/session_search_tool.py:723 _default_fts5_db_path()` → 默认返回 `data/fts5_search.db`
- 调用点：`:1126`（`session_search_prefetch`）、`:1175`（`session_search` 主入口）
- 两条路径会读它：
  - `_session_search_via_fusion()`（backend=semantic_hybrid 且 fusion 开启）
  - `_session_search_via_fts5()`（降级路径 `:1209` / `:1229`）

⇒ **结论：不能删**。它是**陈旧的活体数据源**（停在 11-06），意味着：

1. fusion 路径会混入 11-06 之前的旧结果
2. 降级路径（fts5）读的是旧库，新会话（25 个、174 个会话缺消息）**搜不到**

## 待补（本轮未闭）

- [ ] 统一数据源：让 `_default_fts5_db_path()` 指向 `sessions_search.db`（或停用 fts5 路径）
- [ ] 统一前先确认 `FTS5SearchEngine` 能读 `sessions_search.db` 的老 schema（W2 已修，需补测）
- [ ] 461MB 旧库的处置（统一后归档/删除）

## 复算

```
重跑命令: ~/src/MimirAether/.venv/bin/python3 scripts/dual_db_probe.py
复算数字: sessions_search.db 385MB 121129 / fts5_search.db 461MB 92134
```


---

## §9 跨席影响面（2026-12-21 · 刘哥问「统一会不会影响 OpenClaw 和 Hermes」）

**结论：不会。这两个库是 Mimir 私有资产，另外两席都不读。**

### 搜索面与读数

| 席 | 搜索面 | 模式 | 命中性质 |
|---|---|---|---|
| Hermes | `~/.hermes/`（search_files） | `fts5_search\.db\|sessions_search\.db` | **同名库已退役** |
| OpenClaw | `~/.openclaw/`（search_files） | 同上 | 全是文档提及/备份转录，**无代码调用** |
| Mimir | `~/src/MimirAether/`（search_files） | 同上 | 活体代码路径（本席自己的） |

### Hermes 侧：同名库已退役（2026-12-03）

`~/.hermes/scripts/classify_cron.py:2` 逐字：

> # [R2·2026-12-03 三库停更标注] Hermes 侧三库 ~/.hermes/data/{sessions_search.db,fts5_search.db,chroma_sessions} 消费方=0，已 mv 至 ~/.hermes/data/.archive/*.retired-20261203（不删）；本脚本仅把三库名用作分级正则，不读任何库文件。

⇒ Hermes 侧的同名库是**独立的一份**（在 `~/.hermes/data/` 下，不是本席的 `~/.mimiraether/data/`），且**已退役**。
⇒ 路径不同 + 已退役 ⇒ 本席统一双库**碰不到 Hermes 任何活体路径**。

### OpenClaw 侧：只有文档提及，无代码消费者

命中样本（逐条分类）：
- `workspace-loki/snapshots/MEMORY.md.2026-11-28-full.md:292` — 散文论述（讨论「grep 命中 ≠ 消费者」）
- `data/buzz-inbox-hermes.jsonl.bak-c9anchor-20261115:3058` — buzz 备份转录
- 无 `.py` / 无 import / 无 sqlite 连接

⇒ **文档提及 ≠ 代码消费者**。

### 为什么结构上不可能互相影响

三个席的 data root **各自独立**（Identity Boundary）：
- Mimir: `~/.mimiraether/data/`
- Hermes: `~/.hermes/data/`（同名库已退役）
- OpenClaw: `~/.openclaw/data/`

本席统一动作只改 `~/src/MimirAether/tools/session_search_tool.py::_default_fts5_db_path()` 的返回值
（`fts5_search.db` → `sessions_search.db`，**两个都在 `~/.mimiraether/data/` 内**）——
不跨出本席 data root，不写他席目录，不动他席任何文件。

### 搜索面声明（§11）

```
搜索面: ~/.hermes/ · ~/.openclaw/ · ~/src/MimirAether/（search_files 全文）
搜索模式: fts5_search\.db|sessions_search\.db
覆盖判断: 覆盖三席主写路径；他席代码目录与 data 目录均在面内
```


---

## 10. 统一执行（2026-12-21 · 刘哥批「统一呗」）

### 10.1 改了什么

`tools/session_search_tool.py::_default_fts5_db_path()`

```python
- str(get_mimir_data_dir() / "fts5_search.db"),
+ str(get_mimir_data_dir() / "sessions_search.db"),
```

一处改动，两处消费点（`session_search_prefetch:1126` / `session_search:1175`）自动生效。

### 10.2 改动前验证（schema 兼容性）

`FTS5SearchEngine` 能否打开 `sessions_search.db`（两个库 schema 不同）：

| 库 | open | search | results |
|---|---|---|---|
| sessions_search.db | 193.1ms | 11.6ms | 3 |
| fts5_search.db | 734.5ms | 10.8ms | 3 |

**结论**：兼容，且 sessions_search.db 打开更快（3.8x）。

### 10.3 旧库退役

`~/.mimiraether/data/fts5_search.db`（460.7MB）→ `.archive/fts5_search.db.retired-20261221`

**释放 460.7MB**。回滚 = 移回原位 + revert 那一行改动。

### 10.4 回归

```
重跑命令: ~/src/MimirAether/.venv/bin/python3 -m pytest tests/tools/test_session_search_fusion_rank.py tests/tools/test_session_search_semantic.py tests/tools/test_session_search_semantic_fuse.py tests/tools/test_session_search_indexer.py tests/tools/test_fts5_prepare_query.py tests/gateway/test_session_search_incremental.py -q --no-header
复算数字: 34 passed
```

### 10.5 已知残余（未闭）

- ~~热态 `session_search` p50 = 59.6ms 性能回退~~ → **已修**（见 §11）
- stderr 两条噪音：`[RS20] 唯一索引创建跳过：no such column: content_hash` / `Failed to record search history: no such table: search_history`（sessions_search.db 无这两列/表，非致命）


---

## 11. 59.6ms 回退根因与修复（2026-12-21）

### 11.1 根因

`tools/fts5_search/engine.py::_ensure_trigram_table()` 里的空表探测写的是：

```python
n_tri = self._conn.execute(
    f"SELECT COUNT(*) FROM {TRIGRAM_TABLE_NAME} LIMIT 1"
).fetchone()[0]
```

**`COUNT(*) ... LIMIT 1` 仍是全表聚合** —— LIMIT 只裁结果行，不裁扫描。
12 万行实测 **48.5ms**，而 `SELECT 1 ... LIMIT 1` 是 **0.1ms**（500x）。

该方法的注释当时写着「那是 O(1) 的 COUNT」——**这个假设是错的**。

### 11.2 修复

```python
- n_tri = self._conn.execute(
-     f"SELECT COUNT(*) FROM {TRIGRAM_TABLE_NAME} LIMIT 1"
- ).fetchone()[0]
- if n_tri == 0:
+ row = self._conn.execute(
+     f"SELECT 1 FROM {TRIGRAM_TABLE_NAME} LIMIT 1"
+ ).fetchone()
+ if row is None:
```

### 11.3 读数

| 时点 | 热态 p50 |
|---|---|
| B1 基线（fts5_search.db 路径） | 102.1ms |
| W2 后（trigram 表，未修 COUNT） | 5.7ms |
| 统一双库后（sessions_search.db，COUNT 未修） | 59.6ms |
| **修 COUNT 后** | **2.2ms** |

### 11.4 回归

```
重跑命令: ~/src/MimirAether/.venv/bin/python3 -m pytest tests/tools/test_session_search_fusion_rank.py tests/tools/test_session_search_semantic.py tests/tools/test_session_search_semantic_fuse.py tests/tools/test_session_search_indexer.py tests/tools/test_fts5_prepare_query.py tests/gateway/test_session_search_incremental.py -q --no-header
复算数字: 34 passed
```

### 11.5 教训

**`COUNT(*)` 加 `LIMIT 1` 不等于 O(1)** —— 聚合函数必须先扫完全表才能出结果，
LIMIT 只限制返回几行。要探测「表有没有行」用 `SELECT 1 ... LIMIT 1`。


---

## §10 统一后暴露的 schema 缺口（2026-12-21）

### 10.1 现象：`search()` 直接崩溃，不只是 stderr 噪音

统一 `_default_fts5_db_path()` → `sessions_search.db` 后，用 engine 直接搜索：

```
RC 1
WARNING:tools.fts5_search.engine:[RS20] 唯一索引创建跳过：no such column: content_hash
sqlite3.OperationalError: no such table: query_cache
  at engine.py:936 _get_cached
```

**根因**：`sessions_search.db` 是老 schema（`started_at`/`timestamp`/`seq`），
缺 `FTS5SearchEngine` 期望的三样东西：

| 缺什么 | 在哪用 | 后果 |
|---|---|---|
| `messages.content_hash` 列 | `engine.py:564` `index_message` INSERT | 写路径抛错 |
| `messages` 唯一索引 `(session_id, content_hash)` | `engine.py:464` `_ensure_unique_index` | 只 WARNING（已 try） |
| `query_cache` 表 | `engine.py:936` `_get_cached` | **读路径崩溃**（无 try） |
| `search_history` 表 | `engine.py:1029` `_record_search` | WARNING（已 try） |

### 10.2 为什么线上没崩

`tools/session_search_tool.py` 走的是**自己的** fts5 分支（`_session_search_via_fts5`），
不是 `FTS5SearchEngine.search()` 的完整路径 ⇒ 没触发 `_get_cached`。

**但**：`_get_cached` 无 try 保护 = 定时炸弹——任何直接调 `engine.search()` 的路径
（含 backfill 自检、未来的 fusion 改造）都会崩。

### 10.3 待补清单（下一步）

1. `_get_cached` / `_cache_results` 加 try（表不存在时静默跳过，与 `_record_search` 同款）
2. `_ensure_unique_index` 的 WARNING 降级为 debug（老库没有该列是已知的，不是异常）
3. `index_message` 对老 schema 的 INSERT 需要列自适应（或明确：老库只读不写）
4. 补一条回归：老 schema 库上 `engine.search()` 不抛错


---

## §12 · 写路径的 schema 不兼容（2026-12-21 · 待修）

### 已确证

真实库 `sessions_search.db` 的列：

| 表 | 列 |
|---|---|
| `messages` | `id, session_id, role, content, tool_name, timestamp, seq` |
| `sessions` | `session_id, source, started_at, ended_at, title, message_count` |

`engine.py` 的写路径用的是**另一套列名**：

| 位置 | 语句 | 缺的列 |
|---|---|---|
| `engine.py:564` `index_message` | `INSERT ... (session_id, role, content, content_hash, created_at, metadata)` | `content_hash` `created_at` `metadata` |
| `engine.py:631` `index_batch` | 同上 | 同上 |
| `engine.py:585` | `UPDATE sessions SET message_count+1, updated_at=?` | `updated_at` |
| `_ensure_session` | 需查（待补） | 待补 |

⇒ **两条写路径在真实库上都会抛 `no such column`**。

### 为什么线上没崩

`session_search_indexer.py:180` 是唯一生产调用方，走的是 backfill 路径；
搜索路径只读不写 ⇒ 写路径的 schema 不兼容**从未暴露**。

### 待办

- [x] `_ensure_session` 的列名核对 —— 它也用了 `created_at`/`updated_at`
- [x] 写路径做列自适应（按 `PRAGMA table_info` 决定 INSERT 列集）—— 新增 `_table_columns()`
- [x] 回归：在真实 schema 上 `index_message` / `index_batch` 不抛错

### 已修（2026-12-21）

改面：
- 新增 `_table_columns(table)` —— `PRAGMA table_info` 结果按表缓存
- `_ensure_session`：有 `created_at` 走原 INSERT，否则走 `(session_id, source, title, started_at)`
- `index_message`：有 `content_hash` 走原 INSERT，否则走 `(session_id, role, content, timestamp)`
- `index_batch`：同上
- 两处 `UPDATE sessions ... updated_at`：列不存在时降级为只加 `message_count`

实测（真实库副本）：`index_message -> 167117` / `index_batch -> 1` / `search -> 1 命中`，rc=0，stderr 空。
回归：新增 `test_legacy_schema_write_paths_do_not_raise`；25 passed（engine）+ 36 passed（session_search）
