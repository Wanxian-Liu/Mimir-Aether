"""
任务包
"""

from datetime import datetime
import os
from pathlib import Path


def quarantine_corrupt_log(evolution_log: Path) -> None:
    """损坏的日志隔离改名 ``.corrupt-<ts>``（留盘可恢复，不清零）。"""
    target = evolution_log.with_name(
        f"{evolution_log.name}.corrupt-{datetime.now().strftime('%Y%m%dT%H%M%S%f')}"
    )
    try:
        os.replace(evolution_log, target)
    except OSError:
        pass
