# LIVE_ENTRY_MAP — 活体入口表 · 双胞胎清单 · 依赖图（B2 / W1 架构测绘）

> 状态：**部分完成** — 五节已落盘，余项见 §6 待补清单
> 依据：`docs/MIMIR_POLISH_MASTERPLAN.md` §W1 / §3 批次 B2
> 验收：每条有 grep 证据（可复现命令 + 读数）

---

## 1. 活体入口表（能力 → 真实调用点）

| 能力 | 活体入口（真源） | 证据（grep） |
|---|---|---|
| 会话搜索 | `tools/session_search_tool.py`（**非** `agent/session_search/engine.py` — 该路径不存在） | find 命中 4 个 session_search* 文件，入口为 tool 层 |
| 上下文拼装 | `agent/prompt_builder.py::_build_cross_session_context` | grep `_build_cross_session_context` → **3 命中** |
| 蒸馏 | `agent/dream_memory.py::_run_distillation` | grep `_run_distillation` → **2 命中** |
| 健康闸 | `scripts/mimir_health_check.sh`（R11 段） | grep `R11` → **4 命中** |
| 记忆三数组 | `data/persistent.json`（写者=夜间 dream） | grep `key_decisions` → **2 命中** |
| 技能加载 | 待补 | 待补 |

**注**：`agent/session_search/engine.py` 不存在 ⇒ 此前记忆里的路径是错的，已更正。

---

## 2. 双胞胎模块清单（同一职责两份实现，运行时只读其中一处）

**判据**：同名文件出现在 ≥2 个目录，且内容不相同（md5 不同）⇒ 双胞胎候选。

| 职责 | 实现 A | 实现 B | 活体是哪个 | 证据 |
|---|---|---|---|---|
| 会话搜索用量基线 | `scripts/session_search_usage_baseline.py` (1283B, 70bb3219) | `tools/session_search_usage_baseline.py` (3068B, 8f58fe5e) | **B**（`tools/mimir_ops_tool.py` 引用） | grep 3 引用 |
| 搜索优先审计 | `scripts/search_first_audit.py` (6450B, 2c910ebf) | `docs/phase0/search_first_audit.py` (7413B, 15d899e9) | **B**（`agent/search_first_guard.py` + `tools/wave6_evidence.py` 引用） | grep 6 引用 |
| 报告前验证闸 | `scripts/verify_before_report_guard.py` (11100B, cbb321b2) | `agent/verify_before_report_guard.py` (23191B, c57b78e3) | **B**（`agent/agent_loop.py` / `agent/probe_attest.py` / `agent/verification_ledger.py` 引用） | grep 17 引用 |

**三对全部 `identical=False`** ⇒ 不是拷贝，是**两份独立实现**。

**待定**：A 侧是否仍被任何入口调用（若否 ⇒ T1 死代码候选，B6 批可删）。

### 2.1 重名顶层函数（359 个，多为通用名）

- `main` 174 处 / `_run` 34 / `selftest` 27 / `_home` 14 / `_load` 14 / `run` 13
- 这些是**通用名**（脚本入口），不是双胞胎——**不算**进清单
- 真双胞胎判据须「同功能名 + 不同实现」，仅同名文件对 3 组达标


---

## 3. 依赖图（模块级 import 图：循环依赖 / 层间倒挂）

**口径**：仓内 `.py`，排除 `.venv*` / `.worktrees` / `archive` / `skills` / `optional-skills` / `__pycache__`。
实测文件数 **1094**（修正前误算 28061，因 `.venv.bak-3.11.15` 未在排除名单）。

### 3.1 循环依赖（SCC size>1）· 12 组

| 组 | size | 成员（节选） |
|---|---|---|
| gateway 循环 | 27 | gateway.agent_mixin / cron_mixin / health_mixin / router_mixin / run / platforms.api_server … |
| tools.environments 循环 | 13 | base / docker / modal / daytona / ssh / file_sync / local … |
| tool_call_parsers 循环 | 12 | deepseek_v3 / glm45 / glm47 / hermes / kimi_k2 / llama … |
| tools 核心循环 | 6 | model_tools / tools.registry / memory_tool / todo_tool / strategy / budget_config |
| agent 循环 ×3 | 3,3,2,2,2 | auxiliary_client↔provider_registry↔runtime_provider；decision_compressor_policy↔execution_pipeline↔post_close_analysis；prompt_builder↔subdirectory_hints；redact↔redact_rules；skill_curator↔skill_description_reviewer |
| tools 循环 ×2 | 2,2 | file_operations↔patch_parser；browser_camofox↔browser_tool |
| gateway↔tools | 2 | gateway.channel_directory↔tools.send_message_tool |

### 3.2 层间倒挂（低层依赖高层）· 91 条

层级序：`mimir_cli > gateway > agent > tools`

| 倒挂 | 条数 | 说明 |
|---|---|---|
| tools → gateway | 最多 | `tools.send_message_tool` 直接 import 8 个 gateway.platforms.* + gateway.config/status/mirror/session_context |
| tools → agent | 若干 | `tools.web_tools` / `file_tools` / `vision_tools` / `browser_camofox` → `agent.auxiliary_client` / `agent.redact` |

**注**：`agent.redact` 被 tools 广泛依赖（脱敏）——若视为「公共基础设施」则不算倒挂，属层级定义问题，待定。


---

## 4. 死代码候选（vulture 输出 ∩ 无人引用）

**vulture 未安装**（`ModuleNotFoundError: No module named 'vulture'`）⇒ 改用 AST 自扫，口径不同，读数仅供参考。

- 单点定义函数（全仓仅 1 处 def）：**4015** 个（含 `test_` 前缀已排除）
- 抽样 20 个用 `grep -rn --include=*.py -l <name>` 复核：**15 个**无第二处引用
- 抽样命中示例：`api_service.py` 的 `handle_v1_runs` / `_handle_stream_response` / `_on_startup` / `_on_cleanup`；`mcp_serve.py` 的 `_get_sessions_dir` / `_get_session_db`

**注意**：`api_service.py` / `mcp_serve.py` 在**仓根**（非子目录）——疑为遗留顶层文件，需确认是否仍被启动。

**待补**：安装 vulture 后重跑，取交集。

## 5. 一次性产物（`scripts/migrations/**` 是否还该在仓里）

`scripts/migrations/` 存在，含 **3 个** 4096B 文件（均为 2026-09-17）：

- `20260917_h2_cross_run`
- `20260917_p0b_action_gate`
- `20260917_t32_audit_head_field`

**待定**：三个均为 3 个月前的一次性迁移，是否仍被引用待 grep 验证 ⇒ B6 批（T1 死代码清理）候选。


---

## 6. 待补清单（本轮未做完）

- [x] 活体入口表逐条 grep 取证（5/6 — 技能加载未查）
- [x] 双胞胎扫描（3 组真双胞胎 + 359 重名函数）
- [x] 模块级 import 图 + 循环依赖检测（12 组 SCC + 91 条倒挂）
- [ ] vulture 死代码扫描（**未装**，AST 自扫替代，口径不同）
- [x] `scripts/migrations/**` 盘点（3 个 2026-09-17 迁移）

**未覆盖面**：技能加载入口未取证；vulture 未跑；倒挂 91 条未逐条判定「是否算倒挂」（`agent.redact` 属公共基础设施存疑）。
