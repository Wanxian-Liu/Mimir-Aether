"""R4 会话相（session-phase）· D1 实现：从 interactive 会话里提炼**判断层**教训。

设计底稿: docs/R4_SESSION_REFLECT_D1_DESIGN.md
派单: 刘哥 12-03 批 · 收敛卡 §3 R4 / §6

为什么不复用 dream_memory 的蒸馏
-------------------------------
dream 的输入是「已经整理过的 kd/lp 条目」——它做的是压缩，不是从原始会话里取证据。
会话相要回答的是另一件事：**这次做对了什么/做错了什么、为什么、下次怎么做**，
必须回到 messages 原文，且必须带 `{session_file, message_rowid}` 指针（可回读）。

为什么门要机器判而不是靠模型自觉
-------------------------------
「模型觉得重要」不可度量：单次偶发会被写成永久教训（把噪声写成知识）。
本模块五道门全部是纯函数判定，可在 dry-run 里逐条打印拒绝原因。

回滚
----
env `MIMIR_SESSION_REFLECT` 默认 `0`（关）。关 = 不写盘（D2 才开夜间活跑）。
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

TARGET_KEY = "learned_from_sessions"
STATE_KEY = "session_reflect_state"
ENV_SWITCH = "MIMIR_SESSION_REFLECT"

# interactive 会话 `sessions.source` 白名单（2026-12-04 实测：Platform.FEISHU 144 /
# feishu 1 / unknown 72）。`unknown` 是程序写入面，不计入「人类交互会话」。
INTERACTIVE_SOURCES = ("Platform.FEISHU", "feishu")

# 系统注入模板：不是对话内容，进 prompt 只会烧 token 且污染判断层提炼。
NUDGE_MARKERS = (
    "【空跑闸门】",
    "[MIMIR_PARALLEL_READ_NUDGE]",
    "[MIMIR_SKILL_ROUTE_NUDGE]",
    "[读闸]",
    "[MIMIR_EMPTY_RUN",
)

MAX_PER_NIGHT = 3          # G4 配额
MIN_DISTINCT_SESSIONS = 2  # G1 主门
MIN_OCCURRENCES = 2        # G1 辅门（同会话内两次独立出现）
INJECT_LIMIT = 2           # 注入面限 2 条
MONTH_BUDGET_CNY = 30.0    # 刘哥 12-03 批：¥15–30/月封顶，超则停（中止写入 + 回执）
AGING_FRESH_DAYS = 7
AGING_STALE_DAYS = 28

MODEL = "deepseek-chat"
TEMPERATURE = 0.2
MAP_MAX_TOKENS = 1200
REDUCE_MAX_TOKENS = 1400
TIMEOUT = 120
# 费用口径（2026-12：deepseek-chat 输入 ¥1/1M tokens、输出 ¥2/1M tokens）——只用于估算，
# 不是账单；真实账单以 provider 后台为准。
PRICE_IN_PER_M = 1.0
PRICE_OUT_PER_M = 2.0


# ── 开关 ────────────────────────────────────────────────────────────────────
def is_enabled(env: Optional[Dict[str, str]] = None) -> bool:
    """默认关。只有显式 `1/true/on/yes` 才算开（其余一律当关，不做模糊解析）。"""
    raw = (env if env is not None else os.environ).get(ENV_SWITCH, "0")
    return str(raw).strip().lower() in ("1", "true", "on", "yes")


# ── 取数（消费位）────────────────────────────────────────────────────────────
def connect_ro(path) -> sqlite3.Connection:
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def fetch_messages(
    conn: sqlite3.Connection,
    cursor: int,
    limit: int = 4000,
    sources: Sequence[str] = INTERACTIVE_SOURCES,
    session_ids: Optional[Iterable[str]] = None,
) -> List[Dict]:
    """按 `messages.id`（= rowid，单调）取游标之后的 interactive 会话消息。

    为什么用 id 而不是 timestamp：时钟回拨/同秒多行会漏取或重取；id 单调不重不漏。
    """
    placeholders = ",".join("?" for _ in sources)
    sql = (
        "SELECT m.id AS rowid, m.session_id, m.role, m.content, m.tool_name,"
        " m.timestamp, s.source FROM messages m JOIN sessions s"
        " ON s.session_id = m.session_id"
        " WHERE m.id > ? AND s.source IN (%s)" % placeholders
    )
    params: List = [int(cursor), *sources]
    if session_ids is not None:
        ids = [str(s) for s in session_ids]
        if not ids:
            return []
        sql += " AND m.session_id IN (%s)" % ",".join("?" for _ in ids)
        params.extend(ids)
    sql += " ORDER BY m.id LIMIT ?"
    params.append(int(limit))
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [dict(r) for r in rows]


def next_cursor(rows: Iterable[Dict], cursor: int) -> int:
    """单调：只前进，不因空批/旧批回退。"""
    top = max((int(r.get("rowid") or 0) for r in rows), default=int(cursor))
    return max(int(cursor), top)


def is_nudge(text: object) -> bool:
    s = str(text or "")
    return any(m in s for m in NUDGE_MARKERS)


def filter_messages(rows: Iterable[Dict]) -> List[Dict]:
    """剔 tool 消息（role='tool' 或 tool_name 非空）+ 剔 nudge 模板 + 剔空正文。"""
    out: List[Dict] = []
    for r in rows:
        if str(r.get("role") or "") == "tool":
            continue
        if str(r.get("tool_name") or "").strip():
            continue
        content = str(r.get("content") or "")
        if not content.strip():
            continue
        if is_nudge(content):
            continue
        out.append(r)
    return out


def sessions_in_day(conn: sqlite3.Connection, day: str) -> set:
    """某日（UTC 自然日，按 sessions.started_at）开始的会话集合——dry-run 定点用。"""
    # 按**本地自然日**（刘哥说的「当天」= 本地）：naive strptime → .timestamp() 用本机时区。
    start = datetime.strptime(str(day), "%Y-%m-%d").timestamp()
    rows = conn.execute(
        "SELECT session_id FROM sessions WHERE started_at >= ? AND started_at < ?",
        (start, start + 86400),
    ).fetchall()
    return {r["session_id"] for r in rows}


def group_by_session(rows: Iterable[Dict]) -> Dict[str, List[Dict]]:
    groups: Dict[str, List[Dict]] = {}
    for r in rows:
        groups.setdefault(str(r.get("session_id") or ""), []).append(r)
    return groups


# ── 五道门（纯函数）────────────────────────────────────────────────────────
def _evidence_list(cand: Dict) -> List[Dict]:
    ev = cand.get("evidence")
    return ev if isinstance(ev, list) else []


def _evidence_complete(ev: List[Dict]) -> bool:
    """G3：`{session_file, message_rowid}` 双字段必填，缺一即丢（不可回读的证据不算证据）。"""
    if not ev:
        return False
    for e in ev:
        if not isinstance(e, dict):
            return False
        if not str(e.get("session_file") or "").strip():
            return False
        if e.get("message_rowid") in (None, ""):
            return False
    return True


def _distinct_sessions(ev: List[Dict]) -> int:
    keys = {str(e.get("session_id") or e.get("session_file") or "") for e in ev}
    return len([k for k in keys if k])


def _occurrences(ev: List[Dict]) -> int:
    """独立出现次数 = 去重后的 (session, rowid) 数——同一条消息列两遍不算两次。"""
    keys = {
        (str(e.get("session_id") or e.get("session_file") or ""), str(e.get("message_rowid")))
        for e in ev
    }
    return len(keys)


def _existing_ids(existing: Iterable[Dict]) -> set:
    from agent.dream_memory import memory_id

    ids = set()
    for e in existing or []:
        if not isinstance(e, dict):
            continue
        mid = str(e.get("memory_id") or "") or memory_id(
            e.get("lessons") or e.get("pattern") or ""
        )
        if mid:
            ids.add(mid)
    return ids


def _consumed_rowids(existing: Iterable[Dict]) -> set:
    """已消费证据位（message_rowid）集合——「同一证据不重复提炼」的幂等门。

    为什么要它（2026-12-04 D2 实证）：`memory_id` 是**文本哈希**；重跑同一批数据时
    模型换句表述即得新 id ⇒ 旧版 G2 只拦逐字重复，实测重跑又入账 3 条（3→6）。
    证据位是数据侧恒定锚：同一批 rowid 已被某条教训引用 ⇒ 该证据已消费。
    """
    seen = set()
    for e in existing or []:
        if not isinstance(e, dict):
            continue
        for item in e.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            rid = item.get("message_rowid")
            if rid is None:
                continue
            try:
                seen.add(int(rid))
            except (TypeError, ValueError):
                continue
    return seen


def _added_same_day(existing: Iterable[Dict], now: float) -> int:
    """今夜（同一 UTC 日）已入账条数——G4 配额按「每夜」而非「每次运行」计。"""
    day = datetime.fromtimestamp(float(now), tz=timezone.utc).date()
    count = 0
    for e in existing or []:
        if not isinstance(e, dict):
            continue
        ts = _parse_iso(e.get("created_at"))
        if ts is None:
            continue
        if datetime.fromtimestamp(ts, tz=timezone.utc).date() == day:
            count += 1
    return count


def gate_candidates(
    candidates: Iterable[Dict],
    existing: Iterable[Dict],
    per_night: int = MAX_PER_NIGHT,
    already: int = 0,
) -> Tuple[List[Dict], List[Dict]]:
    """五道门 → (accepted, rejected)。rejected 每项带 `reason`，dry-run 逐条可打印。

    门序：G3 证据齐 → G1 复现 → G2 去重 → G4 配额；G5「只增不改」由 apply_accepted 保证。
    """
    from agent.dream_memory import memory_id

    seen = _existing_ids(existing)
    consumed = _consumed_rowids(existing)
    accepted: List[Dict] = []
    rejected: List[Dict] = []
    for cand in candidates or []:
        if not isinstance(cand, dict):
            rejected.append({"reason": "G3_evidence_missing", "candidate": cand})
            continue
        lessons = " ".join(str(cand.get("lessons") or "").split())
        ev = _evidence_list(cand)
        if not lessons or not _evidence_complete(ev):
            rejected.append({"reason": "G3_evidence_missing", "candidate": cand})
            continue
        if _distinct_sessions(ev) < MIN_DISTINCT_SESSIONS and _occurrences(ev) < MIN_OCCURRENCES:
            rejected.append({"reason": "G1_not_reproduced", "candidate": cand})
            continue
        mid = memory_id(lessons)
        if mid in seen:
            rejected.append({"reason": "G2_duplicate", "candidate": cand, "memory_id": mid})
            continue
        # G2b 证据位去重（幂等）：候选证据里 ≥50% 的 rowid 已被既有教训消费 ⇒ 视为重复。
        # 阈值 0.5 的理由：同一夜不同教训共享少量证据是正常（实测首夜 3 条互相重叠 1–2 个 rowid）；
        # 而「重跑同一批数据」时候选证据几乎全被覆盖 ⇒ 判重。夜间正常运行 cursor 已前进，
        # 证据全是新行 ⇒ 覆盖率 0，不误杀。
        # F4（2026-12-04 收尾整改）：取整方向对齐**文档口径「≥50%」**，即 ceil(n/2)
        # ——原 `int(n * 0.5)` 是**向下取整**，n=3 时 1 条命中即判重（33%，未过半数），
        # 与文档冲突且会误杀「跨夜少量共享证据」这一常态。选改代码而不改文档：
        # 文档写的是判据语义（过半数才算重复），代码是实现；把文档改松等于放宽闸门。
        if consumed and ev:
            covered = sum(1 for it in ev if int(it.get("message_rowid") or -1) in consumed)
            if covered >= max(1, (len(ev) + 1) // 2):  # ceil(n/2)
                rejected.append({"reason": "G2b_evidence_consumed", "candidate": cand,
                                 "covered": covered, "evidence_size": len(ev)})
                continue
        if already + len(accepted) >= int(per_night):
            rejected.append({"reason": "G4_quota", "candidate": cand})
            continue
        seen.add(mid)
        out = dict(cand)
        out["lessons"] = lessons
        out["memory_id"] = mid
        accepted.append(out)
    return accepted, rejected


# ── 写回（独立键 / 只增不改）────────────────────────────────────────────────
def _iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()


def _parse_iso(value: object) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return None


def age_tier(entry: Dict, now: float) -> Tuple[str, float]:
    """确定性老化：同一 (created_at, now) 恒得同一档（禁随机/禁墙钟抖动）。"""
    ts = _parse_iso(entry.get("created_at"))
    if ts is None:
        return ("stale", 0.3)
    days = (float(now) - ts) / 86400.0
    if days < AGING_FRESH_DAYS:
        return ("fresh", 1.0)
    if days < AGING_STALE_DAYS:
        return ("aging", 0.6)
    return ("stale", 0.3)


def select_for_injection(rows: Iterable[Dict], now: float, limit: int = INJECT_LIMIT) -> List[Dict]:
    """注入面选择：剔 stale（>28d），按 (importance × 老化权重) 降序，限 `limit` 条。

    注入读路径**禁写盘**（不更新 last_access）——写盘由夜间活跑单独负责。
    """
    scored = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        tier, weight = age_tier(r, now)
        if tier == "stale":
            continue
        try:
            imp = float(r.get("importance") or 3)
        except (TypeError, ValueError):
            imp = 3.0
        scored.append((imp * weight, ts_key(r), r))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [t[2] for t in scored[: int(limit)]]


def ts_key(entry: Dict) -> float:
    return _parse_iso(entry.get("created_at")) or 0.0


def apply_accepted(data: Dict, accepted: Iterable[Dict], now: float) -> int:
    """把过门条目 append 进 `memory.learned_from_sessions`（只增不改）。

    - 独立键：不碰 kd/lp/bc 三数组（蒸馏每晚重写它们，混进去会被冲掉）。
    - 幂等：同 memory_id 已存在则跳过（重跑不重复入账）。
    - 返回实际新增条数。
    """
    memory = data.setdefault("memory", {})
    rows = memory.get(TARGET_KEY)
    if not isinstance(rows, list):
        rows = []
        memory[TARGET_KEY] = rows
    existing = _existing_ids(rows)
    added = 0
    for cand in accepted or []:
        mid = str(cand.get("memory_id") or "")
        if not mid or mid in existing:
            continue
        entry = {
            "lessons": cand.get("lessons"),
            "memory_id": mid,
            "created_at": _iso(now),
            "importance": int(cand.get("importance") or 3),
            "evidence": cand.get("evidence") or [],
            "source": "session_reflect",
        }
        rows.append(entry)
        existing.add(mid)
        added += 1
    return added


# ── 消费位状态 ──────────────────────────────────────────────────────────────
def get_state(data: Dict) -> Dict:
    memory = (data or {}).get("memory") if isinstance(data, dict) else None
    st = (memory or {}).get(STATE_KEY) if isinstance(memory, dict) else None
    if not isinstance(st, dict):
        return {"cursor": 0, "last_run": None, "sessions": 0,
                "month": None, "month_spend": 0.0}
    # F1（2026-12-04 收尾整改）：month / month_spend 是月度预算闸的**唯一**读面，
    # 修前 get_state/set_state 都只认三键 ⇒ 月账每次被抹掉，¥30/月 退化为单次闸。
    return {
        "cursor": int(st.get("cursor") or 0),
        "last_run": st.get("last_run"),
        "sessions": int(st.get("sessions") or 0),
        "month": st.get("month"),
        "month_spend": round(float(st.get("month_spend") or 0.0), 6),
    }


def set_state(data: Dict, cursor: int, last_run: Optional[str], sessions: int = 0) -> None:
    """写状态三键；**已存在的月账键（month / month_spend）原样留住**。

    F1（2026-12-04 收尾整改）：修前此处整 dict 重建 ⇒ 每次 set_state 都顺手抹掉
    month/month_spend，`budget_allows` 于是永远读到「本月已花 0」⇒ 月度闸退化。
    留住而不是「补默认值」：无月账时不伪造键（缺失即未花费，语义由 budget_allows 给）。
    """
    memory = data.setdefault("memory", {})
    prev = memory.get(STATE_KEY) if isinstance(memory.get(STATE_KEY), dict) else {}
    st = {
        "cursor": int(cursor),
        "last_run": last_run,
        "sessions": int(sessions),
    }
    for k in ("month", "month_spend"):
        if k in prev:
            st[k] = prev[k]
    memory[STATE_KEY] = st



def has_state(data: Dict) -> bool:
    """`memory.session_reflect_state` 是否**真的存在**。

    与 `get_state()` 的分界（2026-12-04 D2 二次打回 · 判断件一）：
    `get_state()` 把「缺键」与「显式 cursor=0」都压成 0，调用方无法区分
    「首跑（从未初始化）」与「有人显式把消费位重置到 0」。前者必须给基线（只学新消息），
    后者必须被尊重（照常从 0 取）；所以「键在不在」单独成函数，不改 `get_state()` 的返回值
    （既有调用方语义不变）。
    """
    memory = (data or {}).get("memory") if isinstance(data, dict) else None
    if not isinstance(memory, dict):
        return False
    return isinstance(memory.get(STATE_KEY), dict)


def max_rowid(conn: sqlite3.Connection) -> int:
    """库内当前最大消息 rowid；空库回 0。缺键首跑拿它当基线。"""
    try:
        row = conn.execute("SELECT COALESCE(MAX(id), 0) AS top FROM messages").fetchone()
    except sqlite3.Error:
        return 0
    if row is None:
        return 0
    try:
        return int(row["top"] or 0)
    except (IndexError, KeyError, TypeError):
        return int(row[0] or 0)



# ── 提示词（判断层，不是工具技巧）──────────────────────────────────────────
MAP_SYSTEM = (
    "你是 Mimir 的会话复盘器。只提炼**判断层**教训：这次何事做对/做错、为什么、"
    "下次怎么做。禁止输出工具操作技巧、命令用法、格式规范、代码片段。"
)

MAP_TMPL = """下面是 Mimir（同一智能体）与刘哥的一段真实会话（{session_id}），
逐行格式 `<rowid> [role] 正文`。请提炼 0-3 条判断层教训。

判据（硬要求）：
1. 只写判断层：做对了什么/做错了什么 → 为什么（根因）→ 下次怎么做。
2. 每条必须带证据指针：你实际读到的 `<rowid>`（可多条）。
3. 不写工具操作技巧、不写命令、不写「要仔细/要认真」这类空话。
4. 没有值得记的判断层教训 ⇒ 返回空数组，不要凑数。

只输出 JSON：
{{"lessons": [{{"lessons": "…", "evidence": [{{"session_file": "{session_file}", "message_rowid": 123, "session_id": "{session_id}"}}], "why": "…", "next_time": "…"}}]}}

会话正文：
{transcript}
"""

REDUCE_TMPL = """下面是同一夜多个会话各自提炼的判断层教训（JSON 数组拼接）。
请合并去重，输出最多 5 条，保持字段不变（lessons/evidence/why/next_time）。
合并规则：语义相同的合成一条并**合并证据数组**（不许丢证据）；不同会话各自出现过的才算候选。
只输出 JSON：{{"lessons": [...]}}

候选：
{candidates}
"""


def build_map_prompt(session_id: str, session_file: str, rows: Sequence[Dict],
                     max_chars: int = 12000) -> str:
    lines = []
    used = 0
    for r in rows:
        body = " ".join(str(r.get("content") or "").split())
        if len(body) > 1200:
            body = body[:1200] + "…"
        line = "%s [%s] %s" % (r.get("rowid"), r.get("role"), body)
        used += len(line) + 1
        if used > max_chars:
            break
        lines.append(line)
    return MAP_TMPL.format(
        session_id=session_id,
        session_file=session_file,
        transcript="\n".join(lines),
    )


def build_reduce_prompt(candidates: Sequence[Dict]) -> str:
    import json as _json

    return REDUCE_TMPL.format(
        candidates=_json.dumps(list(candidates), ensure_ascii=False, indent=1)[:16000]
    )


def parse_lessons(content: str) -> List[Dict]:
    """剥 ``` 围栏 + 解析；解析失败返回 []（禁把坏 JSON 当 0 条教训静默吞掉——
    调用方据 `error` 字段告警，见 run()）。"""
    import json as _json

    text = (content or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        text = text.rsplit("```", 1)[0].strip()
    try:
        obj = _json.loads(text)
    except (ValueError, TypeError):
        return []
    if isinstance(obj, dict):
        obj = obj.get("lessons") or []
    if not isinstance(obj, list):
        return []
    return [c for c in obj if isinstance(c, dict)]


# ── LLM I/O（唯一网络边界，独立成函数便于离线替身）────────────────────────
def estimate_cost(tokens_in: int, tokens_out: int) -> float:
    """估算人民币费用（口径见文件头；不是账单）。"""
    return round(
        float(tokens_in or 0) / 1e6 * PRICE_IN_PER_M + float(tokens_out or 0) / 1e6 * PRICE_OUT_PER_M,
        6,
    )


async def _post_chat(prompt: str, max_tokens: int, api_key: str, base_url: str):
    import aiohttp

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": MAP_SYSTEM},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": TEMPERATURE,
        # JSON 模式：免掉「说一段话再给 JSON」的解析失败（失败会进 errors，不静默）
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": "Bearer %s" % api_key, "Content-Type": "application/json"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as session:
        async with session.post(
            "%s/v1/chat/completions" % base_url, json=payload, headers=headers
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                return None, "LLM HTTP %s: %s" % (resp.status, body[:200])
            return await resp.json(), None


def _resolve_creds() -> Tuple[str, str]:
    from agent.provider_registry import resolve_api_key_provider_credentials

    creds = resolve_api_key_provider_credentials("deepseek") or {}
    key = creds.get("api_key") or ""
    base = creds.get("base_url") or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    return key, base


def call_llm(prompt: str, max_tokens: int = MAP_MAX_TOKENS) -> Tuple[str, Dict]:
    """同步封装（cron / 脚本用）。返回 (content, usage)；失败 content='' 且 usage.error 带原因。

    可观测性：错误不静默——`usage["error"]` 由 run() 汇总进报告的 `errors` 字段。
    """
    import asyncio

    key, base = _resolve_creds()
    if not key:
        return "", {"error": "no_credentials", "prompt_tokens": 0, "completion_tokens": 0}
    try:
        result, err = asyncio.run(_post_chat(prompt, max_tokens, key, base))
    except Exception as exc:  # noqa: BLE001 — 边界：网络/异步异常统一成 error 字段
        return "", {"error": "exception: %s" % exc, "prompt_tokens": 0, "completion_tokens": 0}
    if err or not isinstance(result, dict):
        return "", {"error": err or "bad_response", "prompt_tokens": 0, "completion_tokens": 0}
    choices = result.get("choices") or []
    if not choices:
        return "", {"error": "empty_choices", "prompt_tokens": 0, "completion_tokens": 0}
    content = ((choices[0].get("message") or {}).get("content")) or ""
    usage = result.get("usage") or {}
    return content, {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "finish_reason": choices[0].get("finish_reason"),
        "error": None,
    }


def _llm_with_retry(prompt: str, max_tokens: int, llm) -> Tuple[str, Dict]:
    """截断（finish_reason == 'length'）⇒ 预算翻倍重发**一次**。

    为什么必须重发：截断的 JSON 一定解析失败，若不重发，「输出预算不够」会被读成
    「这段会话没有值得记的教训」——失败被读成健康（同族先例：dream 的 plan_dream_retry）。
    """
    content, usage = llm(prompt, max_tokens)
    if str(usage.get("finish_reason") or "") == "length":
        content2, usage2 = llm(prompt, max(2 * int(max_tokens), max_tokens))
        usage2 = dict(usage2)
        usage2["prompt_tokens"] = int(usage2.get("prompt_tokens") or 0) + int(
            usage.get("prompt_tokens") or 0
        )
        usage2["completion_tokens"] = int(usage2.get("completion_tokens") or 0) + int(
            usage.get("completion_tokens") or 0
        )
        usage2["retried"] = True
        if usage2.get("error") is None:
            return content2, usage2
    return content, usage


def map_reduce_llm(groups: Dict[str, List[Dict]], llm=call_llm,
                   session_file_fmt: str = "data/sessions/%s.jsonl") -> Tuple[List[Dict], Dict]:
    """map（逐会话）→ reduce（合并）。返回 (candidates, usage_stats)。"""
    stats = {"map_calls": 0, "reduce_calls": 0, "prompt_tokens": 0,
             "completion_tokens": 0, "errors": []}
    partials: List[Dict] = []
    for sid, rows in groups.items():
        prompt = build_map_prompt(sid, session_file_fmt % sid, rows)
        content, usage = _llm_with_retry(prompt, MAP_MAX_TOKENS, llm)
        stats["map_calls"] += 1
        stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
        if usage.get("error"):
            stats["errors"].append({"stage": "map", "session": sid, "error": usage["error"]})
            continue
        parsed = parse_lessons(content)
        if not parsed and content.strip():
            # 可观测性：产出非空却解不出 ⇒ 是解析/截断问题，不是「没有教训」。
            stats["errors"].append({
                "stage": "parse_map", "session": sid,
                "finish_reason": usage.get("finish_reason"),
                "chars": len(content), "tail": content[-160:],
            })
        partials.extend(parsed)
    if not partials:
        return [], stats
    content, usage = _llm_with_retry(build_reduce_prompt(partials), REDUCE_MAX_TOKENS, llm)
    stats["reduce_calls"] += 1
    stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
    stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
    if usage.get("error"):
        stats["errors"].append({"stage": "reduce", "error": usage["error"]})
        return partials, stats
    merged = parse_lessons(content)
    if not merged and content.strip():
        stats["errors"].append({
            "stage": "parse_reduce", "finish_reason": usage.get("finish_reason"),
            "chars": len(content), "tail": content[-160:],
        })
    return (merged or partials), stats


# ── 预算闸 + 失败告警（复用 dream 的告警件，不新造通道）─────────────────────
def _month_key(now: float) -> str:
    return datetime.fromtimestamp(float(now)).strftime("%Y-%m")


def budget_allows(data: Dict, now: float, cost: float) -> bool:
    """月度预算闸：本月已花 + 本次估算 > 封顶 ⇒ False（调用方停写并回执）。"""
    st = ((data or {}).get("memory") or {}).get(STATE_KEY) or {}
    spent = float(st.get("month_spend") or 0.0) if st.get("month") == _month_key(now) else 0.0
    return spent + float(cost or 0.0) <= MONTH_BUDGET_CNY


def record_spend(data: Dict, now: float, cost: float) -> None:
    memory = data.setdefault("memory", {})
    st = memory.get(STATE_KEY) if isinstance(memory.get(STATE_KEY), dict) else {}
    if st.get("month") != _month_key(now):
        st = dict(st, month=_month_key(now), month_spend=0.0)
    st["month_spend"] = round(float(st.get("month_spend") or 0.0) + float(cost or 0.0), 6)
    memory[STATE_KEY] = st


def notify_failure(report: Dict) -> Optional[str]:
    """失败出声：把本轮错误**追加**进 dream 的未解决告警件（同一份，不新造通道）。

    只 append、不覆盖（覆盖会抹掉 dream 自己的告警态证据）。返回写入路径或 None。
    """
    errors = report.get("errors") or []
    if not errors:
        return None
    try:
        from agent.dream_memory import _alarm_file_path
    except Exception:  # noqa: BLE001 — 告警件不可用时只记日志，不阻断主流程
        return None
    path = _alarm_file_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n## 会话相提炼失败（session_reflect）\n")
            for e in errors[:10]:
                fh.write("- %s\n" % str(e)[:300])
    except OSError:
        return None
    return path


# ── 主流程 ──────────────────────────────────────────────────────────────────
def run(
    db_path,
    persistent_path,
    now: Optional[float] = None,
    dry_run: bool = True,
    llm=None,
    limit: int = 4000,
    per_night: int = MAX_PER_NIGHT,
    only_day: Optional[str] = None,
) -> Dict:
    """取数 → 剔噪 → 提炼 → 五道门 → （非 dry-run 且开关开）写回。"""
    import json
    import time

    now = float(now if now is not None else time.time())
    report: Dict = {
        "enabled": is_enabled(),
        "dry_run": bool(dry_run),
        "wrote": False,
        "read_messages": 0,
        "read_sessions": 0,
        "interactive_messages": 0,
        "candidates": 0,
        "accepted": 0,
        "rejected": [],
        "tokens_in": 0,
        "tokens_out": 0,
        "cost_cny": 0.0,
        "errors": [],
        "examples": [],
        "cursor_before": 0,
        "cursor_after": 0,
    }
    data: Dict = {}
    if os.path.isfile(str(persistent_path)):
        try:
            with open(persistent_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            report["errors"].append({"stage": "load_persistent", "error": str(exc)})
            data = {}
    state = get_state(data)
    state_initialized = has_state(data)
    fetch_cursor = int(state["cursor"])
    report["cursor_before"] = state["cursor"]

    if not report["enabled"] and not dry_run:
        report["skipped"] = "switch_off"
        return report

    try:
        conn = connect_ro(db_path)
        if only_day:
            # 定点 dry-run：按日取会话（不受 cursor 限制，也不推进 cursor 之外的假设）
            keep = sessions_in_day(conn, only_day)
            raw = fetch_messages(conn, cursor=0, limit=limit, session_ids=keep)
            fetch_cursor = 0
        else:
            if not state_initialized:
                # 缺键首跑：以库内当前最大 rowid 为基线——只学此后新消息，**不回溯**。
                # 实证（2026-12-04 卡 §6.5）：cursor=0 会命中 rowid 889–21616 的旧会话，
                # 63 会话 / 1,681,204 字符 / ≈¥1.10 一夜，且 cursor 只推到 21616
                #（离 164623 还差 14 万行）⇒ 连续多夜重复烧钱，产出的是陈旧教训。
                # 显式 cursor=0（键存在）不在此列：那是有人主动重置，照常取。
                fetch_cursor = max_rowid(conn)
                report["cursor_baseline"] = fetch_cursor
                report["cursor_baseline_reason"] = "state_key_absent"
            raw = fetch_messages(conn, cursor=fetch_cursor, limit=limit)
        filtered = filter_messages(raw)
    except sqlite3.Error as exc:
        report["errors"].append({"stage": "fetch", "error": str(exc)})
        return report

    groups = group_by_session(filtered)
    report["read_messages"] = len(raw)
    report["read_sessions"] = len({r.get("session_id") for r in raw})
    report["interactive_messages"] = len(filtered)
    report["cursor_after"] = next_cursor(raw, max(fetch_cursor, int(state["cursor"])))

    usage_stats = {"prompt_tokens": 0, "completion_tokens": 0, "errors": []}
    candidates: List[Dict] = []
    if groups:
        candidates, usage_stats = map_reduce_llm(groups, llm=llm or call_llm)
    report["candidates"] = len(candidates)
    report["tokens_in"] = usage_stats.get("prompt_tokens", 0)
    report["tokens_out"] = usage_stats.get("completion_tokens", 0)
    report["cost_cny"] = estimate_cost(report["tokens_in"], report["tokens_out"])
    report["errors"].extend(usage_stats.get("errors") or [])

    existing = (data.get("memory") or {}).get(TARGET_KEY) or []
    accepted, rejected = gate_candidates(candidates, existing=existing, per_night=per_night,
                                         already=_added_same_day(existing, now))
    report["accepted"] = len(accepted)
    report["rejected"] = [{"reason": r.get("reason"),
                           "lessons": (r.get("candidate") or {}).get("lessons", "")[:80]
                           if isinstance(r.get("candidate"), dict) else ""}
                          for r in rejected]
    report["examples"] = [
        {"lessons": a.get("lessons"),
         "evidence": a.get("evidence"),
         "why": a.get("why"), "next_time": a.get("next_time")}
        for a in accepted[:2]
    ]

    if report["errors"]:
        report["alarm_file"] = notify_failure(report)

    if dry_run or not report["enabled"]:
        return report

    if not budget_allows(data, now, report["cost_cny"]):
        report["budget_stop"] = True
        report["errors"].append({
            "stage": "budget",
            "error": "month_budget_exceeded",
            "cost_cny": report["cost_cny"],
            "cap_cny": MONTH_BUDGET_CNY,
        })
        notify_failure(report)
        return report

    # ── 落盘：走 persistent_store 单写窗口（F0/F1 · 2026-12-04 收尾整改）─────
    # 修前：裸 `+ ".tmp"` → json.dump(data) → os.replace 整文件覆盖。本进程「读盘→写盘」
    # 之间若有 agent 会话结束保存，对方新写的条目与推进的进度会被盖回旧值（反向丢更新）。
    # 修后：锁内重读活文件，只并入**本轮增量**，其余（他方新增条目 / 他方推进的游标与
    # 会话计数 / 三数组）一律以锁内值为准，不做整体覆盖。
    from pathlib import Path as _Path
    from agent import persistent_store as _ps

    _target = _Path(str(persistent_path))
    if not _target.exists():  # 首跑无文件：先落下空骨架（否则单写窗口拒绝在空库上开窗）
        _ps.save({"memory": {}}, path=_target)

    def _mutate(live: Dict) -> None:
        report["added"] = apply_accepted(live, accepted, now=now)
        live_state = get_state(live)
        set_state(
            live,
            # 游标只进不退：他方（或本进程早前一次运行）推进过的不许被本轮盖回。
            cursor=max(int(live_state.get("cursor") or 0), int(report["cursor_after"])),
            last_run=_iso(now),
            sessions=int(live_state.get("sessions") or 0) + int(report["read_sessions"]),
        )
        record_spend(live, now, report["cost_cny"])  # 先计账、再随同一次原子落盘写出

    try:
        _ps.read_modify_write(_mutate, path=_target)
        report["wrote"] = True
    except (OSError, RuntimeError, ValueError) as exc:
        report["errors"].append({"stage": "write", "error": str(exc)})
    return report
