"""断连恢复的「对席补报」通路（P1-1 · 2026-11-25 第六轮裁决）。

裁决原文（收件箱第 263 行）：补报通路改走对席信箱——CONN-RECOVERED 那条接到出站
buzz 给 hermes（kind=9，一行：断连起止、时长、原因类），由对席通道判据与升级链
统一出声。**不直发刘哥、不硬写 chat_id**；原始告警不进刘哥通道是两边共同的规矩。

契约：
- 唯一发件入口 = ``scripts/buzz_send.py::send``（复用既有单点，不新增第二条写路径）
- 载荷 = 一行文本：``[CONN-RECOVERED] <platform> 断连 HH:MM–HH:MM，时长 N 分钟；原因类：<class>``
- 成功 ⇒ ``conn_downtime.mark_reported()`` 落 reported_at（防重复补报）
- 任何异常一律降级（返回 False + 一行 warning），**绝不影响连接流程**

边界：本模块只做「读账本记录 → 投对席信箱 → 落已报水位」；不写飞书、不碰 chat_id、
不 import 平台适配器（避免与 base.py 循环依赖）。
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

PEER = "hermes"
SENDER = "mimir"
KIND_ARRIVAL = 9  # buzz kind 枚举：9 = 到达信号


def _hhmm(value: Any) -> str:
    """从记录里取 HH:MM；缺值写 ``?``（不臆造时间）。"""
    text = str(value or "").strip()
    return text or "?"


def classify_reason(reason: str) -> str:
    """把自由文本原因归一成「原因类」。

    只做粗分类（裁决只要求「原因类」一个词），映射表故意保持窄：
    识别不出就原样返回前 60 字，绝不把未知原因写成 ``unknown`` 掩盖信息。
    """
    low = (reason or "").strip().lower()
    if not low:
        return "未记录"
    table = (
        ("proxy", "代理/ProxyError"),
        ("ssl", "TLS/握手"),
        ("tls", "TLS/握手"),
        ("handshake", "TLS/握手"),
        ("timeout", "超时"),
        ("timed out", "超时"),
        ("connect", "连接被拒/复位"),
        ("reset", "连接被拒/复位"),
        ("refused", "连接被拒/复位"),
        ("network", "网络不可达"),
        ("unreachable", "网络不可达"),
        ("token", "鉴权/token"),
        ("auth", "鉴权/token"),
        ("401", "鉴权/token"),
        ("403", "鉴权/token"),
    )
    for needle, label in table:
        if needle in low:
            return label
    return (reason or "").strip()[:60]


def build_line(rec: Dict[str, Any]) -> str:
    """一行补报文案：断连起止 + 时长 + 原因类（不带建议、不带 chat_id）。"""
    platform = str(rec.get("platform") or "?")
    minutes = rec.get("minutes")
    if minutes is None and rec.get("seconds") is not None:
        minutes = round(float(rec.get("seconds")) / 60.0, 1)
    try:
        mins_txt = f"{float(minutes):.1f}"
    except (TypeError, ValueError):
        mins_txt = "?"
    return (
        f"[CONN-RECOVERED] {platform} 断连 {_hhmm(rec.get('since_h'))}\u2013{_hhmm(rec.get('until_h'))}，"
        f"时长 {mins_txt} 分钟；原因类：{classify_reason(str(rec.get('reason') or ''))}"
    )


def _buzz_send():
    """取既有单点发件入口（scripts/buzz_send.py），失败返回 None。"""
    try:
        scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        from buzz_send import send  # type: ignore
        return send
    except Exception as exc:  # 发件入口不可用 = 降级，不影响连接
        logger.warning("[CONN-RECOVERED] buzz_send 入口不可用（降级）: %s", exc)
        return None


def report_recovery(rec: Optional[Dict[str, Any]], *, to: str = PEER,
                    sender: str = SENDER) -> bool:
    """把一次恢复记录投到对席信箱；返回是否投递成功。

    幂等：记录里已有 ``reported_at`` 直接返回 True（账本已结过账）。
    所有失败路径只 warning，不抛。
    """
    if not rec:
        return False
    if rec.get("reported_at"):
        return True
    line = build_line(rec)
    send = _buzz_send()
    if send is None:
        return False
    try:
        send(to, line, kind=KIND_ARRIVAL, sender=sender)
    except Exception as exc:
        logger.warning("[CONN-RECOVERED] 对席投递失败（降级，不阻断连接）: %s", exc)
        return False
    try:
        from gateway.conn_downtime import mark_reported
        mark_reported(str(rec.get("platform") or "?"), rec)
    except Exception as exc:  # 水位落盘失败不改变「已投出」事实
        logger.warning("[CONN-RECOVERED] reported_at 落盘失败: %s", exc)
    logger.warning("[CONN-RECOVERED] 已投对席信箱 %s: %s", to, line)
    return True
