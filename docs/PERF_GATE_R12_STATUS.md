# 性能闸 R12 假红修复（2026-12-24 · 已收口）

## 结论：**不是回归，是闸门自身的噪声缺陷**

- 「把 bench 变成常驻闸门」这条 **12-22 已做过**：`scripts/mimir_health_check.sh` 有 `check_r12`（性能回归闸）+ `check_r13`（import 冒烟闸）。
- 12-24 实跑闸门 ⇒ **rc=1 报 H1 +191.8% REGRESS**。
- 复测 5 次（`--iters 10`）：H1 current = 1.23 / 2.054 / 1.021 / 2.451 / 1.021 ms
  ⇒ **中位数 1.23ms < 基线 1.46ms**，5 次里 **2 次假红**。

## 根因

闸门**单次采样**：`replay_harness` 跑一次，拿那一次的 p50 直接比基线。
H1 的 p50 本身在 1.0–2.5ms 间抖动（机器噪声），单次采样撞到 2.45ms 就报 +68%。

## 修法

`perf_regression_gate.py` 新增 `--rounds`（默认 3）：跑 N 轮 harness，
**逐环节取 p50 的中位数**再比基线。

## 读数

| 项 | 修前 | 修后 |
|---|---|---|
| 单次 rc | 1（假红） | 0 |
| 连跑 5 次假红数 | 2/5 | **0/5** |
| H1 current | 4.261ms (+191.8%) | 1.352ms (-7.4%) |
| 负控（基线压到 0.05ms） | — | rc=1 REGRESS ✅ |

正控 rc=0 / 负控 rc=1 双向验过（AGENTS §9 档位 ④）。

## 回归测试

`tests/benchmarks/test_perf_gate_median.py`（3 passed）：
① `--rounds` 存在 ② 源码含中位数聚合 ③ `--json` 输出含 rows。

## 未闭项

- 阈值仍是硬性 20%：若某环节真退化 15% 仍会被放过。暂不动（改阈值需先有噪声分布数据）。
- `--rounds` 默认 3，health_check 的 R12 调 `--iters 5`（未传 `--rounds`，走默认 3）。
