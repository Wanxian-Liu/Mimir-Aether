# error_type 覆盖率 1/8 取证

> 触发：刘哥 2026-11-26「可以去查」——查 7 次异常为何没带上 error_type 字段
> 前置：`4c57615` 声称「ClassifiedError 增 error_type/error_message，_result() 单点挂证据（7 层出口全覆盖）」
> 状态：取证完成 · 未改任何生产代码

## 一、结论（先行）

**那 1 次带 `error_type` 的记录是探针，不是真实故障。**

```
8571:2026-11-25 13:20:46,458 WARNING p0probe [P0PROBE1] DecisionRing reason=unknown error_type=ProxyError status_code=None error_msg='p0 probe: proxy tunnel refused' ...
```

`p0probe` = 探针自测。**真实故障 8 次，带字段 0 次。实际覆盖率 0/8，不是 1/8。**

我上一轮报「覆盖率 1/8」是**把探针读数当成了生产读数**——这是我同族错误第 9 次（把「盘上有这个字符串」当成「生产路径在用」）。

**但「0/8」也不是缺陷**——见 §三：8 次故障全部发生在修复代码提交（11-25 13:25:58）之前，旧版结构上不可能打该字段。修复上线后故障未再发生。

## 二、两条日志路径（源码确证）

真实故障在盘上留下的**唯一**痕迹是：

```
5763:2026-11-24 20:37:03,647 WARNING agent.recovery_mixin: [Recovery] No fallback available (DecisionRing: unknown)
5852:2026-11-24 20:50:18,423 WARNING agent.recovery_mixin: [Recovery] No fallback available (DecisionRing: unknown)
6113:2026-11-24 22:14:28,665 WARNING agent.recovery_mixin: [Recovery] No fallback available (DecisionRing: unknown)
6161:2026-11-24 22:15:47,420 WARNING agent.recovery_mixin: [Recovery] No fallback available (DecisionRing: unknown)
6253:2026-11-24 23:10:13,948 WARNING agent.recovery_mixin: [Recovery] No fallback available (DecisionRing: unknown)
6258:2026-11-24 23:11:05,419 WARNING agent.recovery_mixin: [Recovery] No fallback available (DecisionRing: unknown)
6365:2026-11-24 23:30:17,438 WARNING agent.recovery_mixin: [Recovery] No fallback available (DecisionRing: unknown)
7618:2026-11-25 10:25:48,001 WARNING agent.recovery_mixin: [Recovery] No fallback available (DecisionRing: unknown)
```

这行来自 `recovery_mixin.py:131`：

```python
logger.warning("[Recovery] No fallback available (DecisionRing: %s)",
              _reason.value if _reason else "unknown")
```

**只打 `_reason.value`，从不打 `error_type`。**

而带 `error_type` 的那条日志在 `core_loop.py:1661 _log_decision_ring_error`，调用点在 `core_loop.py:1002`：

```python
1001:  _decision = self.decision_ring.decide(_e, provider=..., model=...)
1002:  _log_decision_ring_error(logger, task_id, _decision, _e)   # 带 error_type
1003:  await self.handle_error_with_recovery(_e)                  # 不带
1004:  return None
```

**1002 和 1003 是相邻两行，同一次异常必然两行都执行。** 但盘上只有 1003 的产物，没有 1002 的。

## 三、真解：故障全部发生在修复上线之前

矛盾（代码在、必然执行、零输出）的答案是**时间线**，不是代码：

| 时刻 | 事件 |
|:--|:--|
| 2026-11-24 20:37:03 | 首次 `No fallback` |
| 2026-11-25 10:25:48 | 末次 `No fallback` |
| **2026-11-25 13:25:58** | **`4c57615` 提交**（`_log_decision_ring_error` 诞生） |
| **2026-11-25 14:34:53** | **gateway 重启，新代码上线** |

**8 次故障全部落在 `4c57615` 提交之前。** 旧版代码里根本没有这个函数：

```
git show 4c57615^:agent/core_loop.py | grep -c '_log_decision_ring_error'
→ 0
```

旧版第 1004 行**直接就是** `await self.handle_error_with_recovery(_e)`——没有 1002 那行。所以旧版只可能打出 `No fallback`，**结构上不可能**打出 `error_type`。

**修复后的验证**：14:34:53 重启之后——

```
awk '$0 >= "2026-11-25 14:34:53"' agent.log | grep -c 'No fallback'      → 0
awk '$0 >= "2026-11-25 14:34:53"' agent.log | grep -c 'DecisionRing reason=' → 0
```

**故障在修复上线后没有再发生**，所以「新代码为何不打字段」这个问题**从未被触发过**，不是代码有问题。

## 三·补、DEPRECATED 路径已排除

`recovery_mixin.py:138 _recovery_error_handler` 全仓**零调用点**（只有定义 + 一个 worktree 副本），不可能绕过 1002。上一轮的「待补」项已闭。

## 四、更正我上一轮的说法

| 我上一轮说 | 实际 |
|:--|:--|
| 「error_type 覆盖率 1/8，P0 字段确实落地了」 | **0/8**。那 1 条是 p0probe 探针，非生产路径 |
| 「4c57615 那个 P0 字段确实落地了」 | 代码落地了（_result() 单点挂证据），但**日志出口没接上**——No fallback 走的是另一条不打该字段的日志 |

## 五、整改建议（全部降级）

原提的 P0 两条**均不成立**，理由见 §三：

| 原建议 | 处置 | 理由 |
|:--|:--|:--|
| P0 `recovery_mixin.py:131` 补 `error_type` | **撤回** | 主路径 `_log_decision_ring_error` 已带字段；`No fallback` 是恢复层的补充信息，非唯一出口 |
| P0 查 DEPRECATED 路径 | **已闭** | 零调用点，见 §三·补 |
| P1 探针日志加 `[PROBE]` 前缀 | **保留** | 本次误判根因就是探针读数与生产读数不可区分 |

**唯一真建议（P1）**：探针日志加可区分前缀。这是本轮唯一的实际发现——不是代码 bug，是**读数可辨识性**问题。

## 六、判据

```
重跑命令: grep -c 'p0probe' ~/.mimiraether/logs/agent.log && grep -c 'No fallback' ~/.mimiraether/logs/agent.log && git show 4c57615^:agent/core_loop.py | grep -c '_log_decision_ring_error'
复算数字: 1（探针）/ 8（真实故障，全在 4c57615 之前）/ 0（旧版无该函数）
```

第二条判据（修复后无复发）：

```
重跑命令: awk '$0 >= "2026-11-25 14:34:53"' ~/.mimiraether/logs/agent.log | grep -c 'No fallback'
复算数字: 0（修复上线后零复发）
```

## 七、边界

- 改了：本文件（新建）
- 未动：`agent/recovery_mixin.py`、`agent/core_loop.py`、`agent/error_classifier.py` —— **一行没改**，等刘哥点头
- 未动：四方议题卡、归档卡

## 双链

- [[四方任务总台账]]
- [[Mimir行为观察日志]]
