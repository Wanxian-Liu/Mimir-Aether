"""T102 · save_state 原子写（os.replace + 同级 tmp）正负控。

判据形态：正控（写得进 + 读得回 + 无 tmp 残留 + inode 变）∧
负控（replace 失败 ⇒ 旧文件完好可解析；把原子写回退成直接写 ⇒ 同一注入必产半截）。
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
MOD_PATH = REPO / "scheduler" / "tasks" / "learn_and_evolve_8h.py"


def _load_mod():
    spec = importlib.util.spec_from_file_location("learn_and_evolve_8h_t102", MOD_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def mod(tmp_path, monkeypatch):
    m = _load_mod()
    monkeypatch.setattr(m, "LEARNINGS_DIR", tmp_path, raising=True)
    return m


def _state_file(tmp_path):
    return tmp_path / "learn_evolve_8h_state.json"


def test_positive_write_read_back_no_tmp_residue(mod, tmp_path):
    mod.save_state({"index": 3, "evolved": ["a"], "nested": {"k": 1}})
    sf = _state_file(tmp_path)
    assert sf.exists(), "正控失败：状态文件未落盘"
    assert json.loads(sf.read_text()) == {"index": 3, "evolved": ["a"], "nested": {"k": 1}}
    residue = sorted(p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp"))
    assert residue == [], f"正控失败：残留 tmp={residue}"


def test_positive_replace_not_inplace(mod, tmp_path):
    """inode 变化 ⇒ 证明走的是 os.replace（非原地覆写）。"""
    mod.save_state({"index": 1})
    ino1 = _state_file(tmp_path).stat().st_ino
    mod.save_state({"index": 2})
    ino2 = _state_file(tmp_path).stat().st_ino
    assert ino1 != ino2, "正控失败：inode 未变 ⇒ 仍是原地覆写"
    assert json.loads(_state_file(tmp_path).read_text()) == {"index": 2}


def test_negative_replace_failure_keeps_old_file_intact(mod, tmp_path, monkeypatch):
    """负控：replace 抛错 ⇒ 旧文件完好可解析、无 tmp 残留、异常不吞。"""
    mod.save_state({"index": 7, "evolved": ["keep-me"]})
    before = _state_file(tmp_path).read_text()

    real_replace = os.replace

    def boom(src, dst, *a, **kw):
        if str(dst).startswith(str(tmp_path)):
            raise OSError("injected: replace failed")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(mod.os, "replace", boom)
    with pytest.raises(OSError):
        mod.save_state({"index": 8, "evolved": []})

    assert _state_file(tmp_path).read_text() == before, "负控失败：旧文件被破坏"
    assert json.loads(_state_file(tmp_path).read_text())["index"] == 7
    residue = sorted(p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp"))
    assert residue == [], f"负控失败：tmp 未清理 {residue}"


def test_discriminative_power_old_direct_write_loses_file(tmp_path):
    """判别力对照：把原子写回退成旧的直接覆写 ⇒ 同一注入必产半截/不可解析。"""
    sf = _state_file(tmp_path)
    sf.write_text(json.dumps({"index": 1, "payload": "x" * 4096}))

    class _Boom(Exception):
        pass

    fh = open(sf, "w", encoding="utf-8")
    try:
        fh.write('{"index": 2, "payload": "')
        fh.flush()
        raise _Boom("injected: killed mid-write")
    except _Boom:
        pass
    finally:
        fh.close()

    with pytest.raises(json.JSONDecodeError):
        json.loads(sf.read_text())
