
"""P0 探针（2026-11-25 双边裁决 §三 1）：造一次 unknown，落一行到 agent.log。

走**生产同一路径** core_loop._log_decision_ring_error（不复制格式串）。
复跑： ~/src/MimirAether/.venv/bin/python3 scripts/probe_p0_unknown_log.py
读数： ~/.mimiraether/logs/agent.log 出现 error_type=ProxyError（P0PROBE1 标记）
"""
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx

from agent.core_loop import _log_decision_ring_error
from agent.error_classifier import classify_api_error

# HOME 可能与数据根不同（execute_code 子进程 HOME=<data root>）⇒ 支持显式覆盖
LOG = os.environ.get("MIMIR_AGENT_LOG") or os.path.expanduser("~/.mimiraether/logs/agent.log")


def main() -> int:
    err = httpx.ProxyError("p0 probe: proxy tunnel refused")
    classified = classify_api_error(err, provider="openai", model="probe-model")

    class _Dec:
        should_retry = True
        should_fallback = False
        backoff_seconds = 2.0
        classified_error = classified

    lg = logging.getLogger("p0probe")
    lg.setLevel(logging.DEBUG)
    lg.propagate = False
    h = logging.FileHandler(LOG, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    lg.addHandler(h)
    _log_decision_ring_error(lg, "P0PROBE1", _Dec(), err)
    h.flush()
    h.close()
    print("reason=", classified.reason.value, "error_type=", classified.error_type,
          "status_code=", classified.status_code, "error_message=", classified.error_message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
