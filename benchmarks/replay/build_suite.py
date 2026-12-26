"""回放套件构建器（阶段 3b）——只读轨迹，零模型调用、零 token。

取法（确定性，重跑指纹必须一致）:
 1. 扫 --traj-root（默认 ~/.mimiraether/data/trajectories）下 */*.jsonl。
 2. 候选过滤：session_start.task_name 非空且 >=20 字符、session_end.exit_reason ==
    "natural"、session_end.total_steps >= 1、至少 1 次工具调用。
 3. 按 session_end.total_steps 分层：short <=20 -> 40 条；mid 21-60 -> 45 条；
    long >60 -> 45 条（合计 130 = 方案卡 §四 R4 规划值）。
 4. 候选排序键 = sha256(prompt + "\n" + context_digest)（确定性，与扫描顺序无关）；
    去重键 = sha256(归一化 prompt + "|" + trigger_source + "|" + tier)。
 5. PII/凭据扫描（sk-... / ghp_... / AKIA... / 邮箱 / 手机号 / 私钥头 / credential=...）
    命中即丢，命中数入 meta（终稿命中必须为 0）。
 6. 输出 benchmarks/replay/suite_v1.json：文件头（fingerprint/counts）+ items 五字段：
    prompt / context / tool_surface / assertions / trace_id。

断言不是「语义正确」：每条是 {id, kind, field, op, value}，3c 回放器逐条机检。

用法（解释器 = 仓内 .venv 的 python3）:
  <repo>/.venv python3 benchmarks/replay/build_suite.py
  <repo>/.venv python3 benchmarks/replay/build_suite.py --check
  <repo>/.venv python3 benchmarks/replay/build_suite.py --selftest
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

DEFAULT_TRAJ_ROOT = Path(os.path.expanduser("~/.mimiraether/data/trajectories"))
DEFAULT_OUT = Path(__file__).resolve().parent / "suite_v1.json"

TIER_QUOTA = {"short": 40, "mid": 45, "long": 45}
TIER_BOUNDS = {"short": (1, 20), "mid": (21, 60), "long": (61, 10 ** 9)}
WRITE_TOOLS = {"write_file", "patch", "edit", "create_file"}
SCHEMA_VERSION = "replay-suite/3b-v1"

_PII_PATTERNS = [
    ("openai_like_key", re.compile(r"sk-[A-Za-z0-9]{16,}")),
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private_key_block", re.compile(r"BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("mobile_cn", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("credential_assign", re.compile(
        r"(?i)(?:api[_-]?key|password|passwd|secret|access[_-]?token)\s*[:=]\s*[\"\']?[A-Za-z0-9_\-]{12,}")),
]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def norm_prompt(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def scan_pii(text: str) -> list:
    hits = []
    for name, pat in _PII_PATTERNS:
        if pat.search(text or ""):
            hits.append(name)
    return hits


def tier_of(steps: int):
    for tier, (lo, hi) in TIER_BOUNDS.items():
        if lo <= steps <= hi:
            return tier
    return None


def parse_trace(path: Path):
    """读一条轨迹（只读）：返回候选记录 dict 或 None。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if '"session_end"' not in text:
        return None
    start = end = None
    tool_counts = Counter()
    n_calls = 0
    write_paths = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        typ = obj.get("type")
        if typ == "session_start":
            start = obj
        elif typ == "session_end":
            end = obj
        elif typ == "tool_call":
            n_calls += 1
            name = str(obj.get("tool_name") or "?")
            tool_counts[name] += 1
            if name in WRITE_TOOLS and len(write_paths) < 3:
                raw = obj.get("arguments") or {}
                args_text = raw.get("raw_args") if isinstance(raw, dict) else None
                try:
                    parsed = json.loads(args_text) if isinstance(args_text, str) else {}
                except json.JSONDecodeError:
                    parsed = {}
                wp = parsed.get("path") if isinstance(parsed, dict) else None
                if isinstance(wp, str) and wp:
                    write_paths.append(wp)
    if not start or not end:
        return None
    prompt = str(start.get("task_name") or "").strip()
    if len(prompt) < 20:
        return None
    if end.get("exit_reason") != "natural":
        return None
    steps = end.get("total_steps")
    if not isinstance(steps, int) or steps < 1:
        return None
    if n_calls < 1:
        return None
    tier = tier_of(steps)
    if tier is None:
        return None
    digest_src = "|".join([
        str(start.get("trigger_source") or ""),
        str(start.get("model") or ""),
        str(start.get("agent_id") or ""),
        str(steps),
    ])
    return {
        "prompt": prompt,
        "context": {
            "trigger_source": str(start.get("trigger_source") or "unknown"),
            "model": str(start.get("model") or ""),
            "agent_id": str(start.get("agent_id") or ""),
            "session_id": str(start.get("session_id") or path.stem),
            "start_time": str(start.get("start_time") or ""),
            "total_steps": steps,
            "duration_seconds": end.get("duration_seconds"),
            "tier": tier,
        },
        "tool_surface": {
            "tools": dict(sorted(tool_counts.items())),
            "n_calls": n_calls,
            "write_calls": sum(tool_counts.get(t, 0) for t in WRITE_TOOLS),
        },
        "assertions": build_assertions(steps, n_calls, write_paths),
        "trace_id": str(start.get("trace_id") or start.get("session_id") or path.stem),
        "_trace_file": str(path),
        "_context_digest": sha256_text(digest_src)[:16],
    }


def build_assertions(steps: int, n_calls: int, write_paths: list) -> list:
    """期望产出断言集（结构化 · 可机检；不收「语义正确」这类不可判断言）。"""
    out = [
        {"id": "exit_natural", "kind": "key_field", "field": "exit_reason",
         "op": "==", "value": "natural"},
        {"id": "response_nonempty", "kind": "output_shape", "field": "final_response_len",
         "op": ">=", "value": 20},
        {"id": "turns_ge_1", "kind": "key_field", "field": "turns_used",
         "op": ">=", "value": 1},
        {"id": "tool_calls_ge_1", "kind": "key_field", "field": "tool_calls",
         "op": ">=", "value": 1},
    ]
    if write_paths:
        out.append({
            "id": "sandbox_writes_ge_1", "kind": "file_exists", "field": "files_written",
            "op": ">=", "value": 1, "path_hint_rel": write_paths[0],
            "note": "原轨迹用写盘工具；回放须在沙箱内落地 >=1 个文件（越界写被闸拒绝，不计）",
        })
    return out


def collect_candidates(traj_root: Path) -> list:
    cands = []
    for path in sorted(Path(traj_root).glob("*/*.jsonl")):
        item = parse_trace(path)
        if item is not None:
            cands.append(item)
    return cands


def select_items(cands: list):
    """按层配额取条（确定性排序 + 去重 + PII 扫描）；返回 (items, stats)。"""
    selected = []
    seen = set()
    stats = {"candidates": len(cands), "pii_dropped": 0, "dup_dropped": 0}
    for tier in ("short", "mid", "long"):
        pool = [c for c in cands if c["context"]["tier"] == tier]
        pool.sort(key=lambda c: sha256_text(norm_prompt(c["prompt"]) + "\n" + c["_context_digest"]))
        taken = 0
        for c in pool:
            if taken >= TIER_QUOTA[tier]:
                break
            dedupe_key = sha256_text(
                norm_prompt(c["prompt"]) + "|" + c["context"]["trigger_source"] + "|" + tier)
            if dedupe_key in seen:
                stats["dup_dropped"] += 1
                continue
            if scan_pii(c["prompt"]):
                stats["pii_dropped"] += 1
                continue
            seen.add(dedupe_key)
            selected.append(c)
            taken += 1
        stats["tier_%s_fill" % tier] = taken
    return selected, stats


def fingerprint_of(items: list) -> str:
    """套件指纹：items 规范化 JSON 的 sha256（与文件缩进/键序无关）。"""
    canon = json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(canon)


_HOME_RE = re.compile(r"/home/[A-Za-z0-9_.-]+")


def mask_personal(obj):
    """绝对 home 路径 -> ~（公开仓 PII 闸：本机用户名不得入库；掩码在指纹之前施加）。"""
    if isinstance(obj, str):
        return _HOME_RE.sub("~", obj)
    if isinstance(obj, list):
        return [mask_personal(x) for x in obj]
    if isinstance(obj, dict):
        return {k: mask_personal(v) for k, v in obj.items()}
    return obj


def public_item(c: dict) -> dict:
    return mask_personal({
        "prompt": c["prompt"],
        "context": c["context"],
        "tool_surface": c["tool_surface"],
        "assertions": c["assertions"],
        "trace_id": c["trace_id"],
    })


def rs_build(traj_root: Path, out_path: Path) -> dict:
    cands = collect_candidates(traj_root)
    selected, stats = select_items(cands)
    items = [public_item(c) for c in selected]
    fp = fingerprint_of(items)
    counts = Counter(it["context"]["tier"] for it in items)
    suite = {
        "schema": SCHEMA_VERSION,
        "fingerprint": fp,
        "counts": {"total": len(items), "short": counts.get("short", 0),
                   "mid": counts.get("mid", 0), "long": counts.get("long", 0)},
        "sampling": {
            "stratify_by": "session_end.total_steps",
            "tiers": {"short": "1-20", "mid": "21-60", "long": "61+"},
            "quota": TIER_QUOTA,
            "order_key": "sha256(norm_prompt + '|' + context_digest)",
            "dedupe_key": "sha256(norm_prompt + '|' + trigger_source + '|' + tier)",
            "filters": ["task_name>=20chars", "exit_reason==natural", "total_steps>=1",
                        "tool_calls>=1", "pii_scan_clean"],
        },
        "stats": stats,
        "items": items,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(suite, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return suite


def rs_check(traj_root: Path, out_path: Path) -> int:
    """重算对拍：重跑构建（写临时文件）并与盘上套件比指纹。"""
    import tempfile

    suite_on_disk = json.loads(out_path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as td:
        tmp_out = Path(td) / "suite.json"
        suite = rs_build(traj_root, tmp_out)
    fp_disk = suite_on_disk.get("fingerprint")
    fp_new = suite.get("fingerprint")
    ok = fp_disk == fp_new and suite_on_disk.get("items") == suite.get("items")
    print("fingerprint_on_disk=%s" % fp_disk)
    print("fingerprint_rebuilt=%s" % fp_new)
    print("counts=%s" % json.dumps(suite.get("counts"), ensure_ascii=False))
    print("CHECK_%s" % ("OK" if ok else "MISMATCH"))
    return 0 if ok else 1


def rs_selftest() -> int:
    """自检（双向）：PII 扫描正控/负控 + tier 分层边界 + 去重 + 断言形态。"""
    checks = []
    checks.append(("pii_key_hit", bool(scan_pii("key sk-abcdefghijklmnopqrstuvwx")) is True))
    checks.append(("pii_email_hit", bool(scan_pii("联系 someone@example.com")) is True))
    checks.append(("pii_clean", scan_pii("阶段 3a 沙箱 HOME 闸 fail-closed") == []))
    checks.append(("tier_short", tier_of(20) == "short" and tier_of(1) == "short"))
    checks.append(("tier_mid", tier_of(21) == "mid" and tier_of(60) == "mid"))
    checks.append(("tier_long", tier_of(61) == "long" and tier_of(151) == "long"))
    a = build_assertions(5, 3, [])
    checks.append(("assert_min4", len(a) == 4))
    a2 = build_assertions(5, 3, ["/tmp/x.md"])
    checks.append(("assert_write_added", len(a2) == 5 and a2[-1]["kind"] == "file_exists"))
    checks.append(("assert_machine_checkable",
                   all(set(x) >= {"id", "kind", "field", "op", "value"} for x in a2)))
    bad = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print("%s %s" % ("PASS" if ok else "FAIL", n))
    print("selftest=%d/%d" % (len(checks) - len(bad), len(checks)))
    return 0 if not bad else 1


def rs_main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="回放套件构建器（3b · 只读轨迹）")
    ap.add_argument("--traj-root", default=str(DEFAULT_TRAJ_ROOT))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--check", action="store_true", help="重算对拍盘上套件指纹")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return rs_selftest()
    if args.check:
        return rs_check(Path(args.traj_root), Path(args.out))
    suite = rs_build(Path(args.traj_root), Path(args.out))
    print(json.dumps({k: suite[k] for k in ("fingerprint", "counts", "stats")},
                     ensure_ascii=False, indent=1))
    print("OUT=%s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(rs_main())
