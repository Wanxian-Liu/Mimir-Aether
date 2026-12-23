# 健康闸状态（2026-12-22 · R1+R6 清理后）

## 读数变化

| 时点 | PASS | FAIL | Verdict |
|---|---|---|---|
| 清理前 | 12 | 2 (R1 cron-hygiene, R6 mixin) | NOT READY |
| 清理后 | **13** | **1** | NOT READY |

## 已清的两条

- **R1 cron-hygiene**：`fail=5 → 0`（4 件一次性任务补 disable_reason + 1 件只读监控补 local_deliver_reason，零行为变更）→ `docs/R1_CRON_HYGIENE_FALSE_POSITIVE.md`
- **R6 mixin 判据**：`find agent/` → `find tests/`，0 → 4 个 → `docs/R6_MIXIN_TEST_PATH_STALE.md`

## 剩下的 1 条：R1 的 Gate2 全量 pytest

```
FAILED tests/scripts/test_check_dead_refs_scope.py::test_corpus_scan_is_clean_and_does_not_crash
FAILED tests/test_config_single_source.py::test_gateway_reader_agrees_with_agent_reader
8 failed, 2464 passed, 89 skipped in 238.71s
```

### 失败 1：dead_refs 扫描 18 处死链（真失败）

`scripts/check_dead_refs.py` 扫 222 个 skill，**18 issues in 12 skills**，全在 `.dormant/` 下：
`related_skills` 引用不存在的 skill（notion / google-workspace / rss-feeds / reddit-reading / youtube-content / sketch）。
测试断言 `returncode == 0` ⇒ 失败。

**性质**：技能库里真有不一致的引用（dormant 技能的 related_skills 指向已删/未装的技能）。

### 失败 2：test_config_single_source 单独跑 5 passed

⇒ **测试顺序污染**（全量跑时才失败），不是代码坏了。

## 下一步

两条都要先定性再动手：
1. dead_refs 的 18 处 —— 是清 dormant 技能的 related_skills，还是让测试对 dormant 豁免？
2. 顺序污染 —— 找出是哪个测试改了全局状态。
