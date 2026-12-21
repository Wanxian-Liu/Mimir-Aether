# B3 · Lint / 类型基线（2026-12-21）

> 口径：`~/src/MimirAether/.venv/bin/{ruff,mypy}`，排除 `.venv .venv.bak-3.11.15 .git node_modules`
> 本文件 = **基线快照**，不是达标声明。修一条改一行读数，勿跨时点比。

## 工具版本

| 工具 | 版本 |
|---|---|
| ruff | 0.17.8 |
| mypy | 2.5.0 (compiled) |

## 基线读数

```
重跑命令: cd ~/src/MimirAether && .venv/bin/ruff check . --exclude .venv,.venv.bak-3.11.15,.git,node_modules --output-format=concise | wc -l
复算数字: 15022
```

```
重跑命令: cd ~/src/MimirAether && .venv/bin/mypy --ignore-missing-imports --explicit-package-bases agent tools gateway | grep -c 'error:'
复算数字: 2234
```

- **ruff 15022 条**（含可自动修复项，见下）
- **mypy 2234 条**（`agent tools gateway` 三目录；全仓因缺 `__init__.py` 需 `--explicit-package-bases`）

## ruff 规则分布（top 20）

| 规则 | 条数 | 性质 |
|---|---|---|
| UP006 `Dict`→`dict` | 2274 | 可自动修 |
| UP045 `X | None` | 2191 | 可自动修 |
| **BLE001 盲 catch** | **1993** | **需人工判** |
| UP006 `List`→`list` | 1479 | 可自动修 |
| I001 import 未排序 | 849 | 可自动修 |
| UP031 percent format | 802 | 可自动修 |
| **S110 try-except-pass** | **486** | **需人工判** |
| RUF013 隐式 Optional | 333 | 需人工判 |
| UP035 `typing.Dict` 弃用 | 282 | 可自动修 |
| UP006 `Tuple`→`tuple` | 276 | 可自动修 |
| PLW1510 subprocess 无 check | 264 | 需人工判 |
| UP035 `typing.List` 弃用 | 257 | 可自动修 |
| EXE001 shebang 但不可执行 | 255 | 可自动修 |
| F541 无占位符 f-string | 207 | 可自动修 |
| RUF100 无用 noqa | 177 | 可自动修 |
| SIM115 未用上下文管理器 | 156 | 需人工判 |
| UP017 `datetime.UTC` | 140 | 可自动修 |
| UP035 `typing.Tuple` | 92 | 可自动修 |
| UP035 `collections.abc` | 88 | 可自动修 |
| UP037 引号类型标注 | 78 | 可自动修 |

**分界**：UP*/I001/F541/RUF100/EXE001 = 机械可修（占绝大多数）；
**BLE001 / S110 / RUF013 / PLW1510 / SIM115 = 语义类，禁批量自动修**（盲 catch 静默吞异常 = 可观测性红线，见 AGENTS §5.5）。

## mypy 错误分布（top 15）

| 错误码 | 条数 |
|---|---|
| attr-defined | 753 |
| assignment | 429 |
| arg-type | 350 |
| union-attr | 255 |
| var-annotated | 74 |
| name-defined | 52 |
| misc | 47 |
| operator | 40 |
| return-value | 37 |
| call-arg | 33 |
| has-type | 29 |
| index | 28 |
| override | 25 |
| dict-item | 22 |
| valid-type | 16 |

## ruff 问题最集中的文件（top 15）

| 文件 | 条数 |
|---|---|
| agent/dream_memory.py | 176 |
| agent/auxiliary_client.py | 171 |
| agent/credential_pool.py | 157 |
| agent/core_loop.py | 147 |
| gateway/platforms/weixin.py | 145 |
| agent/context_compressor.py | 143 |
| scripts/state_engine.py | 142 |
| optional-skills/migration/openclaw-migration/scripts/openclaw_to_hermes.py | 140 |
| agent/agent_loop.py | 136 |
| scripts/migrations/20260917_h2_cross_run/pre/core_loop.py | 135 |
| gateway/run.py | 130 |
| scripts/migrations/20260917_h2_cross_run/pre/context_compressor.py | 128 |
| gateway/platforms/api_server.py | 120 |
| gateway/platforms/matrix.py | 119 |
| gateway/command_handlers.py | 111 |

**注意**：`scripts/migrations/*/pre/` 下的 `core_loop.py`(135) 与 `context_compressor.py`(128) 是**迁移快照**（一次性归档），
不该计入可修面 —— 修它们等于改历史证据。**应从 lint 面排除**。

## 可修面拆分（实测）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/ruff check . --exclude .venv,.venv.bak-3.11.15,.git,node_modules --output-format=concise | grep -c '\[\*\]'
复算数字: 9178
```

```
重跑命令: cd ~/src/MimirAether && .venv/bin/ruff check . --exclude .venv,.venv.bak-3.11.15,.git,node_modules,scripts/migrations --output-format=concise | wc -l
复算数字: 14713
```

- **可自动修 9178 条**（占 61%，`ruff --fix` 一次可清；其中 1258 条 unsafe 需 `--unsafe-fixes`）
- **排除 `scripts/migrations` 后 14713 条** ⇒ 迁移快照占 309 条
- **剩余 ~5844 条为语义类**（BLE001 1993 / S110 486 / RUF013 333 / PLW1510 264 / SIM115 156 …）——**不可批量自动修**

## 判定

1. **可自动修 9178 条**：机械替换，风险低，可一次 `ruff --fix` 清掉 —— 但**必须**先确认
   改完测试全绿（`ruff --fix` 会动 import 顺序，可能破循环依赖）。
2. **语义类 5844 条**：**禁批量**。BLE001（盲 catch）1993 条是最大头，但盲 catch 是
   可观测性红线（AGENTS §5.5「不可裁剪清单」）——**不能**用 `except Exception` 换 `except Exception as e: log` 的
   机械方式批量改，必须逐处判「这里该不该吞」。
3. **mypy 2234 条**：短期不可阻断，只能做「不新增」棘轮（CI 记录基线数，超了才红）。

## 待补

- [ ] `ruff --fix` 是否破测试（需先跑全量测试拿绿基线）
- [ ] 前 50 条语义类修复清单（按「可观测性风险」排序，非按条数）
- [ ] mypy 棘轮基线文件（`benchmarks/perf/results/` 同族位置）
- [ ] `scripts/migrations` 是否该进 ruff 排除配置（改 `pyproject.toml`）
