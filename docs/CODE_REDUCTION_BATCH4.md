# 代码减量 · 第 4 批

> 状态: 待复核（L1 自证完成）
> 基线: 344,900 行（含 archive，排除 .worktrees）· 5% = 17,245 行
> 已减: 第1批 4,899 + 第2批 3,997 + 第3批 4,185 + 第4批 1,663 = **14,744 行**（4.3%）

## 本批删除：21 个文件 / 1,663 行

全部为 T1 死码（零活体引用）——`scripts/` 一次性诊断/证据脚本 + 3 个非脚本件。

| 文件 | 行 |
|---|---|
| scripts/iq_weight_recompute.py | 159 |
| scripts/session_aggregator.py | 151 |
| scripts/iqevo_41_staging_write.py | 134 |
| scripts/skill_surface_census.py | 133 |
| scripts/audit_skills_auto_load.py | 131 |
| scripts/gate_b_auto_evolve_pilot.py | 109 |
| scripts/repro_session_reflect_overwrite.py | 103 |
| scripts/q8_verify_skills_hub_do_list.py | 85 |
| scripts/scan_secret_patterns.py | 78 |
| scripts/a3_patch_core_loop.py | 71 |
| scripts/seed_ops_gateway_single_instance_anchor.py | 63 |
| scripts/archive_signal_bridge.py | 63 |
| agent/provider_profile.py | 58 |
| scripts/session_reflect_dryrun.py | 46 |
| scripts/print_hermes_cli_imports.py | 41 |
| benchmarks/perf/_twindiff.py | 39 |
| scripts/check_ralph_tier0_paths.py | 38 |
| scripts/dual_db_probe.py | 35 |
| scripts/verify_delegate_access.py | 33 |
| benchmarks/perf/module_map_probe.py | 20 |
| heartbeat/log_beat.py | 73 |

## 取证（4 面 + 排除项）

```
搜索面: ~/src/MimirAether 全仓 .py（排除 .venv*/.worktrees/archive/optional-skills/docs）· .sh/.json/.yaml/.yml（排除 docs）· ~/.mimiraether 全部 .json/.sh/.py（cron/jobs.json + scripts + gates）· docs/*.md（只记数不阻断）
搜索模式: 候选模块名 rg -o 全文命中（对每个候选剥掉自身路径与候选内部互引），命中数为 0 才进 clean
覆盖判断: 92 个 .py import 面 + 数据根 cron/scripts 面 + tests 面齐全；动态加载面沿用第 1 批结论（生产面 0 命中）
```

| 面 | 读数 |
|---|---|
| 候选池（`docs/_t1_candidates.json` 179 项）中仍在盘 | 104 个 / 16,317 行 |
| 四面全清（py/sh/json/yaml + 数据根） | 57 个（24 非 .dormant / 33 .dormant） |
| 剔除：`skills/.dormant/**` | 33 个 / 4,533 行（第 3 批结论：活体胶囊机制，整体不删） |
| 剔除：`scripts/dead_code_gate.py` | 291 行（死码闸门自身，活件） |
| 剔除：`agent/self_evolution/test_voe.py` | 94 行（pytest 收集 5 tests） |
| 剔除：`scripts/_t1_probe_tmp.py` | 77 行（BATCH1「重跑命令」量具锚，留作可复现） |
| 被 tests/cron/数据根引用（不删） | 40 个 / 8,498 行（清单见下） |
| **本批可删** | **21 个 / 1,663 行** |

## 候选池收敛路径

179（初始）→ 104（前三批已删 74 个文件）→ 57（四面全清）→ 24（剔 .dormant）→ 21（剔 dead_code_gate / test_voe / _t1_probe_tmp）→ **21 删**

## 不删清单（本批新增）

- `scripts/dead_code_gate.py`（291）——活体闸门
- `agent/self_evolution/test_voe.py`（94）——pytest 收集
- `scripts/_t1_probe_tmp.py`（77）——候选池探针（BATCH1 重跑命令锚）
- 40 个被引用候选 / 8,498 行：tests 引用 21 个（如 `scripts/probe_attest_clusters.py` 422 · `scripts/check_water_level.py` 312）· 数据根 cron/scripts 调用 11 个（`chroma_backfill_full` · `chroma_health_report` · `check_dir_perms` 等）· 活体 import 8 个（`gateway/command_handlers.py` 2135 · `environments/web_research_env.py` 742 等）

## 池子读数（诚实报）

T1 候选池**本批后基本耗尽**：clean 非 .dormant 只剩 0（24 全为本批 21 删 + 3 剔）。
下一批（第 5 批）按派单口径转 **T2 重复合并面**（`_mimir_home` 9 处 · `_parse_ts` 5 · `_load_config` 5 · `ledger_path` 4）与 `agent/` 遗留 `test_*.py` 15 个 / 1,498 行。

## 读数 + 判据

重跑命令: cd ~/src/MimirAether && git show --numstat --format= HEAD -- scripts agent benchmarks heartbeat | awk '{a+=$1;b+=$2;n++} END {print "files="n" deleted="b}'
复算数字: files=21 deleted=1663（本批 commit 的 numstat）

重跑命令: ~/src/MimirAether/.venv/bin/python3 -m pytest -q --tb=line 2>&1 | tail -1
复算数字: 3503 passed, 95 skipped（批前 3503/95，批后 3503/95，持平）

冒烟档位: ②记录面 — 删除面四面取证零活体引用（无运行路径可冒），读数 = 全量 pytest 3503 passed 持平
状态: 待复核
