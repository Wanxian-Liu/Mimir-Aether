#!/usr/bin/env python3
"""
O2 工单 · 实体卡候选双链抽取器
- 扫描 ~/wiki/entities/*.md
- 对每张卡 content，匹配其他 78 张卡的短名/别名
- 输出 reports/2026-09-12-o2-candidate-links.md
- 不入主链，一次性工具
"""

import os
import re
import json
from pathlib import Path
from collections import defaultdict

ENT_DIR = Path(os.path.expanduser("~/wiki/entities"))
OUT_REPORT = Path(os.path.expanduser("~/wiki/reports/2026-09-12-o2-candidate-links.md"))
OUT_JSON = Path(os.path.expanduser("~/wiki/reports/2026-09-12-o2-candidate-links.json"))

def card_short_names(filename_stem: str) -> list[str]:
    """从文件名作别名池：原名 + 拆 '-'/'_'/'·'/'空格' 的首段 + 中文段"""
    names = {filename_stem}
    # 拆 - 后取前段
    if "-" in filename_stem:
        names.add(filename_stem.split("-")[0].strip())
        names.add(filename_stem.split("-")[-1].strip())
    if "_" in filename_stem:
        for p in filename_stem.split("_"):
            if len(p) >= 2:
                names.add(p.strip())
    # 拆空格
    if " " in filename_stem:
        for p in filename_stem.split(" "):
            if len(p) >= 2:
                names.add(p.strip())
    # 拆·
    if "·" in filename_stem:
        for p in filename_stem.split("·"):
            if len(p) >= 2:
                names.add(p.strip())
    # 拆括号
    name_clean = re.sub(r"[（(].*?[)）]", "", filename_stem).strip()
    if name_clean and name_clean != filename_stem:
        names.add(name_clean)
    # 只保留 ≥2 字符且不是数字
    return [n for n in names if len(n) >= 2 and not n.isdigit()]

def main():
    EXCLUDE = {"index.md", "WV索引.md"}  # 索引卡，非实体
    files = sorted(f for f in ENT_DIR.glob("*.md") if f.name not in EXCLUDE)
    print(f"扫描 {len(files)} 张实体卡（已排除 index.md / WV索引.md）")
    
    # 建索引: short_name → [(card_stem, full_path)]
    name_index = defaultdict(list)
    for f in files:
        stem = f.stem
        for alias in card_short_names(stem):
            name_index[alias].append((stem, str(f)))
    
    # 去重同名
    print(f"别名索引条目: {len(name_index)}（含多对一）")
    
    # 抽候选
    candidates = []  # [(source, target, count, lines)]
    for src_f in files:
        src_stem = src_f.stem
        src_content = src_f.read_text(encoding="utf-8")
        # 已有的 [[]] 跳过不重复
        existing = set(re.findall(r"\[\[([^\]]+)\]\]", src_content))
        # 扫所有别名
        target_counter = defaultdict(list)  # target_stem → [(line_no, line_text)]
        for alias, targets in name_index.items():
            # 别名不能等于源
            for tgt_stem, tgt_path in targets:
                if tgt_stem == src_stem:
                    continue
                # 别名是 tgt_stem 的别名之一才认
                if src_stem == tgt_stem:
                    continue
                # 文本搜索（行级）
                for line_no, line in enumerate(src_content.splitlines(), 1):
                    if alias in line:
                        target_counter[tgt_stem].append((line_no, line.strip()))
        # 输出候选
        for tgt_stem, hits in target_counter.items():
            if tgt_stem in existing:
                continue  # 已有 [[]] 的不再重复建议
            candidates.append({
                "source": src_stem,
                "target": tgt_stem,
                "count": len(hits),
                "lines": hits[:5],  # 最多 5 条样本
            })
    
    print(f"候选双链数: {len(candidates)}")
    
    # 落盘 JSON（结构化）
    OUT_JSON.write_text(json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8")
    
    # 落盘 Markdown（人读）
    lines = ["# O2 工单 · 候选双链清单（2026-09-12 · 自动抽）", ""]
    lines.append(f"**总候选数**: {len(candidates)}")
    lines.append(f"**总源卡数**: {len(files)}")
    lines.append(f"**生成方式**: `python3 scripts/o2-extract-candidates.py`")
    lines.append("")
    lines.append("> 候选 = 在源卡 content 中匹配到目标卡短名/别名。下一步人工校语义方向（mentor_of / student_of / author_of 等）。")
    lines.append("")
    
    # 按 source 分组
    by_source = defaultdict(list)
    for c in candidates:
        by_source[c["source"]].append(c)
    
    for src in sorted(by_source.keys()):
        items = by_source[src]
        lines.append(f"## {src}（{len(items)} 候选）")
        for c in sorted(items, key=lambda x: -x["count"]):
            lines.append(f"- → `[[{c['target']}]]` × {c['count']} · 样本: " + " / ".join(
                f"L{h[0]}:{h[1][:60]}" for h in c["lines"][:2]
            ))
        lines.append("")
    
    OUT_REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"已落盘: {OUT_REPORT}")
    print(f"已落盘: {OUT_JSON}")

if __name__ == "__main__":
    main()
