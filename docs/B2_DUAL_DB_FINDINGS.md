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
