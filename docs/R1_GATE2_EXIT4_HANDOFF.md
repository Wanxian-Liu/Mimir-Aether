# R1 Gate2 exit 4 — 交棒（半段）

## 已完成读数

| 项 | 命令 | 读数 |
|---|---|---|
| tests/agent 全量 | `pytest tests/agent -q` | **1423 passed, 0 failed**（修前 6 failed） |
| 非 gateway/agent 面 | `pytest tests/ --ignore=tests/gateway --ignore=tests/agent -q` | 1601 passed, 5 skipped |
| tier0 全跑 | `bash scripts/pytest_isolated.sh --tier0` | **RC=4**，但 pytest 报 2472 passed, 89 skipped |
| 健康闸 | `bash scripts/mimir_health_check.sh` | 15 probes: 13 PASS / 1 FAIL（R1）/ 1 MANUAL |

已提交：`45878f6`（清 6 failed，零生产代码改动）

## 关键发现（未闭）

- tier0 的 Gate2 里 **pytest 全绿（2472 passed）但脚本仍 exit 4**
- 输出顺序：`U10 full-tree sweep: 280 tests/ file(s) absent from explicit list` → pytest 跑完 2472 passed → `*** Ralph Wiggum Loop: Gate2 failed after 1 attempt(s) ***`
- exit 4 = pytest 的 **usage error** 退出码，但日志里**没有** usage error 文本
- 待查：`_GATE2_SWEEP_EXIT` / `_GATE2_EXPLICIT_EXIT` 两个变量哪个非零；`_gate2_pytest` 的 `PIPESTATUS[0]` 在 `tee` 管道下是否取错

## 未闭项

- [ ] 定位 exit 4 的真来源（`_GATE2_EXPLICIT_EXIT` vs `_GATE2_SWEEP_EXIT`）
- [ ] 确认 280 个 sweep 文件里是否有 pytest 用法错误（如空参数展开）
- [ ] 修完后重跑 `bash scripts/pytest_isolated.sh --tier0` 应 RC=0
- [ ] 健康闸 Verdict 回到 READY

## 下一段第一件事

在 `run_ralph_tier0.sh` 的 `_gate2_pytest` 前后加 `echo "EXPLICIT_EXIT=$_GATE2_EXPLICIT_EXIT SWEEP_EXIT=$_GATE2_SWEEP_EXIT"`，
或直接单跑 sweep 那 280 个文件看 RC。

重跑命令: cd ~/src/MimirAether && timeout 900 bash scripts/pytest_isolated.sh --tier0 2>&1 | tail -5
复算数字: 当前 RC=4 且末行 2472 passed；修好后应 RC=0
