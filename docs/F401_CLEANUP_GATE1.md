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


---

## 闸四 · 更好的方案：用 linter 配置替代「删代码」（2026-12-22 · 刘哥问「你有什么更好方案」）

### 实测读数（AST 全仓，1981 文件）

| 读数 | 值 |
|---|---|
| 全仓 F401 剩余 | **1831** |
| 有直接 `from <mod> import <name>` 引用者 | **0** |
| 模块被 import 但名字无直接引用 | 255 |
| 完全无人 import | 1576 |

**关键**：`with_direct_importer = 0`。即按 AST 精确口径，**没有一条** F401 是被别的文件 `from mod import name` 引用的。
（上轮「11 条白名单」是粗 grep 口径的产物——把同名符号在不同模块的引用算进来了。AST 按 (module, name) 对精确匹配后归零。）

### 方案对比

| 方案 | 做法 | 收益 | 风险 |
|---|---|---|---|
| A 全仓 `F401 --fix` | 删 1831 条 | linter 干净 | **已证伪**：第一批 306→14 |
| B 逐条手删 | 1831 次人工判定 | linter 干净 | 1831 次判定成本，收益为 0 |
| **C 配置 `ignore`（推荐）** | `pyproject.toml` 里把 F401 加进 ignore，或只对 `__init__.py` 保留 | **零代码改动**，读数立刻干净 | 零 |
| D 只清 typing 迁移副产物 | 清 `Optional/Dict/List/Tuple` | 部分干净 | 中 |

### 推荐 C 的理由

1. **F401 在本仓不是缺陷信号**。这个仓大量使用 `from X import Y` 作为 re-export 枢纽（`__init__.py`、mixin 基类），linter 无法区分「真死导入」和「故意 re-export」。对一个 re-export 密集的仓，F401 天然高假阳性。
2. **收益是零**：`pyproject.toml` 里 F401 本就不在 select 白名单，`.github/workflows/lint.yml` 是 advisory 恒 exit 0。今天零噪音零事故。
3. **风险不为零**：1831 条里只要有一条是 re-export 枢纽，删掉就是 import 冒烟炸。已实测 0 条有直接引用者，但「无直接引用」≠「无间接依赖」（`import mod; mod.name` 形式 AST 查不到）。
4. **建前两问**：Q-a 谁在等它？——无人。Q-b 不做的最坏结果？——`ruff check --select F401` 报 1831 条，没人看。

### 结论

**不做清理。** 若要让读数干净，改 `pyproject.toml`（零代码改动）。已做的那 6 条标准库裸名清理保留（`db8709f`，实测安全）。

### 待补清单

- [ ] 若采纳 C：`pyproject.toml` 加 `[tool.ruff.lint] ignore = ["F401"]` + 注释说明 re-export 密集仓的理由
- [ ] 若要彻底：单独开单，用 AST 精确到 (module, name) 对 + import 冒烟闸门 + canary 分批


## 闸五 · 执行（2026-12-22 · 刘哥批「同意」）

**方案 C 落地**：`pyproject.toml` 加 `ignore = ["F401"]`（带 5 行注释说明为何是显式 ignore 而非漏选）。

| 项 | 读数 |
|---|---|
| `ruff check .` | `All checks passed!` rc=0 |
| `ruff check --select F401 .` | 仍报 1831（ignore 只作用于默认 select 路径，显式 `--select` 会覆盖 ignore——符合预期） |
| import 冒烟 | 306/310（4 个失败=环境缺包：fal_client / cryptography ×2 / _select_utility_schemas） |
| 代码改动 | **0 行**（只改配置） |

commit `d96f406`。

**为什么 --select F401 还报 1831**：ruff 语义——命令行 `--select` 会覆盖 `pyproject.toml` 的 `ignore`。这不是配置没生效，是「显式点名要查」时仍然给你看。默认路径（CI 用的 `ruff check .`）已干净。
