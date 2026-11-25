"""断连时长账本（P1-1 · 2026-11-25 双边裁决问 2）。

裁决原文：**两席不共用告警文件，各写各域，互读只读**；断连时写本域一个**零 token**
状态文件；通道恢复后第一件事用飞书补报刘哥一句「我断连了 HH:MM–HH:MM」；
桌面通知不当主通道。

本模块只管**零 token 状态账本**（写盘，不调 API、不发通知）：
- 断连：`note_down()` 幂等记 `since`（重复调用不改首次时间）
- 恢复：`note_up()` 返回该段未上报的停摆记录（含 seconds）
- 上报：`mark_reported()` 落 reported_at，防重复补报

文件：`<数据根>/state/conn_downtime.json`（默认 `~/.mimiraether/state/`，可用
`MIMIR_CONN_DOWNTIME_PATH` 覆盖）。写入失败一律降级（返回 None），**绝不阻断连接流程**。
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _state_path() -> Path:
    override = os.environ.get("MIMIR_CONN_DOWNTIME_PATH")
    if override:
        return Path(override)
    return Path(os.path.expanduser("~/.mimiraether/state/conn_downtime.json"))


def _load() -> Dict[str, Any]:
    try:
        p = _state_path()
        if not p.exists():
            return {}
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _save(data: Dict[str, Any]) -> bool:
    try:
        p = _state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception as exc:  # 状态账本不得反噬连接路径
        logger.warning("[CONN-DOWNTIME] 写状态失败（降级）: %s", exc)
        return False


def note_down(platform: str, reason: str = "", now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """记一次断连起点。幂等：已有未恢复的 since 时只更新 reason。"""
    ts = time.time() if now is None else now
    data = _load()
    cur = data.get(platform) or {}
    if cur.get("since") is None:
        cur = {"since": ts, "since_h": _hhmm(ts), "reason": reason, "reported_at": None}
        data[platform] = cur
        if not _save(data):
            return None
    elif reason and reason != cur.get("reason"):
        cur["reason"] = reason
        data[platform] = cur
        _save(data)
    return dict(cur)


def note_up(platform: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """记一次恢复。若该段断连尚未上报 ⇒ 返回停摆记录（含 seconds），否则 None。"""
    ts = time.time() if now is None else now
    data = _load()
    cur = data.get(platform) or {}
    since = cur.get("since")
    if since is None:
        return None
    secs = max(0.0, ts - float(since))
    rec = {
        "platform": platform,
        "since": since,
        "until": ts,
        "since_h": cur.get("since_h") or _hhmm(float(since)),
        "until_h": _hhmm(ts),
        "seconds": round(secs, 1),
        "minutes": round(secs / 60.0, 1),
        "reason": cur.get("reason") or "",
        "reported_at": cur.get("reported_at"),
    }
    data[platform] = {"reported_at": None}  # 清 since，等下一条断连
    _save(data)
    if rec.get("reported_at"):
        return None
    return rec


def mark_reported(platform: str, record: Dict[str, Any]) -> bool:
    """补报成功后落 reported_at（防重复补报；跨进程只读可查）。"""
    data = _load()
    cur = data.setdefault(platform, {})
    cur["reported_at"] = time.time()
    cur["last_report"] = record
    return _save(data)


def pending() -> List[Dict[str, Any]]:
    """只读：当前仍处于断连状态（since 存在）的平台清单。"""
    out = []
    for plat, cur in (_load() or {}).items():
        if isinstance(cur, dict) and cur.get("since") is not None:
            out.append({"platform": plat, **cur})
    return out


def report_line(rec: Dict[str, Any]) -> str:
    """补报文案（裁决问 2 原样口径：时间＋现象，不带建议）。"""
    return f"我断连了 {rec.get('since_h', '?')}–{rec.get('until_h', '?')}（{rec.get('platform', '?')}）"


def _hhmm(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))
