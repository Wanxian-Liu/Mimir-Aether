"""replay_harness.py — 非 LLM 开销离线重放尺（B1 立尺 · W0）

测什么：每轮 Mimir 自身开销（不含 LLM API 往返）的分环节墙钟。
  H1 prompt_builder._build_cross_session_context()  上下文拼装
  H2 prompt_builder.build_system_prompt()            系统提示拼装
  H3 session_search 检索（fts5）                      会话检索
  H4 context_compressor 压缩判定                      压缩器

口径：
  - 同一机器、同一输入集、冷/热两套读数
  - 每环节 N 次重复，报 p50 / p95 / p99 / mean
  - 输出 JSON 到 benchmarks/perf/results/

用法：
  .venv/bin/python3 benchmarks/perf/replay_harness.py --iters 20 --json out.json

判据（AGENTS 8.5 形态 1）：
  rc=0 出数；rc=2 参数错；rc=3 导入失败（环境问题，不是性能问题）
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time


def timed(fn, iters: int, warmup: int = 2):
    """跑 iters 次，返回 (p50, p95, p99, mean, min, max) 毫秒。

    warmup: 预热次数（不计入样本）。冷启动开销（首次调用要 import/建缓存）
    会污染 p95 —— 实测 build_system_prompt_parts 首次 13.3ms、稳态 2.38ms。
    活体是常驻进程，冷启动只发生一次，不该算进稳态读数。
    """
    for _ in range(max(0, warmup)):
        try:
            fn()
        except Exception:  # noqa: BLE001 - 预热失败留给正式跑报错
            break
    samples = []
    for _ in range(iters):
        t0 = time.perf_counter()
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - 尺子要能量到失败
            return {"error": "%s: %s" % (type(e).__name__, e)}
        samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()
    n = len(samples)

    def pct(q):
        if n == 0:
            return 0.0
        idx = min(n - 1, int(round(q * (n - 1))))
        return round(samples[idx], 3)

    return {
        "n": n,
        "p50": pct(0.50),
        "p95": pct(0.95),
        "p99": pct(0.99),
        "mean": round(statistics.fmean(samples), 3),
        "min": round(samples[0], 3),
        "max": round(samples[-1], 3),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters", type=int, default=20)
    ap.add_argument("--json", default="")
    args = ap.parse_args()
    if args.iters < 1:
        print("ERROR: iters must be >= 1", file=sys.stderr)
        return 2

    sys.path.insert(0, os.getcwd())
    results = {"iters": args.iters, "cwd": os.path.basename(os.getcwd()), "handlers": {}}

    # H1 / H2: prompt_builder
    try:
        from agent import prompt_builder as pb
    except Exception as e:  # noqa: BLE001
        print("IMPORT FAIL prompt_builder: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 3

    if hasattr(pb, "_build_cross_session_context"):
        results["handlers"]["H1_cross_session_context"] = timed(
            pb._build_cross_session_context, args.iters)
    # H2: 测活体路径 build_system_prompt_parts（callers_mixin.py:532/787 真调用它）。
    # 旧接口 build_system_prompt 已标 [DEPRECATED]，活体不走它。
    if hasattr(pb, "build_system_prompt_parts"):
        results["handlers"]["H2_build_system_prompt"] = timed(
            lambda: pb.build_system_prompt_parts("deepseek-chat"), args.iters)
    elif hasattr(pb, "build_system_prompt"):
        results["handlers"]["H2_build_system_prompt"] = timed(
            lambda: pb.build_system_prompt("deepseek-chat"), args.iters)

    # H3: session search (fts5)
    try:
        from agent import search_first_guard as sfg
        if hasattr(sfg, "block_tool_reason"):
            msgs = [{"role": "user", "content": "上次我们聊的那个方案还在吗"}]
            results["handlers"]["H3_search_first_guard"] = timed(
                lambda: sfg.block_tool_reason("read_file", msgs), args.iters)
    except Exception as e:  # noqa: BLE001
        results["handlers"]["H3_search_first_guard"] = {"error": "%s: %s" % (type(e).__name__, e)}

    # H5: 真会话检索（fts5）
    try:
        from tools import session_search_tool as sst
        if hasattr(sst, "session_search"):
            results["handlers"]["H5_session_search"] = timed(
                lambda: sst.session_search("测试查询", limit=5), args.iters)
    except Exception as e:  # noqa: BLE001
        results["handlers"]["H5_session_search"] = {"error": "%s: %s" % (type(e).__name__, e)}

    # H4: context compressor
    try:
        from agent import context_compressor as cc
        if hasattr(cc, "resolve_threshold_tokens"):
            results["handlers"]["H4_resolve_threshold_tokens"] = timed(
                lambda: cc.resolve_threshold_tokens(128000), args.iters)
        else:
            results["handlers"]["H4_resolve_threshold_tokens"] = {
                "error": "no resolve_threshold_tokens in context_compressor"}
    except Exception as e:  # noqa: BLE001
        results["handlers"]["H4_resolve_threshold_tokens"] = {"error": "%s: %s" % (type(e).__name__, e)}

    out = json.dumps(results, ensure_ascii=False, indent=2)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            f.write(out)
        print("WROTE %s" % args.json)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
