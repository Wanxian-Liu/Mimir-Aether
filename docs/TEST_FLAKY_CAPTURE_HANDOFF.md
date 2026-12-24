# 交棒 · flaky 捕获 + 根因修复（2026-12-24）

## 已完成（读数）

| 项 | 读数 | commit |
|---|---|---|
| Gate2 flaky 捕获 | 正控 rc=0 / 负控 rc=1 / 回退 rc=1 | `d1c88e5` |
| 3 条 flaky 根因排查 | 2 条已定因 / 1 条未定因 | `d477fae` |
| b3r1 两条断言改 env 无关 | 全量 **3420 passed / 0 failed** | `b099944` |

### 关键读数

- 修前全量：**2 failed, 3418 passed, 95 skipped** in 309.84s
- 修后全量：**3420 passed, 95 skipped, 0 failed** in 370.75s
- 顺序无关：`test_b3r1_impl_contract.py` + `test_t91_write_path_fixes.py` 两种顺序均 24 passed
- `bash -n run_ralph_tier0.sh` rc=0

### 根因（实证）

```
assert PosixPath('/tmp/mimir-pytest-home-2zp3n0tx/data/cron_jobs.write.lock') ==
       PosixPath('/tmp/pytest-of-rayliu/pytest-175/test_single_source_lock_path_i0/mimir_aether_home/data/cron_jobs.write.lock')
```

`cron.jobs` 绑**更早用例**的 env（`/tmp/mimir-pytest-home-*`），`scheduler.jobs` 绑**本用例**的 tmp。
模块级常量 `_WRITE_LOCK_FILE`/`JOBS_FILE` 在各自首次 import 时绑定 env，而
`tests/conftest.py:54` 每用例 monkeypatch `MIMIR_AETHER_HOME` 到独立 tmp ⇒ 常量不等。

## 未闭项

- [ ] `test_t110_soul_injector_truth_source::test_smoke_script_positive_control` **未定因**
      （跑外部 `scripts/smoke_mimir_home.sh`，`_clean_env()` 但 `HOME` 是真实 `Path.home()`
      ⇒ 读真实 `~/.mimiraether` 状态；单条连跑 5 次全绿，未并发复现）
- [ ] 全量 pytest 只跑了**一遍**（flaky 捕获机制本身未被全量路径验证）
- [ ] 回执未落 `~/.hermes/inbox/` + buzz 未投
- [ ] 四方任务总台账未回填
- [ ] `benchmarks/perf/results/_gate_tmp.json` 未跟踪临时件（未清）

## 下一段第一件事

写回执落 `~/.hermes/inbox/` + 投 buzz kind=9 + 回填 `~/wiki/concepts/四方任务总台账.md`。

重跑命令: cd ~/src/MimirAether && git log --oneline -3
复算数字: 3 行 commit（d1c88e5 / d477fae / b099944）
