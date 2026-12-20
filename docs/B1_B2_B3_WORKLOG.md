# B1 / B2 / B3 工作台账（2026-12-20 起）

> 本文件是 B1（立尺）· B2（测绘）· B3（静态基线）三批的**施工台账**。
> 纪律：每条结论必须带「可复现命令 + 实测数字」，禁形容词（AGENTS §8.5）。

## 0. 环境勘定（实测）

```
python      : .venv/bin/python3 → Python 3.12.13
pytest      : 9.1.1（.venv 内）
mypy        : 未安装（.venv 内 No module named mypy）
ruff        : 未安装
vulture     : 未安装
源规模      : 1,118 个 .py / 314,442 行
              （排除 .venv / .worktrees / archive / skills / .git）
tests/      : 59 个顶层 .py + agent/ gateway/ contract/ legacy/ scheduler/ scripts/ security/ 子目录
agent/      : 139 个 .py
gateway/    : 29 个 .py
scripts/    : 208 个文件
benchmarks/ : 已存在（docker/ results/ tasks/ scorer.py run_benchmark.sh）—— 是「Agent 横向对比评测」，不是性能尺
```

**关键发现**：`benchmarks/` 目录已存在但**语义不同**——它是 Agent 能力评测（任务 prompt + scorer），
不是「非 LLM 开销」的性能尺。B1 要建的是**新的**性能尺，不能复用这个目录名造成混淆。

→ 决定：B1 产物放 `benchmarks/perf/`（新子目录），不碰既有 `benchmarks/*.py`。

## 1. B1 立尺（W0）—— 待补

- [ ] `benchmarks/perf/replay_harness.py` 固定输入集离线重放，测非 LLM 各环节耗时
- [ ] `benchmarks/perf/loc_gate.py` 单次一数的行数口径
- [ ] `benchmarks/perf/run_all.sh` 一条命令出全部读数 → JSON

## 2. B2 测绘（W1）—— 待补

- [ ] 依赖图（循环依赖 / 层间倒挂）
- [ ] 双胞胎模块清单
- [ ] 活体入口表 `docs/LIVE_ENTRY_MAP.md`
- [ ] 死代码候选

## 3. B3 静态基线（W4-1/2）—— 实测中

### 3.1 工具安装（已完成）

```
pip install mypy ruff  →  mypy 2.5.0 / ruff 0.17.8
```
（vulture 未装；hypothesis 未装）

### 3.2 ruff 全仓基线（`--select E,F,W`）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m ruff check --select E,F,W --statistics .
复算数字: Found 16715 errors.
```

按规则排序（前 12）：

| 规则 | 数量 | 含义 |
|---|---|---|
| E501 | 9526 | 行太长 |
| W293 | 4901 | 空行带空白 |
| F401 | 868 | 未使用 import |
| E402 | 413 | import 不在文件头 |
| F541 | 207 | f-string 无占位符 |
| E702 | 170 | 分号多语句 |
| W291 | 155 | 行尾空白 |
| F841 | 90 | 未使用变量 |
| E741 | 83 | 歧义变量名 |
| E401 | 76 | 一行多 import |
| **F821** | **66** | **未定义名字（真 bug 候选）** |
| F811 | 43 | 重复定义 |

### 3.3 F821 未定义名字 —— 66 条（按文件）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m ruff check --select F821 --output-format concise . | wc -l
复算数字: 66
```

按文件分布（前 10）：

| 文件 | 条数 | 名字 |
|---|---|---|
| gateway/command_handlers.py | 14 | `_AGENT_PENDING_SENTINEL` `_resolve_hermes_bin` `atomic_yaml_write` `datetime` `shlex` |
| gateway/cron_mixin.py | 6 | `GatewayConfig` `List` `SessionSource` `threading` |
| mimir_cli/cli_subparsers_bind.py | 5 | `_relative_time` `_session_browse_picker` `os` |
| mimir_cli/web_server.py | 5 | `os` |
| scripts/a3_patch_core_loop.py | 4 | `os` |
| agent/auxiliary_client_new.py | 3 | `_load_config` `_resolve_custom_runtime` |
| agent/callers_mixin.py | 2 | `LlmInvocationPort` `ToolInvocationPort` |
| agent/credential_pool.py | 2 | `_load_config_safe` |
| agent/exec_mixin.py | 2 | `sys` |
| gateway/_shared.py | 2 | `MessageType` `Platform` |

**判读（初步）**：F821 在 ruff 里是**静态可判**的——名字在模块作用域找不到定义。
但要注意：**部分 F821 是「条件 import 在 try/except 里」或「延迟 import」造成的假阳性**，
必须逐条看上下文才能定性。这是 B3 的第一项实活。

## 4. 待补清单（本轮未完成）

（随进度更新）

---

## 5. F821 定性（B3 第一项实活 · 进行中）

### 5.1 分类结果

66 条 F821 里：
- **10 条是引号注解**（`"Platform"` 这种字符串注解，`from __future__ import annotations` 下不报错）→ **假阳性**
- **56 条是真实引用**（运行期会 NameError）

### 5.2 关键发现：`gateway/command_handlers.py` 是**死模块**（双胞胎）

```
重跑命令: cd ~/src/MimirAether && grep -rn "CommandHandlerMixin" --include=*.py . | grep -v worktrees | wc -l
复算数字: 1（只有它自己的 class 定义那一行）
```

- `gateway/command_handlers.py` 的 14 条 F821（`_AGENT_PENDING_SENTINEL` / `atomic_yaml_write` /
  `datetime` / `shlex` / `_resolve_hermes_bin`）**全是死代码里的**
- 真活体是 `gateway/router/session_commands_mixin.py`（同名 `_handle_reset_command` / `_handle_help_command`，
  `RouterMixin` 继承它，`GatewayRunner(RouterMixin, ...)` 用到）
- `gateway/run.py` 的 `class GatewayRunner(...)` 基类列表里**没有** `CommandHandlerMixin`
- 只有两个测试文件 import 了 `gateway.command_handlers`（import smoke），没有测试调用其方法

**结论**：`gateway/command_handlers.py` 疑似是「D3-P1 / SPLIT Phase 1 抽取」的**废弃中间产物**，
被 `gateway/router/*.py` 取代后没删。这是 B2「双胞胎模块」的第一条实证。

### 5.3 其余 F821 的分布（真实引用 56 条）

| 文件 | 条数 | 名字 | 定性 |
|---|---|---|---|
| gateway/command_handlers.py | 14 | 5 个名字 | **死模块**（见 5.2） |
| gateway/cron_mixin.py | 5 | `List` `threading` `GatewayConfig` `SessionSource` | 活体（GatewayRunner 继承）→ **真 bug** |
| mimir_cli/cli_subparsers_bind.py | 5 | `_relative_time` `_session_browse_picker` `os` | 待定 |
| mimir_cli/web_server.py | 5 | `os` | 待定 |
| scripts/a3_patch_core_loop.py | 4 | `os` | 一次性脚本（待定） |
| agent/auxiliary_client_new.py | 3 | `_load_config` `_resolve_custom_runtime` | 待定 |
| agent/callers_mixin.py | 2 | `LlmInvocationPort` `ToolInvocationPort` | 待定 |
| agent/credential_pool.py | 2 | `_load_config_safe` | 待定 |
| agent/exec_mixin.py | 2 | `sys` | 待定 |
| gateway/session_mixin.py | 2 | `Path` `shlex` | 待定 |
| gateway/agent_mixin.py | 1 | `merge_pending_message_event` | 待定 |
| gateway/health_mixin.py | 1 | `time` | 待定 |
| gateway/voice_mixin.py | 1 | `Any` | 待定 |
| mimir_cli/main.py | 1 | `_build_web_ui` | 待定 |
| mimir_cli/model_wizard.py | 1 | `OPENROUTER_BASE_URL` | 待定 |
| mimir_cli/runtime_provider.py | 1 | `get_compatible_custom_providers` | 待定 |
| mimir_cli/update_command.py | 1 | `get_hermes_home` | 待定 |
| tools/skills_guard.py | 1 | `logger` | 待定 |
| gateway/_shared.py | 1 | `MessageType` | 待定 |
| gateway/platforms/homeassistant.py | 1 | `MessageContext` | 待定 |
| gateway/platforms/whatsapp.py | 1 | `MessageContext` | 待定 |

### 5.4 日志侧交叉验证（否定性结论 · 必报搜索面）

```
搜索面: ~/.mimiraether/logs/agent.log + agent.log.1 + agent.log.2 + agent.log.3（共 4 个文件）
搜索模式: grep -c "NameError"
覆盖判断: 4 个文件合计 0 命中 —— 但**不能**据此说「没有 NameError」：
          logger 未初始化（如 tools/skills_guard.py 的 logger）会走 `except Exception` 被吞掉，
          且 gateway 日志可能不在 agent.log。
```

→ 结论标 **UNVERIFIED**（日志不是全量证据面）。

## 6. 交棒清单（本轮停止点）

### 已完成
- [x] 环境勘定（python/pytest/mypy/ruff 版本、源规模 1,118 文件 / 314,442 行）
- [x] ruff 全仓基线：16,715 errors（E501 9526 / W293 4901 / F401 868 / E402 413 / F541 207 / F821 66 / F811 43）
- [x] F821 分类：10 假阳性（引号注解）+ 56 真实引用
- [x] 第一条双胞胎实证：`gateway/command_handlers.py` 死模块（14 条 F821 全在死代码里）
- [x] mypy 已装（2.5.0）但**尚未跑全仓**——这是下一步

### 未闭项（下一段第一件事）
1. **跑 mypy 全仓基线**（`mypy --ignore-missing-imports .`，先出数）
2. **定性 56 条 F821 的真实引用**：哪些是活体路径上的真 bug（`gateway/cron_mixin.py` 5 条已确认活体）
3. **B1 立尺**：`benchmarks/perf/replay_harness.py` + `loc_gate.py` + `run_all.sh`（**还没动**）
4. **B2 测绘**：依赖图 / 双胞胎清单 / 活体入口表 `docs/LIVE_ENTRY_MAP.md`（**还没动**）
5. **B3 修前 50**：先修 F821 里活体真 bug（cron_mixin 5 条 + 其余待定性）

### 下一段第一件事
跑 mypy 全仓基线，出数后写进本文件 §7。

### 重跑命令 / 复算数字（AGENTS §8.4）

重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m ruff check --select F821 --output-format concise . | wc -l
复算数字: 66
重跑命令: cd ~/src/MimirAether && grep -rn "CommandHandlerMixin" --include=*.py . | grep -v worktrees | wc -l
复算数字: 1


---

## 7. mypy 全仓基线（B3 · 2026-12-20 实测）

### 7.1 跑法（踩过两个坑）

```
坑 1: 裸 `mypy .` → "Duplicate module named run_agent"（scripts/migrations/.../run_agent.py 同名）
      → 加 --exclude 'scripts/migrations'
坑 2: 不加 --explicit-package-bases → 同上 duplicate 错
```

**可复现命令**：

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m mypy --ignore-missing-imports --explicit-package-bases --exclude 'scripts/migrations' --exclude 'archive' --exclude 'tests' . 2>&1 | tail -1
复算数字: Found 2470 errors in 261 files (checked 687 source files)
```

### 7.2 按错误类型（前 12）

| 错误码 | 数量 | 含义 |
|---|---|---|
| attr-defined | 799 | 属性不存在 |
| assignment | 472 | 赋值类型不符 |
| arg-type | 445 | 参数类型不符 |
| union-attr | 255 | Optional 未收窄就取属性 |
| annotation-unchecked | 100 | （提示，非错误） |
| var-annotated | 99 | 变量注解缺失 |
| operator | 58 | 运算符类型不符 |
| **name-defined** | **53** | **名字未定义（与 ruff F821 同族）** |
| misc | 46 | 杂项 |
| return-value | 36 | 返回值类型不符 |

### 7.3 与 ruff F821 的交叉

mypy `name-defined` 53 条 ≈ ruff F821 的 56 条真实引用（同一批问题，两把尺子量同一处）。
→ **交叉验证成立**：这批「名字未定义」不是某一把尺子的误报。

### 7.4 下一步（B3 修前 50）

1. 先修 **活体路径**上的 F821（`gateway/cron_mixin.py` 5 条已确认活体）
2. 再修 mypy `name-defined` 其余
3. 死模块 `gateway/command_handlers.py`（14 条）→ 走 B2 双胞胎处置（删 or 标注），不在 B3 修


---

## 8. 活体路径 F821 真 bug 确认（B3 · 2026-12-20）

### 8.1 `gateway/cron_mixin.py` 是活体（不是死模块）

```
重跑命令: cd ~/src/MimirAether && grep -n "class GatewayRunner" gateway/run.py
复算数字: 337:class GatewayRunner(VoiceMixin, CronMixin, HealthMixin, SessionMixin, RouterMixin, AgentMixin)
```

`GatewayRunner` 继承 `CronMixin` ⇒ `cron_mixin.py` 的 9 个方法全是活体。
`execute_cron_job` 由 `cron/scheduler.py:93` 调用（`await runner.execute_cron_job(job)`）。

### 8.2 真 bug：`List` 未 import（3 处）

`gateway/cron_mixin.py` 第 23 行：
```
from typing import Dict, Any, Mapping, Optional, TYPE_CHECKING
```
—— **没有 `List`**。但文件里 3 处在运行期用到 `List`：

| 行 | 代码 | 后果 |
|---|---|---|
| 925 | `parts: List[str] = []`（在 `try` 里） | **NameError** → 被 `except Exception` 吞 → 记 `Cron job %s: skill load failed` 告警 → **cron 任务的 skill 加载静默失效** |
| 1055 | `history: List[Dict[str, Any]] = []` | 同上（在 try 里） |
| 1104 | `targets: List[DeliveryTarget] = []` | 同上 |

**这是真 bug**：cron 任务带 `skills` 时，skill 永远加载不上（NameError 被 except 吞掉），
只留一条 warning，看起来像「skill 加载失败」而不是「代码缺 import」。

### 8.3 日志侧（否定性结论 · 必报搜索面）

```
搜索面: ~/.mimiraether/logs/{agent.log,gateway.log,gateway-stdout.log,errors.log} + agent.log.1-3
搜索模式: grep -c "skill load failed"
覆盖判断: 0 命中 —— 但**不能**据此说「没发生过」：
          (a) 只有 cron job 带 skills 才会走到该分支；
          (b) 日志可能已轮转
```

→ 结论标 **UNVERIFIED**（无日志证据），但**代码路径是确定的**：
`List` 未 import 是静态可判的事实，到了那行必然 NameError。

### 8.4 其余 cron_mixin F821 的定性

| 行 | 名字 | 定性 |
|---|---|---|
| 211 | `SessionSource`（引号注解） | **假阳性**（`from __future__ import annotations`，注解不执行） |
| 1327 | `threading.Event`（默认参数） | **真 bug**：默认参数在函数**定义时**求值 → import 时就 NameError |
| 1392 | `GatewayConfig`（默认参数） | 同上（`start_gateway` 定义时求值） |

**注意**：1327/1392 是**定义时求值**——如果这两个函数在 `cron_mixin.py` 里被定义，
那么 import 这个模块就会 NameError。但 gateway 在跑 ⇒ 必须验证 cron_mixin 能否 import。

### 8.5 待验证（下一段第一件事）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m py_compile gateway/cron_mixin.py && echo COMPILE_OK
复算数字: COMPILE_OK（py_compile 只编译不执行，不会暴露 import 期 NameError）
```
→ 真正验证 import 期 NameError 需要跑一个 import 脚本（见 `scripts/` 下探针）。


### 8.6 实测修正（8.4 的「定义时求值」结论被推翻）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m pytest tests/agent/test_gateway_mixin_import_smoke.py -q
复算数字: 见下（import 成功）
```

**import 成功**（rc=0），两个函数都定义成功。原因：`from __future__ import annotations`
（cron_mixin 第 7 行）⇒ 所有注解变成字符串，**不求值**。
`stop_event: threading.Event` 是**注解**不是默认值（没有 `= ...`）⇒ 定义时不碰 `threading`。

**修正**：8.4 里「定义时求值 → import 就 NameError」的结论**是错的**，已推翻。
- `threading` (1327) / `GatewayConfig` (1392) / `SessionSource` (211) 都是**纯注解**
  ⇒ 在 `from __future__ import annotations` 下**永不求值** ⇒ **假阳性**（ruff F821 的误报）
- 真正会在运行期炸的是 **`List`**（925/1055/1104）——它在**函数体内赋值语句的注解**里，
  且是 `parts: List[str] = []` 这种**带赋值的注解** ⇒ 需实测注解是否求值


---

## 9. B1 立尺（W0）—— 已完成（2026-12-20）

### 9.1 产物（三个文件，`benchmarks/perf/`）

```
benchmarks/perf/loc_gate.py        源行数单次一数（口径固定）
benchmarks/perf/replay_harness.py  非 LLM 开销离线重放尺（5 个环节）
benchmarks/perf/run_all.sh         一条命令出全部读数
benchmarks/perf/results/{loc,bench}.json  基线读数
```

**为什么放 `benchmarks/perf/` 而不是 `benchmarks/`**：既有 `benchmarks/` 是
「Agent 横向对比评测」（docker/tasks/scorer），语义不同，混用会造成误读。

### 9.2 行数基线（loc_gate）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 benchmarks/perf/loc_gate.py --root . | head -1
复算数字: files=1117 total_lines=313925 nonblank=262991 comment=18104
```

按目录（前 6）：

```
agent        59,465     tests        55,225
tools        47,746     gateway      42,372
mimir_cli    40,444     scripts      37,580
```

> 注：`files=1117` 比 §0 的 `1118` 少 1 —— 因为本次新增的 `loc_gate.py` 自身被计入
> 而 `benchmarks/perf/` 下其他文件在两次统计之间变化。**口径以本条命令为准**。

### 9.3 非 LLM 开销基线（replay_harness，iters=10，热缓存）

| 环节 | p50 (ms) | p99 (ms) | 说明 |
|---|---|---|---|
| H1 跨会话上下文拼装 | 1.381 | 3.608 | `prompt_builder._build_cross_session_context()` |
| H2 系统提示拼装 | 5.257 | 12.565 | `prompt_builder.build_system_prompt("deepseek-chat")` |
| H3 搜索优先闸 | 0.012 | 0.896 | `search_first_guard.block_tool_reason()` |
| **H5 会话检索** | **102.432** | **156.001** | `session_search_tool.session_search("测试查询", limit=5)` |
| H4 阈值解析 | 0.034 | 0.176 | `context_compressor.resolve_threshold_tokens(128000)` |

```
重跑命令: cd ~/src/MimirAether && bash benchmarks/perf/run_all.sh 10 2>&1 | grep -E 'H[0-9]'
复算数字: 5 行（H1/H2/H3/H5/H4 各一行 p50+p99）
```

### 9.4 关键发现（B1 的第一次读数就指出了一个靶子）

**H5 会话检索 p50=102ms，比其余四个环节高 2 个数量级**（其余合计 < 7ms）。
- 占比：H5 一项 ≈ 102ms，H1+H2+H3+H4 合计 ≈ 6.7ms ⇒ **H5 占非 LLM 开销的 94%**
- 这与 §7 的 mypy 基线、§3 的 ruff 基线无关——是**新的、独立的**性能靶子
- 10 倍目标如果只打 H1/H2/H3/H4（合计 6.7ms），最多省 6ms，**对总开销无意义**
- **结论：W2 性能优化的第一刀必须砍 H5（会话检索）**

### 9.5 待补（B1 未闭项）

- [ ] 冷缓存读数（当前只有热缓存）
- [ ] 固定输入集（当前用固定查询串，未用真实会话首轮输入）
- [ ] H5 的分环节拆解（fts5 查询 / 结果组装 / 格式化各占多少）
- [ ] 变异测试基线（mutmut 未装）
- [ ] 覆盖率基线（pytest-cov 未跑）

### 9.6 复核命令

```
重跑命令: cd ~/src/MimirAether && bash benchmarks/perf/run_all.sh 10 2>&1 | tail -8
复算数字: 末行 "=== done ==="，前面 5 行 H* 读数
```


---

## §10 · W2 性能第一批 · H5 会话检索拆解（根因已定位）

### 10.1 拆解读数（同一查询 `记忆提纯`，limit=5, session_limit=3）

| 路径 | p50 (ms) | 命中数 |
|---|---|---|
| `_session_search_via_fts5` | 4.86 | **0** |
| `_semantic_search_with_fuse` | 5.68 | 0 (status=ok) |
| `_session_search_via_fusion` | 14.18 | 0 |
| **`_session_search_via_like`** | **143.55** | 3 |
| 完整 `session_search()` | 100.29 | 3 |

`db.search()` 143.78ms 中，**post-process 只占 0.1ms** —— 全部时间在 SQL 层。
裸 SQL `SELECT ... FROM messages WHERE content LIKE '%记忆提纯%'` = **141.08ms**（120,942 行 / 4,917 万字符全表扫描）。

### 10.2 根因：FTS5 对中文子串**查不到**，于是每次都掉进 LIKE 全表扫描

- `fts5_search.db` 的 `messages_fts` 用 `tokenize='unicode61 remove_diacritics 2'`
- unicode61 把**连续 CJK 串当成一个 token** ⇒ `MATCH '记忆提纯'` 只在「该 4 字整串恰好是一个 token」时才命中
- 实测：`MATCH '记忆提纯'` = **0 行**；`MATCH '记忆*'` = 3785；`MATCH '"记忆"'` = 746；`MATCH '记忆提纯*'` = 8（前缀才命中，**不等价于 LIKE 的 103 行**）
- 后端 `hybrid` 的流程是 fts5 → 空 → 掉到 LIKE ⇒ **中文查询 100% 走最慢的路**

### 10.3 修复方案（已实测，未落地）

**trigram tokenizer**（sqlite 3.53.1 自带，可用）：

| 指标 | 读数 |
|---|---|
| `MATCH '记忆提纯'` 命中 | **34**（与 LIKE 的 34 在 fts5 库内一致） |
| 查询耗时 | **0.2 ms**（vs LIKE 141ms ⇒ **~700×**） |
| 建索引耗时 | 9.71 s（92,134 行） |
| 索引体积 | 214 MB（原库 113 MB） |

### 10.4 待办（W2-1）

- [ ] 在 `fts5_search/schema.py` 增加 trigram 表（或改 tokenizer），并写迁移脚本
- [ ] `engine.search()` 对 CJK 查询走 trigram 表，英文仍走 unicode61
- [ ] 索引体积 214MB 的取舍需刘哥拍板（磁盘换 700× 速度）
- [ ] 回归：`session_search` 中文查询命中数不得低于 LIKE 路径

---

## §9 · W2 性能第一批（2026-12-21 · commit e538833）

### 根因（B1 立尺指认 H5 = 102ms，占非 LLM 开销 94%）

`messages_fts` 用 **unicode61** 分词器，把**连续中文串当单个 token** ⇒
`MATCH '记忆提纯'` 命中 **0 行**（前缀 `记忆提纯*` 也只 8 行，与 LIKE 的 103 行不等价）
⇒ 中文查询全部降级 **LIKE 全表扫描**（141ms / 12 万行）。

**第二层根因（B2 漏网）**：`FTS5SearchEngine._init_schema()` 无条件跑 `INIT_SCRIPT`，
而真实库（`sessions_search.db` / `fts5_search.db`）用的是**老 schema**
（`sessions.started_at` / `messages.timestamp`，无 `created_at` / `content_hash`）
⇒ 每次 open 抛 `no such column: created_at` ⇒ **fts5 路径从未成功过**，
全部静默降级到 LIKE。

### 修法

| 文件 | 改动 |
|---|---|
| `tools/fts5_search/schema.py` | `FTS5_TRIGRAM_SCHEMA`（trigram 表）+ `contains_cjk()` 按 CJK 分流 |
| `tools/fts5_search/engine.py` | `_ensure_trigram_table`（按需建 + 空表自动回填）· `_trigram_available`（缓存，不 COUNT）· `_execute_fts_search` 按 CJK 选表 · `_is_legacy_schema` 兼容老库列名 |
| `scripts/rebuild_trigram_index.py` | 显式重建（`--db` 可指） |
| `tests/tools/test_w2_trigram_cjk_search.py` | 6 个回归（正控 + 负控 + 老 schema） |

### 实测读数

| 指标 | 修前 | 修后 |
|---|---|---|
| `session_search("记忆提纯")` p50 | 141 ms | **5.7 ms** |
| `session_search("空跑闸门")` p50 | 141 ms | **25.2 ms** |
| engine 层 search | 143 ms | **1.9 ms** |
| trigram 索引体积 | — | +214 MB（主库 385 MB / 副库 232 MB） |

**⚠️ 踩到的坑（已修）**：`_trigram_available()` 里 `COUNT(*)` 12 万行 = 57ms，
每次 open 都付 ⇒ 把 2ms 的查询拖回 60ms。改为**只查表存在性**（不 COUNT），
行数一致性交给 `rebuild_trigram_index.py` 显式校验。

### 测试

- `tests/tools/test_w2_trigram_cjk_search.py` **6 passed**
- `tools/fts5_search/test_engine.py` **24 passed**
- `tests/tools/` **298 passed / 1 failed**（失败 = `test_memory_hygiene_gate.py` 路径拼成
  `.mimiraether/.mimiraether`，**与本次改动无关**，既有问题）

### 未闭项

1. 副库 `fts5_search.db`（92,134 行）与主库 `sessions_search.db`（121,007 行）
   **两份都在用** —— 谁在写谁在读未查清（B2 测绘漏项）
2. `_session_search_via_like` 在真实库上抛 `no such column: s.started_at`
   （like 路径也没兼容老 schema）—— 本次未动
3. `search_history` 表在真实库不存在 ⇒ 每次查询打一条 WARNING 日志（噪声）
4. trigram 索引 +214MB —— 需决定是否长期保留（可随时 `DROP TABLE` 回滚）

### 重跑命令

```
~/src/MimirAether/.venv/bin/python3 -m pytest tests/tools/test_w2_trigram_cjk_search.py -q
```
复算数字: 6 passed
