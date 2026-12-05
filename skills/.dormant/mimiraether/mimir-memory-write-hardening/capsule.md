# [DORMANT] mimir-memory-write-hardening

**沉寂时间**: 2026-12-05T17:27:49.294644+00:00
**原始分类**: mimiraether
**描述**: 给「会写记忆主路径」的批处理入口做三件套加固——① 出错出声（rc 即结论）② 写前备份（可回滚）③ 单写窗口（跨进程 flock）。触发词：静默失败/只写字段没人知道/写前备份/单写窗口/两个写者写坏库/梦境蒸馏/行为观察周报/索引重建。
**触发阈值**: 60天未触碰

---

## 技能要点

# 记忆面写入加固三件套

**何时用**：任何会写 `data/persistent.json` / `memory/persistent.json` / `memories/` 的入口
（cron 脚本、批处理、旁路写者）被判定「出错静默」或「可能与另一写者并发」时。
实例：③ 梦境蒸馏（2026-10-06 已落地）· ④ 行为观察周报 · ⑤ 索引重建——同一个病同一个方。

## 根因模式（先判，别急改）

**「静默」几乎总是出口没接上，不是忘记录日志。** 先查三层出口：

1. 库内失败 → `logger.error` + 返回字符串（无人投递）
2. 入口函数 → 永远 `return`，**exit 0**
3. 调度器 → 判的是 **rc**（`gateway/cron_mixin.py:930` 对 script job：`returncode != 0` ⇒
   `mark_job_run("error")`；rc=0 ⇒ `ok`）⇒ 失败连 `last_status=error` 都不产生

⇒ 修法落点在第 2 层：给模块加 `cli_main()`，**退出码即结论**；stderr 带逐字标记
（gateway 把 `stdout + "--- stderr ---" + stderr` 一起投递给 job 的 deliver 目标 ⇒ 真有人被告知）。

## 三件套落地（照抄形态）

### ① 出错出声 —— 三处信号 + rc
```python
_MARKER = "MYJOB-FAILED"          # 纯 ASCII，逐字可 grep；不要用 emoji 当唯一标记

def _record_failure(stage: str, exc: BaseException) -> str:
    detail = f"{type(exc).__name__}: {exc}"
    logger.error("[X] %s stage=%s %s", _MARKER, stage, detail)
    sys.stderr.write(f"{_MARKER} stage={stage} {detail}\n"); sys.stderr.flush()   # → cron 投递
    json.dump({...'stage','error','traceback_tail'...}, open(.../x_failure.json, "w"))  # 取证面
    return detail

def cli_main(argv=None) -> int:      # cron 脚本改调这个（不再是直调业务函数）
    try:
        report = sync_run_x()
    except Exception as exc:          # 未捕获异常也必须是「出声」而不是 traceback 了事
        _record_failure("unhandled", exc); return 1
    print(report)
    return 1 if _MARKER in report else 0
```
报告串里**逐字**带上 marker；**失败路径一律不得写盘**（`return` 在写段之前）。

### ② 写前备份 —— 失败即拒写
- `data/backups/<job>-<UTCts>/{data,memory,memories}/...` 镜像目录结构（回滚 = `cp -a <bk>/. <home>/`）
- `MANIFEST.json`：逐件 `rel / bytes / sha256(源) / sha256(备份) / exists` + 一行 `restore_cmd`
- 保留 N=14 份，超出按目录名（= 时间序）剪除；**失败时把半成品目录删掉**（否则空档被当有效档）
- 记忆面清单写**全**（今天不写的也列上）：边界不由今天的写点决定
- 清单里一件都不存在 ⇒ 抛（拒绝无回滚点写盘）

### ③ 单写窗口 —— 跨进程 flock（`agent/persistent_store.write_window()` 已就绪，直接用）
```python
from agent.persistent_store import write_window
with write_window(on_timeout="abort") as held:      # 批处理：拿不到就拒写
    if not held: ...拒绝 + 出声...
    _save_p

... (truncated)

---

> 此胶囊由 Skill Curator 自动生成。原始技能已移入 .dormant/。
> 调用 `skill_view("mimir-memory-write-hardening")` 即可自动唤醒。
