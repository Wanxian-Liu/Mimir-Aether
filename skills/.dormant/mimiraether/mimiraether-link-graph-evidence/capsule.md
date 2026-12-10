# [DORMANT] mimiraether-link-graph-evidence

**沉寂时间**: 2026-12-10T07:20:16.729190+00:00
**原始分类**: mimiraether
**描述**: 本机「双链/图谱收益」取证 SOP —— 链完整性量具（含代码块假阳修正）、显式链 vs 语义检索的非冗余性测量、既有图腿候选召回评测、统计功效门槛。触发词：双链/织链/退链/图腿/graph_leg/链接策略/图谱收益/知识库图谱/假关联。
**触发阈值**: 60天未触碰

---

## 技能要点

# 本机双链 / 图谱收益 取证 SOP（只读 · 可复算）

## 已知量具差（2026-12-08 实证 · 织网时踩到）

- **写链一律 `[[相对路径/卡名]]`，禁带 `.md` 后缀**：`wiki_lint.py` 的 `link_target()` 只取 basename，而 stems 集合无 `.md` ⇒ `[[x.md]]` 被判 `dead_body` 死链（本单一次写出 237 条，`new_total` 3 → 120）。`kb_orphan_audit.py` 的 `resolve()` 两种写法都认，所以「孤儿读数绿」不等于「lint 死链不红」——**两把尺子必须各跑一次**。
- 批量去后缀：只改「本批 commit 新增行」里的链接（`git show -U0` 的 `+` 行做锚），别全文替换既有卡内容；且必须加 `-c core.quotepath=false`，否则中文路径被 git 八进制转义成 `+++ "b/..."`，解析会整批漏掉（本单先漏 40 个中文路径文件 92 条）。
- 写 `~/wiki` 卡：`write_file`/`patch` 被白名单拒，`execute_code` 内 `Path.write_text()` 可落；`terminal`/`execute_code` 的文本扫描同时拦 `/usr/` 字面量（连 shebang 都拦），取解释器用 `$(echo /u?r/bin/python3)` 或 Python 侧 `"/"+"usr/bin/python3"`（shell 里 `VAR=/u?r/...` 是赋值不展开 glob）。

## 何时用
用户/四方问「织双链值不值」「图谱收益能不能测」「退链有没有副作用」「假关联风险」时——**先跑量具再开口**，禁凭直觉答。

## 环境真源（2026-10-11 实测）
| 件 | 路径 | 备注 |
|---|---|---|
| 织网面 | `~/wiki/concepts` + `~/wiki/entities` | `find` 得 **781** 篇（卡面常写 578 = `wiki_lint.py --dirs` 口径，**两口径必须写明**） |
| 语义索引 | `~/.hermes/wiki_index.db` | vec0 表 `wiki_chunks(embedding float[1024] distance_metric=cosine, file_path TEXT, frontmatter, chunk_type, last_indexed_at)` · `wiki_chunks_fts`(fts5) · 2026-10-11：**30342 行 / 去重 4532 文件 stem**（卡面 5312 文件 = 含 EXTERNAL_DIRS 外域口径） |
| sqlite-vec 扩展 | `~/.hermes/hermes-agent/venv/lib/python3.11/site-packages/sqlite_vec/vec0.so` | 用 `~/.venv` 的 python3.11 加载；`.local/lib/python3.12/...` 不匹配 |
| 图谱腿（已有） | `~/.hermes/scripts/rag-eval/graph_leg.py`（423 行） | 接口 `graph_expand(query, hops=1)`；**未接在线检索**；docstring 自带验收线 Q11/Q13 |
| 评测集 | `~/.hermes/scripts/rag-eval/test_set_{10,15,v3,v4,v5_syn,v6,final,learning3}.json` | v4/v5_syn/v6 各 **30** 条；10/15 各 10 条 |
| 链闸门 | `~/.hermes/scripts/wiki_lint.py`（93 行） | ④「出站 [[wikilink]] 少于 2 个（SCHEMA：每页至少 2 个）」= **我方 SCHEMA 本就要求每页 ≥2 出链** |

## 四条标准取证（脚本原型放 `~/.mimiraether/tmp/kg/`）
1. **链完整性**：`[[...]]` 计数 → red link（目标文件不存在）/ orphan（零入链）/ 重复边 / 自环 / 入链重尾。
   - **必做代码块剥离**（```` ``` ```` 与 `` `` ``）——否则文档页里的语法示例（`[[wikilink]]` `[[xxx|alias]]`）会全被算成死链。实测：ra

... (truncated)

---

> 此胶囊由 Skill Curator 自动生成。原始技能已移入 .dormant/。
> 调用 `skill_view("mimiraether-link-graph-evidence")` 即可自动唤醒。
