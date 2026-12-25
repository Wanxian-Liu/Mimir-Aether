# [DORMANT] mimiraether-probe-attestation

**沉寂时间**: 2026-12-25T08:00:16.293121+00:00
**原始分类**: mimiraether
**描述**: RS17 探针自证闸——凡声明类结论（未生效/为 0/缺失/从未/not found）落盘前必须附「控制组通过的探针自证」。触发词：探针/自证/UNVERIFIED/误报/为 0/未生效/缺失/验证失败/负结论/grep 计数。是「探针失效被读成事实」这一类误报的机制化修复（非意志）。
**触发阈值**: 60天未触碰

---

## 技能要点

# 探针自证闸（Probe Attestation Gate · RS17）

## 同类第 31 种死法：**同一命令差一个旗标——rc 相同，语义相反**（2026-11-24 实测 · T107-② 白名单验收）

**症状**：审计与我都用 `git -C <repo> check-ignore -v <path>` 当判据，读数 rc 恒 `0`——**放行件与未放行件同一个 rc**。差别只在输出里有没有 `!` 前缀：

```
$ git check-ignore -v scripts/verify_before_report_guard.py     # 已放行
.gitignore:258:!scripts/verify_before_report_guard.py    rc=0
$ git check-ignore -v scripts/zz_not_allowlisted.py             # 未放行
.gitignore:18:scripts/*                                  rc=0
```

⇒ 「rc=0」被读成「被拦」，于是审计结论「两守卫仍被 .gitignore 拦」在盘面上**永远成立**，修与不修一个读数。**这就是闸门恒不生效的第三种指纹：判据命令本身没有判别力。**

**同族第二坑**：`check-ignore` **对不存在的路径也返回匹配**——`~/.mimiraether/scripts/verify_before_report_guard.py` 实际不存在，`check-ignore -v` 照样报 `.gitignore:18:scripts/*`。「文件不存在」被读成「文件被忽略」，负结论直接假阳。

**判据（三条）**：
1. **rc 必须有判别力**：忽略判定一律 `check-ignore -q`（忽略 ⇒ rc=0；不忽略 ⇒ rc=1）。`-v` 只用于**看是哪条规则命中**，不用于判定。
2. **正负控成对**：正控 = 已放行件 `-q` 应 rc=1；负控 = 同目录未放行件 `-q` 应 rc=0。两组读数并列，才是「有界放行 ≠ 放宽整目录」的证据。
3. **存在性单独测**：`test -e <path>` 与 `check-ignore` 分开报——放行声明（`!scripts/x.py`）**不等于**文件已存在；否则会把「声明」读成「实物」。

**可复用问句**：这条判据，把**被测对象换成反例**再跑一次，读数会变吗？不变 ⇒ 它不是判据，是常量。

## 同类第 23 种死法：**口径不同源——分母与命中各用一把尺子**（2026-11-13 实测 · T53-P3 子代理清单验收）

**症状**：子代理报「仓面命中 352 / 分母 1170」，我复跑同命令得 **562**；三方都不是算错，是**口径未闭合**：
① 分母用 `find -name '*.py'`（1170，含被 ignore 文件）而命中用 `grep -rn`（与分母不同集合；`git ls-files` 只有 1160）；
② 它自己写的「排除 `/.venv/`」条款**未生效**——清单 §3.1 的 352 条里 **152 条（43%）** 正是 `.venv`(144)+`.venv.bak`(8) 路径。

**与第 22 种的区别**：第 22 种是「输入面不是生产输入」；本种是**输入对、尺子不同** —— F1（对象名写错 ⇒ 读成 0）的孪生：F1 防「对象不存在」，本种防「两把尺子量不同集合」，两者都能让「造」与「验」在**同一份错口径**上互证清白（delta≡0）。

**判据（三条）**：
1. **同源**：分母与命中取**同一集合**——要么都走 `git ls-files`/`git grep`（锚 HEAD + `git status --porcelain` 为空），要么都在同一个 `find` 结果上 grep；禁「find 分母 + grep 命中」混搭。
2. **排除条款要自证生效**：排除 `.venv/.git/node_modules` 时，加一条正控 `grep -c '\.venv/' <命中清单>` **== 0**；不做这条自证，排除子句写没写都一样。
3. **数字必带锚**：`HEAD 短哈希 + dirty 行数`（或文件 `sha256`）与读数同段落地——否则复核方无法判断差异来自口径还是来自漂移。

**可复跑样例（本仓）**：
```
git -C ~/src/MimirAether grep -n -e expand

... (truncated)

---

> 此胶囊由 Skill Curator 自动生成。原始技能已移入 .dormant/。
> 调用 `skill_view("mimiraether-probe-attestation")` 即可自动唤醒。
