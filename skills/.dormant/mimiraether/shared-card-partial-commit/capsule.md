# [DORMANT] shared-card-partial-commit

**沉寂时间**: 2026-12-12T07:53:41.327804+00:00
**原始分类**: mimiraether
**描述**: 在四方共享会议卡（~/wiki/discussions/*.md、四方任务总台账.md）上，只把自己那一段入 git，不带他席在途未提交改动。触发词：只提交我这段/git add -p 不行/带上别人的改动/他席在途改动/共享卡并行写/partial commit/stage hunk。
**触发阈值**: 60天未触碰

---

## 技能要点

# 共享卡「只提交自己 hunk」技法

## 什么时候用

四方并行写同一张卡的场景（`~/wiki/discussions/*.md` · `~/wiki/concepts/四方任务总台账.md`）：

- `git diff` 出现**别的席**的 hunk（他们写完还没 commit）
- 直接 `git commit` 会把**别人的在途改动**一并带走 ⇒ 越界 + 归因错乱（他们的 commit 历史里出现我的署名，反之亦然）
- `git add -p` 是交互式 ⇒ agent 用不了
- `git stash` 会把别人的改动一起 stash ⇒ **禁**

## 核心方法：按 hunk 过滤后 `git apply --cached`

```bash
git diff -U3 -- '<文件>'          # 1. 取完整 diff
# 2. 切 hunk：header（前 4 行 = diff --git/index/---/+++）+ 只保留目标 hunk
git apply --cached --whitespace=nowarn stage.patch   # 3. 只 stage 那一个 hunk
git commit -m '<msg>'             # 4. 提交（工作区里别人的改动原样留下）
```

**两种选 hunk 的键（择一）**：

| 键 | 写法 | 何时用 |
|---|---|---|
| **序号** | 取 `lines[:first_@@] + lines[first_@@ : second_@@]` | 自己的 hunk 排第一（新追加段常在文件尾部 ⇒ **不适用**） |
| **关键词**（推荐） | 保留「含 `<关键词>` 的那一个 hunk」 | 自己的行有唯一标记（段名/commit 号/自己写的句子） |

现成脚本：`~/.mimiraether/tmp/p3/partial_commit3.py <repo相对路径> <关键词> <commit-msg>`
（跑法：`cd ~/wiki && ~/src/MimirAether/.venv/bin/python3 …/partial_commit3.py "concepts/四方任务总台账.md" "台账更新 #29" "msg"`）

### 变体：我段与他席段**同处一个 hunk**（纯追加场景）—— 2026-10-14 实战新增

**症状**：`git diff -U3` 只出**一个** hunk（如 `@@ -428,3 +428,234 @@`）——HEAD 的卡止于我段之前，我段 + 他席在途段全是「新增」⇒ 关键词法（按 hunk 选）**必然 ABORT**。

**判据（先看一眼再动手）**：
```bash
git diff --numstat -- <卡>        # 插入数 >> 我自己那段的行数 ⇒ 里面混着他席内容
git diff -U0 -- <卡> | grep -c '^@@'   # =1 ⇒ 同 hunk（走本变体）；≥2 ⇒ 走关键词法
```

**修法**：按「起关键词 → 段尾关键词 → 停关键词」从该 hunk 里**切出自己那几行**，重建单 hunk（保留前置 context、丢掉尾随 context），再 `git apply --cached`：

```bash
cd ~/wiki && ~/src/MimirAether/.venv/bin/python3 ~/.mimiraether/scripts/partial_stage_mine.py \
  "discussions/<卡>.md" "### mimir（第2轮" "【END-mimir】" "### loki（第1轮"
```

**自检（与关键词法同款三判据）**：① `index numstat` 插入数 = **我自己那段**行数；② `工作区仍剩（他席）numstat` > 0 ⇒ **没带走**（真负控）；③ commit 后 `git show --stat HEAD | head -3` 插入数 = 自己那段。

**实战读数（2026-10-14）**：`git add <卡>` 走整件 = 231 行（我 63 + loki 在途 168）⇒ 会被 pre-commit 拦住（他席行里含**绝对 home 路径形式的占位样例**，掩码规则命中）**且**带走他席署名；改用本脚本 ⇒ index 63 行 / 工作区余 168 行。

**配套纪律（必看）**：**长内容落盘仍走「分片 + 拼接器」**（见下），别用

... (truncated)

---

> 此胶囊由 Skill Curator 自动生成。原始技能已移入 .dormant/。
> 调用 `skill_view("shared-card-partial-commit")` 即可自动唤醒。
