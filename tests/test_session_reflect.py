"""R4 会话相 D1 回归：消费位 / 剔噪 / 五道门 / 独立键 / 开关 / 老化（2026-12-04 刘哥批）。

护的是什么事故
--------------
1. 消费位不单调 ⇒ 同一段会话被反复提炼（重复入账）或漏取（记忆缺口）。
2. tool 消息与 nudge 模板入 prompt ⇒ token 烧在系统注入上。
3. 门只靠「模型觉得重要」⇒ 单次偶发被写成永久教训（把噪声写成知识）。
4. 写回混进 kd/lp/bc 三数组 ⇒ 蒸馏每晚重写会把会话相教训冲掉（数据无声消失）。
5. 开关关着还写盘 = 无回滚能力。

变异点（关键）：把 gate_candidates 的 G1 改成「任意 1 条即过」，
test_gate_requires_two_sessions 与 test_gate_accepts_two_occurrences_same_session 必失败。
"""
import hashlib
import json
import sqlite3

import pytest

import agent.session_reflect as sr

DDL = """
CREATE TABLE sessions (session_id TEXT PRIMARY KEY, source TEXT, started_at REAL,
                       ended_at REAL, title TEXT, message_count INTEGER DEFAULT 0);
CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT,
                       content TEXT, tool_name TEXT, timestamp REAL, seq integer);
"""


def _mk_db(tmp_path, rows, sessions=(("s1", "Platform.FEISHU"), ("s2", "Platform.FEISHU"))):
    path = tmp_path / "sessions_search.db"
    conn = sqlite3.connect(path)
    conn.executescript(DDL)
    for sid, src in sessions:
        conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?)", (sid, src, 0, 0, "t", 0))
    for r in rows:
        conn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, timestamp, seq)"
            " VALUES (?,?,?,?,?,?)", r)
    conn.commit()
    return path


def _cand(text, sessions=("s1", "s2"), rowids=None):
    rowids = rowids or tuple(range(1, len(sessions) + 1))
    return {
        "lessons": text,
        "evidence": [
            {"session_file": "data/sessions/%s.jsonl" % s, "message_rowid": r,
             "session_id": s}
            for s, r in zip(sessions, rowids)
        ],
    }


# ── ① 消费位 ────────────────────────────────────────────────────────────────
def test_cursor_monotonic(tmp_path):
    db = _mk_db(tmp_path, [("s1", "user", "a", None, 1.0, 1),
                           ("s1", "assistant", "b", None, 2.0, 2),
                           ("s2", "user", "c", None, 3.0, 1)])
    conn = sr.connect_ro(db)
    first = sr.fetch_messages(conn, cursor=0)
    assert [m["rowid"] for m in first] == [1, 2, 3]
    cursor = sr.next_cursor(first, 0)
    assert cursor == 3
    assert sr.fetch_messages(conn, cursor=cursor) == []
    conn.close()
    # 只读连接不能写：新行由独立可写连接插入（模拟活体库增长）
    rw = sqlite3.connect(db)
    rw.execute("INSERT INTO messages (session_id, role, content, timestamp, seq)"
               " VALUES ('s2','user','d',4.0,2)")
    rw.commit()
    rw.close()
    tail = sr.fetch_messages(sr.connect_ro(db), cursor=cursor)
    assert [m["rowid"] for m in tail] == [4]
    assert sr.next_cursor(tail, cursor) == 4


def test_cursor_never_regresses():
    assert sr.next_cursor([{"rowid": 7}], 9) == 9
    assert sr.next_cursor([], 9) == 9


def test_filters_tool_and_nudge(tmp_path):
    db = _mk_db(tmp_path, [
        ("s1", "user", "正常提问", None, 1.0, 1),
        ("s1", "tool", "工具回包", "search", 2.0, 2),
        ("s1", "user", "【空跑闸门】本 run 已连续 4 轮只读", None, 3.0, 3),
        ("s1", "user", "[MIMIR_PARALLEL_READ_NUDGE] 并行", None, 4.0, 4),
        ("s1", "assistant", "[读闸] 你已重复读取", None, 5.0, 5),
        ("s1", "assistant", "正常回答", None, 6.0, 6),
    ])
    rows = sr.fetch_messages(sr.connect_ro(db), cursor=0)
    kept = sr.filter_messages(rows)
    assert [m["rowid"] for m in kept] == [1, 6]


def test_only_interactive_sessions(tmp_path):
    db = _mk_db(tmp_path,
                [("s1", "user", "人说的", None, 1.0, 1),
                 ("s9", "user", "机器生成的", None, 2.0, 1)],
                sessions=(("s1", "Platform.FEISHU"), ("s9", "unknown")))
    rows = sr.fetch_messages(sr.connect_ro(db), cursor=0)
    assert [m["session_id"] for m in rows] == ["s1"]


# ── ② 五道门 ────────────────────────────────────────────────────────────────
def test_gate_requires_two_sessions():
    ok, rej = sr.gate_candidates([_cand("教训A")], existing=[])
    assert len(ok) == 1 and rej == []
    only_one = {"lessons": "教训B", "evidence": [
        {"session_file": "data/sessions/s1.jsonl", "message_rowid": 1, "session_id": "s1"}]}
    ok, rej = sr.gate_candidates([only_one], existing=[])
    assert ok == [] and rej[0]["reason"] == "G1_not_reproduced"


def test_gate_accepts_two_occurrences_same_session():
    twice = {"lessons": "教训C", "evidence": [
        {"session_file": "data/sessions/s1.jsonl", "message_rowid": 11, "session_id": "s1"},
        {"session_file": "data/sessions/s1.jsonl", "message_rowid": 12, "session_id": "s1"}]}
    ok, _ = sr.gate_candidates([twice], existing=[])
    assert len(ok) == 1


def test_gate_rejects_duplicate_rowid_as_single_occurrence():
    """同一条消息重复列进 evidence ≠ 两次出现（否则 G1 可刷）。"""
    dup = {"lessons": "教训D", "evidence": [
        {"session_file": "data/sessions/s1.jsonl", "message_rowid": 11, "session_id": "s1"},
        {"session_file": "data/sessions/s1.jsonl", "message_rowid": 11, "session_id": "s1"}]}
    ok, rej = sr.gate_candidates([dup], existing=[])
    assert ok == [] and rej[0]["reason"] == "G1_not_reproduced"


def test_gate_requires_evidence_pointer():
    bad = {"lessons": "教训E", "evidence": [{"session_file": "data/sessions/s1.jsonl"}]}
    ok, rej = sr.gate_candidates([bad], existing=[])
    assert ok == [] and rej[0]["reason"] == "G3_evidence_missing"
    no_ev = {"lessons": "教训F", "evidence": []}
    ok, rej = sr.gate_candidates([no_ev], existing=[])
    assert ok == [] and rej[0]["reason"] == "G3_evidence_missing"


def test_gate_dedupes_by_memory_id():
    from agent.dream_memory import memory_id

    existing = [{"lessons": "教训A", "memory_id": memory_id("教训A")}]
    ok, rej = sr.gate_candidates([_cand("教训A")], existing=existing)
    assert ok == [] and rej[0]["reason"] == "G2_duplicate"


def test_gate_quota_three_per_night():
    cands = [_cand("教训%d" % i, sessions=("s1", "s2"), rowids=(i, i + 10)) for i in range(5)]
    ok, rej = sr.gate_candidates(cands, existing=[], per_night=3)
    assert len(ok) == 3
    assert [r["reason"] for r in rej] == ["G4_quota"] * 2


# ── ④ 写回：独立键 / 只增不改 ────────────────────────────────────────────────
def test_apply_append_only_and_independent_key():
    kd = [{"decision": "d1", "created_at": "2026-01-01T00:00:00+00:00"}]
    lp = [{"pattern": "p1", "created_at": "2026-01-01T00:00:00+00:00"}]
    bc = [{"rule": "r1"}]
    data = {"memory": {"key_decisions": kd, "learned_patterns": lp,
                       "behavioral_constraints": bc}}

    def sha(obj):
        return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False)
                            .encode()).hexdigest()

    before = (sha(kd), sha(lp), sha(bc))
    ok, _ = sr.gate_candidates([_cand("教训A"), _cand("教训B", rowids=(21, 22))], existing=[])
    sr.apply_accepted(data, ok, now=1_800_000_000.0)
    after = (sha(data["memory"]["key_decisions"]), sha(data["memory"]["learned_patterns"]),
             sha(data["memory"]["behavioral_constraints"]))
    assert before == after
    lfs = data["memory"][sr.TARGET_KEY]
    assert [e["lessons"] for e in lfs] == ["教训A", "教训B"]
    assert all(e["memory_id"] for e in lfs)


def test_apply_twice_does_not_duplicate():
    data = {"memory": {}}
    ok, _ = sr.gate_candidates([_cand("教训A")], existing=[])
    sr.apply_accepted(data, ok, now=1_800_000_000.0)
    ok2, rej2 = sr.gate_candidates([_cand("教训A")], existing=data["memory"][sr.TARGET_KEY])
    assert ok2 == [] and rej2[0]["reason"] == "G2_duplicate"
    sr.apply_accepted(data, ok2, now=1_800_000_000.0)
    assert len(data["memory"][sr.TARGET_KEY]) == 1


def test_apply_does_not_rewrite_existing_body():
    old = {"lessons": "老教训", "memory_id": "abc",
           "created_at": "2026-01-01T00:00:00+00:00", "importance": 3}
    data = {"memory": {sr.TARGET_KEY: [dict(old)]}}
    ok, _ = sr.gate_candidates([_cand("新教训")], existing=data["memory"][sr.TARGET_KEY])
    sr.apply_accepted(data, ok, now=1_800_000_000.0)
    assert data["memory"][sr.TARGET_KEY][0] == old


# ── ⑤ 开关 ──────────────────────────────────────────────────────────────────
def test_switch_off_means_zero_write(tmp_path, monkeypatch):
    pj = tmp_path / "persistent.json"
    pj.write_text(json.dumps({"memory": {}}), encoding="utf-8")
    before = pj.read_bytes()
    db = _mk_db(tmp_path, [("s1", "user", "问题", None, 1.0, 1),
                           ("s2", "user", "问题2", None, 2.0, 1)])
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "0")
    rep = sr.run(db_path=db, persistent_path=pj, now=1_800_000_000.0, dry_run=False)
    assert rep["enabled"] is False
    assert rep["wrote"] is False
    assert pj.read_bytes() == before


def test_switch_default_is_off(monkeypatch):
    monkeypatch.delenv("MIMIR_SESSION_REFLECT", raising=False)
    assert sr.is_enabled() is False
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    assert sr.is_enabled() is True


# ── 老化 + 注入选择 ─────────────────────────────────────────────────────────
def test_aging_tiers_deterministic():
    now = 1_800_000_000.0
    fresh = {"created_at": sr._iso(now - 1 * 86400)}
    aging = {"created_at": sr._iso(now - 14 * 86400)}
    stale = {"created_at": sr._iso(now - 40 * 86400)}
    assert sr.age_tier(fresh, now)[0] == "fresh"
    assert sr.age_tier(aging, now)[0] == "aging"
    assert sr.age_tier(stale, now)[0] == "stale"
    assert sr.age_tier(fresh, now) == sr.age_tier(fresh, now)


def test_injection_selects_two_and_skips_stale():
    now = 1_800_000_000.0
    rows = [
        {"lessons": "A", "created_at": sr._iso(now - 1 * 86400), "importance": 5},
        {"lessons": "B", "created_at": sr._iso(now - 2 * 86400), "importance": 4},
        {"lessons": "C", "created_at": sr._iso(now - 3 * 86400), "importance": 3},
        {"lessons": "D", "created_at": sr._iso(now - 60 * 86400), "importance": 9},
    ]
    got = sr.select_for_injection(rows, now=now, limit=2)
    assert [r["lessons"] for r in got] == ["A", "B"]


def test_state_roundtrip(tmp_path):
    pj = tmp_path / "persistent.json"
    pj.write_text(json.dumps({"memory": {}}), encoding="utf-8")
    data = json.loads(pj.read_text())
    sr.set_state(data, cursor=42, last_run="2026-12-04T02:00:00+00:00", sessions=3)
    pj.write_text(json.dumps(data), encoding="utf-8")
    st = sr.get_state(json.loads(pj.read_text()))
    assert st["cursor"] == 42 and st["sessions"] == 3
    st0 = sr.get_state({"memory": {}})
    assert (st0["cursor"], st0["last_run"], st0["sessions"]) == (0, None, 0)
    # F1：月账键必须出现在读面（否则 budget_allows 永远按「本月 0 花费」算）
    assert st0["month"] is None and st0["month_spend"] == 0.0


# ── 注入面（prompt_builder 活体路径）────────────────────────────────────────
def _write_persistent(tmp_path, memory):
    (tmp_path / "data").mkdir(exist_ok=True)
    pj = tmp_path / "data" / "persistent.json"
    pj.write_text(json.dumps({"memory": memory}, ensure_ascii=False), encoding="utf-8")
    return pj


def _patch_paths(monkeypatch, tmp_path):
    import mimir_constants

    monkeypatch.setattr(mimir_constants, "get_mimir_data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(mimir_constants, "get_mimir_home", lambda: tmp_path)


def test_injection_section_limited_to_two(tmp_path, monkeypatch):
    import time as _t

    import agent.prompt_builder as pb

    now = _t.time()
    _write_persistent(tmp_path, {sr.TARGET_KEY: [
        {"lessons": "教训一", "created_at": sr._iso(now - 86400), "importance": 5},
        {"lessons": "教训二", "created_at": sr._iso(now - 2 * 86400), "importance": 4},
        {"lessons": "教训三", "created_at": sr._iso(now - 3 * 86400), "importance": 3},
        {"lessons": "陈旧教训", "created_at": sr._iso(now - 60 * 86400), "importance": 9},
    ]})
    _patch_paths(monkeypatch, tmp_path)
    out = pb._build_cross_session_context()
    assert "会话相教训(2):" in out
    assert "教训一" in out and "教训二" in out
    assert "教训三" not in out and "陈旧教训" not in out


def test_injection_section_env_zero_suppresses(tmp_path, monkeypatch):
    import time as _t

    import agent.prompt_builder as pb

    now = _t.time()
    _write_persistent(tmp_path, {sr.TARGET_KEY: [
        {"lessons": "教训一", "created_at": sr._iso(now - 86400), "importance": 5},
    ]})
    _patch_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("MIMIR_CROSS_SESSION_REFLECT_MAX", "0")
    out = pb._build_cross_session_context()
    assert "会话相教训" not in out


def test_injection_does_not_export_to_other_arrays(tmp_path, monkeypatch):
    """注入面只读 TARGET_KEY：kd/lp/bc 段落里不得出现会话相教训。"""
    import time as _t

    import agent.prompt_builder as pb

    now = _t.time()
    _write_persistent(tmp_path, {
        "key_decisions": [{"decision": "决策甲"}],
        "learned_patterns": [{"pattern": "模式乙"}],
        "behavioral_constraints": [{"rule": "约束丙"}],
        sr.TARGET_KEY: [{"lessons": "会话相丁", "created_at": sr._iso(now - 3600),
                         "importance": 5}],
    })
    _patch_paths(monkeypatch, tmp_path)
    out = pb._build_cross_session_context()
    assert "会话相教训(1):" in out
    assert out.index("会话相丁") > out.index("行为约束")


# ── 预算闸 / 截断重发 / 失败出声 ────────────────────────────────────────────
def _stub_llm(payload):
    import json as _j

    def _call(prompt, max_tokens):
        return _j.dumps(payload, ensure_ascii=False), {
            "prompt_tokens": 100, "completion_tokens": 50,
            "finish_reason": "stop", "error": None,
        }

    return _call


def test_budget_stop_blocks_write(tmp_path, monkeypatch):
    import time as _t

    month = sr._month_key(_t.time())
    pj = tmp_path / "persistent.json"
    seed = {"memory": {sr.STATE_KEY: {
        "cursor": 0, "last_run": None, "sessions": 0,
        "month": month, "month_spend": sr.MONTH_BUDGET_CNY}}}
    pj.write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8")
    before = pj.read_bytes()
    db = _mk_db(tmp_path, [("s1", "user", "问题一", None, 1.0, 1),
                           ("s2", "user", "问题二", None, 2.0, 1)])
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    monkeypatch.setattr(sr, "notify_failure", lambda rep: None)
    rep = sr.run(db_path=db, persistent_path=pj, dry_run=False,
                 llm=_stub_llm({"lessons": [_cand("预算闸教训")]}))
    assert rep["wrote"] is False
    assert rep.get("budget_stop") is True
    assert pj.read_bytes() == before


def test_budget_allows_under_cap():
    now = 1_800_000_000.0
    data = {"memory": {sr.STATE_KEY: {"month": sr._month_key(now), "month_spend": 1.0}}}
    assert sr.budget_allows(data, now, 0.5) is True
    assert sr.budget_allows(data, now, 40.0) is False


def test_record_spend_accumulates_and_resets_month():
    now = 1_800_000_000.0
    data = {"memory": {}}
    sr.record_spend(data, now, 1.5)
    sr.record_spend(data, now, 2.5)
    assert data["memory"][sr.STATE_KEY]["month_spend"] == 4.0
    assert data["memory"][sr.STATE_KEY]["month"] == sr._month_key(now)


def test_llm_retry_on_truncation():
    calls = []

    def fake(prompt, max_tokens):
        calls.append(max_tokens)
        if len(calls) == 1:
            return '{"lessons": [{"lessons": "半截', {
                "prompt_tokens": 10, "completion_tokens": 20,
                "finish_reason": "length", "error": None}
        return '{"lessons": []}', {"prompt_tokens": 11, "completion_tokens": 21,
                                   "finish_reason": "stop", "error": None}

    content, usage = sr._llm_with_retry("p", 1200, fake)
    assert calls == [1200, 2400]
    assert content == '{"lessons": []}'
    assert usage["prompt_tokens"] == 21 and usage["completion_tokens"] == 41
    assert usage["retried"] is True


def test_notify_failure_appends_to_dream_alarm(tmp_path, monkeypatch):
    import agent.dream_memory as dm

    alarm = tmp_path / "alarm.md"
    alarm.write_text("# 既有告警\n", encoding="utf-8")
    monkeypatch.setattr(dm, "_alarm_file_path", lambda: str(alarm))
    path = sr.notify_failure({"errors": [{"stage": "map", "error": "boom"}]})
    assert path == str(alarm)
    text = alarm.read_text(encoding="utf-8")
    assert "既有告警" in text and "会话相提炼失败" in text and "boom" in text
    assert sr.notify_failure({"errors": []}) is None


# ── ⑤ 幂等 / G4 每夜配额（2026-12-04 D2 实证补丁）───────────────────────────
def test_rerun_same_evidence_is_idempotent(tmp_path, monkeypatch):
    """重跑同一批数据 ⇒ accepted=0（证据位已消费），条数不增。

    护的事故（D2 实测）：memory_id 是文本哈希，重跑时模型换句表述 ⇒ 旧版 G2 只拦逐字
    重复，实测 12-03 数据重跑又入账 3 条（3→6）。
    """
    db = _mk_db(tmp_path, [("s1", "user", "问题一", None, 1.0, 1),
                           ("s2", "user", "问题二", None, 2.0, 1)])
    pj = tmp_path / "persistent.json"
    pj.write_text(json.dumps({"memory": {}}), encoding="utf-8")
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    monkeypatch.setattr(sr, "notify_failure", lambda rep: None)
    cand = _cand("证据已消费的教训")
    # only_day 强制走「按日回灌」路径（cursor=0），这才是重跑同一批数据的真实场景
    only = "1970-01-01"
    first = sr.run(db_path=db, persistent_path=pj, dry_run=False, only_day=only,
                   llm=_stub_llm({"lessons": [cand]}))
    n1 = len(json.loads(pj.read_text())["memory"][sr.TARGET_KEY])
    second = sr.run(db_path=db, persistent_path=pj, dry_run=False, only_day=only,
                    llm=_stub_llm({"lessons": [dict(cand, lessons="换句表述的同一教训")]}))
    n2 = len(json.loads(pj.read_text())["memory"][sr.TARGET_KEY])
    assert first["accepted"] == 1 and n1 == 1
    assert second["accepted"] == 0 and n2 == 1
    assert any(r.get("reason") == "G2b_evidence_consumed" for r in second["rejected"])


def test_quota_counts_entries_added_tonight(tmp_path, monkeypatch):
    """G4 配额按「每夜」计：今夜已入账 2 条 + 候选 2 条 ⇒ 只再收 1 条。

    注意：本用例假定「消费位已初始化」⇒ 必须显式带 STATE_KEY。缺键（= 首跑）
    会走 D2 二次打回的基线分支（不回溯最旧行），那是另一条被测语义。
    """
    import time as _t

    now = _t.time()
    db = _mk_db(tmp_path, [("s1", "user", "问题一", None, 1.0, 1),
                           ("s2", "user", "问题二", None, 2.0, 1)])
    pj = tmp_path / "persistent.json"
    seeded = {"memory": {sr.STATE_KEY: {"cursor": 0, "last_run": None, "sessions": 0},
                        sr.TARGET_KEY: [
        {"lessons": "今夜甲", "memory_id": "seed-a", "created_at": sr._iso(now),
         "importance": 3, "evidence": [{"session_file": "x", "message_rowid": 9001,
                                        "session_id": "s1"}], "source": "session_reflect"},
        {"lessons": "今夜乙", "memory_id": "seed-b", "created_at": sr._iso(now),
         "importance": 3, "evidence": [{"session_file": "x", "message_rowid": 9002,
                                        "session_id": "s2"}], "source": "session_reflect"},
    ]}}
    pj.write_text(json.dumps(seeded, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    monkeypatch.setattr(sr, "notify_failure", lambda rep: None)
    payload = {"lessons": [_cand("候选甲", rowids=(9101, 9102)),
                           _cand("候选乙", rowids=(9103, 9104))]}
    rep = sr.run(db_path=db, persistent_path=pj, dry_run=False,
                 llm=_stub_llm(payload))
    rows = json.loads(pj.read_text())["memory"][sr.TARGET_KEY]
    assert rep["accepted"] == 1, rep
    assert len(rows) == 3
    assert any(r.get("reason") == "G4_quota" for r in rep["rejected"])


# ── ⑥ cursor 缺省行为（2026-12-04 D2 二次打回 · 判断件一）────────────────────
def test_missing_state_key_baselines_to_max_rowid(tmp_path, monkeypatch):
    """缺键首跑 ⇒ 以当前最大 rowid 为基线，**不回溯**最旧 4000 行。

    护的事故（卡 §6.5 实测）：`get_state()` 缺键回 0 ⇒ `fetch_messages(cursor=0)`
    从最旧行取（命中 rowid 889–21616 的旧会话：63 会话 / 168 万字符 / ≈¥1.10 一夜，
    cursor 只推到 21616）⇒ 连续多夜重复烧钱，产出陈旧教训。
    修法：缺键时基线 = `SELECT MAX(id)`，首次只落基线、零 LLM 调用、零花费。
    """
    db = _mk_db(tmp_path, [("s1", "user", "旧问题一", None, 1.0, 1),
                           ("s2", "user", "旧问题二", None, 2.0, 1),
                           ("s1", "assistant", "旧回答", None, 3.0, 2)])
    pj = tmp_path / "persistent.json"
    pj.write_text(json.dumps({"memory": {}}), encoding="utf-8")
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    monkeypatch.setattr(sr, "notify_failure", lambda rep: None)
    calls = []

    def _boom(prompt, max_tokens):  # 基线跑不该有任何 LLM 调用
        calls.append(prompt)
        return '{"lessons": []}', {"prompt_tokens": 0, "completion_tokens": 0,
                                   "finish_reason": "stop", "error": None}

    rep = sr.run(db_path=db, persistent_path=pj, dry_run=False, llm=_boom)
    assert rep["read_messages"] == 0, rep          # 旧行一条没取
    assert rep["read_sessions"] == 0, rep
    assert rep["cursor_baseline"] == 3
    assert rep["cursor_baseline_reason"] == "state_key_absent"
    assert calls == []                            # 没烧 LLM
    assert rep["cost_cny"] == 0.0
    state = json.loads(pj.read_text())["memory"][sr.STATE_KEY]
    assert state["cursor"] == 3                   # 基线落盘 ⇒ 下次只取此后的新行


def test_explicit_state_cursor_zero_is_respected(tmp_path, monkeypatch):
    """键存在且 cursor=0（有人显式重置）⇒ 照常从最旧取，不被基线逻辑劫持。

    「缺键」与「显式 0」必须分开判：把显式重置也改成基线，等于让人无法主动重跑。
    """
    db = _mk_db(tmp_path, [("s1", "user", "问题一", None, 1.0, 1),
                           ("s2", "user", "问题二", None, 2.0, 1)])
    pj = tmp_path / "persistent.json"
    pj.write_text(json.dumps({"memory": {sr.STATE_KEY: {
        "cursor": 0, "last_run": None, "sessions": 0}}}), encoding="utf-8")
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    monkeypatch.setattr(sr, "notify_failure", lambda rep: None)
    rep = sr.run(db_path=db, persistent_path=pj, dry_run=False,
                 llm=_stub_llm({"lessons": []}))
    assert rep["read_messages"] == 2, rep         # 照常取
    assert "cursor_baseline" not in rep            # 未走基线分支
    assert rep["cursor_after"] == 2


# ── ⑦ 收尾整改（F0 反向丢更新 / F1 预算台账落盘）· 2026-12-04 ────────────────
def test_write_window_does_not_clobber_concurrent_update(tmp_path, monkeypatch):
    """F0：本进程「读盘后、写盘前」活文件被他方更新 ⇒ 他方更新不得被整体覆盖盖回。

    护的事故（SRE 深审 P2）：修前 run() 落盘 = 裸 `+ ".tmp"` → json.dump → os.replace，
    写的是本进程开头读到的整份快照 ⇒ 中间若有 agent 会话结束保存（并发写者），
    对方新写的条目、推进的 cursor/sessions、以及三数组都会被盖回旧值（反向丢更新）。
    修后：persistent_store.read_modify_write 在全局写窗口内**重读**，只并入本轮增量。
    """
    import time as _t

    db = _mk_db(tmp_path, [("s1", "user", "问题一", None, 1.0, 1),
                           ("s2", "user", "问题二", None, 2.0, 1)])
    pj = tmp_path / "persistent.json"
    pj.write_text(json.dumps({"memory": {
        sr.STATE_KEY: {"cursor": 0, "last_run": None, "sessions": 0},
        sr.TARGET_KEY: [],
    }}, ensure_ascii=False), encoding="utf-8")

    injected = {"done": False}

    def _concurrent(prompt, max_tokens):
        # 模拟「他方在本进程读盘之后、写盘之前完成一次保存」（只注入一次：map 阶段会多次调 LLM）
        if injected["done"]:
            return json.dumps({"lessons": []}, ensure_ascii=False), {
                "prompt_tokens": 100, "completion_tokens": 50,
                "finish_reason": "stop", "error": None}
        injected["done"] = True
        live = json.loads(pj.read_text())
        live["memory"][sr.TARGET_KEY].append({
            "lessons": "他方并发写的教训", "memory_id": "other-party",
            "created_at": sr._iso(_t.time()), "importance": 9,
            "evidence": [], "source": "agent_session_end"})
        live["memory"][sr.STATE_KEY].update({"cursor": 900, "sessions": 7})
        live["memory"]["key_decisions"] = [{"decision": "他方决策"}]
        pj.write_text(json.dumps(live, ensure_ascii=False), encoding="utf-8")
        return json.dumps({"lessons": [_cand("本轮教训")]}, ensure_ascii=False), {
            "prompt_tokens": 100, "completion_tokens": 50,
            "finish_reason": "stop", "error": None}

    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    monkeypatch.setattr(sr, "notify_failure", lambda rep: None)
    rep = sr.run(db_path=db, persistent_path=pj, dry_run=False, llm=_concurrent)
    assert rep["wrote"] is True, rep
    assert rep["added"] == 1, rep

    live = json.loads(pj.read_text())["memory"]
    ids = [e.get("memory_id") for e in live[sr.TARGET_KEY]]
    assert "other-party" in ids, live[sr.TARGET_KEY]        # 他方条目存活
    assert len(live[sr.TARGET_KEY]) == 2, live[sr.TARGET_KEY]  # 本轮只 append，不覆盖
    assert live[sr.STATE_KEY]["cursor"] >= 900                 # 游标未被盖回
    assert live[sr.STATE_KEY]["sessions"] >= 7                 # 会话计数未被吞掉
    assert live["key_decisions"] == [{"decision": "他方决策"}]  # 三数组未被整体覆盖


def test_budget_accumulates_across_runs(tmp_path, monkeypatch):
    """F1：月账跨运行累计（修前 record_spend 在 os.replace 之后 ⇒ 永不落盘）。"""
    import time as _t

    db = _mk_db(tmp_path, [("s1", "user", "问题一", None, 1.0, 1),
                           ("s2", "user", "问题二", None, 2.0, 1)])
    pj = tmp_path / "persistent.json"
    pj.write_text(json.dumps({"memory": {
        sr.STATE_KEY: {"cursor": 0, "last_run": None, "sessions": 0}}}), encoding="utf-8")
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    monkeypatch.setattr(sr, "notify_failure", lambda rep: None)
    only = "1970-01-01"   # 按日回灌：两次运行都真取数、都真烧钱

    r1 = sr.run(db_path=db, persistent_path=pj, dry_run=False, only_day=only,
                llm=_stub_llm({"lessons": [_cand("累计教训甲")]}))
    m1 = json.loads(pj.read_text())["memory"][sr.STATE_KEY]["month_spend"]
    r2 = sr.run(db_path=db, persistent_path=pj, dry_run=False, only_day=only,
                llm=_stub_llm({"lessons": []}))
    st2 = json.loads(pj.read_text())["memory"][sr.STATE_KEY]

    assert r1["cost_cny"] > 0 and r2["cost_cny"] > 0, (r1["cost_cny"], r2["cost_cny"])
    assert m1 == pytest.approx(r1["cost_cny"], rel=1e-6)          # 第一次就落盘
    assert st2["month_spend"] == pytest.approx(m1 + r2["cost_cny"], rel=1e-6)  # 跨运行累加
    assert st2["month"] == sr._month_key(_t.time())               # 月键未被 set_state 抹掉


def test_budget_cap_blocks_after_accumulation(tmp_path, monkeypatch):
    """F1：累计到 ¥30 后封顶 ⇒ wrote=False 且**活文件字节不变**（一个字节都不写）。"""
    import time as _t

    db = _mk_db(tmp_path, [("s1", "user", "问题一", None, 1.0, 1),
                           ("s2", "user", "问题二", None, 2.0, 1)])
    pj = tmp_path / "persistent.json"
    pj.write_text(json.dumps({"memory": {
        sr.STATE_KEY: {"cursor": 0, "last_run": None, "sessions": 0}}}), encoding="utf-8")
    monkeypatch.setenv("MIMIR_SESSION_REFLECT", "1")
    monkeypatch.setattr(sr, "notify_failure", lambda rep: None)
    only = "1970-01-01"

    sr.run(db_path=db, persistent_path=pj, dry_run=False, only_day=only,
           llm=_stub_llm({"lessons": [_cand("封顶前教训")]}))
    # 模拟「本月累计已顶到封顶」（等价于多夜累积），随后再跑一次
    live = json.loads(pj.read_text())
    live["memory"][sr.STATE_KEY]["month"] = sr._month_key(_t.time())
    live["memory"][sr.STATE_KEY]["month_spend"] = sr.MONTH_BUDGET_CNY
    pj.write_text(json.dumps(live, ensure_ascii=False), encoding="utf-8")
    before = pj.read_bytes()

    rep = sr.run(db_path=db, persistent_path=pj, dry_run=False, only_day=only,
                 llm=_stub_llm({"lessons": [_cand("封顶后教训")]}))
    assert rep["wrote"] is False and rep.get("budget_stop") is True, rep
    assert pj.read_bytes() == before


def test_g2b_threshold_is_ceil_half_not_floor():
    """F4：G2b 取整方向 = 文档「≥50%」⇒ ceil(n/2)；不得向下取整（n=3 时 1/3 就判重）。

    边界三例：n=3 covered=1 ⇒ 33%（收）· n=3 covered=2 ⇒ 67%（拒）· n=4 covered=2 ⇒ 50%（拒）。
    """
    def _existing(rowids):
        return [{"lessons": "既有", "memory_id": "seed", "created_at": sr._iso(1_800_000_000.0),
                 "importance": 3, "source": "session_reflect",
                 "evidence": [{"session_file": "x", "message_rowid": r, "session_id": "s1"} for r in rowids]}]

    def _run(rowids, consumed):
        cand = {"lessons": "候选教训", "evidence": [
            {"session_file": "x", "message_rowid": r, "session_id": "s%s" % (i % 3)} for i, r in enumerate(rowids)]}
        acc, rej = sr.gate_candidates([cand], existing=_existing(consumed), per_night=5)
        return len(acc), [r.get("reason") for r in rej]

    assert _run((1, 2, 3), [1])[0] == 1                       # 1/3 命中 ⇒ 收（floor 版会误拒）
    assert _run((1, 2, 30), [1, 2])[1] == ["G2b_evidence_consumed"]      # 2/3 ⇒ 拒
    assert _run((1, 2, 30, 40), [1, 2])[1] == ["G2b_evidence_consumed"]  # 2/4 = 50% ⇒ 拒
