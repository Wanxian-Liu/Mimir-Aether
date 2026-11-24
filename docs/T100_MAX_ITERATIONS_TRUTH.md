# T100 · agent.max_iterations 真源化（实作记录）

状态: 已完成（L1 自证；L2 待复核）
派单真源: `~/wiki/discussions/2026-11-24-Mimir第四轮-验收与核心三件执行单.md` §五
方案真源: `~/wiki/discussions/2026-11-24-Mimir核心三件-T98T100T102-方案v1.md` §3 / §7

## 1. 裁决原文（逐字 · 执行单 §五）

> T100：真源为 `~/.mimiraether/config.yaml` 结构化键 agent.max_iterations，环境变量裸键降 deprecated，不复用 delegation.max_iterations；默认值须等于现行为等价值，A/B 对拍行为零变化。

## 2. 改动面（净增常驻件 = 0）

| 件 | 改动 | 类型 |
|---|---|---|
| `mimir_constants.py` | 新增 `MAX_ITERATIONS_DEFAULT` / `DEPRECATED_MAX_ITERATIONS_ENV_KEYS` / `ResolvedMaxIterations` / `resolve_max_iterations()`（+150 行 / -0 行，纯新增段） | 既有件内加段 |
| `~/.mimiraether/config.yaml` | 新增 `agent.max_iterations: 90` + 更正 T92 旧注释（原文写「真源=envfile」，与本裁决冲突） | 既有件内加键 |
| `~/.mimiraether/envfile` | 裸键 `MAX_ITERATIONS=90` 加 deprecated 注释（**值未改**，32 键 before/after 全等） | 注释 |
| `gateway/agent_mixin.py:1021` | `int(os.getenv("HERMES_MAX_ITERATIONS","90"))` → `resolve_max_iterations(caller="gateway.agent_mixin").value` | 换读口 |
| `gateway/cron_mixin.py:243` | 同上（`gateway.cron_mixin`） | 换读口 |
| `gateway/platforms/api_server.py:575` | `MIMIRAETHER_MAX_ITERATIONS` 裸读 → 同上（`gateway.api_server`） | 换读口 |
| `gateway/run.py:182` | 桥接改真源优先：`agent.max_iterations` > 旧键 `agent.max_turns` → `HERMES_MAX_ITERATIONS` | 换读口 |
| `mimir_cli/chat_runner.py:23` | 删自带 `agent.max_turns`/`max_turns`/90 三段兜底，改为同读 `resolve_max_iterations(args.max_turns)` | 去重复源 |
| `tests/test_t100_max_iterations_source.py` | 新增 10 例（正控 1 + 负控 2 + 独立/显式/旧键/非法值/CLI 各 1） | 新测试件 |

**不复用 `delegation.max_iterations`（=50）**：两键语义独立（子代理上限 vs 主循环 turn 上限），已由 `test_delegation_key_is_not_reused` 钉住。

## 3. 解析顺序（`resolve_max_iterations` → value + source 双字段）

1. `explicit`（CLI `--max-turns`）→ `source=explicit`
2. `config.yaml::agent.max_iterations` → `source=config.yaml:agent.max_iterations` ← **唯一真源**
3. 旧键 `agent.max_turns` / 顶层 `max_turns` / 顶层 `max_iterations` → `source=...(deprecated)` + stderr 出声
4. 环境裸键 `MAX_ITERATIONS` / `HERMES_MAX_ITERATIONS` / `MIMIRAETHER_MAX_ITERATIONS` → `source=env:<KEY>(deprecated)` + 出声（**仅 config 缺键时生效**）
5. `MAX_ITERATIONS_DEFAULT = 90` → `source=default` + 出声

「默认值 == 现行为等价值」依据：改动前 `gateway/agent_mixin.py` 读 `int(os.getenv("HERMES_MAX_ITERATIONS","90"))`，生产 envfile 裸键为 90 ⇒ 生效值 90。

## 4. 读数（可复跑）

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m pytest tests/test_t100_max_iterations_source.py -q
复算数字: 10 passed（负控用例：env_fallback_is_loud / default_is_loud_not_silent / delegation_key_is_not_reused）
```

```
重跑命令: cd ~/src/MimirAether && .venv/bin/python3 "-c" "from mimir_constants import resolve_max_iterations as r; print(r(caller='t100').receipt())"
复算数字: value=90 source=config.yaml:agent.max_iterations (<MIMIR_HOME>/config.yaml)
```

A/B 值对拍（改动前活体读法 vs 新读口，同进程同 envfile）：

```
A_old=90                # int(os.getenv("HERMES_MAX_ITERATIONS","90"))
B_new=90 source=config.yaml:agent.max_iterations
EQUAL=True
```

## 5. 冒烟档位

- 档位 ①：`config.yaml` 为活体注入面 ⇒ 真跑读取路径（上 §4 第二条，原始输出已贴）。
- 档位 ③ **PENDING-SMOKE**：`gateway/{agent_mixin,cron_mixin,platforms/api_server}.py` 属 gateway 驻留代码，**进程重启后**才跑新读口。重启后验证命令：上 §4 第二条 + `grep -c 'max-iterations-source' ~/.mimiraether/logs/agent.log`（默认路径不应出现该行；只有回落/默认才出声）。
- 档位 ④：新增 10 例含正控/负控两向。

## 6. 边界（未动）

- 未动 `delegation.max_iterations`（仍 50）、未动 `agent/core_loop.py` 等构造参数默认值（`max_iterations: int = 90` 属库级入参默认，非 env 读取点）。
- 未重启服务、未 push、未动 hermes 侧文件/台账/cron。
