# H5 trigram 收口（2026-12-22）

## 未闭项 ① 副库/主库两份都在用 —— **已解决**

三份证据：

1. `tools/session_search_tool.py:723 _default_fts5_db_path()` 默认值已是
   `get_mimir_data_dir() / "sessions_search.db"`（不是 `fts5_search.db`）。
2. `OPENCLAW_FTS5_DB` 环境变量**未设置**（`~/.mimiraether/` 的配置文件无该键；
   全仓仅测试 monkeypatch 用）。
3. 磁盘实测（2026-12-22）：
   - `sessions_search.db` **367 MB**（活体，含 messages_fts_trigram）
   - `fts5_search.db` **0 MB**（已被清空，schema 还是老的：无 started_at 列）

⇒ 副库已空，代码默认指主库，环境变量未覆盖。**未闭项 ① 关闭。**

## 未闭项 ② `_session_search_via_like` 老 schema 报错 —— 根因已定位，未修

`session_search_tool.py:1074` → `SessionSearchDB(db_path).search(...)`；
`search()`（同文件 :290-324）SQL 逐字：

    SELECT DISTINCT m.session_id, s.source, s.started_at, s.title
    FROM messages m JOIN sessions s ON m.session_id = s.session_id
    WHERE ... ORDER BY s.started_at DESC LIMIT ?

老 schema（`fts5_search.db` 形态）的 `sessions` 表列为
`session_id / source / title / created_at / updated_at / message_count / is_archived / metadata`
—— **无 `started_at`**（有 `created_at`）。

⇒ 报 `no such column: s.started_at` 的根因 = 未做列名兼容。

**现状影响**：① 已解决后，`_default_fts5_db_path()` 不再指向老库 ⇒
该报错路径**在当前默认配置下不可达**。只有当环境变量被显式指向老库时才触发。

## 未闭项 ③ search_history 缺失 WARNING —— **已降级**

`tools/fts5_search/engine.py:1090` 现在是 `logger.debug(...)`（不是 warning）。
**未闭项 ③ 关闭。**

## 未闭项 ④ trigram 索引 +214MB —— 待刘哥拍板

`messages_fts_trigram` 表在主库存在。可随时 `DROP TABLE` 回滚。

## 待补清单

- [x] ① 副库/主库 —— 已验证关闭
- [x] ③ search_history 噪声 —— 已降级 debug
- [x] ② `SessionSearchDB.search` 的 `started_at` 列兼容 —— **已修**（见下）
- [ ] ④ 索引体积取舍（需刘哥拍板）


---

## ② 修复记录（2026-12-22）

**改动**：`tools/session_search_tool.py` `SessionSearchDB.search()`

按 `PRAGMA table_info` 实测列名兜底，不再硬编码：

| 表 | 硬编码列 | 兜底 |
|---|---|---|
| `sessions` | `s.started_at` | 无则用 `s.created_at` |
| `messages` | `tool_name` | 无则 `NULL` |
| `messages` | `timestamp` | 无则 `created_at`，再无则 `NULL` |

**实测（两向）**：

```
LEGACY ROWS 1 s1 November 15, 2023 at 06:13 AM
MODERN ROWS 1 s2 November 15, 2023 at 06:13 AM
```

- 老 schema 库（sessions 无 started_at / messages 无 tool_name+timestamp）→ 不再抛错，返回 1 行
- 现代 schema 库 → 行为不变，返回 1 行

**回归**：

- `tests/tools/test_w2_trigram_cjk_search.py` **8 passed**（原 6 + 新增 2）
- `tests/tools/test_w2_trigram_cjk_search.py` + `test_session_search_semantic_fuse.py` + `tools/fts5_search/test_engine.py` **42 passed**
- `tests/tools/ -k "session_search or fts5"` **36 passed**

**新增回归测试**（`tests/tools/test_w2_trigram_cjk_search.py`）：

- `test_session_search_db_legacy_schema_no_started_at`（老 schema 正控）
- `test_session_search_db_modern_schema_still_works`（现代 schema 正控）
