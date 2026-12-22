# B3 · ruff --fix 第一批执行记录

状态: **已回滚**（第一批 50 文件 --fix 后 import 冒烟 14/17，`git checkout` 全部回退，恢复 17/17）

## 结论：`ruff --fix` 不能直接跑

第一批 50 文件执行 `ruff check <files> --fix --no-unsafe-fixes`：
- 修复 **1475 条**（2300 → 825），50 files changed, 1211 insertions / 1252 deletions
- `compileall` rc=0（语法没问题）
- **import 冒烟 14/17** ⇒ 3 个模块 ImportError

### 根因：F401 删掉了 re-export import

`agent/core_loop.py` 被删掉：

```python
from .types import (MessageRole, Message, ToolCall, ToolResult, ToolError,
                    ExecutionMetadata, Plan, ExecutionResult, ...)
from .skill_funcs import (skill_view_func, skills_list_func, skill_manage_func, ...)
from .context_compressor import ContextCompressor, CompressionResult, MimirContextCompressor
from .insights import InsightsEngine, MetricType
from .recovery import (MultiLevelRecovery, RecoveryContext, RecoveryStats, ...)
```

这些名字在 `core_loop.py` 内**确实没被用到**（所以 F401 判 unused），但
`agent/agent_loop.py` / `agent/auto_tuner.py` / `agent/auxiliary_client.py`
是**通过 core_loop 转手 import** 的：

```
ImportError: cannot import name 'IterationBudget' from 'agent.core_loop'
```

⇒ **`core_loop.py` 是 re-export 枢纽**，F401 对它没有语义判断力。

### 教训

`--fix` 的「可自动修」标记（`[*]`）只保证**语法上**安全，不保证**语义上**安全。
F401 的 `[-]` 标记（不可自动修）也不代表「不会自动修」——本批 `--no-unsafe-fixes`
下 F401 仍然被改了（`--fix` 会修 safe fix 类，F401 的 unused-import 在某些情况下
被归为 safe）。

**判据缺失**：我上一轮说「改后失败集 ⊆ 基线 7 个」，但 import 冒烟**不在**那 7 个
基线失败集里 —— 基线失败集只覆盖 `tests/` 里的测试，**不覆盖「模块能否 import」**。
这是判据设计的漏洞。

## 修正后的做法（待执行）

1. **先建 import 冒烟基线**：对 `agent/` `tools/` `gateway/` 下所有模块跑
   `importlib.import_module`，记录基线通过数（当前 17/17 = 抽样 17 个）
2. **只修 UP006 / UP045 / UP017 / UP037 / UP041 / F541 / RUF010 / UP024**
   —— 这些是**类型注解与字面量**替换，不碰 import 语句
3. **显式排除 F401 / I001 / UP035**（import 相关，会动 re-export 枢纽）
4. 每批后跑：`compileall` + import 冒烟 + `tests/` 子集

## 读数（已确证）

- ruff 路径: `.venv/bin/ruff`（0.17.8），**不在** `~/.local/bin`
- 范围: `agent tools gateway` = **8389 条**（占全仓 15020 的 56%）
- 可自动修复: **285 个文件 / 31959 行 diff**
- 规则分布: UP006 2627 / UP045 1581 / BLE001 1306（跳过）/ UP035 474 / F401 469 / S110 334 / I001 327
- 他席未提交件 4 个（bench.json / loc.json / 2×capsule.md）均为 json/md ⇒ ruff 不碰
- 仓内无 pyproject.toml / ruff.toml ⇒ 无 exclude 配置

## 待补清单

- [ ] import 冒烟基线（全量模块，非抽样 17）
- [ ] 第二批：只修类型注解类规则（排除 import 类）
- [ ] 改后测试读数（对比基线 7 failed）
