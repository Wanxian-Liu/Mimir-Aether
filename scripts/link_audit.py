#!/usr/bin/env python3
"""知识库链接审计器 —— 悬空双链三类分离（可复跑·机器可核）

背景（刘哥 2026-10-08）：公共知识库被 Obsidian 连在一起后，出现一片**灰色节点**
= 未解析链接（`[[…]]` 指向不存在的文件）。要分清三类，处置方式完全不同：

  · **示例**  ：文档里讲语法时写的 `[[wikilink]]`/`[[xxx]]` —— 用反引号包住即不再成链（改文档）
  · **路径式**：`[[concepts/01-overview.md]]` 这类带路径/扩展名的指向 —— 修指向
  · **真断链**：其余（目标文件确实不存在）—— 建目标文件 或 改指向

用法：
    python3 link_audit.py            # 打印汇总
    python3 link_audit.py --write    # 同时落盘 reports/link-audit.md
"""
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path.home() / "wiki"
OUT = ROOT / "reports/link-audit.md"
SKIP_DIRS = {".git", ".obsidian", "archive", "node_modules", "_attachments"}
PLACEHOLDER = {"wikilink", "关联", "xxx", "...", ":space:", "file", "链接", "tts:...",
               "audio_as_voice", "reply_to_current", "evolution-engine", "id", "name", "target",
               "双链", "link", "标题", "slug", "路径"}
RE_LINK = re.compile(r"\[\[([^\]\|#]{1,90})")
RE_PATHISH = re.compile(r"[/\\]|\.md$|\.py$|\.json$|\.txt$")
RE_INLINE_CODE = re.compile(r"`[^`]*`")   # 行内代码跨度
RE_CODEISH = re.compile(r"[,;\"'=\[\](){}<>|]|^\d|\s\d")   # 代码痕迹（Python 嵌套列表/JSON/引号串）


def main():
    write = "--write" in sys.argv
    mds = [p for p in ROOT.rglob("*.md") if not (set(p.parts) & SKIP_DIRS)]
    index = set()
    for p in mds:
        index.add(p.stem)
        index.add(p.name)
        index.add(str(p.relative_to(ROOT)).removesuffix(".md"))

    buckets = defaultdict(Counter)          # 类别 -> {目标: 次数}
    where = defaultdict(lambda: defaultdict(list))   # 类别 -> 目标 -> [文件#行]
    infence = Counter()
    total = 0
    for p in mds:
        lines = p.read_text(encoding="utf-8", errors="ignore").split("\n")
        fenced = False
        for i, l in enumerate(lines, 1):
            if l.lstrip().startswith("```"):
                fenced = not fenced
                continue
            # Obsidian 不解析行内代码里的 [[...]]——必须剔除，否则把"已规范引用"误判为灰点
            clean = RE_INLINE_CODE.sub(" ", l)
            for m in RE_LINK.finditer(clean):
                tgt = m.group(1).strip()
                if not tgt:
                    continue
                total += 1
                if tgt in index or Path(tgt).stem in index:
                    continue                     # 已解析，跳过
                if RE_CODEISH.search(tgt) or len(tgt) < 2:
                    k = "代码痕迹"
                elif tgt in PLACEHOLDER:
                    k = "示例(占位词)"
                elif RE_PATHISH.search(tgt):
                    k = "路径式"
                else:
                    k = "真断链"
                buckets[k][tgt] += 1
                if len(where[k][tgt]) < 3:
                    where[k][tgt].append(f"{p.relative_to(ROOT)}#{i}")
                if fenced:
                    infence[tgt] += 1

    print("=" * 64)
    print(f"扫描 md {len(mds)} 个 · 总双链引用 {total}")
    for k in ("真断链", "路径式", "示例(占位词)", "代码痕迹"):
        print(f"  {k:<12} 唯一 {len(buckets[k]):>4} · 引用 {sum(buckets[k].values()):>4}")
    print(f"  其中出现在代码块内（示例可能性高）= {sum(infence.values())}")
    print("=" * 64)
    for k in ("真断链", "路径式", "示例(占位词)"):
        print(f"\n## {k} top 12")
        for t, c in buckets[k].most_common(12):
            print(f"   {c:>3}x  {t[:60]:<60} {where[k][t][0][:52]}")

    if not write:
        print("\n（未落盘；加 --write 生成报告）")
        return
    lines = [f"# 知识库链接审计（悬空双链三类）\n",
             f"> 由 `~/src/MimirAether/scripts/link_audit.py --write` 派生，禁手工维护。\n",
             f"> 扫描 md {len(mds)} 个 · 总引用 {total} · 代码块内引用 {sum(infence.values())}\n"]
    for k in ("真断链", "路径式", "示例(占位词)"):
        lines.append(f"\n## {k}（唯一 {len(buckets[k])} · 引用 {sum(buckets[k].values())}）\n")
        lines.append("| 次数 | 目标 | 出现处 |\n|:-:|---|---|")
        for t, c in buckets[k].most_common(200):
            lines.append(f"| {c} | `{t}` | {where[k][t][0]} |")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n✅ 已落盘 {OUT}")


if __name__ == "__main__":
    main()
