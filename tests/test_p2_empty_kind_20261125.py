"""P2（2026-11-25 双边裁决）：empty_response 旧名保留，新增 empty_kind=exception|blank|none。

判据不动：exit_reason 仍是 empty_response。
"""
import asyncio

from agent.agent_loop import MimirAgentLoop


def _loop(model_call):
    return MimirAgentLoop(
        model_call=model_call,
        model="probe/model",
        tool_schemas=[],
        valid_tool_names=set(),
        tool_dispatcher=lambda name, args, task_id: "",
        max_turns=2,
        task_id="P2PROBE",
    )


def _run(loop):
    return asyncio.run(loop.run([{"role": "user", "content": "hi"}]))


def test_empty_kind_none_when_no_exception():
    async def mc(msgs):
        return None

    res = _run(_loop(mc))
    assert res.exit_reason == "empty_response"
    assert res.empty_kind == "none"


def test_empty_kind_exception_when_adapter_raised():
    async def mc(msgs):
        return None

    mc.last_error_kind = "exception"
    res = _run(_loop(mc))
    assert res.exit_reason == "empty_response"
    assert res.empty_kind == "exception"
