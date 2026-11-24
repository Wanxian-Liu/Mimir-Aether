#!/usr/bin/env python3
"""
verify_before_report_guard.py — 声称"完成"前必须验证的运行时守卫。

⚠️ 与 agent/verify_before_report_guard.py 的分工（2026-08-05 Hermes整理）：
- agent/ 版：生产守卫（agent_loop.py/core_loop.py 使用）——消息级拦截（should_block_finish）
- scripts/ 版：独立文本扫描守卫（tests 引用）——文本级检测（has_claim/check_verification）
两版功能互补，默认值已对齐（MIMIR_VERIFY_BEFORE_REPORT 默认均=1），勿互相删除。

触发条件：在 Agent 输出包含声称性结论（"已完成"/"已修"/"已验证"等）时，
检查最近 N 条工具调用是否包含至少一次验证操作（read_file / json.load / terminal cat）。
如果没有，则阻止该输出，并返回提示消息。

OpenSpace v2 Pattern: Signal Detector (P3)
  — 扩展版支持主动扫描模式：在 Agent 开始响应前检查 verification_results.jsonl
    中是否有未处理的验证失败记录，提前发出预警而非等到 claim 出现才反应。

Env gate: MIMIR_VERIFY_BEFORE_REPORT=1 (default: enabled)

用法 (作为模块导入):
    from scripts.verify_before_report_guard import check_verification
    result = check_verification(tool_call_history)
    if result['blocked']:
        print(result['message'])

    # 主动扫描模式（OpenSpace v2 P3）:
    from scripts.verify_before_report_guard import proactive_scan
    scan_result = proactive_scan()
    if scan_result['has_unresolved_failures']:
        print(f\"警告：有 {scan_result['failure_count']} 个未处理的验证失败\")

用法 (命令行):
    python3 verify_before_report_guard.py --check \"已完成\" --calls read_file,web_search
    python3 verify_before_report_guard.py --scan   # 主动扫描模式
"""

import os
import re
import json
from pathlib import Path

# 声称性结论的触发词
CLAIM_PATTERNS = [
    r"\b已完成\b",
    r"\b已修\b",
    r"\b已修复\b",
    r"\b已验证\b",
    r"\b验证通过\b",
    r"\b成功了\b",
    r"\b成功\b(?:地|了|完成|提交)",
    r"\b完成\b(?:了|成功|提交)",
    r"\bdone\b",
    r"\bfinished\b",
    r"\bverified\b",
    r"\bfixed\b",
]

# 验证类工具调用（可信来源）
VERIFICATION_TOOL_PATTERNS = [
    "read_file",
    "json.load",
    r'terminal.*cat.*persistent',
    r'terminal.*cat.*\.json',
    r'terminal.*cat.*\.md',
    r"json\.load",
    r"json\.dumps",
    # NOTE: write_file and patch are intentionally included so the regex
    # check below matches them but then EXCLUDES them via the "skip" logic:
]


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# 疑问 / 否定语境标记（只压「紧邻」这一档，不做全句语义判断）
_QUESTION_AFTER = ("吗", "么", "嘛")
_NEG_BEFORE = ("没", "未", "别", "不", "无", "尚未", "还没")


def _cjk_pattern_hits(text: str, pattern: str) -> bool:
    r"""CJK 模式的命中判定：去掉 \b（汉字无词边界语义）+ 紧邻疑问/否定短路。

    为什么需要短路：去掉 \b 后 `成功(?:了|地|完成|提交)` 会命中「成功了吗」这种
    **疑问句**（旧测试把这条当契约，实际是靠 \b 恰好漏检，不是设计）。
    这里只压「紧邻」一档：疑问词紧随其后、否定词紧邻其前 ⇒ 不算声称。
    """
    pat = pattern.replace("\\b", "")
    for m in re.finditer(pat, text):
        after = text[m.end():m.end() + 2]
        before = text[max(0, m.start() - 3):m.start()]
        if after[:1] in _QUESTION_AFTER or after[:2] in ("了吗", "了没", "了么"):
            continue
        if any(before.endswith(x) for x in _NEG_BEFORE):
            continue
        return True
    return False


def has_claim(text: str) -> bool:
    r"""检查文本是否包含声称性结论

    2026-11-24（T104-G1）修正：原实现对**全部**模式套 `\b`，而 `\b` 只在
    \w / 非 \w 之间成立 —— 中文汉字彼此都是 \w，故「这个任务已完成」句中
    **不命中**，仅句首命中。实测（`--selftest` P1/P4）：闸对中文散文近乎全死角，
    而 rc 又恒 0 ⇒ 双重假绿。修法：含 CJK 的模式去掉 `\b` 并做紧邻疑问/否定短路；
    ASCII 模式保留 `\b`（防 undone / prefixfixed 之类子串误报）。
    """
    if not text:
        return False
    text_lower = text.lower()
    for pattern in CLAIM_PATTERNS:
        if _CJK_RE.search(pattern):
            if _cjk_pattern_hits(text_lower, pattern):
                return True
        elif re.search(pattern, text_lower):
            return True
    return False


def has_verification_call(tool_history: list, lookback: int = 5) -> bool:
    """检查最近 lookback 条工具调用中是否包含验证操作

    验证操作定义：至少一次 read_file / json.load / terminal cat 到持久化文件
    """
    if not tool_history:
        return False
    recent = tool_history[-lookback:] if len(tool_history) > lookback else tool_history
    for call in recent:
        call_str = json.dumps(call).lower() if isinstance(call, dict) else str(call).lower()
        for vpat in VERIFICATION_TOOL_PATTERNS:
            if re.search(vpat, call_str):
                # Skip patterns that are NOT real verification:
                # - terminal cat without persistent/json/md paths
                # - write_file / patch (these modify, not verify)
                if "cat" in vpat and "persistent" not in call_str and ".json" not in call_str and ".md" not in call_str:
                    continue
                if vpat in ("write_file", "patch") or re.fullmatch(r"write_file|patch", vpat):
                    continue
                return True
    return False


def check_verification(output_text: str, tool_call_history: list) -> dict:
    """主入口：检查输出是否需要阻止

    返回:
        {"blocked": bool, "message": str, "reason": str}
    """
    # 环境变量门控（默认开启）
    env_gate = os.environ.get("MIMIR_VERIFY_BEFORE_REPORT", "1")
    if env_gate != "1":
        return {"blocked": False, "message": "", "reason": "env_gate_disabled"}

    if not has_claim(output_text):
        return {"blocked": False, "message": "", "reason": "no_claim"}

    if has_verification_call(tool_call_history):
        return {"blocked": False, "message": "", "reason": "verified"}

    # 阻止：有声称性结论但无验证调用
    return {
        "blocked": True,
        "message": (
            "[BLOCKED:verify-before-report] 你输出的最后一句话包含声称性结论 "
            "（已完成/已修/已验证），但最近 5 条工具调用中没有验证操作（read_file / json.load 等）。\n\n"
            "请在声称完成之前先调 read_file 或 json.load 确认盘上数据与声称一致。\n"
            "这条消息已从对话中移除，验证通过后请重新输出你的结论。"
        ),
        "reason": "claim_without_verification",
    }


def proactive_scan(max_lookback: int = 10) -> dict:
    """主动扫描模式 — OpenSpace v2 P3: Signal Detector

    在 Agent 开始响应前检查 verification_results.jsonl 中是否有
    未处理的验证失败记录，提前发出预警而非等到 claim 出现才反应。

    返回:
        {
            "has_unresolved_failures": bool,
            "failure_count": int,
            "failures": [{"time": str, "failure_type": str, "detail": str}],
            "scan_time": str
        }
    """
    from mimir_constants import get_mimir_home
    log_path = Path(get_mimir_home()) / "data" / "verification_results.jsonl"
    if not log_path.exists():
        # R2（2026-09-21）：无数据 ≠ 无失败 —— 原先此处静默返回 failure_count=0 且
        # has_unresolved_failures=False ⇒ 把「量具缺失」读成「没有失败」（假绿）。
        return {
            "has_unresolved_failures": None,
            "data_available": False,
            "instrument_status": "absent",
            "n_a_reason": (
                "verification_results.jsonl 不存在（无生产端产出）—— "
                "无数据 ≠ 无失败，不得读作「无失败」"
            ),
            "failure_count": None,
            "failures": [],
            "scan_time": __import__("datetime").datetime.now().isoformat()
        }

    failures = []
    with open(log_path) as f:
        lines = f.readlines()
        # 只读最近 max_lookback 条
        for line in lines[-max_lookback:]:
            try:
                entry = json.loads(line)
                if not entry.get("passed", True):
                    failures.append({
                        "time": entry.get("timestamp", "unknown"),
                        "failure_type": entry.get("failure_type", "unknown"),
                        "detail": entry.get("message", "")
                    })
            except (json.JSONDecodeError, KeyError):
                continue

    now = __import__("datetime").datetime.now().isoformat()
    return {
        "has_unresolved_failures": len(failures) > 0,
        "failure_count": len(failures),
        "failures": failures,
        "scan_time": now
    }


def selftest() -> int:
    """两向 selftest：正控（该拦的拦 / 该放的放）+ 负控（把判据打桩后必红）。

    为什么要有它（T104-G1）：本脚本此前 CLI **无 rc 路径** —— 恒 exit 0 ⇒
    AGENTS §8.3 把它当 L1 闸门指名时是**假绿**（判据读 rc 永远 0，闸死不自知）。
    这里把「闸会拦」与「拦的理由是这条判据」同时证出来：
    负控专治「闸在，但拦的理由不是我以为的那条」。

    rc: 0 = 全部条目符合预期 / 1 = 有条目红（不藏）
    """
    cases = []

    def _case(name: str, expected, actual):
        ok = expected == actual
        cases.append((name, expected, actual, ok))
        print("[%s] %s: expected=%s actual=%s" % ("PASS" if ok else "FAIL", name, expected, actual))

    # ── 正控：该拦的拦、该放的放 ──────────────────────────────────
    _case("P1 声称+无验证调用 → 拦", True,
          check_verification("这个任务已完成", [{"tool": "web_search"}])["blocked"])
    _case("P2 声称+read_file → 放", False,
          check_verification("这个任务已完成", [{"tool": "read_file"}])["blocked"])
    _case("P3 无声称 → 放（闸只管声称）", False,
          check_verification("我先看看文件内容", [{"tool": "web_search"}])["blocked"])
    _case("P4 声称在句中（CJK 无词边界）→ 拦", True,
          check_verification("文件已经写盘，所以这事已完成，收工。", [{"tool": "web_search"}])["blocked"])

    _saved_env = os.environ.get("MIMIR_VERIFY_BEFORE_REPORT")
    os.environ["MIMIR_VERIFY_BEFORE_REPORT"] = "0"
    try:
        _case("P5 env gate 关闭 → 放", False, check_verification("已完成", [])["blocked"])
    finally:
        if _saved_env is None:
            os.environ.pop("MIMIR_VERIFY_BEFORE_REPORT", None)
        else:
            os.environ["MIMIR_VERIFY_BEFORE_REPORT"] = _saved_env

    # ── 负控：把判据打桩，对应断言必须红 ────────────────────────────
    global CLAIM_PATTERNS
    _saved_claims = CLAIM_PATTERNS
    CLAIM_PATTERNS = []
    try:
        _case("N1 声称词表打空 → P1 不再拦（该红）", False,
              check_verification("这个任务已完成", [{"tool": "web_search"}])["blocked"])
    finally:
        CLAIM_PATTERNS = _saved_claims

    _saved_fnv = globals()["has_verification_call"]
    globals()["has_verification_call"] = lambda *a, **k: False
    try:
        _case("N2 验证判据打桩为永假 → P2 转拦（该红）", True,
              check_verification("这个任务已完成", [{"tool": "read_file"}])["blocked"])
    finally:
        globals()["has_verification_call"] = _saved_fnv

    _case("N3 只有 write_file（改性调用不算验证）→ 拦", True,
          check_verification("已完成", [{"tool": "write_file"}])["blocked"])
    _case("N4 terminal cat 到非持久化路径 → 不算验证 ⇒ 拦", True,
          check_verification("已完成", [{"tool": "terminal", "args": "cat /tmp/x.log"}])["blocked"])

    failed = [c for c in cases if not c[3]]
    print("[SELFTEST] %d/%d pass" % (len(cases) - len(failed), len(cases)))
    return 0 if not failed else 1


def main(argv=None) -> int:
    """CLI 入口 —— 返回 rc（不再恒 0）。

    rc 语义（T104-G1）：
      --check    : 0 = 放行 / 1 = 拦（blocked=True）
      --scan     : 0 = 无未处理失败 / 1 = 有未处理失败
      --selftest : 0 = 两向全绿 / 1 = 有条目红
    """
    import argparse

    parser = argparse.ArgumentParser(description="验证守卫：检查声称前是否先验证")
    parser.add_argument("--check", help="要检查的文本")
    parser.add_argument("--calls", help="逗号分隔的工具调用列表")
    parser.add_argument("--scan", action="store_true", help="主动扫描模式（检查未处理的验证失败）")
    parser.add_argument("--selftest", action="store_true", help="两向自测（正控+负控）")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()

    if args.scan:
        result = proactive_scan()
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 1 if result.get("has_unresolved_failures") else 0

    text = args.check or "已完成"
    calls = [{"tool": c.strip()} for c in (args.calls or "").split(",") if c.strip()]
    result = check_verification(text, calls)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if result.get("blocked") else 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
