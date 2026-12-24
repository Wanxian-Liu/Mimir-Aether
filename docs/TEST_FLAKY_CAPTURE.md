# 全量 pytest flaky 捕获（2026-12-24）

## 问题（审计发现）

2026-12-24 自我审计（`docs/SELF_AUDIT_20261224.md`）发现**全量 pytest 有 3 条不可复现的失败**：

- `tests/agent/test_b3r1_impl_contract.py::test_single_source_lock_path_is_shared`
- `tests/agent/test_b3r1_impl_contract.py::test_same_target_file_different_schema`
- `tests/agent/test_t110_soul_injector_truth_source.py::test_smoke_script_positive_control`

复验读数：
- 单文件连跑 3 次 -> 13 passed（不复现）
- `pytest --lf` 重跑 -> **none**（lastfailed 为空）
- 161 文件全 prefix + target -> 不复现

**根因不是源码缺陷，是测试面不可信**：红的时候分不清「真缺陷」还是「偶发」，
绿的时候同样分不清。=> 测试信号本身失去了判据价值。

**为什么此前没发现**：之前各轮只跑 `tests/agent` + `tests/tools`（1715 passed），
从未跑过全量 3418 条。

## 修法

改 `run_ralph_tier0.sh::_gate2_pytest`（Gate2 三处 pytest 的统一入口）：

首次跑红时，用 `--lf`（lastfailed）**只重跑失败的那些**：

| 情形 | 判定 | 返回值 |
|---|---|---|
| 第一遍绿 | 正常 | 0 |
| 第一遍红 · `--lf` 重跑绿 | **flaky**（偶发） | **0**（不阻断门禁） |
| 第一遍红 · `--lf` 重跑仍红 | **真失败** | 原退出码（门禁判红） |

- 为什么用 `--lf` 而非整条命令重跑：只重跑失败子集，成本 ≈ 失败条数而非全量 3418 条。
- 回退开关：`MIMIR_FLAKY_CAPTURE=0` -> 旧行为（一遍定生死）。
- 台账：`logs/ralph-flaky.txt`（只追加不覆盖；`logs/` 已在 .gitignore）。
- 标签：`FLAKY(判为偶发，不阻断门禁)` / `REAL-FAIL(两遍均红)`。

## 验证（三向）

| 控 | 注入 | 读数 |
|---|---|---|
| **正控** | `test_flaky_once`（首次红、二次绿） | first rc=1 -> `--lf` retry rc=0 => 判 flaky，**RESULT_RC=0** |
| **负控** | `test_always_fails`（稳定红） | first rc=1 -> `--lf` retry rc=1 => 两遍均红，**RESULT_RC=1** |
| **回退** | `MIMIR_FLAKY_CAPTURE=0` + flaky 测试 | 只跑一遍，**RESULT_RC=1**，无 flaky-capture 行 |

`bash -n run_ralph_tier0.sh` -> rc=0（语法通过）。
探针测试已删除（`tests/_tmp_flaky_probe` 不存在），台账探针行已清理。

## 未做 / 待补

- [ ] 3 条 flaky 的**根因**排查（本轮只做「捕获」，未做「定因」）
- [ ] 全量两遍读数（本轮未重跑全量 3418 条）
- [ ] `run_ralph_tier0.sh` 有 RETRY_COUNT 外循环（整条命令重跑）——
      flaky 捕获是**内层**（`--lf` 只重跑失败子集），两者不冲突但需注意叠加成本

## 根因排查（2026-12-24 · 已定因）

**不是随机 flaky，是顺序依赖（env 绑定时机）**。

### 机制

| 位置 | 事实 |
|---|---|
| `cron/jobs.py:20-21` | `MIMIR_HOME = get_mimir_home()` · `JOBS_FILE = MIMIR_HOME / "cron" / "jobs.json"` —— **模块级常量，import 时绑定一次** |
| `scheduler/jobs.py` | 同构（同样的模块级常量） |
| `tests/conftest.py:54` | `monkeypatch.setenv("MIMIR_AETHER_HOME", str(home))` —— **每个用例**都换到独立 tmp |

=> 两条测试（`test_single_source_lock_path_is_shared` / `test_same_target_file_different_schema`）
在函数内 `importlib.import_module("cron.jobs")` 后断言模块级常量：

- 若 `cron.jobs` 与 `scheduler.jobs` 在**同一个用例的 env** 下首次 import -> 两者常量绑同一个 tmp -> 相等 -> 绿
- 若其中一个已被**更早的用例** import（绑了那个用例的 tmp）-> 两者常量不等 -> 红

### 自证（测试自己的注释就写了）

`tests/test_b3r1_impl_contract.py:115-122` 逐字写着：

> 口径修正（2026-11-18 自审实测）：**不能**直接断言
> `module._WRITE_LOCK_FILE == get_cron_jobs_lock_path()` ——
> `tests/conftest.py` 每个用例 monkeypatch `MIMIR_AETHER_HOME` 到独立 tmp，
> 而 `get_cron_jobs_lock_path()` 每次读 env、模块级常量只在 import 时绑定一次
> => 该断言在**单文件跑**时绿、与 t91 同跑时红（顺序相关假红，实测 `1 failed, 23 passed`）。

作者当年已识别此机制并改过一条断言（`_WRITE_LOCK_FILE` 改成「两实现互相相等」），
但**同类断言仍在**：`test_same_target_file_different_schema` 的
`cron_jobs.JOBS_FILE == sched_jobs.JOBS_FILE` 与
`test_single_source_lock_path_is_shared` 的 `cron_jobs._WRITE_LOCK_FILE == sched_jobs._WRITE_LOCK_FILE`
—— 只要两模块**不是在同一用例的 env 下首次 import**，就仍会红。

### 结论

- 这类红是**测试设计缺陷**（断言模块级常量 vs 每用例换 env），不是生产代码缺陷。
- 修法方向（未做）：断言改为 **env 无关** 形态——如
  `Path(cron_jobs.JOBS_FILE).name == Path(sched_jobs.JOBS_FILE).name == "jobs.json"`
  + 源码级断言两者都走 `get_mimir_home()`（与作者对 `_WRITE_LOCK_FILE` 的修法同构）。
- 第三条 `test_t110_soul_injector_truth_source::test_smoke_script_positive_control`
  未定因（本轮未查）。

### 第三条（test_t110）· 未定因（已取证边界）

`tests/test_t110_soul_injector_truth_source.py::test_smoke_script_positive_control`
跑的是**外部 bash 脚本** `scripts/smoke_mimir_home.sh`（`subprocess.run`，`_clean_env()`）：

- `_clean_env()` 清掉 `MIMIR_AETHER_HOME`/`MIMIRAETHER_HOME`/`MIMIR_HOME`/`HERMES_HOME`，
  但 **`HOME` = 真实 `Path.home()`** => 脚本会读真实 `~/.mimiraether` 状态。
- 断言：`rc == 0` 且 stdout 含 `"all checks passed"`。
- 复验：单条连跑 5 次 -> 5 passed（2.07~2.56s，不复现）。

**假设（未验证）**：全量并发/长跑时，别的测试或 gateway 进程改动了 `~/.mimiraether`
的状态，脚本读到不一致 => 偶发红。**未做**：未在并发条件下复现，未读脚本全文找
具体读哪些文件、哪些可能被并发改。

### 三条的定性汇总

| 测试 | 定性 | 证据强度 |
|---|---|---|
| `test_single_source_lock_path_is_shared` | 顺序依赖（模块级常量 vs 每用例换 env） | **已定因**（代码 + 作者自注 + 机制可推） |
| `test_same_target_file_different_schema` | 同上（`JOBS_FILE == JOBS_FILE`） | **已定因**（同上） |
| `test_smoke_script_positive_control` | 外部脚本 + 真实 HOME 状态 | **未定因**（单条 5 次全绿，未并发复现） |

## 修复（2026-12-24 · 已做）

改 `tests/test_b3r1_impl_contract.py` 两条断言为 **env 无关**：

| 测试 | 旧断言（env 依赖） | 新断言（env 无关） |
|---|---|---|
| `test_single_source_lock_path_is_shared` | `cron_jobs._WRITE_LOCK_FILE == sched_jobs._WRITE_LOCK_FILE` | `Path(...).name` 相同 + 源码逐字同引 `get_cron_jobs_lock_path()` |
| `test_same_target_file_different_schema` | `cron_jobs.JOBS_FILE == sched_jobs.JOBS_FILE` | 两者 `Path(...).name == "jobs.json"` + 源码级断言两者都走 `get_mimir_home()` |

（与作者 2026-11-18 对 `_WRITE_LOCK_FILE` 的修法同构——他自己写了「不能直接断言
`module._WRITE_LOCK_FILE == get_cron_jobs_lock_path()`」，但同类断言仍留在另两条。）

### 全量读数（修前 / 修后）

| 时点 | 读数 |
|---|---|
| 修前（2026-12-24 12:0x） | **2 failed, 3418 passed, 95 skipped** in 309.84s |
| 修后（2026-12-24 12:1x） | **3420 passed, 95 skipped, 0 failed** in 370.75s |

失败详情（实证定因）：
```
assert PosixPath('/tmp/mimir-pytest-home-2zp3n0tx/data/cron_jobs.write.lock') ==
       PosixPath('/tmp/pytest-of-rayliu/pytest-175/test_single_source_lock_path_i0/mimir_aether_home/data/cron_jobs.write.lock')
```
=> `cron.jobs` 绑的是**更早用例**的 env（`/tmp/mimir-pytest-home-*`），
`scheduler.jobs` 绑的是**本用例**的 tmp。**env 绑定时机不同 = 常量不等**。

### 顺序无关验证

`tests/test_b3r1_impl_contract.py` + `tests/test_t91_write_path_fixes.py`
两种顺序各跑一次 -> 均 **24 passed**。
