#!/usr/bin/env python3
"""p4b_fm_migrate.py — P4B 织网面 frontmatter 归一（type → 13 受控词）迁移器（dry-run / 受控 apply）。

口径：
  · 词表与映射真源 = ~/.hermes/scripts/wiki_vocab.json（与量具同源，本器不另写一套）
  · 判定：type∈vocab ⇒ keep；type∈mapping ⇒ remap；type 空 ⇒ 按域/标题判定补 type（有 fm 补行，无 fm 补块）
  · 只动 frontmatter 块内 type 行；正文（fm 闭 `---` 之后全文，量具 kba.parse_card 口径）逐件前后 sha256 比对，
    任一变更即整批中止（先内存校验，全过才落盘）
用法：
  p4b_fm_migrate.py --root ~/wiki --domain concepts [--apply] [--csv out.csv] [--sample 20 --seed 20261208]
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import os
import random
import re

def _shared_scripts_dir():
    """定位共享量具目录：优先 MIMIR_REAL_HOME，其次 /home/<USER>，最后 expanduser("~")。
    理由：本仓子进程可能带 HOME=~/.mimiraether（非登录 HOME），单用 expanduser 会走偏。"""
    cands = []
    if os.environ.get("MIMIR_REAL_HOME"):
        cands.append(os.environ["MIMIR_REAL_HOME"])
    if os.environ.get("USER"):
        cands.append(os.path.join(os.sep + "home", os.environ["USER"]))
    cands.append(os.path.expanduser("~"))
    for h in cands:
        d = os.path.join(h, ".hermes", "scripts")
        if os.path.isfile(os.path.join(d, "kb_frontmatter_audit.py")):
            return d
    raise SystemExit("找不到共享量具目录（试过：%s）" % ", ".join(cands))


_SCRIPTS = _shared_scripts_dir()
KBA = os.path.join(_SCRIPTS, "kb_frontmatter_audit.py")
VOCAB = os.path.join(_SCRIPTS, "wiki_vocab.json")


def load_kba():
    spec = importlib.util.spec_from_file_location("kba", KBA)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


INDEXISH = re.compile(r"(README|readme|index|索引|总览|MOC|quickstart|学习说明|已迁移)")


def guess_type(rel):
    """缺 type 时的判定（判法逐件写回执）：域名默认 + 导航类按标题。"""
    top = rel.split("/")[0]
    name = rel.rsplit("/", 1)[-1]
    if INDEXISH.search(name):
        return "index", "标题为导航/说明类（README/index/索引/总览/已迁移）→ index"
    if top == "reports":
        return "report", "reports 域报告/回执件 → report"
    if top == "concepts":
        return "report", "concepts 域统计台账件（cron 使用统计）→ report（台账子类）"
    if top == "learning":
        return "note", "learning 域课程/学习笔记/草案 → note（主题散件）"
    if top == "liuge":
        return "note", "liuge 域原话/散文/对话存档 → note（含 观点/感悟/原话/档案/素材）"
    return "note", "无域规则命中 → note（保守散件）"


def decide(rel, card, mapping, words):
    t = card["type"]
    if t in words:
        return t, "keep", ""
    if t in mapping:
        return mapping[t], "remap", "映射表 %s → %s" % (t, mapping[t])
    if not t:
        new, why = guess_type(rel)
        return new, ("add_type" if card["fm"] else "add_fm"), "缺 type（%s）" % why
    return t, "keep", "UNMAPPED（本轮不动，回执列未取到）"


def apply_edit(text, action, new_type):
    """按 fm 块 span 局部替换：只改 type 行/补块，其余字节原样。"""
    if action == "add_fm":
        if text.startswith("---"):
            raise RuntimeError("add_fm 但文本以 --- 开头（未闭合 fm），拒改")
        return "---\ntype: %s\n---\n" % new_type + text
    m = re.match(r"(?s)^---\n(.*?)\n---\n?(.*)$", text)
    if not m:
        raise RuntimeError("无闭合 fm，不能 %s" % action)
    fmb = m.group(1)
    lines = fmb.split("\n")
    if action == "remap":
        hit = False
        for i, l in enumerate(lines):
            if re.match(r"^type\s*:", l):
                lines[i] = "type: " + new_type
                hit = True
                break
        if not hit:
            raise RuntimeError("remap 但块内无 type 行")
    elif action == "add_type":
        lines.insert(0, "type: " + new_type)
    else:
        raise RuntimeError("未知 action " + action)
    return text[: m.start(1)] + "\n".join(lines) + text[m.end(1):]


def body_sha(kba, text, root):
    return hashlib.sha256(kba.parse_card(text, root)["body"].encode("utf-8")).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--domain", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--csv")
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    kba = load_kba()
    words, mapping, _sv = kba.load_vocab(VOCAB)
    root = a.root.rstrip("/")
    rels = [r for r in kba.enumerate_md(root) if r.split("/")[0] == a.domain]

    rows, plans = [], []
    for rel in rels:
        path = os.path.join(root, rel)
        text = open(path, encoding="utf-8").read()
        card = kba.parse_card(text, root)
        new, action, why = decide(rel, card, mapping, words)
        rows.append({"rel": rel, "old_type": card["type"], "new_type": new,
                     "action": action, "reason": why, "status": card["status"]})
        if action != "keep":
            new_text = apply_edit(text, action, new)
            if kba.parse_card(new_text, root)["body"] != card["body"]:
                raise SystemExit("ABORT 正文变更：%s" % rel)
            if body_sha(kba, new_text, root) != body_sha(kba, text, root):
                raise SystemExit("ABORT 正文 sha 变更：%s" % rel)
            if kba.parse_card(new_text, root)["type"] != new:
                raise SystemExit("ABORT 首行 type 归位失败：%s" % rel)
            plans.append((rel, path, new_text))

    counts = {}
    for r in rows:
        counts[r["action"]] = counts.get(r["action"], 0) + 1
    print("domain=%s total=%d %s" % (a.domain, len(rows), json.dumps(counts, ensure_ascii=False)))

    if a.csv:
        with open(a.csv, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["rel", "old_type", "new_type", "action", "reason", "status"])
            w.writeheader()
            for r in rows:
                if r["action"] != "keep" or r["reason"]:
                    w.writerow(r)
        print("csv=%s rows=%d" % (a.csv, sum(1 for r in rows if r["action"] != "keep" or r["reason"])))

    if a.sample:
        changed = sorted(r["rel"] for r in rows if r["action"] != "keep")
        rnd = random.Random(a.seed)
        pick = rnd.sample(changed, min(a.sample, len(changed)))
        idx = {r["rel"]: r for r in rows}
        print("--- sample seed=%d n=%d ---" % (a.seed, len(pick)))
        for rel in pick:
            r = idx[rel]
            head = open(os.path.join(root, rel), encoding="utf-8").read().split("\n")
            title = next((l.strip() for l in head if l.strip().startswith("#")), "")
            print("%s | %s→%s | %s | %s" % (rel, r["old_type"] or "(空)", r["new_type"], r["reason"], title[:60]))

    if a.apply:
        for rel, path, new_text in plans:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(new_text)
        print("APPLIED files=%d" % len(plans))


if __name__ == "__main__":
    main()
