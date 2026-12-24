# H5 trigram 收口 · 续（2026-12-24）

## 结论先行

**H5 的四个未闭项中，①②③ 已于 12-22 关闭（有 commit + 回归测试）。**
**只剩 ④「trigram 索引 +214MB 体积取舍」需刘哥拍板。**

## 已确证（本轮复核）

| 项 | 状态 | 证据 |
|---|---|---|
| ① 副库/主库两份都在用 | 关闭 | `_default_fts5_db_path()` 默认指主库；`OPENCLAW_FTS5_DB` 未设置 |
| ② `_session_search_via_like` 老 schema 报错 | 已修 | `SessionSearchDB.search()` 按 `PRAGMA table_info` 兜底列名 |
| ③ search_history 缺失 WARNING | 已降级 | `tools/fts5_search/engine.py:1090` 是 `logger.debug` |
| ④ trigram 索引体积 | 待拍板 | 见下 |

**磁盘实测（2026-12-24）**：
- `~/.mimiraether/data/sessions_search.db` **386 MB**（主库，含 messages_fts_trigram）
- `~/.mimiraether/data/fts5_search.db` **114 KB**（副库，已空）

## 待补清单

- [ ] ④ 索引体积取舍：保留 trigram（+214MB，中文搜索 141ms->5.7ms）还是回滚？
- [ ] trigram 表实际字节数（dbstat 实测，不是估算）
- [ ] 若保留：有无 VACUUM / 压缩空间
- [ ] 若回滚：中文搜索会退回 LIKE 全表扫描（141ms）

---

## 本轮新发现（2026-12-24 实测）—— 两个真 bug

### bug A：英文/数字查询 **0 命中**

`messages_fts`（unicode61）**表是空的**（0 行），只有 `messages_fts_trigram` 有数据（121,007 行）。
但 `tools/fts5_search/engine.py:802` 硬编码 `table = "messages_fts"`，
只有 `contains_cjk(query)` 时才切到 trigram。

实测（只读连库）：
```
messages_fts             q='memory'  -> 0 hits
messages_fts_trigram     q='memory'  -> 10323 hits
messages_fts             q='config'  -> 0 hits
```

⇒ **所有非 CJK 查询走空表，恒返回 0**。这是 12-22 切 trigram 时只重建了 trigram 表、
没管 unicode61 表留下的。

### bug B：2 字中文查询 **0 命中**

trigram 分词器要求子串 >= 3 字符：
```
trigram q='记忆提纯'  -> 110
trigram q='记忆'      -> 0
trigram q='会话'      -> 0
LIKE    q='记忆'      -> 9171
```

⇒ 2 字中文词（很常见）走 trigram 恒 0，无兜底。

## 索引体积实测（dbstat）

| 表 | 字节 |
|---|---|
| messages_fts_trigram_data | 172.6 MB |
| messages（正文） | 106.0 MB |
| messages_fts_trigram_content | 96.5 MB |
| messages_fts_trigram_docsize | 1.3 MB |
| messages_fts_trigram_idx | 0.6 MB |
| **trigram 合计** | **271.0 MB** |
| messages_fts（空壳） | 0.0 MB |

主库总计 386 MB。trigram 占 **70%**。

## 待补清单（更新）

- [ ] 修 bug A：非 CJK 也走 trigram（trigram 对英文同样有效，10323 命中证明）
- [ ] 修 bug B：2 字中文兜底（LIKE 或 prefix 索引）
- [ ] ④ 体积取舍：删空壳 messages_fts 可省 0MB（本来就是 0）；trigram 271MB 是否保留
