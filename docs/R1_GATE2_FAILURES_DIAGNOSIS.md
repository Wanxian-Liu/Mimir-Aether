# R1 Gate2 全量 pytest 的 2 条失败 · 诊断与交棒（2026-12-22）

## 已完成读数

健康闸：**13 PASS / 1 FAIL**（清理前 12/2）。R6 已 PASS，R1 的 cron-hygiene 部分已 PASS。
R1 现在卡在 **Gate2 全量 pytest**：`8 failed, 2464 passed, 89 skipped in 238.71s`。

### 失败 1 · dead_refs 扫描 18 处死链

`scripts/check_dead_refs.py` 扫 222 skills → 18 issues in 12 skills，**全在 `.dormant/` 下**，
全是 `related_skills references non-existent skill`（notion / google-workspace / rss-feeds /
reddit-reading / youtube-content / sketch / excalidraw）。

### 失败 2 · test_config_single_source 单独跑 5 passed

⇒ **测试顺序污染**，不是代码坏了。未定位到污染源。

## 本轮已做但**未提交**的改动（重要）

`scripts/check_dead_refs.py::collect_skill_mds` 加了跳过 `.dormant` 的过滤：

```python
return sorted(md for md in SKILLS_DIR.rglob("SKILL.md") if ".dormant" not in md.parts)
```

**这个改法有问题，需要回滚或修正**：
- 效果：扫描 222 → 28 skills，18 处死链降到 3 处
- **但剩下的 3 处是新引入的假阳性**——`mimiraether-tool-triggers`（活体技能）引用
  `mimiraether-skill-solidify` / `mimiraether-skill-prune` / `mimiraether-plan-mode`，
  这 3 个技能**都在 `.dormant/` 下**（没消失，只是归档）
- ⇒ 跳过 `.dormant` 让 `build_skill_index()` 也漏掉了它们 ⇒ 活体→dormant 的合法引用被报成死链

### 正确修法（下一步第一件事）

`collect_skill_mds()` 拆成两个口径：
- **扫描面**（`check_skill` 的对象）= 活体技能（跳过 `.dormant`）
- **索引面**（`build_skill_index` 的键）= 活体 + dormant 全部（引用目标是 dormant 是合法的）

即 `build_skill_index()` 改用 `SKILLS_DIR.rglob("SKILL.md")` 全量，不走过滤后的 `collect_skill_mds()`。

## 未闭项

1. 修 `check_dead_refs.py` 的两口径（见上）→ 预期 Issues: 0
2. 定位 `test_config_single_source` 的顺序污染源
3. 全量 pytest 还剩 6 个 failed 未看（只看了 2 个）

## 下一段第一件事

改 `build_skill_index()` 用全量 rglob，跑 `check_dead_refs.py` 验证 Issues: 0。

重跑命令: cd ~/src/MimirAether && .venv/bin/python3 scripts/check_dead_refs.py 2>&1 | tail -3
复算数字: 期望 `Issues: 0 in 0 skills`（当前 3 in 1，修索引面后归零）
