# B2 · 模块测绘（双胞胎 / 活体入口 / 死代码）

> 目的：为后续改动建立「改哪里才生效」的地图。判据 = `importlib.util.find_spec` 实测解析，
> 不用 grep 猜（grep 匹配模块名分不清哪份是活体）。

## 1. 双胞胎模块（同名 .py 多份）

排除 `.worktrees` / `.venv` / `tests` / `__pycache__` 后，同名 `.py` 共 **44 组**。

### 1.1 已实测确认的活体入口（find_spec 解析结果）

| 模块名 | 活体路径 | 影子路径 | 字节数（活体 / 影子） | 内容相同？ |
|---|---|---|---|---|
| `toolsets` | `toolsets.py` | `tools/toolsets.py` | 22115 / 12571 | 不同 |
| `mimir_constants` | `mimir_constants.py` | `agent/mimir_constants.py` | 23054 / 8959 | 不同 |
| `checkpoint_manager` | `checkpoint_manager.py` | `tools/checkpoint_manager.py` | 9348 / 22593 | 不同 |
| `skills_hub` | find_spec 返回 None | `tools/` · `agent/` · `mimir_cli/` 三份 | — | 三份互不相同 |

**结论**：影子副本**不是**活体的复制品，而是**分叉的旧版**（字节数差 2-3 倍）。
改影子 = 不生效（`mimiraether-live-entry-attest` 技能记载的「双胞胎模块」事故形态）。

### 1.2 风险点

- `checkpoint_manager`：影子（22593B）比活体（9348B）**大 2.4 倍** —— 疑似影子才是新版、
  活体是旧版，或两者功能已分叉。**改动前必须先确认哪份被运行时真正加载**。
- `skills_hub`：`find_spec` 解析不到裸模块名 ⇒ 三份都以包路径导入
  （`tools.skills_hub` / `mimir_cli.skills_hub`）。`scripts/q8_verify_skills_hub_do_list.py`
  同时 import 了 `mimir_cli.skills_hub::do_list` 和 `tools.skills_hub::HubLockFile` ——
  **两份都在活体路径上**，不是死代码。

## 2. 复现命令

探针脚本 `benchmarks/perf/module_map_probe.py`（一轮一跑，输出 JSON）：

```
重跑命令: cd ~/src/MimirAether && python3 benchmarks/perf/module_map_probe.py
复算数字: {"toolsets": "toolsets.py", "mimir_constants": "mimir_constants.py", "checkpoint_manager": "checkpoint_manager.py", "skills_hub": null}
```

## 3. 待补清单（B2 未闭项）

- [ ] `checkpoint_manager` 活体/影子功能分叉的**语义差异**（需逐函数 diff，本轮未做）
- [ ] 44 组同名文件中，除上述 4 组外的其余 40 组（多为 `benchmarks/tasks/*/score.py`
      这类同构任务脚本，非双胞胎）—— 需逐组判定是否真双胞胎
- [ ] 死代码测绘：未被任何入口 import 的模块清单（本轮只查了 4 个候选）
- [ ] 活体入口表（gateway / cron / tools 三条链路的真实加载点）—— 本轮只覆盖 4 个模块

## 4. 边界

- 未改任何代码；本文件为唯一产物。
- 判据用 `importlib.util.find_spec`（实测），非 grep 猜测。
