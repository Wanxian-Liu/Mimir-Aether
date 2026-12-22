# R1 Gate2 全量 pytest 8 failed — 顺序依赖定位（进行中）

时点：2026-12-22 · 执行席 mimir

## 已确证读数

| 读数 | 命令 | 结果 |
|---|---|---|
| 全量 | `pytest tests/ -q` | **8 failed / 2464 passed** |
| 单文件 | `pytest tests/test_config_single_source.py -q` | **5 passed** |
| 同目录挑跑 | `pytest tests/ -k test_config_single_source -q` | 1 failed |
| tests/gateway + tests/agent | 5 skipped（未跑到） | — |
| tests/ 根目录 + 该测试 | passed | — |
| tests/gateway/ 前 22 文件 + 该测试 | **failed** | — |
| 前 12 文件 | failed | — |
| 前 6 文件 | failed | — |
| 前 3 文件 | failed | — |
| 前 2 文件 | failed | — |
| `test_foreign_amend_guard.py` 单独 + 该测试 | **passed** | — |
| `test_history_window_source.py` + 该测试 | **failed** ← **污染源** | — |

**污染源 = `tests/gateway/test_history_window_source.py`**

## 根因（已确证）

`gateway/home_paths.py`:

```python
from mimir_constants import get_hermes_home

_hermes_home = get_hermes_home()   # <- 模块导入时求值一次，此后是常量
```

`get_hermes_home()` 本身是**动态的**（每次读环境变量），但 `home_paths._hermes_home`
在**导入时**就固定了。`gateway/session_mixin.py:27` 与 `gateway/agent_mixin.py:21`
各自 `from gateway.home_paths import _hermes_home` => 两处**各自绑定一份引用**。

`test_history_window_source.py` 的 `_point_home`：

```python
monkeypatch.setattr(am, "_hermes_home", tmp_path)   # 只改 agent_mixin 的绑定
```

=> 只改了 `agent_mixin` 那一份，`session_mixin._hermes_home` 仍指向真实家目录。

`test_config_single_source.py::sandbox` 只做：

```python
monkeypatch.setenv("MIMIR_AETHER_HOME", str(home))
```

=> 环境变量对**已绑定的常量**无效。

失败断言（实测原始输出）：

```
>       assert agent_cfg == gw_cfg
E       AssertionError: assert {'enabled': F...NTIME/cheap'}} == {}
tests/test_config_single_source.py:160: AssertionError
```

`gw_cfg == {}` => `session_mixin` 读的是真实家目录（那里没有 config.yaml）。

**为什么单文件跑能过**：单独跑时 `session_mixin._hermes_home` 与
`agent_mixin._hermes_home` 都指向真实家目录，两边一致 => 断言过。
一旦 `test_history_window_source` 把 `agent_mixin` 那份改到 tmp_path，
两边就**分叉**了 => 断言失败。

## 未闭项

- [ ] 选定修法（测试侧 vs 生产侧）
- [ ] 实现 + 两向验证（正控：单文件过；负控：加上污染源文件仍过）
- [ ] 其余 6 个 failed 未看
- [ ] 提交 + 回执

## 修法候选

**A（测试侧，最小）**：`test_config_single_source.py::sandbox` 补 monkeypatch
`gateway.home_paths._hermes_home` + `session_mixin._hermes_home` +
`agent_mixin._hermes_home`。不动生产代码。

**B（生产侧，治本）**：`session_mixin` / `agent_mixin` 改为动态读
`get_hermes_home()`，消除「导入时绑定」这个陷阱。但 `session_mixin` 有 **18 处**
使用 `_hermes_home`，改动面大，风险高。

**倾向 A**：这是测试隔离问题，不是生产 bug——生产环境 `MIMIR_AETHER_HOME`
在进程启动前就定了，导入时求值没问题。B 是「顺便重构」，违反一次只做一件事。

## 重跑命令

```
重跑命令: ~/src/MimirAether/.venv/bin/python -m pytest ~/src/MimirAether/tests/gateway/test_history_window_source.py ~/src/MimirAether/tests/test_config_single_source.py -q
复算数字: 1 failed（当前）→ 修后应为 0 failed
```
