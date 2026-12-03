"""R1/R2/R3 回归（2026-12-03 · 蒸馏 v2 审计三执行条件）。

护的是什么事故
--------------
- **R1 差分换序**：差分算在截断**之后** ⇒「当晚新增但随即被超限截断」的条目
  既不在 old、也不在 new ⇒ 既不进 added 也不进 removed ⇒ 日报显示 (+0)，
  与「什么都没变」不可区分。实证：12-02 有 2 条如此消失。
  本组用例用**受控差分**（同一输入，唯一变量 = 顺序）证明换序后能看见这 2 条。
- **R1 归档去重键**：换序后 `added` 会包含将被截断的条目 ⇒ 若下游按 added 再
  归档一次，同一批条目被写两遍（旧实现 L561-566 直接 append，无去重）。
- **R2 三态**：`zero_growth`（跑了但零增）与 `missed_run`（根本没跑）此前都记为
  0 ⇒ 失败被读成健康。
- **R3 日历晚计**：连续计数曾按**调用次数**累加 ⇒ 同晚 3 条记录算 3 晚
  （11-22 实证）。`missed_run` 必须有**写入方**，否则是空字段。

状态隔离：monkeypatch `_mimir_home` 到 tmp_path ⇒ 不碰真实
`data/dream_alert_state.json` 与 `data/dream_memory_archive.json`。
"""
import json

import pytest

import agent.dream_memory as dm


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "_mimir_home", lambda: str(tmp_path))
    return tmp_path


def _zero_diff():
    return {"key_decisions": {"added": [], "removed": [], "kept": 3, "_removed_text": []},
            "learned_patterns": {"added": [], "removed": [], "kept": 2, "_removed_text": []}}


def _decisions(n, prefix="d"):
    return [{"decision": f"{prefix}-{i:03d}"} for i in range(n)]


# ── R1 差分换序 ────────────────────────────────────────────────────────────


def test_delta_sees_items_truncated_same_night():
    """正控：当晚新增 2 条、随即被超限截断 ⇒ 换序后 delta 必须看见这 2 条。"""
    cap = dm._MAX_DECISIONS
    old = _decisions(cap)
    new = old + [{"decision": "12-02 新增甲"}, {"decision": "12-02 新增乙"}]
    delta, kept, _ = dm._delta_before_truncate(old, [], new, [])
    added_ids = set(delta["key_decisions"]["added"])
    expect = {dm.memory_id("12-02 新增甲"), dm.memory_id("12-02 新增乙")}
    assert len(kept) == cap, "截断后仍应保持上限"
    assert delta["key_decisions"]["_truncated"] == 2
    assert expect <= added_ids, f"换序后必须看见被截断的 2 条；实得 added={len(added_ids)}"


def test_old_order_is_blind_to_them():
    """受控差分（唯一变量 = 顺序）：截断后再算差 ⇒ added 为空 = 旧口径失明。"""
    cap = dm._MAX_DECISIONS
    old = _decisions(cap)
    new = old + [{"decision": "12-02 新增甲"}, {"decision": "12-02 新增乙"}]
    blind = dm._diff_memory_arrays(old, [], new[:cap], [])
    fixed, _, _ = dm._delta_before_truncate(old, [], new, [])
    assert blind["key_decisions"]["added"] == [], "旧口径应当看不见（这就是事故）"
    assert len(fixed["key_decisions"]["added"]) == 2, "新口径必须看得见"


# ── R1 归档去重键 + 原子写 ────────────────────────────────────────────────


def test_archive_dedupes_same_item(isolated):
    """同一条目走两遍归档（截断路径 + 约束路径都会调它）⇒ 只应留 1 条。"""
    item = {"decision": "同一条决策"}
    assert dm._archive_evicted("key_decisions", [item], "truncation") == 1
    assert dm._archive_evicted("key_decisions", [item], "truncation") == 0, "第二次必须判重复"
    rows = json.loads((isolated / "data" / "dream_memory_archive.json").read_text(encoding="utf-8"))
    assert len(rows) == 1


def test_archive_dedupes_whitespace_variant(isolated):
    """口径与 `memory_id()` 同源：只差空白视为同一条（_norm_mem_text 压平空白）。"""
    assert dm._archive_evicted("key_decisions", [{"decision": "甲 乙"}], "truncation") == 1
    assert dm._archive_evicted("key_decisions", [{"decision": "甲  乙 "}], "truncation") == 0
    rows = json.loads((isolated / "data" / "dream_memory_archive.json").read_text(encoding="utf-8"))
    assert len(rows) == 1


def test_archive_keeps_distinct_items(isolated):
    """负控：两条**不同**条目不得被误并（防去重键写太粗）。"""
    assert dm._archive_evicted("key_decisions", [{"decision": "甲"}], "truncation") == 1
    assert dm._archive_evicted("key_decisions", [{"decision": "乙"}], "truncation") == 1
    rows = json.loads((isolated / "data" / "dream_memory_archive.json").read_text(encoding="utf-8"))
    assert len(rows) == 2


def test_archive_distinct_constraints_not_merged(isolated):
    """约束类：`_item_text(it,'pattern')` 取不到键 ⇒ 文本为空。

    若去重键只用空文本的 hash，所有约束会被并成一条 ⇒ 本条护这个坑。
    """
    a = {"rule": "不许静默回滚"}
    b = {"rule": "不许把失败算成零增"}
    assert dm._archive_evicted("behavioral_constraints", [a], "constraint_cap") == 1
    assert dm._archive_evicted("behavioral_constraints", [b], "constraint_cap") == 1
    rows = json.loads((isolated / "data" / "dream_memory_archive.json").read_text(encoding="utf-8"))
    assert len(rows) == 2


def test_archive_write_is_atomic(isolated):
    """原子写：落盘后不得残留 `.tmp`，且文件必须是可解析 JSON。"""
    dm._archive_evicted("key_decisions", [{"decision": "原子写"}], "truncation")
    p = isolated / "data" / "dream_memory_archive.json"
    assert p.exists()
    assert not (isolated / "data" / "dream_memory_archive.json.tmp").exists()
    assert isinstance(json.loads(p.read_text(encoding="utf-8")), list)


# ── R2 三态 ────────────────────────────────────────────────────────────────


def test_state_three_values(isolated):
    """三态各归各位：有增删=ok / 跑了零增=zero_growth / 没跑=missed_run。"""
    grow = {"key_decisions": {"added": ["x"], "removed": [], "kept": 1, "_removed_text": []},
            "learned_patterns": {"added": [], "removed": [], "kept": 0, "_removed_text": []}}
    st = dm.record_alert_night(grow, today="2026-12-01", persist=False)
    assert st["state"] == "ok"
    st = dm.record_alert_night(_zero_diff(), today="2026-12-02", persist=False)
    assert st["state"] == "zero_growth"
    st = dm.record_alert_night(_zero_diff(), today="2026-12-03", persist=False, ran=False)
    assert st["state"] == "missed_run"


def test_unknown_state_raises(isolated):
    """固定集合外的状态必须抛错——不许静默兜底成 zero_growth。"""
    with pytest.raises(ValueError):
        dm.record_alert_night(_zero_diff(), today="2026-12-03", persist=False,
                              state="something_else")


def test_missed_run_is_not_zero_growth(isolated):
    """R2 要害：未运行夜**不得**被算成零增夜（此前两者都是 0）。"""
    dm.record_alert_night(_zero_diff(), today="2026-12-01")
    st = dm.record_alert_night(_zero_diff(), today="2026-12-02", ran=False)
    assert st["state"] == "missed_run"
    assert st["consecutive_zero"] == 0, "未运行夜不许进零增计数"
    assert st["consecutive_missed"] == 1


def test_missed_run_escalates_with_distinct_copy(isolated):
    """连续未运行 ≥ 阈值 ⇒ 升级，且文案必须说「未运行」（不是「零增」）。"""
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        st = dm.record_alert_night(_zero_diff(), today=d, ran=False)
    assert st["escalated"] is True
    assert st["escalation_reason"] == "missed_run"
    block = dm._escalation_block(st)
    assert block.startswith("[ALARM]")
    assert "未运行" in block
    assert "零增" not in block.splitlines()[0]
    alarm = isolated / "data" / "DREAM_ALARM_UNRESOLVED.md"
    assert "未运行告警" in alarm.read_text(encoding="utf-8")


# ── R3 日历晚计 + missed_run 写入点 ───────────────────────────────────────


def test_same_night_twice_counts_once(isolated):
    """同晚重复记录只算 1 晚（旧口径按调用次数 ⇒ 一晚当三晚）。"""
    dm.record_alert_night(_zero_diff(), today="2026-12-01")
    dm.record_alert_night(_zero_diff(), today="2026-12-01")
    st = dm.record_alert_night(_zero_diff(), today="2026-12-01")
    assert st["consecutive_zero"] == 1, f"同晚 3 条记录被计成 {st['consecutive_zero']} 晚"
    assert len([h for h in st["history"] if h["date"] == "2026-12-01"]) == 1


def test_backfill_writes_missed_run_entries(isolated):
    """R3 写入点：日期缺口回填成 `missed_run`（这是该字段唯一可能的写入方）。"""
    dm.record_alert_night(_zero_diff(), today="2026-12-01")
    st = dm.record_alert_night(_zero_diff(), today="2026-12-05")
    missed = [h for h in st["history"] if h.get("state") == "missed_run"]
    assert [h["date"] for h in missed] == ["2026-12-02", "2026-12-03", "2026-12-04"]
    assert all(h.get("backfilled") for h in missed)


def test_backfill_caps_long_gap(isolated):
    """长间隔（休眠/迁移）只记一条汇总，不展开——防一次接入打满连续计数。"""
    dm.record_alert_night(_zero_diff(), today="2026-11-01")
    st = dm.record_alert_night(_zero_diff(), today="2026-12-01")
    missed = [h for h in st["history"] if h.get("state") == "missed_run"]
    assert len(missed) == 1
    assert missed[0]["gap_days"] == 29


def test_backfill_does_not_fire_without_baseline(isolated):
    """首次接入（history 空）不得凭空造出未运行夜。"""
    st = dm.record_alert_night(_zero_diff(), today="2026-12-01")
    assert not [h for h in st["history"] if h.get("state") == "missed_run"]
