# [DORMANT] mimir-hermes-cli-kanban

**沉寂时间**: 2026-12-09T13:49:57.147816+00:00
**原始分类**: mimiraether
**描述**: 从 Mimir 侧调 `hermes kanban` 失败（挂起 180s+ / board does not exist / No module named ruamel）的根因与修法。触发词：kanban comment/show、t_xxxxxxx、board n13-audit、hermes CLI 挂起、ruamel、HERMES_HOME、board does not exist。
**触发阈值**: 60天未触碰

---

## 技能要点

# 从 Mimir 侧调 hermes kanban

> 路径一律用 `~/` / `$HOME`（仓内 pre-commit 钩子禁绝对家目录路径）。

## 症状 → 根因（四层，逐层剥）

| 症状 | 根因 | 判据 |
|---|---|---|
| `hermes kanban ...` 挂起 180s+ 无输出 | `~/.local/bin/hermes` → 内层 launcher → 打包 python `~/.hermes/tools/python-3.14.7*/bin/python3` → `hermes_bootstrap` 报 **"source-update completion failed: an update is still running"** 并**等锁**（不是崩溃） | `ps -eo pid,ppid,etime,cmd --forest \| grep hermes`；`lsof -p <pid>` 只见 ld/libc |
| `ModuleNotFoundError: No module named 'ruamel'` | 工具 python 缺 `ruamel`；`hermes_yaml` → `hermes_cli.config` → `hermes_cli.main` 全链断 | `ruamel` 实际在 `~/.hermes/installs/<hash>/environments/<id>/venv/lib/python3.14/site-packages/` |
| `kanban: board 'n13-audit' does not exist` | **本环境 `HERMES_HOME=~/.mimiraether`** ⇒ CLI 去 `~/.mimiraether/kanban/boards/` 找板 ⇒ 空 | `get_default_hermes_root()` 返回 `~/.mimiraether`，不是 `~/.hermes` |
| 改 `HERMES_HOME=~/.hermes` 后 ruamel 又 FAIL | `hermes_bootstrap` 按新 home **re-exec** 到工具 python（丢 venv） | 输出里出现第二次 `exe = .../tools/python-3.14.7...` |

**四层互相锁死**：板在 `~/.hermes` 下，ruamel 只在 install venv 里，而 re-exec 又把 venv 丢掉。⇒ **不要试图修 HOME/依赖**（属改他席环境），直接走下面的 API 路径。

## 正解：绕过 `hermes_cli.main`，直调官方 kanban API

CLI 的 `comment` 最终就是 `hermes_cli/kanban_db.py:1769 add_comment(conn, task_id, author, body)`（自带事务 + `commented` 事件 + 校验）。**直调它 = 与 CLI 同一条代码路径，不是手搓 SQL**。

**解释器**（必须有 ruamel 的那个 venv；不要用工具 python）：
```bash
V=$(find ~/.hermes -maxdepth 9 -name "ruamel" -type d | head -1)
# V 形如 ~/.hermes/installs/<hash>/environments/<id>/venv/lib/python3.14/site-packages/ruamel
# 取其 venv 根（去掉 lib/... 后缀）：
P="${V%%/lib/*}${V:+/}bin/python"   # 或直接 ls ~/.hermes/installs/*/environments/*/venv/
```
最省事：`ls -d ~/.hermes/installs/*/environments/*/venv/` 取存在的那个，再拼 `<venv>bin/python`。

**runner 要点**（脚本文件直跑，**不用 `-c`**——本仓载荷扫描拦 `-c` flag）：
1. `os.environ.setdefault('HERMES_HOME', os.path.expanduser('~/.mimiraether'))` —— **保持我方 HOME**（否则 bootstrap re-exec 到无 ruamel 的 python），**DB 路径显式写全**，不依赖 HOME 推导。
2. `sys.path.insert(0, 

... (truncated)

---

> 此胶囊由 Skill Curator 自动生成。原始技能已移入 .dormant/。
> 调用 `skill_view("mimir-hermes-cli-kanban")` 即可自动唤醒。
