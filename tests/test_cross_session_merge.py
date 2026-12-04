"""R4-D2 打回续单：会话结束 save() 不得吞掉脚本独占的 memory 子键。

正控（历史缺陷）：09:47:26 agent save() 回写旧内存快照 ⇒ memory.learned_from_sessions /
memory.session_reflect_state（session_reflect 脚本 09:45:43 活写的两键）被静默丢弃。
本文件锁两件事：① 脚本独占键磁盘侧胜 ② memory 段通用 fallthrough（禁白名单式吞字段）。
"""
from __future__ import annotations

from agent.cross_session_memory import CrossSessionMemory


def test_script_owned_keys_survive_agent_save():
    disk = {
        "memory": {
            "learned_from_sessions": [
                {"memory_id": "m1", "lessons": "x", "evidence": [{}, {}]},
                {"memory_id": "m2", "lessons": "y", "evidence": [{}, {}, {}]},
                {"memory_id": "m3", "lessons": "z", "evidence": [{}, {}, {}, {}]},
            ],
            "session_reflect_state": {"cursor": 164623, "last_run": None, "sessions": 2},
        }
    }
    memory = {"memory": {"key_decisions": []}, "session_count": 798}
    out = CrossSessionMemory.merge_disk_into_memory(disk, memory)
    assert [len(r["evidence"]) for r in out["memory"]["learned_from_sessions"]] == [2, 3, 4]
    assert out["memory"]["session_reflect_state"]["cursor"] == 164623


def test_disk_wins_when_memory_snapshot_is_stale():
    """内存侧有旧值（会话开始时载入）时，脚本刚写的磁盘新值必须胜出。"""
    disk = {"memory": {"learned_from_sessions": [{"memory_id": "a"}, {"memory_id": "b"}]}}
    memory = {"memory": {"learned_from_sessions": [{"memory_id": "a"}]}}
    out = CrossSessionMemory.merge_disk_into_memory(disk, memory)
    assert [r["memory_id"] for r in out["memory"]["learned_from_sessions"]] == ["a", "b"]


def test_memory_fallthrough_keeps_disk_only_key():
    """memory 段与顶层 / progress 同构：磁盘有而内存无的子键一律保留（禁白名单式吞字段）。"""
    disk = {"memory": {"some_future_script_key": {"v": 1}}}
    memory = {"memory": {"key_decisions": []}}
    out = CrossSessionMemory.merge_disk_into_memory(disk, memory)
    assert out["memory"]["some_future_script_key"] == {"v": 1}
    assert out["memory"]["key_decisions"] == []


def test_memory_key_absent_both_sides_not_invented():
    """反向：磁盘与内存都没有的键不得凭空出现。"""
    out = CrossSessionMemory.merge_disk_into_memory({"memory": {}}, {"memory": {}})
    assert "learned_from_sessions" not in out["memory"]
    assert "session_reflect_state" not in out["memory"]
