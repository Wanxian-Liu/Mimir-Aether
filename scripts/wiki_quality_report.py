#!/usr/bin/env python3
"""Wiki 质量门禁 —— 报告层（零 LLM · B2 script 形态 · 2026-09-26）。

为什么有这一层（根因，不是洁癖）：
    本 job 原为 **agent 形态**（`script: None` + 563 字符 prompt）。2026-09-22 20:00 起
    上游 402 使 agent run 只返回 49 字节兜底文本，台账仍记 `last_status=ok`
    / `last_delivery_ok=true` —— 「调度在跑、投递在跑、检查没跑」。改成 script 形态
    后：**零 LLM**（402 暴露面归零、省 2 次 run/日）、**判据可复算**、**失败真改退出码**。

    判定逻辑写在这里而不是 home 的 `~/.mimiraether/scripts/*`（那层不进版本控制），
    避免重演「在跑版 != 版本控制版」（audit_send_paths.py 前例）。

作用域纪律（本次修的主体）：
    旧门禁（home 侧 wiki-quality-gate.sh）的注释与实际不符，产生三类稳定假阳性：
      1. 用 grep -roP 扫**所有文件**（不限 .md）
         => 非 md 文件里的 bash [[ ... ]] 被判成 wikilink；
      2. **不跳过代码块/行内代码** => 文档里「举例说明」的链接被判成死链
         （与 check_dead_refs.py 注释扫全文同型；那一类刚从 FAIL 修成 PASS）；
      3. 重复页检测用 glob -name "*-*.md" => 只看得见含连字符的名字，
         漏报「无连字符重名」与「空格 vs 连字符」同页变体。
    本文件把这三条按**声明的作用域**收回：只扫 .md、跳过代码、按归一化名判重/判存在。

范围（显式声明，避免「零问题」被外推）：
    默认只扫**策展层** concepts/ entities/ comparisons/ queries/ readings/。
    不含 raw/（第三方导入内容，链接相对其自身体系）、discussions/（历史留痕、
    含大量举例链接）、archive/、drafts/、_attachments/、data/。
    可用 --paths 覆盖；报告首行打印实际扫描面与文件数。

退出码：
    0 = 门禁跑完（无论有无 issue —— issue 是本层正常产出，不是门禁故障）
    2 = **门禁自己没跑成**（wiki 目录缺失 / 扫到 0 个页面 / 不可读）
        => 刻意让「仪表死掉」进 cron 台账 error，而不是记 ok。这正是假绿族的修法。
    --strict 可让「有 issue」也返回 1（留给以后改判，不必重构）。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Set, Tuple


def _os_home() -> Path:
    """操作系统层家目录。

    本机 HOME 语义是双的（agent 沙箱里 HOME 就是 mimir home，实测），
    home 名恰为 .mimiraether 时上溯一层 —— 与 RS19 那族修复同一纪律。
    """
    home = Path.home()
    return home.parent if home.name == ".mimiraether" else home


def default_wiki() -> Path:
    """默认 wiki 根：env WIKI_DIR > <os home>/wiki。

    为什么不写成常量字面量：把真实用户名/家目录写进**公开仓**会被 pre-push 路径闸
    拦下（那道闸是对的）。生产路径由 home 壳显式 --wiki 传入，公开仓只留可推导形式。
    """
    env = os.environ.get("WIKI_DIR")
    if env:
        return Path(env)
    return _os_home() / "wiki"

DEFAULT_LAYERS: Tuple[str, ...] = ("concepts", "entities", "comparisons", "queries", "readings")
EXCLUDED_DIRS = ("raw", "discussions", "archive", "drafts", "_attachments", "data", ".git", "state-snapshots")

# 语法占位符：文档里「举例说明链接形态」用的词，不是真实页面名。
# 为什么要显式列出：把「过滤掉什么」写进判据真源并计数，而不是靠肉眼无视告警
#   （与 check_dead_refs.py 的散文假阳性同族）。
PLACEHOLDER_TARGETS = frozenset({"x", "file", "page", "target", "link", "wikilink", "path", "url"})
# 每个目录下的约定名，不是「同页重复」；旧 glob 判重把 README 判成 8 组重复。
CONVENTIONAL_STEMS = frozenset({"readme", "index", "log", "schema", "agents", "todo", "inbox"})

# `[[:space:]]` 这类 POSIX 字符类不是 wikilink：`[[` 后紧跟 `:name:` + `]` 即字符类形态。
# 为什么用负向先行、不用 `startswith(':')` 一刀切：`[[memory:ID]]` / `[[tts:text]]` 是**真语法**
#   （TTS 指令 / 记忆引用），跳过所有以 `:` 开头的会把它们永久挡在量具之外。
# 形态与 hermes 两尺一致：同插入点（`\[\[` 之后）+ 同一段 `(?!:[A-Za-z]+:\])`，
#   各尺只保留自己原有的目标字符类，禁自写近似正则。
LINK_RE = re.compile(r"\[\[(?!:[A-Za-z]+:\])([^\[\]]+)\]\]")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")

# 裸路径引用（frontmatter relations.target）判据用的常量。
# 为什么需要单独的跳过表：解析面 _iter_all_md 排除了 raw/discussions/archive 等目录，
#   指向这些目录的 target 是**合法形态**（不是死链）——不显式列出就只能靠肉眼无视告警
#   （与 PLACEHOLDER_TARGETS 同族：把「过滤掉什么」写进判据真源并计数）。
TARGET_SKIP_PREFIXES = ("raw/", "skills/", "discussions/", "archive/", "drafts/",
                        "misc/", "wiki/", "books/", "~")
FM_BLOCK_RE = re.compile(r"\A---\n(.*?)\n---", re.S)
TARGET_RE = re.compile(r"(?m)^\s*target:\s*(.+?)\s*$")


def normalize(name: str) -> str:
    """归一化页面名：小写、空格/下划线 -> 连字符、折叠多个连字符。

    这是「空格 vs 连字符」同页变体与大小写变体的判据真源。
    """
    s = name.strip().lower()
    s = s.replace("_", "-").replace(" ", "-")
    s = re.sub(r"-{2,}", "-", s)
    return s.strip("-")


def _sep_insensitive(name: str) -> str:
    """抹掉全部分隔符的键 —— 抓「连字符位移」这一类同页变体。

    为什么必须有第二级键：normalize() 只把空格/下划线**换成**连字符，不移除连字符，
    所以「连字符位置不同」的同页名（实测 `AERIS-10开源相控阵雷达` vs
    `aeris10-开源相控阵雷达`）对 normalize 判据恒不相等 => 永久盲区
    （2026-09-29 实证：该组重复从未被报出）。
    """
    return re.sub(r"[\s_\-]+", "", name.strip().lower())


def strip_code(text: str) -> str:
    """移除围栏代码块与行内代码，**保持行号不变**（换行保留）。

    为什么要保持行结构：死链报告要给出源文件行号，行号错位会让溯源失效。
    """
    out: List[str] = []
    in_fence = False
    for line in text.split("\n"):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            out.append("")
            continue
        if in_fence:
            out.append("")
            continue
        out.append(INLINE_CODE_RE.sub(" ", line))
    return "\n".join(out)


def _iter_md(wiki: Path, layers: Sequence[str]) -> List[Path]:
    """按层收集 .md；层不存在则跳过（并计入缺失层，供报告披露）。"""
    files: List[Path] = []
    for layer in layers:
        root = wiki / layer
        if not root.is_dir():
            continue
        for p in root.rglob("*.md"):
            if any(part in EXCLUDED_DIRS for part in p.parts):
                continue
            if p.is_file():
                files.append(p)
    return sorted(files)


def _layer_summary(wiki: Path, layers: Sequence[str]) -> Tuple[List[str], List[str]]:
    present = [l for l in layers if (wiki / l).is_dir()]
    missing = [l for l in layers if not (wiki / l).is_dir()]
    return present, missing


def _iter_all_md(wiki: Path) -> List[Path]:
    """解析面：整个 wiki 的 .md（排除 raw/discussions/archive 等）。

    为什么解析面 != 扫描面：链到 `SCHEMA.md`（wiki 根）或 `learning/spec.md`
    （非策展层）都是**合法链接**。若只按扫描面建索引，会稳定误报成死链
    —— 实测该口径差异一项就占旧报告 16/20 条。
    """
    files: List[Path] = []
    for p in wiki.rglob("*.md"):
        if any(part in EXCLUDED_DIRS for part in p.parts):
            continue
        if p.is_file():
            files.append(p)
    return sorted(files)


def _iter_all_md_any(wiki: Path) -> List[Path]:
    """全库 .md —— **含** EXCLUDED_DIRS，只跳 .git。

    为什么必须有第三个索引面（2026-11-07 实测 42/46 假死链的根因）：
        `_iter_all_md`（解析面）排除 discussions/ raw/ archive/ drafts/，
        但**讨论卡是合法链接目标**（台账里大量 `[[2026-10-11-四方会议-...]]`
        指向 discussions/ 下真卡）。带路径形态靠 `_has_excluded_component`
        豁免了，**裸名形态**没有路径段，豁免永远走不到
        —— 同一语义两种写法只保护了一种。

        本索引只用于**判定「这条链真的死没死」**，不用于「该不该扫」。
        两个问题不能混：解析面决定扫谁，本索引决定目标在不在。
    """
    files: List[Path] = []
    for p in wiki.rglob("*.md"):
        if ".git" in p.parts:
            continue
        if p.is_file():
            files.append(p)
    return sorted(files)


def build_index(files: Iterable[Path]) -> Dict[str, List[str]]:
    """归一化名 -> 文件路径集合。同时收录「带父目录」的相对键（[[entities/x]]）。"""
    index: Dict[str, List[str]] = {}
    for f in files:
        for key in (normalize(f.stem), normalize(f.parent.name + "/" + f.stem)):
            index.setdefault(key, []).append(str(f))
    return index


def _parse_alias_values(body: str) -> List[str]:
    r"""从 frontmatter 正文里取 `aliases:` 的所有取值（行内 `[a, b]` 与块状 `- a`）。

    为什么不用单条正则（2026-11-14 实测踩到）：`FM_BLOCK_RE` 的捕获组止于
    `\n---` 之前 ⇒ **块状写法的最后一个别名行没有尾换行**，
    `((?:\s*-\s*.+\n)+)` 这类要求「每项以换行结尾」的形态会整块漏掉
    （`aliases:\n  - 别名甲\n---` ⇒ 一个都解析不出，假红照旧）。
    行式解析对「末行有无换行」不敏感，且块状可跨多行、可带缩进。
    """
    names: List[str] = []
    lines = body.split("\n")
    i = 0
    while i < len(lines):
        m = re.match(r"^aliases:\s*(.*)$", lines[i])
        if not m:
            i += 1
            continue
        rest = m.group(1).strip()
        if rest.startswith("["):
            names.extend(rest.strip("[]").split(","))
            i += 1
            continue
        if rest:                      # 非空、非方括号：单一值形态 `aliases: 甲`
            names.append(rest)
            i += 1
            continue
        j = i + 1                     # 块状：连续 `- 值` 行
        while j < len(lines) and re.match(r"^\s*-\s*\S", lines[j]):
            names.append(re.sub(r"^\s*-\s*", "", lines[j]))
            j += 1
        i = j
    return names


def build_alias_index(files: Iterable[Path]) -> Dict[str, str]:
    """frontmatter `aliases:` -> 归一化别名键（值 = 声明该别名的文件，留溯源）。

    为什么必须有这一层（2026-11-14 · 知识库治理内部集中会议终裁 F1）：
        wiki 应用（Obsidian 等）按 **basename / 全路径 / aliases** 三路解析链接，
        而本门禁原本只建前两路（build_index）⇒ 指向别名的链接被稳定判成死链。
        实证：`[[1Q84]]` 9 条全落 `readings/books/1Q84/reflections/*`，而
        `concepts/1Q84-世界.md:8` 已声明 `aliases: [1Q84, 背负着疑问的世界]`
        ⇒ 9 条 100% 假红（主尺 wiki_deadlinks.py:101 早有 `tgt in aliases`，
        两把尺口径不一致正是会议判「门禁方修 alias 后归零」的由来）。

    两种写法都收（与主尺 L63-70 同口径）：行内 `aliases: [a, b]`、块状 `- a`。
    键用本文件 normalize()，比主尺的字面比较更宽 —— 宽的方向只减假红，
    不会把真死链藏起来（别名命中即视为目标存在，与 wiki 应用解析一致）。
    """
    alias_index: Dict[str, str] = {}
    for f in files:
        try:
            head = f.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            continue
        m = FM_BLOCK_RE.match(head)
        if not m:
            continue
        names: List[str] = _parse_alias_values(m.group(1))
        for name in names:
            key = normalize(name.strip().strip(chr(34)).strip(chr(39)))
            if key:
                alias_index.setdefault(key, str(f))
    return alias_index


def partition_outside_surface(broken: Sequence[Dict[str, object]],
                               ext_index: Dict[str, List[str]]) -> Tuple[List[Dict[str, object]], List[Dict[str, object]]]:
    """把死链拆成 (真死链, 解析面外豁免)。

    判据：目标归一化名在**全库索引** ext_index 里 ⇒ 文件真实存在，
    只是落在解析面外 ⇒ 不是死链（wiki 应用按名解析，照样跳得过去）。

    为什么不并进 find_broken_links：
        那是 25 个既有测试的契约面；改元数收益不成比例。
        拆成纯函数后：输入输出都是数据，正控/负控可靠它直接喂。

    返回的豁免项带 `found` 字段（真实相对路径）——给复核方留溯源，
    否则「豁免了 42 条」是一句无法验证的话。
    """
    kept: List[Dict[str, object]] = []
    exempt: List[Dict[str, object]] = []
    for item in broken:
        key = normalize(str(item.get("target", "")))
        hits = ext_index.get(key)
        if hits:
            record = dict(item)
            record["found"] = hits[0]
            exempt.append(record)
        else:
            kept.append(item)
    return kept, exempt


def partition_alias_resolved(broken: Sequence[Dict[str, object]],
                             alias_index: Dict[str, str]) -> Tuple[List[Dict[str, object]], List[Dict[str, object]]]:
    """把「目标名其实是某页的 frontmatter 别名」从死链里拆出来。

    判据：目标归一化名命中别名索引 ⇒ wiki 应用可解析 ⇒ 不是死链。
    为什么不并进 find_broken_links：那是既有测试的契约面（同 partition_outside_surface
    的理由）——纯函数可直接喂正控/负控，且豁免项带 `alias_of` 留溯源。
    """
    kept: List[Dict[str, object]] = []
    resolved: List[Dict[str, object]] = []
    for item in broken:
        key = normalize(str(item.get("target", "")))
        hit = alias_index.get(key)
        if hit:
            record = dict(item)
            record["alias_of"] = hit
            resolved.append(record)
        else:
            kept.append(item)
    return kept, resolved


def find_duplicates(scan_files: Sequence[Path], wiki: Path) -> Tuple[List[Tuple[str, List[str]]], List[Tuple[str, List[str]]]]:
    """返回 (同目录同页重复, 同名跨目录)。

    判据收紧（旧版是稳定假阳性）：
      * 旧法按「去目录后同名」判 => README/index 这类每目录约定名被报成重复
        （实测 8 + 2 组假阳性），跨层同名（concepts/X 与 entities/X）也被报出。
      * 本判据只把**同一目录下、归一化后同名**视为真重复（这就是「空格 vs 连字符」
        同页变体那一类）；跨目录同名只作**信息级**计数，不计入问题。
    """
    by_dir: Dict[Tuple[str, str], List[str]] = {}
    by_dir_sep: Dict[Tuple[str, str], List[str]] = {}
    by_scope: Dict[Tuple[str, str], List[str]] = {}
    for f in scan_files:
        stem = normalize(f.stem)
        if stem in CONVENTIONAL_STEMS:
            continue
        by_dir.setdefault((str(f.parent), stem), []).append(str(f))
        sep = _sep_insensitive(f.stem)
        if sep:
            by_dir_sep.setdefault((str(f.parent), sep), []).append(str(f))
        try:
            scope = f.relative_to(wiki).parts[0]     # 层 = wiki 下第一段
        except ValueError:
            scope = f.parent.name
        by_scope.setdefault((scope, stem), []).append(str(f))

    real = [(k[1], sorted(set(v))) for k, v in sorted(by_dir.items()) if len(set(v)) >= 2]
    # 第二级：分隔符位移变体（normalize 判据看不见的那一类）。按「文件集合」去重，
    #   避免与第一级已报组重复计数 —— 键命名空间不同，不能直接比 key。
    covered = {frozenset(v) for _, v in real}
    shift = [(k[1], sorted(set(v))) for k, v in sorted(by_dir_sep.items())
             if len(set(v)) >= 2 and frozenset(set(v)) not in covered]
    real = sorted(real + shift)
    cross = [(k[1], sorted(set(v))) for k, v in sorted(by_scope.items()) if len(set(v)) >= 2]
    cross_keys = {k for k, _ in real}
    cross = [(k, v) for k, v in cross if k not in cross_keys]
    return real, cross


def find_broken_links(files: Sequence[Path], index: Dict[str, List[str]]) -> Tuple[List[Dict[str, object]], int]:
    """死链 = [[target]] 的归一化名不在索引里。

    返回 (死链列表, 被占位符过滤器跳过的条数)。
    跳过：空目标、纯锚点 [[#x]]、带协议的外链、行内代码/围栏代码块内的内容、
          **语法占位符**（PLACEHOLDER_TARGETS，如 [[file#x]] 这种举例形态）。
    别名形式 [[page|显示名]] 取 page；带锚点 [[page#x]] 取 page。
    """
    broken: List[Dict[str, object]] = []
    skipped = 0
    for f in files:
        try:
            raw = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = strip_code(raw)
        for lineno, line in enumerate(text.split("\n"), start=1):
            for m in LINK_RE.finditer(line):
                inner = m.group(1)
                target = inner.split("|")[0].strip()
                if not target or target.startswith("#"):
                    continue
                if "://" in target or target.startswith("mailto:"):
                    continue
                target = target.split("#")[0].strip()
                if not target:
                    continue
                base = target.rsplit("/", 1)[-1]
                key = normalize(base)
                if key in PLACEHOLDER_TARGETS:
                    skipped += 1
                    continue
                if _has_excluded_component(target):
                    skipped += 1
                    continue
                if key in index:
                    continue
                broken.append({
                    "src": str(f),
                    "line": lineno,
                    "raw": "[[" + inner + "]]",
                    "target": target,
                    "key": key,
                })
    return broken, skipped


def _has_excluded_component(target: str) -> bool:
    """目标路径里**任一段**（末段除外）落在 EXCLUDED_DIRS ⇒ 解析面外。

    为什么必须与建索引算法一致：`_iter_all_md` 用 `any(part in EXCLUDED_DIRS ...)`
    排除这些目录，所以指向 `raw/papers/X`（真文件）的引用**永远**解不出；
    而旧判据只比「前缀」，于是把真文件当断链报 —— 假红（2026-09-29 实测：整改后
    仅剩的这一条正是此类）。末段除外 ⇒ 名为 `archive.md` 的文件不受影响。
    """
    parts = [p for p in target.replace(chr(92), "/").split("/") if p]
    return any(p in EXCLUDED_DIRS for p in parts[:-1])


def find_broken_targets(files: Sequence[Path], index: Dict[str, List[str]]) -> Tuple[List[Dict[str, object]], int]:
    """裸路径引用死链：扫 frontmatter 的 `relations.target:`（不是 [[...]]）。

    为什么必须单独扫：find_broken_links 只认 `[[...]]`，而 relations.target 用的是
    「entities/青豆 Aomame」这种**裸路径**形态 —— 2026-09-29 实测该面存在从未被门禁
    报过的失效引用（青豆-aomame / 天吾-tengo 指向已不存在的页），是「无人守的真断链」。

    返回 (失效列表, 被跳过条数)。跳过：URL、空值、占位形态 [[x]]（归 find_broken_links），
    以及 TARGET_SKIP_PREFIXES 前缀（解析面外目录，合法形态）。
    """
    bad: List[Dict[str, object]] = []
    skipped = 0
    for f in files:
        try:
            raw = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = FM_BLOCK_RE.match(raw)
        if not m:
            continue
        for tm in TARGET_RE.finditer(m.group(1)):
            t = tm.group(1).strip().strip(chr(34)).strip(chr(39)).strip()
            if not t or "://" in t or t.startswith("mailto:") or t.startswith("[["):
                skipped += 1
                continue
            if t.startswith(TARGET_SKIP_PREFIXES) or _has_excluded_component(t):
                skipped += 1
                continue
            base = t.rsplit("/", 1)[-1]
            if base.endswith(".md"):
                base = base[:-3]
            key = normalize(base)
            if key in index:
                continue
            bad.append({"src": str(f), "target": t, "key": key})
    return bad, skipped


STACKED_FM_RE = re.compile(r"(?m)^---$\n^---$")


def find_stacked_frontmatter(files: Sequence[Path]) -> List[Dict[str, object]]:
    """叠置 frontmatter = 文件头附近出现**连续两行顶格 `---`**（空壳块 + 真块）。

    为何算真问题：`FM_BLOCK_RE` 用非贪婪 `.*?` ⇒ 只吃**第一块**，第二块
    （常含 `relations`）永不进入检查面 ⇒ 死链 / 裸路径两条判据对该文件**全盲**。
    实证：`entities/Agent-架构三篇论文.md`、`entities/Agentic-Design-Patterns.md`
    （2026-10-14 修；10-13 那次「修 7 篇」只补了字段、没并块）。
    判据只认「连续两行」⇒ 正文里作水平线用的 `---` 不误报。
    """
    out: List[Dict[str, object]] = []
    for f in files:
        try:
            head = f.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            continue
        m = STACKED_FM_RE.search(head)
        if m:
            out.append({"src": str(f), "line": head[: m.start()].count("\n") + 1})
    return out
def count_drafts(files: Sequence[Path]) -> List[str]:
    """frontmatter 里 maturity: draft 的页面（信息级，不算 issue）。"""
    drafts: List[str] = []
    for f in files:
        try:
            head = f.read_text(encoding="utf-8", errors="replace")[:600]
        except OSError:
            continue
        if re.search(r"^maturity:\s*draft\s*$", head, re.MULTILINE):
            drafts.append(str(f))
    return drafts


def _mimir_home() -> Path:
    """与运行时同一真源；import 失败退回环境变量/约定路径（CI 可用）。

    注意：本机 HOME 语义是双的（agent 沙箱里 HOME 就是 mimir home），
    所以不能直接 $HOME/.mimiraether，会双嵌套。见 RS19 同族修复。
    """
    try:
        from mimir_constants import get_mimir_home  # type: ignore

        return Path(get_mimir_home())
    except Exception:
        env = os.environ.get("MIMIR_AETHER_HOME") or os.environ.get("MIMIR_HOME")
        if env:
            return Path(env)
        home = Path.home()
        return _os_home() / ".mimiraether"


def _rel(paths: Sequence[str], wiki: Path, limit: int) -> List[str]:
    out: List[str] = []
    for p in list(paths)[:limit]:
        try:
            out.append(str(Path(p).relative_to(wiki)))
        except ValueError:
            out.append(str(p))
    return out


def render_report(wiki: Path, files: Sequence[Path], resolve_count: int, dups, cross, broken,
                  skipped_ph: int, drafts, present, missing,
                  elapsed_s: float, list_limit: int,
                  broken_targets: Sequence[Dict[str, object]] = (), skipped_tg: int = 0,
                  stacked: Sequence[Dict[str, object]] = (),
                  outside_exempt: Sequence[Dict[str, object]] = (),
                  alias_resolved: Sequence[Dict[str, object]] = ()) -> Tuple[str, bool]:
    """返回 (报告文本, 是否有 issue)。报告首行是判定行 —— 它会被投递到飞书。"""
    ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    issues = bool(dups or broken or broken_targets or stacked)
    ph_note = (" · 例举占位符跳过 " + str(skipped_ph)) if skipped_ph else ""
    if skipped_tg:
        ph_note += " · 裸路径外域跳过 " + str(skipped_tg)
    if alias_resolved:
        _al_t = len({str(e.get("target", "")) for e in alias_resolved})
        ph_note += (" · 别名解析豁免 " + str(len(alias_resolved))
                    + " 条/" + str(_al_t) + " 个目标")
    if outside_exempt:
        _ex_t = len({str(e.get("target", "")) for e in outside_exempt})
        ph_note += (" · 解析面外豁免 " + str(len(outside_exempt))
                    + " 条/" + str(_ex_t) + " 个目标")
    head = "[Wiki 质量门禁] " + ("⚠ 有真问题" if issues else "✅ 无问题") + " · " + ts
    lines = [
        head,
        "扫描: " + ",".join(present) + " · " + str(len(files)) + " 篇 .md"
        + "（解析面 " + str(resolve_count) + " 篇）· 跳过代码块与行内代码" + ph_note
        + " · 用时 " + ("%.2f" % elapsed_s) + "s",
    ]
    if missing:
        lines.append("未覆盖层（目录不存在，不是零问题）: " + ",".join(missing))
    if broken:
        lines.append("① 死链 " + str(len(broken)) + " 条:")
        for b in broken[:list_limit]:
            src = _rel([str(b["src"])], wiki, 1)[0]
            lines.append("   - " + src + ":" + str(b["line"]) + " → " + str(b["raw"]))
        if len(broken) > list_limit:
            lines.append("   …余 " + str(len(broken) - list_limit) + " 条（全量见 JSON）")
    if broken_targets:
        lines.append("①b 裸路径引用失效 " + str(len(broken_targets)) + " 条（frontmatter relations.target）:")
        for b in broken_targets[:list_limit]:
            src_p = _rel([str(b["src"])], wiki, 1)[0]
            lines.append("   - " + src_p + " → target " + str(b["target"]))
        if len(broken_targets) > list_limit:
            lines.append("   …余 " + str(len(broken_targets) - list_limit) + " 条（全量见 JSON）")
    if dups:
        lines.append("② 同页重复 " + str(len(dups)) + " 组（同目录、归一化后同名；含分隔符位移变体）:")
        for key, paths in dups[:list_limit]:
            lines.append("   - " + key + " → " + ", ".join(_rel(paths, wiki, 4)))
        if len(dups) > list_limit:
            lines.append("   …余 " + str(len(dups) - list_limit) + " 组")
    if cross:
        lines.append("   （信息级）同名跨目录 " + str(len(cross)) + " 组，未计入问题")
    if drafts:
        lines.append("③ 成熟度 draft 待晋级 " + str(len(drafts)) + " 篇（信息级）")
    if stacked:
        lines.append("④ 叠置 frontmatter " + str(len(stacked))
                     + " 篇（连续两行 --- ⇒ 第二块对检查面全盲）:")
        for s in stacked[:list_limit]:
            lines.append("   - " + _rel([str(s["src"])], wiki, 1)[0] + ":" + str(s["line"]))
        if len(stacked) > list_limit:
            lines.append("   …余 " + str(len(stacked) - list_limit) + " 篇")
    lines.append("判定真源: repo scripts/wiki_quality_report.py（零 LLM）")
    return "\n".join(lines), issues


def _write_issues_marker(out: Path, broken, broken_targets, dups, stacked,
                         outside_exempt) -> None:
    """写机读问题计数 sidecar：`<json>.issues`。

    为什么需要它（P0-1 · 2026-11-07）：
        cron 台账只有 last_status=ok/failed，而壳刻意让 rc=0（有无 issue 都算跑完）
        ⇒ 「跑完且干净」与「跑完但有 46 条死链」在台账里**完全同形**。
        实测代价：我为此白查了一轮「为什么全 ok 但盘上有问题」。

    格式（逐字、机读、可用 cut -d= -f2 取）：
        ISSUES=<总问题数>   ← 只数**真问题**（豁免不计，否则又把噪声算回来）
        BROKEN=<真死链数>
        EXEMPT=<解析面外豁免数>
        TS=<时间戳>

    边界：写失败不静默吞——抛给调用方的 OSError 兜底（该 try 块已有告警）。
    """
    issues_total = len(broken) + len(broken_targets) + len(dups) + len(stacked)
    marker = out.parent / (out.name + ".issues")
    lines = [
        "ISSUES=" + str(issues_total),
        "BROKEN=" + str(len(broken)),
        "EXEMPT=" + str(len(outside_exempt)),
        "TS=" + _dt.datetime.now().isoformat(timespec="seconds"),
    ]
    marker.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Wiki 质量门禁报告层（零 LLM）")
    ap.add_argument("--wiki", default=None, help="wiki 根（默认 env WIKI_DIR 或 <os home>/wiki）")
    ap.add_argument("--paths", default="", help="逗号分隔的层名，覆盖默认策展层")
    ap.add_argument("--json", default="", help="机器可读结果落点（默认 data/ops/wiki_quality_last.json）")
    ap.add_argument("--list-limit", type=int, default=8)
    ap.add_argument("--strict", action="store_true", help="有 issue 时返回 1")
    ap.add_argument("--append-log", action="store_true", help="额外在 wiki/log.md 追加一行（默认不写）")
    args = ap.parse_args(argv)

    t0 = _dt.datetime.now()
    wiki = Path(args.wiki) if args.wiki else default_wiki()
    layers = tuple(x.strip() for x in args.paths.split(",") if x.strip()) or DEFAULT_LAYERS

    if not wiki.is_dir():
        print("[Wiki 质量门禁] ❌ 无法运行: wiki 目录不存在 " + str(wiki))
        return 2

    present, missing = _layer_summary(wiki, layers)
    files = _iter_md(wiki, layers)
    if not files:
        _dirs = ",".join(present) or "(无)"
        print("[Wiki 质量门禁] ❌ 无法运行: 策展层扫到 0 篇 .md（目录=" + _dirs
              + "）—— 这是仪表故障，不是「零问题」")
        return 2

    resolve_files = _iter_all_md(wiki)
    if not resolve_files:
        print("[Wiki 质量门禁] ❌ 无法运行: wiki 下扫不到任何 .md（解析面为空）")
        return 2

    index = build_index(resolve_files)
    # 第三索引面：含排除目录 —— 只用于判「目标真的不存在吗」，判完即拆分
    all_md = _iter_all_md_any(wiki)
    ext_index = build_index(all_md)
    dups, cross = find_duplicates(files, wiki)
    broken, skipped_ph = find_broken_links(files, index)
    # 别名豁免：[[别名]] 在 wiki 应用里可解析（2026-11-14 会议终裁 F1；播报不静默）
    # 别名索引建在**最宽存在面**（全库 .md，含 discussions/raw，只跳 .git）：
    #   「目标存在吗」与「该不该扫」是两个问题（与本文件 _iter_all_md_any 的纪律同源），
    #   别名解析属前者 ⇒ 与解析面外豁免同一面，避免「别名写在 discussions 卡里就失效」。
    alias_index = build_alias_index(all_md)
    broken, alias_resolved = partition_alias_resolved(broken, alias_index)
    # 裸名豁免：全库能找到就不是死链（播报在 render_report，不许静默）
    broken, outside_exempt = partition_outside_surface(broken, ext_index)
    broken_targets, skipped_tg = find_broken_targets(files, index)
    drafts = count_drafts(files)
    stacked = find_stacked_frontmatter(files)
    elapsed = (_dt.datetime.now() - t0).total_seconds()

    text, issues = render_report(wiki, files, len(resolve_files), dups, cross, broken, skipped_ph,
                                 drafts, present, missing, elapsed, args.list_limit,
                                 broken_targets, skipped_tg, stacked, outside_exempt,
                                 alias_resolved)
    print(text)

    if args.append_log:
        try:
            log = wiki / "log.md"
            with open(log, "a", encoding="utf-8") as fh:
                fh.write("- " + _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " — " + text.split("\n")[0] + "\n")
        except OSError as exc:
            print("(警告: log.md 追加失败 " + str(exc) + ")")

    out = Path(args.json) if args.json else (_mimir_home() / "data" / "ops" / "wiki_quality_last.json")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "ts": _dt.datetime.now().isoformat(timespec="seconds"),
            "wiki": str(wiki),
            "layers_present": present,
            "layers_missing": missing,
            "files_scanned": len(files),
            "broken_count": len(broken),
            "duplicate_groups": len(dups),
            "cross_dir_same_name": len(cross),
            "resolve_files": len(resolve_files),
            "placeholder_skipped": skipped_ph,
            "broken_targets_count": len(broken_targets),
            "target_skipped": skipped_tg,
            "draft_count": len(drafts),
            "stacked_frontmatter_count": len(stacked),
            "alias_resolved_count": len(alias_resolved),
            "alias_resolved": alias_resolved[:200],
            "alias_index_size": len(alias_index),
            "outside_exempt_count": len(outside_exempt),
            "outside_exempt_targets": sorted({str(e.get("target", "")) for e in outside_exempt}),
            "outside_exempt": outside_exempt[:200],
            "broken": broken[:200],
            "broken_targets": broken_targets[:200],
            "stacked_frontmatter": stacked[:200],
            "duplicates": [{"key": k, "paths": v} for k, v in dups[:50]],
            "elapsed_s": round(elapsed, 3),
            "exit_code": 1 if (issues and args.strict) else 0,
        }
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, out)
        _write_issues_marker(out, broken, broken_targets, dups, stacked, outside_exempt)
    except OSError as exc:
        print("(警告: JSON 落点失败 " + str(exc) + ")")

    if issues and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
