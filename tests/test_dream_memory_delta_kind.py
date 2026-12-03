"""R1 口径包回归：夜间 history 每条固定四值 `delta_kind`（2026-12-03 刘哥批）。

护的是什么事故
--------------
`changed` 只回答「变没变」，答不了「怎么变」：一晚淘汰 3 条与一晚新增 3 条
在读数上一样（都 `changed=True`，`added/removed` 才分得开，但报告只读 changed）。
零增/未跑更是只有 `changed=False` 一个值 ⇒ 失败被读成健康。
本组用例护四件：① 四值映射完备且互斥 ② 新记录落盘带字段
③ 回填的 missed_run 记录带 `none` ④ 旧记录在下次写入时被补齐（回溯同一把尺）。

变异点（关键）
-------------
若把 `classify_delta_kind` 改回「只判 changed」，`test_four_values_cover_all_combinations`
与 `test_evict_only_night` 必失败 —— 这就是防退化的那条。
"""
import json

import pytest

import agent.dream_memory as dm


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "_mimir_home", lambda: str(tmp_path))
    return tmp_path


def _diff(added_kd=(), removed_kd=(), added_lp=(), removed_lp=()):
    return {
        "key_decisions": {"added": list(added_kd), "removed": list(removed_kd),
                          "kept": 0, "_removed_text": []},
        "learned_patterns": {"added": list(added_lp), "removed": list(removed_lp),
                             "kept": 0, "_removed_text": []},
    }


def _state(isolated):
    p = isolated / "data" / "dream_alert_state.json"
    return json.loads(p.read_text(encoding="utf-8"))


def test_four_values_cover_all_combinations():
    """四值映射完备且互斥（含 missed_run 强制 none）。"""
    assert dm.classify_delta_kind(1, 0) == "new"
    assert dm.classify_delta_kind(2, 1) == "merge"
    assert dm.classify_delta_kind(0, 1) == "evict"
    assert dm.classify_delta_kind(0, 0) == "none"
    assert dm.classify_delta_kind(0, 0, dm.ALARM_STATE_MISSED) == "none"
    assert dm.classify_delta_kind(3, 3, dm.ALARM_STATE_MISSED) == "none"
    assert set(dm.DELTA_KINDS) == {"new", "merge", "evict", "none"}


def test_negative_counts_raise():
    """负控：负数读数不许静默兜底成 none。"""
    with pytest.raises(ValueError):
        dm.classify_delta_kind(-1, 0)


def test_new_night_lands_delta_kind_on_disk(isolated):
    """正控：有新增的一晚 ⇒ 落盘记录 delta_kind == new。"""
    st = dm.record_alert_night(_diff(added_kd=["tid-a"]), today="2026-12-01")
    assert st["history"][-1]["delta_kind"] == "new"
    on_disk = _state(isolated)["history"][-1]
    assert on_disk["delta_kind"] == "new", "字段必须落盘，不能只活在返回值里"


def test_evict_only_night(isolated):
    """变异点：只淘汰没新增 ⇒ evict（旧实现只有 changed=True，读不出淘汰）。"""
    st = dm.record_alert_night(_diff(removed_kd=["tid-old"]), today="2026-12-01")
    assert st["history"][-1]["delta_kind"] == "evict"
    assert st["history"][-1]["changed"] is True


def test_merge_night(isolated):
    """有增有减 ⇒ merge。"""
    st = dm.record_alert_night(_diff(added_kd=["tid-a"], removed_kd=["tid-b"]),
                              today="2026-12-01")
    assert st["history"][-1]["delta_kind"] == "merge"


def test_zero_growth_night_is_none(isolated):
    """零增（跑了没变）⇒ none。"""
    st = dm.record_alert_night(_diff(), today="2026-12-01")
    assert st["state"] == dm.ALARM_STATE_ZERO
    assert st["history"][-1]["delta_kind"] == "none"


def test_backfilled_missed_nights_are_none(isolated):
    """回填的 missed_run 记录必须带 none（否则字段在历史段里缺失）。"""
    dm.record_alert_night(_diff(), today="2026-12-01")
    st = dm.record_alert_night(_diff(), today="2026-12-04")
    missed = [h for h in st["history"] if h.get("state") == dm.ALARM_STATE_MISSED]
    assert missed, "12-02/12-03 应被回填成 missed_run"
    assert all(h.get("delta_kind") == "none" for h in missed)
    on_disk = [h for h in _state(isolated)["history"]
               if h.get("state") == dm.ALARM_STATE_MISSED]
    assert on_disk and all(h["delta_kind"] == "none" for h in on_disk)


def test_old_records_get_field_backfilled(isolated):
    """旧记录（无 delta_kind）在下次写入时被补齐，且取值恒在四值集合内。"""
    (isolated / "data").mkdir(parents=True, exist_ok=True)
    legacy = {"consecutive_zero": 0, "escalated": False, "history": [
        {"date": "2026-11-29", "state": dm.ALARM_STATE_OK, "changed": True,
         "added": 2, "removed": 0, "consecutive_zero": 0},
        {"date": "2026-11-30", "state": dm.ALARM_STATE_OK, "changed": True},
        {"date": "2026-12-01", "state": dm.ALARM_STATE_ZERO, "changed": False,
         "added": 0, "removed": 0, "consecutive_zero": 1},
    ]}
    (isolated / "data" / "dream_alert_state.json").write_text(
        json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    st = dm.record_alert_night(_diff(added_kd=["tid-x"]), today="2026-12-02")
    kinds = [h.get("delta_kind") for h in st["history"]]
    assert kinds == ["new", "new", "none", "new"], kinds
    assert all(k in dm.DELTA_KINDS for k in kinds)
