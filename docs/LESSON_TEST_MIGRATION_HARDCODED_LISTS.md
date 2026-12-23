# 教训：测试文件迁移后，硬编码路径清单会静默失效

日期: 2026-12-23
触发: R1 健康闸 Gate2 exit 4（pytest 2472 passed 却判 FAIL）

## 现象

pytest 全量明明 **2472 passed, 0 failed**，健康闸 R1 仍报
`[FAIL] R1 — tier0 exit 4 — Ralph Wiggum Loop: Gate2 failed`。

## 根因

`run_ralph_tier0.sh`（仓库根） 的 Gate2 有一段**硬编码显式测试清单**（189 条路径），
其中 **23 条仍是旧路径 `agent/test_*.py`**——测试文件早已迁到 `tests/agent/`。

pytest 遇到不存在的路径直接报 **usage error（rc=4）**，一行测试都不跑：

```
ERROR: file or directory not found: agent/test_agent_loop.py
no tests ran in 0.00s
```

`_GATE2_EXPLICIT_EXIT=4` ⇒ Gate2 判 FAIL。日志里那 2472 passed 是 **U10 sweep**
（跑 `tests/` 整树）产出的，跟显式清单**不是同一次调用**——所以看起来「全绿却 FAIL」。

## 为什么难查

- 显式清单的失败输出只有 3 行，被后面 2472 passed 的大段输出淹掉
- `_GATE2_EXPLICIT_EXIT` 与 `_GATE2_SWEEP_EXIT` 两个变量名相近，日志没分开打
- pytest 的 rc=4 是「用法错误」不是「测试失败」，容易误判成环境问题

## 修法

把清单里失效的路径改成 `tests/agent/...`。**注意**：批量替换前必须先确认哪些
路径**仍然存在**（本例 14 个文件确实还在 `agent/` 下，盲目替换会误伤）。

验证：`188 路径 0 失效`，显式清单从「0 tests ran」变成 **1143 passed**。

## 同类风险（待查）

- R6 mixin 判据里的路径是否也硬编码了测试位置
- 任何 `grep`/`glob` 之外的**字面量路径清单**，测试迁移时都会静默失效

## 判据（§8.5 形态 2）

**注意**：`grep -c 'agent/test_'` 是**错的判据**——`tests/agent/test_*` 也含该子串
（实测 100，修后仍是 100）。真正要量的是「清单里的路径字面量有几个在盘上不存在」。

```
重跑命令: ~/src/MimirAether/.venv/bin/python3 -P ~/src/MimirAether/scripts/check_ralph_tier0_paths.py
复算数字: missing=0（修前 23）；清单路径数=104
```

（判据脚本见 `scripts/check_ralph_tier0_paths.py`，从 run_ralph_tier0.sh 里
正则提取 `(tests/)?(agent|gateway)/test_*.py` 字面量后逐个 `Path.exists()`。）
