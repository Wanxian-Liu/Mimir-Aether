# 宽 except 静默吞异常 · 扫描结论

## 扫描面与判据

- 扫描面: `agent/` `tools/` `gateway/` `scripts/` 共 **493** 个 `.py`
- 判据（ast）: `ExceptHandler` 且 type ∈ {None, Exception, BaseException}，body 全为 `pass` | `continue` | `return None`
- 二次筛（高危）: 该 handler 的 `try` 块内含 写盘 / 网络 / DB 提交 / 进程启动

## 读数

| 层 | 数 |
|---|---|
| 宽 except（Exception/BaseException/裸） | 1652 |
| 其中静默（pass/continue/return None） | 401 |
| 排除 `scripts/migrations/` 历史副本后 | 389 |
| 其中「try 含写盘/网络/DB」高危静默 | **30** |
| 裸 `except:` | **0**（12-22 ruff 批已清） |

清单文件：`docs/EXCEPT_SILENT_SWALLOW_SCAN.md`（389 条全量）· `docs/EXCEPT_HIGH_RISK_SILENT.md`（30 条高危）

## 逐条复核结论（30 条高危静默）

抽查 6 处代表，**5 处是设计如此的 best-effort**：

| 位置 | try 内容 | 判定 |
|---|---|---|
| `gateway/session_mixin.py:229` | 读 config.yaml | ✅ 合法（读失败用默认值） |
| `agent/credential_pool.py:582` | 解析 JWT 取 label | ✅ 合法（失败用 fallback） |
| `agent/dream_memory.py:251` | 写 stderr | ✅ 合法（已在上一行 logger.error） |
| `agent/run_context.py:567` | 写审计 jsonl | ✅ 合法（注释写明 best-effort） |
| `gateway/platforms/feishu_adapter.py:1538` | 写审计 | ✅ 合法（注释「审计失败不得阻断投递」） |
| `agent/exec_mixin.py:55` | **atexit 排空审计队列** | ⚠️ **可疑**（见下） |

## 唯一可疑项：`agent/exec_mixin.py:55` `_audit_flush`

```python
def _audit_flush() -> None:
    """atexit 钩子（P3）：进程退出前排空队列——daemon 线程被杀前写出。"""
    try:
        while _AUDIT_QUEUE:
            _line = _AUDIT_QUEUE.popleft()
            with open(_audit_log_path(), "a", encoding="utf-8") as _af:
                _af.write(_line)
    except Exception:
        pass
```

**问题**：`while` 循环里第一次写失败（磁盘满 / 权限 / 路径不可写）⇒ 异常跳出整个 `try` ⇒
**队列里剩余的 1~2000 条审计记录全部丢失，且没有任何痕迹**（无日志、无计数、无 stderr）。

对比同文件 `_audit_writer_worker`（line 68-72）也是同样结构 —— 后台线程每次只 pop 一条，
失败只丢那一条；但 atexit 版是**批量 pop**，失败会丢掉整个队列。

**判据**：AGENTS §5.5 第 0 级「可观测性字段 / 审计留痕」不得以「删/简/省 LOC」为名清除 ——
这里不是删，是**静默丢失**，同族。

## 待补清单

- [ ] `_audit_flush` 逐条 try（失败继续下一条）+ 失败计数 + stderr 一行告警
- [ ] 其余 24 条高危静默未逐条复核（已抽查 6 处，5 合法 1 可疑）
- [ ] 389 条全量清单未分类（合法降级 vs 真 bug）
