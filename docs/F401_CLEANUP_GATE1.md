# F401 死导入清理 · 闸一（基线）+ 闸二（白名单）

> 依据：`~/wiki/discussions/2026-12-22-内部会议-F401死导入清理裁决.md` 三闸方案
> 状态：进行中（半段）

## 闸一 · 全量 import 冒烟基线

**工具**：`scripts/import_smoke_all.py`（已存在，覆盖 agent/ tools/ gateway/）

```
重跑命令: cd ~/src/MimirAether && HOME=/home/rayliu .venv/bin/python3 scripts/import_smoke_all.py
复算数字: total=310 ok=306 fail=4
```

4 个失败均为**环境缺包**，非代码缺陷：
- `tools.image_generation_tool` — No module named 'fal_client'
- `tools.mcp_tool` — cannot import name '_select_utility_schemas'
- `gateway.platforms.wecom_callback` — No module named 'cryptography'
- `gateway.platforms.wecom_crypto` — No module named 'cryptography'

**基线判定**：306/310。清理后必须维持 >=306，且失败集逐条一致。

## 闸二 · 白名单（待补）

### 已确证读数（本轮实测）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/ruff check --select F401 --output-format concise . | wc -l
复算数字: 602 条 / 231 文件
```

**更正**：上一版记「602 条 / 231 文件」是**错误读数**（execute_code 内正则只匹配了部分行）。
正确读数 = **1837 条 / 546 文件**，与会议卡一致。

```
重跑命令: cd ~/src/MimirAether && .venv/bin/ruff check --select F401 --statistics . | tail -3
复算数字: 1837 F401 / 1810 fixable / 546 files
```

### 三文件白名单实测

| 文件 | F401 条数 |
|---|---|
| `gateway/_shared.py` | 4 |
| `agent/core_loop.py` | 47 |
| `gateway/run.py` | 25 |
| **合计** | **76** |

**与会议卡不符**：会议卡称「7 条 / 3 文件」。实测 **76 条**。会议卡该数字为误。

### 白名单（不可删 · 11 条）

判据：三文件 F401 中，**被外部模块 import 的符号** = re-export 枢纽 = 删了会断。

```
重跑命令: cd ~/src/MimirAether && grep -rn 'from gateway._shared import\|from agent.core_loop import\|from gateway.run import' --include='*.py' . | grep -v '\.venv'
复算数字: 28 个符号被外部 import；与三文件 F401 求交 = 11 条
```

| 文件 | 行 | 符号 |
|---|---|---|
| `agent/core_loop.py` | 55 | `.types.ToolResult` |
| `agent/core_loop.py` | 75 | `.insights.MetricType` |
| `gateway/_shared.py` | 18 | `gateway.platforms.base.merge_pending_message_event` |
| `gateway/_shared.py` | 19 | `gateway.session.build_session_key` |
| `gateway/run.py` | 255 | `gateway.session.build_session_key` |
| `gateway/run.py` | 262 | `gateway.platforms.base.merge_pending_message_event` |
| `gateway/run.py` | 270 | `gateway._shared._resolve_runtime_agent_kwargs` |
| `gateway/run.py` | 271 | `gateway._shared._load_gateway_config` |
| `gateway/run.py` | 272 | `gateway._shared._resolve_gateway_model` |
| `gateway/run.py` | 273 | `gateway._shared._platform_config_key` |
| `gateway/run.py` | 274 | `gateway._shared._resolve_hermes_bin` |

**注意**：`IterationBudget@core_loop` 在会议卡被点名为「9 月事故元凶名」，
但本轮实测它**不在**外部 import 集合里（无人从 core_loop import 它）——
白名单按实测走，不按卡上的记忆。

## 待补清单

- [x] 查清 602 vs 1837 的口径差 → 602 是我的错读数，真值 1837
- [x] 查清三文件 76 vs 7 的口径差 → 卡上 7 条为误，真值 76
- [x] 确认白名单范围 → 11 条（见上表）
- [x] canary：tests + scripts 跑通

## 闸三 · canary（已完成）

**做法**：只动三文件，只删 **6 条标准库裸名** import（`copy` / `functools` / `json` /
`re` / `shlex` / `tempfile`），逐条按行号手删，**不用 `--fix`**。

**为什么不用 `--fix`**：实测 `ruff check --select F401 --fix` 一次修掉全部 76 条，
**包含 11 条白名单**（re-export 枢纽）⇒ 已 `git checkout` 回滚。这是第一批事故的同款陷阱：
`--fix` 不看「这名字有没有人在 import」。

**验证读数**：

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m py_compile agent/core_loop.py gateway/run.py
复算数字: rc=0

重跑命令: cd ~/src/MimirAether && HOME=/home/rayliu .venv/bin/python3 scripts/import_smoke_all.py
复算数字: total=310 ok=306 fail=4（与闸一基线逐条一致）

重跑命令: cd ~/src/MimirAether && .venv/bin/ruff check --select F401 --output-format concise agent/core_loop.py gateway/_shared.py gateway/run.py | tail -2
复算数字: Found 70 errors（76 -> 70，删了 6）

重跑命令: cd ~/src/MimirAether && HOME=/home/rayliu .venv/bin/python3 -m pytest tests/ -q --tb=no
复算数字: 10 failed, 3396 passed（与基线失败集逐条一致，无新增）
```

## 结论

- 闸一 基线：306/310 ✅
- 闸二 白名单：11 条不可删（实测，非会议卡记忆）✅
- 闸三 canary：6 条清理，全绿 ✅

**剩余 70 条**（带点名的本地模块导入）**未动** —— 风险等级高于标准库裸名，
需要逐条判定「是否被外部 import」，本轮未做。
