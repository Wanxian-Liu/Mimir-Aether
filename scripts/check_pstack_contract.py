#!/usr/bin/env python3
"""pstack 可跑判据（2026-12-24 · AGENTS 11.3/11.4）。

R1 修复件先复现：件内 `件型: 修复` 或标题含 修复/fix ⇒ 必须带 `复现:` 字段。
R2 数字七问：件内 `数字结论:` 行 ⇒ 必须带 `数字判定:`（四态之一）+ `七问:` 段（>=3 答）；
   inconclusive 时必须写 `限制项:`。

用法: check_pstack_contract.py <回执文件>   rc=0 过 / rc=1 拦 / rc=2 参数错
      check_pstack_contract.py --selftest
"""
import os
import re
import sys

FOUR = ("faster", "slower", "no measurable difference", "inconclusive")


def check(path):
    try:
        t = open(path, encoding="utf-8", errors="ignore").read()
    except OSError as e:
        return 2, ["READ-ERROR: %s" % e]
    errs = []
    first = t.split("\n", 1)[0]
    is_fix = bool(re.search(r'^件型[:：]\s*修复', t, re.M)) or bool(re.search(r'修复|fix', first, re.I))
    if is_fix and not re.search(r'^复现[:：]\s*\S', t, re.M):
        errs.append("R1-FAIL: 修复类件缺 复现 字段（先复现再修）")
    if re.search(r'^数字结论[:：]', t, re.M):
        m = re.search(r'^数字判定[:：]\s*(.+)$', t, re.M)
        if not m:
            errs.append("R2-FAIL: 数字结论缺 数字判定")
        else:
            v = m.group(1).strip().lower()
            if not any(v.startswith(x) for x in FOUR):
                errs.append("R2-FAIL: 数字判定非四态: %r" % m.group(1)[:60])
            if v.startswith("inconclusive") and not re.search(r'限制项?[:：]\s*\S', t):
                errs.append("R2-FAIL: inconclusive 未写限制项")
        m7 = re.search(r'^七问[:：](.*)', t, re.M | re.S)
        seg = None
        if m7:
            body = re.split(r'^(?:状态|重跑命令|复算数字|冒烟档位|结论|边界|件型|复现|数字结论|数字判定|限制项)[:：]', m7.group(1), flags=re.M)[0]
            seg = len(re.findall(r'^[\s\-*]*\d[.、)]', body, re.M)) >= 3
        if not seg:
            errs.append("R2-FAIL: 缺 七问 段或答数 <3")
    return (0 if not errs else 1), errs


def selftest():
    import tempfile
    cases = [
        ("ok-plain", "# 普通件\n状态: 已完成\n", 0),
        ("ok-fix", "# 修复 X\n件型: 修复\n复现: pytest tests/test_x.py -k repro => 2 failed before fix\n", 0),
        ("bad-fix", "# 修复 Y\n状态: 已完成\n", 1),
        ("ok-num", "# 方案\n数字结论: 删 100 行\n数字判定: no measurable difference\n七问:\n1. a\n2. b\n3. c\n", 0),
        ("bad-num-state", "# 方案\n数字结论: 快了 30%\n数字判定: 好很多\n七问:\n1. a\n2. b\n3. c\n", 1),
        ("bad-inconclusive", "# 方案\n数字结论: 快了 30%\n数字判定: inconclusive\n七问:\n1. a\n2. b\n3. c\n", 1),
    ]
    bad = 0
    with tempfile.TemporaryDirectory() as d:
        for name, body, want in cases:
            p = os.path.join(d, name + ".md")
            open(p, "w", encoding="utf-8").write(body)
            rc, errs = check(p)
            if rc != want:
                bad += 1
                print("SELFTEST-FAIL", name, "want", want, "got", rc, errs)
    print("selftest cases=%d bad=%d" % (len(cases), bad))
    return 0 if bad == 0 else 1


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "--selftest":
        return selftest()
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    rc, errs = check(sys.argv[1])
    for e in errs:
        print(e)
    print("rc=%d" % rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())
