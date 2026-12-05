# [DORMANT] mimiraether-full-suite-red-triage

**沉寂时间**: 2026-12-05T19:29:33.419580+00:00
**原始分类**: mimiraether
**描述**: 整仓 pytest「读数 + 红灯三分类」SOP——三臂设计（HEAD默认 / HEAD换env / baseline worktree）+ 定向 bisect 定出生点。触发词：整仓 pytest/全量测试/红灯三分类/既有红/真新引入/环境相关/红是不是我引入的。
**触发阈值**: 60天未触碰

---

## 技能要点

# 整仓 pytest 读数 + 红灯三分类

**目标**：把「仓库现在有多少红」变成可对账的读数，并把每条红钉到「出生点」，而不是猜。

## 0. 铁律

- **只测量，不修灯**。不许为数字好看改/删用例，**不许标 xfail/skip 清账**。
- 每条结论配「命令 + 数字」。禁「大概是既有问题」。
- 跑不完 ⇒ 落盘半段 + 交棒（跑到哪 / 剩哪些 / 下一步命令），**不许静默停**。

## 1. 跑之前：隔离（不隔离会 OOM 掉 gateway）

**一切重测试只走** `cd <repo> && bash scripts/pytest_isolated.sh tests -q --no-header -rf`
（内部 `systemd-run --user --scope -p MemoryMax=6G` 脱离 gateway cgroup；无 systemd-run 则 exit 97 拒跑）。

**但该脚本有两个已实测缺口，做环境臂/自证前必读**：

1. **重入不透传 `TMPDIR`**：重入行是 `env MIMIR_PYTEST_ISOLATED=1 HOME=.. PATH=..` ⇒ TMPDIR 被重置。
   凡「换 env 跑第二条臂」必须**自建 scope**：
   ```
   systemd-run --user --scope -q -p MemoryMax=6G -p TasksMax=1024 --unit=<unique> \
     env MIMIR_PYTEST_ISOLATED=1 TMPDIR=<scratch> HOME=$HOME PATH="$PATH" MIMIR_TIER0_PYTHON=<repo>/.venv/bin/python3 \
     bash <repo>/scripts/pytest_isolated.sh tests -q --no-header -rf
   ```
2. **`set -e` 让收尾自证在「红」时不可达**：脚本 `pytest` 行后 `rc=$?`，红即退出 ⇒ 末尾
   `[isolated] cgroup(后)=` / `MemoryCurrent(后)=` **永不打印**。判据：
   `grep -c 'cgroup(后)' <log>` 在红跑下正常应为 **0** ⇒ **别把「没这行」当异常**，也别指望它自证；
   隔离只能靠**首行** `[isolated] cgroup=` 不含 `mimiraether.service` 来验。

## 2. 三臂设计（缺一臂就有类别答不出）

| 臂 | 命令差异 | 回答的问题 |
|---|---|---|
| **A** | HEAD，默认 env | 当前红集合 |
| **B** | HEAD，**唯一变量** = 换一个 env（如 `TMPDIR`） | **乙·环境相关**（`A △ B`） |
| **C** | **改动前版本**（git worktree），其余同 A | **甲·既有红**（`A ∩ C`）与**丙·真新引入**（`A − C`） |

**外加对照臂 A2 = 与 A 完全同环境再跑一次**。
> **为什么必须有 A2**：A 与 B 的读数差（哪怕只是 skipped 数）会被顺手归因成「环境造成的」。
> A2 是判「这差异到底是不是环境」的**唯一控制组**。本 SOP 的作者就是在这一步抓到过一次假归因
> （A skipped=9 vs B=10 疑似 TMPDIR，A2 复跑 = 10 ⇒ 归因推翻，是运行间抖动、不是环境）。

**worktree 臂 C 的正确姿势**：

```
git worktree add /tmp/<x>/baseline-<sha> <改动前 sha>     # 不动主工作区
cd <worktree> && MIMIR_TIER0_PYTHON=<repo>/.venv/bin/python3 bash scripts/pytest_isolated.sh tests -q --no-header -rf
```

## 2.5 可移植性臂（`HOME` 变量）——**禁用同进程批跑**（2026-10-08 实测）

**症状**：你想测「哪些用例假设了操作者本机」，于是 `env HOME=<干净目录> pytest <N 个文件>`。
**血压陷阱**：读数不可信——因为 pytest **收集期会 import 所有测试模块**，模块 import 期的副作用会改变整个进程的 env。

**本仓实活**：`tes

... (truncated)

---

> 此胶囊由 Skill Curator 自动生成。原始技能已移入 .dormant/。
> 调用 `skill_view("mimiraether-full-suite-red-triage")` 即可自动唤醒。
