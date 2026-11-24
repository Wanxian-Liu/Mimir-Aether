#!/usr/bin/env python3
"""机械产数器 · 加权加和复算（T106 处①）

来历：`docs/phase0/iq-scoring-rubric.md` 的主观 10 维加权分长期是**手算**字符串，
2026-08-15 已实证手算错 0.1（原写 5.72，真值 5.62）。本器把「加权表达式」变成
**可复跑的产数命令**：解析 doc 里的 `a×b + c×d + …` 项对，独立重算加和，
与同段落声明的结果对拍，输出逐块读数与差值。

口径（写死，勿改）：
- 项对识别：`<数字>×<数字>`（也接受 `*`）——只认显式乘号，不做语义猜测。
- 声明值识别：该表达式行**及其后 5 行**内（遇标题/新项对块即停），`= **X**` / `-> **X**` / `= X` 形式。
- 差值判据：|重算 - 声明| <= 1e-9 ⇒ 该块 PASS。
- 权重完整性：块内权重（每项第二个因子）之和须 = 1.00 +- 1e-9（加权口径自检）。
- 反向自证：**找不到任何表达式块 ⇒ rc=2**（探针失效不得读成「全对」）。
- 未声明值的块 ⇒ 计入 UNANCHORED，rc=1（无锚即不合格，不静默放行）。

用法：
  iq_weight_recompute.py <file.md> [--json]
  iq_weight_recompute.py --selftest        # 正负控两向

rc: 0 全块对拍通过且权重和=1 · 1 有对拍不符/无锚块 · 2 无块可算或文件不可读
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

TOL = Decimal("1e-9")
MIN_TERMS = 5  # 10 维加权式 = 10 项；<5 项是算式片段（差值/修正扰动），不是加权式 ⇒ 跳过并列名
TERM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[×*]\s*(\d+(?:\.\d+)?)")
DECL_RE = re.compile(r"(?:=|→|≈)\s*\**\s*(\d+(?:\.\d+)?)\s*\**")
MECHANICAL = "机械产数器"


def _declared_in_window(lines, idx):
    """在表达式行及其后 5 行内找声明值；遇标题或新的项对块即停（不跨块借值）。"""
    for j in range(idx, min(idx + 6, len(lines))):
        seg = lines[j]
        if j > idx and (seg.lstrip().startswith("#") or len(TERM_RE.findall(seg)) >= 2):
            return None
        for m in DECL_RE.finditer(seg):
            if j == idx and any(
                t.start() <= m.start(1) < t.end() for t in TERM_RE.finditer(seg)
            ):
                continue
            return Decimal(m.group(1))
    return None


def scan(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    blocks = []
    skipped = []
    for i, line in enumerate(lines):
        terms = TERM_RE.findall(line)
        if len(terms) < 2:
            continue
        if len(terms) < MIN_TERMS:
            skipped.append({"line": i + 1, "terms": len(terms), "text": line.strip()[:120]})
            continue
        products = [Decimal(a) * Decimal(b) for a, b in terms]
        total = sum(products, Decimal(0))
        wsum = sum((Decimal(b) for _, b in terms), Decimal(0))
        declared = _declared_in_window(lines, i)
        diff = None if declared is None else (total - declared)
        blocks.append({
            "line": i + 1,
            "terms": len(terms),
            "recomputed": str(total.normalize()),
            "declared": None if declared is None else str(declared),
            "diff": None if diff is None else str(diff),
            "weight_sum": str(wsum.normalize()),
            "weight_ok": abs(wsum - Decimal("1")) <= TOL,
            "pass": bool(diff is not None and abs(diff) <= TOL and abs(wsum - Decimal("1")) <= TOL),
        })
    return {"file": str(path), "blocks": blocks, "skipped": skipped}


def report(res, as_json):
    blocks = res["blocks"]
    if not blocks:
        print(f"{MECHANICAL}: FAIL reason=no_expression_block file={res['file']}")
        return 2
    passed = sum(1 for b in blocks if b["pass"])
    unanchored = sum(1 for b in blocks if b["declared"] is None)
    bad = len(blocks) - passed
    skipped = res.get("skipped", [])
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        for b in blocks:
            tag = "PASS" if b["pass"] else ("UNANCHORED" if b["declared"] is None else "FAIL")
            print(
                f"L{b['line']:<5} terms={b['terms']:<2} recomputed={b['recomputed']:<8} "
                f"declared={b['declared'] or '-':<8} diff={b['diff'] or '-':<10} "
                f"wsum={b['weight_sum']:<6} {tag}"
            )
    maxdiff = max(
        (abs(Decimal(b["diff"])) for b in blocks if b["diff"] is not None), default=Decimal(0)
    )
    print(
        f"{MECHANICAL}: BLOCKS={len(blocks)} PASS={passed} FAIL={bad} "
        f"UNANCHORED={unanchored} MAXABS_DIFF={maxdiff} "
        f"WEIGHT_SUM_OK={sum(1 for b in blocks if b['weight_ok'])}/{len(blocks)} "
        f"SKIPPED={len(skipped)}"
    )
    for s in skipped:
        print(f"  SKIP L{s['line']} terms={s['terms']} (算式片段，非加权式): {s['text']}")
    return 0 if bad == 0 else 1


def selftest():
    """正负控：① 正确表达式 ⇒ rc=0 · ② 篡改声明值 ⇒ rc=1 · ③ 无块 ⇒ rc=2"""
    body = (
        "**加权：** `5.0×0.15 + 4.8×0.10 + 5.5×0.10 + 6.0×0.10 + 6.0×0.10 + 6.0×0.10 + "
        "8.0×0.10 + 4.5×0.10 + 4.2×0.05 + 5.8×0.10`\n|= **%s**\n"
    )
    cases = []
    with tempfile.TemporaryDirectory() as d:
        for name, decl, expect in (("pos", "5.62", 0), ("neg", "5.72", 1)):
            p = Path(d) / f"{name}.md"
            p.write_text(body % decl, encoding="utf-8")
            rc = report(scan(p), as_json=False)
            cases.append((name, rc, expect, rc == expect))
        p = Path(d) / "empty.md"
        p.write_text("no expression here\n", encoding="utf-8")
        rc = report(scan(p), as_json=False)
        cases.append(("empty", rc, 2, rc == 2))
    good = sum(1 for c in cases if c[3])
    for name, rc, expect, c in cases:
        print(f"SELFTEST {name}: rc={rc} expect={expect} {'OK' if c else 'BROKEN'}")
    print(f"SELFTEST_SUMMARY {good}/{len(cases)}")
    return 0 if good == len(cases) else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.file:
        ap.error("need <file.md> or --selftest")
    p = Path(a.file)
    if not p.is_file():
        print(f"{MECHANICAL}: FAIL reason=unreadable path={p}")
        return 2
    return report(scan(p), a.json)


if __name__ == "__main__":
    sys.exit(main())
