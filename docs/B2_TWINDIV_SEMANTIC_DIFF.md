# B2 · 双胞胎模块语义 diff（2026-12-20）

> 目的：查清三组「同名双胞胎」模块是「复制品」还是「分叉版」，以及哪个是活体。
> 方法：AST 逐函数取源码段 + sha 比对（非 grep 猜）；import 点用 `from X.Y import` 精确语法查。
> 探针：`benchmarks/perf/_twindiff.py`（可复跑）

## 结论先行

**三组双胞胎全部是「分叉版」，不是复制品——且两组影子是活体（有真实 import 点）。**

这与 B2 初版文档（`docs/B2_MODULE_MAP.md`）的「影子是未加载的旧版」判断**相反**，须更正。

## 逐组读数

### 1. `toolsets`

| | 路径 | 字节 | 函数数 | 最后改动 |
|---|---|---|---|---|
| 根 | `toolsets.py` | 22115 | 9 | 2026-05-05 `5099fc6` |
| 影子 | `tools/toolsets.py` | 12571 | 10 | 2026-05-27 `6112f38` |

- only_live (1): `_get_plugin_toolset_names`
- only_shadow (2): `_get_registry_toolset_names`, `resolve_enabled_tools`
- both_diff (8): 全部 8 个同名函数实现**都不同**
- both_same: **0**

**import 点（影子是活体）**：
```
agent/core_loop.py:933        from tools.toolsets import resolve_enabled_tools
agent/callers_mixin.py:772    from tools.toolsets import resolve_enabled_tools
```
⇒ `resolve_enabled_tools` **只在影子里有**，活体（根）没有 ⇒ 影子是必需件，**不可删**。

### 2. `mimir_constants`

| | 路径 | 字节 | 函数数 | 最后改动 |
|---|---|---|---|---|
| 根 | `mimir_constants.py` | 23054 | 31 | 2026-11-24 `86bcc4c` |
| 影子 | `agent/mimir_constants.py` | 8959 | 19 | 2026-12-03 `0cefb78` |

- only_live (18): `get_mimir_home`, `get_mimir_data_dir`, `get_cron_jobs_lock_path`, `resolve_max_iterations`, `receipt` …
- only_shadow (6): `ensure_initialized`, `ensure_mimir_dirs`, `get_mimir_root`, `get_sessions_dir`, `get_skills_snapshot_path`, `get_legacy_memory_dir`
- both_diff (13): `get_mimir_home` 等 13 个同名函数**实现不同**
- both_same: **0**

**import 点（影子是活体）**：
```
agent/skill_utils.py:24       from agent.mimir_constants import (...)
agent/skill_curator.py:78     from agent.mimir_constants import get_skills_dir
```
**另有测试明令禁止影子复活**：
```
tests/test_t110_soul_injector_truth_source.py:119  assert "from agent.mimir_constants import get_mimir_home" not in src
tests/agent/test_memory_archive.py:180             assert "from agent.mimir_constants import" not in src
```
⇒ 设计意图是「**根 = 真源，影子 = 遗留**」，但 `agent/skill_utils.py` 仍在用影子 ⇒ **两套并存**。

### 3. `checkpoint_manager`

| | 路径 | 字节 | 函数数 | 最后改动 |
|---|---|---|---|---|
| 根 | `checkpoint_manager.py` | 9348 | 10 | 2026-05-11 `7c7ac13` |
| 影子 | `tools/checkpoint_manager.py` | 22593 | 19 | 2026-05-01 `f57520e` |

- only_live (8): `get_checkpoint_manager`, `save_checkpoint`, `load_checkpoint`, `clear_checkpoint`, `has_checkpoint`, `cleanup_expired`, `_get_checkpoint_path`, `_generate_task_id`
- only_shadow (17): `CheckpointManager` 类 + `_run_git`, `_init_shadow_repo`, `restore`, `diff`, `new_turn`, `ensure_checkpoint`, `format_checkpoint_list` …
- both_diff (2): `__init__`, `list_checkpoints`
- both_same: **0**

**import 点（影子是活体）**：
```
gateway/command_handlers.py:1009          from tools.checkpoint_manager import CheckpointManager, format_checkpoint_list
gateway/router/tuning_commands_mixin.py:45 from tools.checkpoint_manager import CheckpointManager, format_checkpoint_list
```
⇒ **两个完全不同的实现**：
- 根 = 任务状态快照（`CheckpointState` dict 存盘）
- 影子 = **git shadow repo 版**（`_run_git` / `restore` / `diff` / `_validate_commit_hash`）

**这是两套不相干的东西，只是撞名。** 影子那套是「代码回滚 checkpoint」，根那套是「任务进度 checkpoint」。

## 判定表

| 模块 | 影子是否活体 | 可否删影子 | 风险 |
|---|---|---|---|
| `tools/toolsets.py` | ✅ 是（`resolve_enabled_tools` 只此一份） | ❌ 不可删 | 删了 `core_loop` 直接崩 |
| `agent/mimir_constants.py` | ⚠️ 是（`skill_utils` 在用）但测试明令禁止 | ❌ 不可删（先迁移调用点） | 两套 `get_mimir_home` 语义可能不同 |
| `tools/checkpoint_manager.py` | ✅ 是（gateway 在用） | ❌ 不可删 | **撞名不同物**，不是双胞胎是重名 |

## 未闭项

1. `agent/mimir_constants.get_mimir_home` vs 根 `get_mimir_home` 的**语义差异**（是否指向不同目录）— 需读两处实现
2. `tools/toolsets.resolve_enabled_tools` 是否应**合并**进根 `toolsets.py`（消双胞胎）
3. `checkpoint_manager` 撞名是否应**改名**（如 `tools/git_checkpoint.py`）— 改名涉及 gateway 两处 import
4. 其余 40 组同名文件未判定（多为 `benchmarks/tasks/*/score.py` 同构脚本）

## 下一步建议

**先做 1**（`get_mimir_home` 语义差异）——若两套指向不同目录，则是**数据正确性**问题；
若一致，则 2/3 只是清理债，可排到 B5 之后。

---

## 未闭项 1 已查：`get_mimir_home` 语义差异 — **严重**

### 两套实现

**根 `mimir_constants.py:12`（真源）**
```python
def get_mimir_home() -> Path:
    # 1. MIMIR_AETHER_HOME
    # 2. MIMIRAETHER_HOME
    # 3. 默认 ~/.mimiraether
    for key in ("MIMIR_AETHER_HOME", "MIMIRAETHER_HOME"):
        v = os.getenv(key, "").strip()
        if v:
            return Path(v).expanduser()
    _warn_ignored_hermes_home()
    return _DEFAULT_MIMIR_HOME          # ~/.mimiraether
```

**影子 `agent/mimir_constants.py:25`（遗留）**
```python
def get_mimir_home() -> Path:
    return Path(os.getenv("MIMIR_HOME", Path.home() / ".mimir"))
```

### 差异对照

| 项 | 根（真源） | 影子（遗留） |
|---|---|---|
| 环境变量 | `MIMIR_AETHER_HOME` / `MIMIRAETHER_HOME` | `MIMIR_HOME` |
| 默认目录 | `~/.mimiraether` | `~/.mimir` |
| `HERMES_HOME` | 显式忽略并告警 | 不读 |

**⇒ 两套指向不同目录，环境变量名也不同。**

### 影响面

- 活体调用 `agent/mimir_constants.get_mimir_home` 的地方（`agent/skill_utils.py:24` 导入）
  ⇒ 拿到的是 `~/.mimir`，**不是**真实的 `~/.mimiraether`
- 但该影子模块的 `get_skills_dir` 等函数**可能**基于 `~/.mimir` 拼路径
  ⇒ 若 `~/.mimir` 不存在，这些调用会静默落到空目录

### 判定

**这是「数据正确性」级隐患，不是清理债。**
`agent/skill_utils.py` 是活体路径（技能加载），它 import 影子模块的 `get_skills_dir`。

### 待查（下一步）

1. `agent/skill_utils.py:24` 具体 import 了哪几个符号
2. 这些符号在影子里是否也基于 `~/.mimir` 拼路径
3. `~/.mimir` 目录是否存在（若存在且为空 ⇒ 静默空目录风险坐实）
4. 迁移方案：把 `agent/skill_utils.py` 的 import 改到根 `mimir_constants`
   （测试 `test_t110_soul_injector_truth_source.py:119` 已在守这条线）

### 实测坐实（2026-12-20）

```
shadow get_mimir_home: ~/.mimir
shadow get_skills_dir: ~/.mimir/skills
root   get_mimir_home: ~/.mimiraether
```

- `~/.mimir/` **存在**（7月30日建），内有 `data/ logs/ memory/ sessions/ skills/`
- `~/.mimir/skills/` **是空目录**（`ls` 0 项）
- 真实技能目录在 `~/.mimiraether/skills/`

### 调用链

```
agent/skill_utils.py:24   from agent.mimir_constants import (
                              get_mimir_home,
                              get_skills_dir as _get_mimir_skills_dir,
                              get_skills_snapshot_path,
                              ensure_initialized,
                          )
                          ↓
agent/mimir_constants.py:62  def get_skills_dir(): return get_mimir_home() / "skills"
                          ↓
                        ~/.mimir/skills   ← 空目录
```

**⇒ `agent/skill_utils.py` 拿到的技能目录是空的 `~/.mimir/skills`，不是真实的 `~/.mimiraether/skills`。**

### 判定：数据正确性隐患（已坐实）

| 项 | 值 |
|---|---|
| 受影响文件 | `agent/skill_utils.py`（活体路径） |
| 受影响符号 | `get_mimir_home`, `get_skills_dir`, `get_skills_snapshot_path`, `ensure_initialized` |
| 实际返回 | `~/.mimir/skills`（**空**） |
| 应为 | `~/.mimiraether/skills`（真实技能） |
| 是否已造成故障 | **待查**（需看 `skill_utils` 的调用方是否真依赖这个返回值） |

### 修复方案（未执行，待批）

**方案 A（推荐）**：把 `agent/skill_utils.py:24` 的 import 从 `agent.mimir_constants`
改到根 `mimir_constants`——但根的 `mimir_constants` 没有 `get_skills_snapshot_path`
和 `ensure_initialized`（在 only_shadow 名单里）⇒ **需先补这两个函数到根**。

**方案 B**：在影子 `agent/mimir_constants.py` 里把 `get_mimir_home` 改成
委托给根（`from mimir_constants import get_mimir_home`）——一行改动，但会
让影子与根耦合。

**方案 C**：删 `~/.mimir/skills` 空目录 + 改 env `MIMIR_HOME=~/.mimiraether`
——治标，env 一丢就复发。

**建议 A**，但**先查 `skill_utils` 调用方**确认是否真在跑这条路径（若 `skill_utils`
本身是死代码，则降级为清理债）。

### 调用方实测（2026-12-20）— 活体，非死代码

`agent/skill_utils.py` 有 **14 处活体调用方**：
```
tools/skill_manager_tool.py:283     from agent.skill_utils import get_all_skills_dirs
agent/skill_commands.py:48,95,133,214  from agent.skill_utils import ...
gateway/_shared.py:154              from agent.skill_utils import get_all_skills_dirs
gateway/router/core_route_mixin.py:449  from agent.skill_utils import get_disabled_skill_names
agent/skill_curator.py:84           from agent.skill_utils import get_external_skills_dirs
tools/credential_files.py:259,348   from agent.skill_utils import get_external_skills_dirs
mimir_cli/config.py:1560            from agent.skill_utils import discover_all_skill_config_vars
agent/__init__.py:64,128            from .skill_utils import ...
```

**实测返回值**：
```
skill_utils.get_skills_dir(): ~/.mimir/skills
  exists: True  n_items: 0
  all_dirs: ~/.mimir/skills n= 0
```

**⇒ 坐实：`get_all_skills_dirs()` 返回的本地技能目录是空的 `~/.mimir/skills`，
0 个技能。真实技能在 `~/.mimiraether/skills/`。**

### 但注意：这可能「一直如此」

`~/.mimir/skills` 空目录自 2026-04-29 存在至今（8 个月）。
若系统一直在用空目录，则说明**技能加载走的是别的路径**（比如
`MIMIR_HOME` 环境变量在 gateway 进程里被设成了 `~/.mimiraether`）。

**⇒ 必须查 gateway 进程的实际 env**，否则无法判定这是「已发生的故障」
还是「仅潜在隐患」。**这是下一步第一件事。**

### 修复方案（未执行，待批）

**方案 A（推荐）**：把 `agent/skill_utils.py:24` import 改到根 `mimir_constants`
——但根缺 `get_skills_snapshot_path` / `ensure_initialized`，需先补。

**方案 B**：影子 `agent/mimir_constants.get_mimir_home` 委托给根（一行）。

**方案 C**：设 `MIMIR_HOME=~/.mimiraether`（治标，env 一丢就复发）。

**建议 A**，但**先查 gateway 进程 env** 再决定是否紧急。

### gateway 进程 env 实测（2026-12-20）— **隐患坐实，且是活的**

```
PID 826211  ~/src/MimirAether/.venv/bin/python3 gateway/run.py

gateway env（ps eww 取）：
  MIMIR_AETHER_HOME=~/.mimiraether
  HERMES_HOME=~/.mimiraether
  MIMIR_CHROMA_INCREMENTAL=1
  MIMIR_MODEL=deepseek/deepseek-flash
  ...
  ✗ 无 MIMIR_HOME
```

**关键**：gateway 进程里**没有 `MIMIR_HOME`**。

⇒ 影子 `agent/mimir_constants.get_mimir_home()` 走
`os.getenv("MIMIR_HOME", Path.home()/".mimir")` ⇒ **返回 `~/.mimir`**
（因为 `MIMIR_HOME` 未设，走默认分支）。

⇒ 根 `mimir_constants.get_mimir_home()` 读 `MIMIR_AETHER_HOME`
⇒ 返回 `~/.mimiraether` ✅

**⇒ 在活的 gateway 进程里，`agent/skill_utils.get_skills_dir()` 实际返回
`~/.mimir/skills`（空目录），而不是 `~/.mimiraether/skills`。**

### 判定：**已发生的故障**，不是潜在隐患

| 项 | 值 |
|---|---|
| 活体进程 | gateway PID 826211 |
| 受影响调用 | `agent/skill_utils.get_skills_dir()` → `~/.mimir/skills`（0 项） |
| 应有值 | `~/.mimiraether/skills` |
| 调用方 | `skill_manager_tool` / `skill_commands` / `gateway/_shared` / `skill_curator` / `credential_files` 等 14 处 |
| 严重度 | **高**（技能目录为空 ⇒ 技能发现/管理相关功能可能全部失效） |

### 但需二次确认（防假阳性）

`skill_utils` 的调用方可能**自己**另有路径解析（比如直接读 `MIMIR_AETHER_HOME`），
不依赖 `get_skills_dir()` 的返回值。⇒ 下一步：抽查 `skill_manager_tool.py:283`
附近，看它拿到 `get_all_skills_dirs()` 后怎么用。

### 修复方案（未执行，待批）

**方案 A（推荐）**：`agent/skill_utils.py:24` import 改到根 `mimir_constants`
——根缺 `get_skills_snapshot_path` / `ensure_initialized`，需先补两个函数。

**方案 B**：影子 `agent/mimir_constants.get_mimir_home` 委托给根（一行改动）。

**方案 C**：gateway env 加 `MIMIR_HOME=~/.mimiraether`（治标，env 一丢就复发）。

**建议 A**（根治），但**先做二次确认**再动手。

### 二次确认结果：**已知问题，已被绕过，但根因未修**

`tools/skill_manager_tool.py:255-300` 的 docstring **逐字记录了这个问题**：

> 2026-11-02: previously iterated only
> ``agent.skill_utils.get_all_skills_dirs()``, which resolves to the legacy
> ``~/.mimir/skills`` (0 SKILL.md at this install). It therefore returned None
> for *every* real skill, which made ``gateway.run._has_setup_skill`` report
> "not installed" for an installed skill and made the tools-side skill_manage
> unable to find anything at all.

**⇒ 故障确实发生过**（2026-11-02 前）：`_has_setup_skill` 报「未安装」、
`skill_manage` 找不到任何技能。

**当时的修法 = 绕过，不是修根因**：`_iter_skill_dirs()` 里做 union：
```python
dirs.extend(get_all_skills_dirs())          # ~/.mimir/skills（空）
home = os.environ.get("MIMIR_AETHER_HOME") or "~/.mimiraether"
dirs.append(Path(home) / "skills")          # ← 手动补上真目录
dirs.append(Path(__file__).parents[1] / "skills")  # ← 再补仓内 skills
```

**⇒ 根因（影子 `agent/mimir_constants.get_mimir_home` 返回 `~/.mimir`）仍在。
只是 `skill_manager_tool` 这一处打了补丁。**

### 剩余风险

**其他 13 处调用方没有这个 union 补丁**，它们仍拿到空的 `~/.mimir/skills`：

| 调用方 | 是否已绕过 |
|---|---|
| `tools/skill_manager_tool.py` | ✅ 已 union 绕过（2026-11-02） |
| `agent/skill_commands.py` (4 处) | ❓ 未查 |
| `gateway/_shared.py:154` | ❓ 未查 |
| `gateway/router/core_route_mixin.py:449` | ❓ 未查 |
| `agent/skill_curator.py:84` | ❓ 未查 |
| `tools/credential_files.py:259,348` | ❓ 未查 |
| `mimir_cli/config.py:1560` | ❓ 未查 |
| `scripts/skill_surface_census.py:53` | ❓ 未查 |

### 结论修正

**严重度：中**（不是「高」）——因为最要命的那处（`skill_manage`）已经绕过，
系统当前能正常工作。但**根因未修**，剩下 13 处是「定时炸弹」：
谁哪天依赖 `get_skills_dir()` 的返回值，就会拿到空目录。

**修复仍建议方案 A**（把影子 `agent/mimir_constants.get_mimir_home`
委托给根 `mimir_constants`，或把 `skill_utils` 的 import 改到根），
但**优先级从「紧急」降为「B5 之后的技术债」**。

### 本项已闭

- ✅ 双胞胎三组语义 diff 完成
- ✅ `get_mimir_home` 语义差异坐实（`~/.mimir` vs `~/.mimiraether`）
- ✅ gateway 进程 env 实测（无 `MIMIR_HOME`）
- ✅ 二次确认：已知问题 + 已被绕过 + 根因未修
- ⬜ 剩余 13 处调用方是否也需绕过（未查，建议排入 B5）
