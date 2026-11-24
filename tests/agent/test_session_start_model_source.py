"""T98 · 归因链 ``model_source`` 来源字段 + ``session_start`` 入参 model 优先。

背景（第四轮 §五裁定）：本次 run 用了 override 模型时，``session_start`` 行仍写
``config.yaml model.default`` —— 归因失真，且**无来源字段可证伪**（只有一个值，
分不清「真用了 override」与「记的是默认值」）。修法两段：

1. ``_resolve_model_with_source(session_model)`` 返回 ``(model, model_source)``，
   ``session_model`` 非空即最高优先（``model_source="session_start"``）；
2. ``ExecutionRecorder(..., model=...)`` / ``start_execution_pipeline(..., model=...)``
   把入参一路透传到 ``session_start`` 行。

F1 判据（裁定降级版）：**来源字段齐 + 哨兵命中率**——``model_source`` 恒在，且
``sentinel`` 占比可量（两源皆空时才命中，不得用空串冒充「有值」）。

本文件 = 正控 + 负控 + 一条「把改动回退一处、对应断言必红」的变异控。
"""

import json
from pathlib import Path

import pytest

import agent.run_context as rc


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """隔离 runtime home + 清 MIMIR_MODEL（防宿主进程假绿）+ 清 run 上下文。"""
    home = tmp_path / "mimir_home"
    (home / "data").mkdir(parents=True)
    monkeypatch.setenv("MIMIR_AETHER_HOME", str(home))
    monkeypatch.delenv("MIMIR_MODEL", raising=False)
    rc.end_run()
    try:
        from agent.execution_pipeline_sessions import reset_execution_pipeline_state

        reset_execution_pipeline_state()
    except Exception:
        pass
    yield home
    rc.end_run()


@pytest.fixture
def cfg_default(monkeypatch):
    """把 config.yaml 的 model.default 固定成 ``cfg/model-a``（可控真源）。"""

    def _set(value):
        import agent.context_usage_snapshot as cus

        monkeypatch.setattr(cus, "_config_default_model", lambda: value, raising=False)
        return value

    return _set


def _head(rec) -> dict:
    text = Path(rec.file_path).read_text(encoding="utf-8")
    assert text.strip(), "trajectory file is empty"
    return json.loads(text.splitlines()[0])


# ── ① 正控 · 入参优先（T98 的主断言）──────────────────────────────────────────


def test_explicit_model_wins_over_config_and_env(_isolated, cfg_default, monkeypatch):
    """入参非空 ⇒ model=入参 ∧ model_source="session_start"（压过 config 与 env）。"""
    from agent.execution_recorder import ExecutionRecorder

    cfg_default("cfg/model-a")
    monkeypatch.setenv("MIMIR_MODEL", "env/model-b")

    rec = ExecutionRecorder(task_name="t-override", session_id="s-override",
                            model="override/model-x")
    head = _head(rec)

    assert head["model"] == "override/model-x"
    assert head["model_source"] == "session_start"
    # 既有归因字段不回归
    assert head["type"] == "session_start"
    assert head["session_id"] == "s-override"


def test_explicit_model_is_stripped(_isolated, cfg_default):
    """入参去空白后非空才算「显式传入」——落盘值不带空白。"""
    from agent.execution_recorder import ExecutionRecorder

    cfg_default("cfg/model-a")
    head = _head(ExecutionRecorder(task_name="t-strip", session_id="s-strip",
                                   model="  override/model-y  "))
    assert head["model"] == "override/model-y"
    assert head["model_source"] == "session_start"


# ── ② 负控 · 不传入参时**不得**冒充「显式来源」────────────────────────────────


def test_no_explicit_model_falls_back_to_config_source(_isolated, cfg_default, monkeypatch):
    """不传入参 ⇒ 取 config 默认值，且来源必须是 ``config_default``（不是 session_start）。"""
    from agent.execution_recorder import ExecutionRecorder

    cfg_default("cfg/model-a")
    monkeypatch.setenv("MIMIR_MODEL", "env/model-b")

    head = _head(ExecutionRecorder(task_name="t-cfg", session_id="s-cfg"))
    assert head["model"] == "cfg/model-a"
    assert head["model_source"] == "config_default"


def test_blank_explicit_model_is_not_treated_as_explicit(_isolated, cfg_default):
    """空 / 纯空白入参 = 未传（防「传了空串也被记成 session_start」的假绿）。"""
    from agent.execution_recorder import ExecutionRecorder

    cfg_default("cfg/model-a")
    for blank in ("", "   "):
        head = _head(ExecutionRecorder(task_name="t-blank", session_id="s-blank-%d" % len(blank),
                                       model=blank))
        assert head["model"] == "cfg/model-a"
        assert head["model_source"] == "config_default"


def test_env_source_when_no_config(_isolated, cfg_default, monkeypatch):
    """无 config 默认值 ⇒ 退到 MIMIR_MODEL，来源标 ``env``（不混记为 config）。"""
    from agent.execution_recorder import ExecutionRecorder

    cfg_default("")
    monkeypatch.setenv("MIMIR_MODEL", "env/model-b")

    head = _head(ExecutionRecorder(task_name="t-env", session_id="s-env"))
    assert head["model"] == "env/model-b"
    assert head["model_source"] == "env"


# ── ③ 哨兵 · 两源皆空：字段齐、值非空串、来源可量 ──────────────────────────────


def test_sentinel_source_when_no_source_at_all(_isolated, cfg_default):
    """全空 ⇒ ``model="unknown"`` ∧ ``model_source="sentinel"``（不写空串，不静默）。"""
    from agent.execution_recorder import ExecutionRecorder, MODEL_SOURCES

    cfg_default("")
    head = _head(ExecutionRecorder(task_name="t-none", session_id="s-none"))

    assert head["model"] == "unknown"
    assert head["model_source"] == "sentinel"
    assert head["model_source"] in MODEL_SOURCES
    assert "model_source" in head and head["model_source"] != ""


# ── ④ 接线 · start_execution_pipeline 透传（gateway 实际入口）───────────────────


def test_pipeline_entry_forwards_model_to_session_start(_isolated, cfg_default):
    from agent.execution_pipeline_sessions import start_execution_pipeline

    cfg_default("cfg/model-a")
    rc.begin_run(trace_id="run_t98", trigger_source="api")
    rec = start_execution_pipeline(task_name="t-pipe", session_id="sid-pipe",
                                  model="override/model-pipe")
    head = _head(rec)

    assert head["model"] == "override/model-pipe"
    assert head["model_source"] == "session_start"
    assert head["trace_id"] == "run_t98"   # X2-a 归因不回归


# ── ⑤ 变异控 · 把改动回退一处，①②的断言必须红（证明断言承重）────────────────


def test_negative_control_old_behaviour_would_fail(_isolated, cfg_default, monkeypatch):
    """把 ``_resolve_model_with_source`` 回退成 T98 前的语义（只读 config/env，
    忽略入参）⇒ 同一输入下 ``model`` 变成 config 值、来源不再可能是 session_start。

    等价于「回退一处 patch ⇒ 正控断言必红」，在测试内可执行、不靠人工改源码。
    """
    import os

    import agent.execution_recorder as er

    cfg_default("cfg/model-a")

    def _legacy(session_model=""):  # T98 之前的取值链：入参被忽略
        value = ""
        try:
            from agent.context_usage_snapshot import _config_default_model

            value = str(_config_default_model() or "").strip()
        except Exception:
            value = ""
        if not value:
            value = (os.getenv("MIMIR_MODEL") or "").strip()
        return (value or "unknown"), "config_default"

    monkeypatch.setattr(er, "_resolve_model_with_source", _legacy, raising=True)

    head = _head(er.ExecutionRecorder(task_name="t-mut", session_id="s-mut",
                                     model="override/model-x"))
    # 旧行为：override 丢失，落盘记成 config 默认值
    assert head["model"] == "cfg/model-a"
    assert head["model"] != "override/model-x"
    assert head["model_source"] != "session_start"


# ── ⑥ 单源真相 · wrapper 与来源判定同处一处（防两份逻辑漂移）────────────────────


def test_resolve_model_name_delegates_with_session_model(_isolated, cfg_default, monkeypatch):
    from agent.execution_recorder import _resolve_model_name, _resolve_model_with_source

    cfg_default("cfg/model-a")
    assert _resolve_model_name("override/model-z") == "override/model-z"
    assert _resolve_model_with_source("override/model-z") == (
        "override/model-z",
        "session_start",
    )
    assert _resolve_model_with_source("") == ("cfg/model-a", "config_default")
