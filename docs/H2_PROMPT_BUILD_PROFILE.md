# H2 build_system_prompt 性能优化（已完成）

## 读数
| | p50 | p95 |
|---|---|---|
| 改前 | 5.56 ms | 20.6 ms |
| 改后 | **1.93 ms** | 3.44 ms |

**2.9x**（p50），p95 降 6x。

## profile（20 iters，cProfile · 改前）
- 总 0.134s / 20 次 ⇒ 6.7ms/次，155,598 function calls

| 函数 | cumtime | 占比 | 调用次数 |
|---|---|---|---|
| `build_system_prompt` | 0.137 | 100% | 20 |
| `build_tool_quality_guidance` | 0.043 | 31% | 20 |
| `build_context_files_prompt` | 0.041 | 30% | 20 |
| `_build_cross_session_context` | 0.035 | 26% | 20 |
| `ToolQualityManager.__init__` | 0.033 | 24% | 20 |
| `load_all` | 0.028 | 21% | 20 |
| `load_context_file` | 0.031 | 23% | **100** |
| `scan_context_content` | 0.026 | 19% | **100** |
| `re.Pattern.search` | 0.022 | 16% | **1100** |
| `json.loads` | 0.021 | 16% | **2001** |

## 两个根因

**1. `load_context_file` 无缓存**
每轮 `build_system_prompt` 会重复读同一批 context 文件（实测 5 次/轮、100 次/20 轮），
每次 `read_text` + `scan_context_content`（10 条正则）+ `truncate_content`。
文件没变 ⇒ 结果必然相同。

**2. `ToolQualityManager.__init__` 每轮重建**
`build_tool_quality_guidance()` 每轮 `ToolQualityManager(enable_persistence=True)`
⇒ 新建 SQLite 连接 + `load_all()` 全表读 + `json.loads` 100 次（2001 次/20 轮）。
而它只是「读只读提示」，不需要每轮新鲜到毫秒级。

## 改法

**`agent/prompt_builder.py`** — `_CONTEXT_FILE_CACHE`
- 键 = `(str(path), st_mtime_ns, st_size, strip_frontmatter)`
- 键含 mtime_ns + size ⇒ 文件一改即失效，不会读陈旧内容
- 上限 64 条，超了 clear（防无界增长）

**`agent/tool_quality.py`** — `_TOOL_QUALITY_LOAD_CACHE` + `_load_all_cached()`
- 键 = `(db_path, st_mtime_ns, st_size)`
- 同样按 mtime 失效；db 一写 mtime 即变
- 上限 8 条

## 验证

| 项 | 读数 |
|---|---|
| perf harness H2 p50 | 5.56 → **1.93** ms |
| perf harness H2 p95 | 20.6 → **3.44** ms |
| `pytest -k 'prompt_builder or tool_quality'` | **38 passed**, 5 skipped |
| 缓存命中一致性 | same content: True |
| 文件改动后失效 | cache invalidated: True |
| 无陈旧内容 | no stale: True |

## 边界
- 未改 `scan_context_content` 的正则逻辑（安全扫描不变）
- 未改 `truncate_content` / frontmatter 剥离逻辑
- 未动 `build_context_files_prompt` 的发现顺序
- 缓存是进程内的（每进程一份），不跨进程共享
