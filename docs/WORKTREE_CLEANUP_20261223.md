# 工作区零散件清理清单（2026-12-23）

来源：R1 全清后 `git status --porcelain` 剩 12 条（非本轮产生）。
状态: 待刘哥确认（可逆项我定，不可逆项上收）

## 已确证读数

### A. skills/.dormant 嵌套重复目录（4 处，未跟踪）

| 嵌套路径 | 内容 | 与父级关系 |
|---|---|---|
| `.dormant/infrastructure/mimiraether-autonomous-daemon/mimiraether-autonomous-daemon/` | SKILL.md 1473B | 父级只有 capsule.md，**内容不同** |
| `.dormant/mimiraether/mimir-backup/mimir-backup/` | SKILL.md 3712B | md5 与父级 SKILL.md **完全相同** (`0b01dba4...`) |
| `.dormant/mimiraether/mimiraether-agent-iq-measurement/mimiraether-agent-iq-measurement/` | SKILL.md 9262B + rubric-v4 | 父级未跟踪 |
| `.dormant/mimiraether/mimiraether-buzz-inbox-wake/mimiraether-buzz-inbox-wake/` | SKILL.md 155905B | 父级未跟踪 |

- 4 处**均未被 git 跟踪**（`git ls-files` 空），父级目录才有跟踪件。
- 前两处 mtime = **12-22 10:02**（与 capsule.md 同刻）；后两处 mtime = 9-20 / 10-11。
- `skills_dormant_audit.py` 当前读数：`注入技能名 57 | live 57 | dormant-only 0`，`同名内外层内容分叉: 0 处` => **审计不报分叉**，嵌套目录不在活体面。

### B. benchmarks/perf/results（2 改 + 1 新增）
- `bench.json` 58 行变动 / `loc.json` 18 行变动（12-22 跑 perf 产生）
- `_gate_tmp.json` 未跟踪（gate 临时产物，含 H1/H2 handler 时延 p50/p95）

### C. 未跟踪文档
- `docs/HEALTH_GATE_STATUS_20261222.md`
- `docs/SELFCHECK_GOAL_STATUS.md`

### D. data/half_drafts/
- `2026-12-14-frontmatter-plan.md`（唯一一件，staging）

## A 项根因（已确证 · 12-22 那次 capsulize 的产物）

### 事实链（全部有盘上读数）

1. **12-22 10:02:36 确实跑过 capsulize**（`~/.mimiraether/logs/agent.log` 20872 / 20876 行）：
   ```
   Skill mimiraether-autonomous-daemon capsulized → dormant (category=infrastructure)
   Skill mimir-backup capsulized → dormant (category=mimiraether)
   ```
2. **同一分钟 persistent.json 写盘成功**（日志 20870 / 20874 / 20877）：
   `dual-write OK: data/persistent.json mirrored to ~/.mimiraether/memory/persistent.json`
3. **真源是 `~/.mimiraether/memory/persistent.json`**（138907 B / 162 条 dormant），
   我先前读的 `~/src/MimirAether/data/persistent.json` 是 **7-23 的旧副本**
   （已脱 git 跟踪 · commit `5cb668c`）——**读数陷阱，记一笔**。
4. **真源里这 4 条都在，但 `capsule_path` 字段消失**、`dormant_at` 仍是旧值
   （9-27 / 9-27 / 11-18 / 11-21，**不是** 12-22）。

### 机制

`agent/persistent_normalize.py` 的 `DEPRECATED_FIELDS` 声明（第 93-109 行）：

| 字段 | action | reason（逐字） |
|---|---|---|
| `dormant_skills.*.capsule_path` | `_DROP` | 「可推导死重（79 条，回滚态 4,795 B）」 |
| `dormant_skills.*.dormant_at` | `_TRUNCATE` | 「只写不读的时间戳（79 条…）压成日期」 |

`_save_dormant_registry`（`skill_curator.py:428-435`）走
`mwf.write_persistent_mutator(lambda data: data.__setitem__("dormant_skills", registry))`
⇒ **写盘前 normalize 把 `capsule_path` 删掉、把 `dormant_at` 截成日期**。
日志 20869 / 20873 的 `[PERSISTENT-NORMALIZE] removed=1 truncated=1` 就是这两条。

### 嵌套目录怎么来的

`capsulize_and_dormant`（`skill_curator.py:585-596`）：

```python
dormant_root = _get_dormant_root()
dormant_dir = dormant_root / category / name
dormant_dir.parent.mkdir(parents=True, exist_ok=True)
...
if skill_dir.parent.name == DORMANT_DIR:  # 只认「直接子目录」这一种形态
    pass
elif skill_dir != dormant_dir:
    shutil.move(str(skill_dir), str(dormant_dir))
```

`shutil.move(src, dst)` 在 **`dst` 已存在**时的语义是「把 src 放进 dst 内部」
⇒ 得到 `.dormant/<cat>/<name>/<name>`。第 592 行的 pass 判据只认
`skill_dir.parent.name == ".dormant"`，对 `.dormant/<cat>/<name>` 这种**已嵌套**
形态（parent 是 `<cat>`）**拦不住**；`_find_dormant_skill`（:438-455）也只扫两层，
看不到嵌套层 ⇒ 不会触发 pass。

4 处嵌套目录均**无** `skills/<cat>/<name>` 残留 ⇒ 是**一次** move 落进了已存在的
目标目录，不是移了两次。

### 修法（待做 · 未动代码）

- `shutil.move` 前先判 `dormant_dir.exists()`，存在则合并/替换（或先 `rmtree` 目标）
- 第 592 行判据改成 `DORMANT_DIR in skill_dir.parts`（任意深度）而非 `parent.name ==`

## 待补 / 待确认
- [x] 嵌套目录成因：见上「A 项根因」
- [ ] 4 处嵌套目录是否清理（未跟踪件，删=不可逆 ⇒ 上收刘哥）
- [ ] `dormant_at` 未更新为 12-22 是否算 bug（normalize 截断 + 赋值顺序）
- [ ] bench.json / loc.json 改动是否要提交（perf 基线更新）
- [ ] 两份 docs 是否保留
- [ ] half_drafts 那件是否已过期可删
