"""
CronMixin — cron jobs, background tasks, update notifications.

Extracted from GatewayRunner (gateway/run.py) as part of d3 GOD class split.
"""

from __future__ import annotations
from pathlib import Path
from gateway.restart import _AGENT_PENDING_SENTINEL
from gateway.session import build_session_context, build_session_context_prompt

import asyncio
from datetime import datetime
import json
import logging
import os
import re as _re
import signal
import subprocess
import tempfile
import uuid as _uuid
from pathlib import Path
from typing import Dict, Any, Mapping, Optional, TYPE_CHECKING

from gateway.config import Platform
from gateway.home_paths import _hermes_home, get_hermes_home
from gateway.platforms.base import MessageEvent, MessageType

if TYPE_CHECKING:
    from gateway.run import GatewayRunner


# ── B5 (2026-10-09 · A 组审计整改 · 作者=Mimir) ────────────────────────────
# 事故形态：O-11 修好「受控臂失败 ≠ 事故」之后，本文件的 except-fallback 会把它
# **改回原样**：fallback 版 delivery_verdict 收 `_expected` 却不用它，且
# expected_failure_map 退化成 `{}` ⇒ import 失败时受控臂失败全部计入 unexpected
# ⇒ ok=False ⇒ last_status 又被压成 `delivery_failed` ⇒ 真故障与设计失败再次同形
# （O-11 症状在降级路径复活），而且**看不出这是降级态**（读起来像真故障）。
#
# 为什么保留 fallback（而不是改成抛错）：本模块告警路径的铁律是「不得因自身错误
# 静默或自爆」（cron/delivery_alerts.py 头 L10-19：a broken target must not
# silence its own alarm · never raises）。import 失败若上抛，cron 循环会被告警
# 路径自己打断 —— 那是拿一个更大的事故换一个小的。
#
# 正确行为（选 (b) 并加强）= 保留降级，但三件事同时成立：
#   ① 不抛错（告警路径铁律）；
#   ② **显式标记**降级（verdict["degraded"] + 调用点 WARNING 出声）——
#      「静默降级」这个形态本身被消掉；
#   ③ **判据语义不因降级而改变**：降级版 expected_failure_map 只读 job spec 的
#      两个键（纯数据，不需要 import）⇒「受控臂失败不算事故」在降级路径下仍成立。
#      等价性由 tests/gateway/test_b5_degraded_verdict.py 的「漂移守卫」用例钉住
#      （同一 spec 两侧必须给出同一 map）——这是**有测试保护的复制**，不是无保护
#      的重复（Code Reviewer 卡 L52「Code duplication that should be extracted」
#      的替代合规：无法抽公共时，用漂移守卫把复制钉死）。
_EXPECTED_FAILURES_KEY = "expected_failures"
_EXPECTED_TARGETS_KEY = "expected_failure_targets"


def _degraded_expected_failure_map(job):
    """降级版 expected_failure_map：只读 spec 纯数据，语义与真函数一致。

    畸形 spec ⇒ 什么都不预期（安全方向：宁可警报吵，不可警报哑）。
    """
    if not isinstance(job, Mapping):
        return {}
    out = {}
    raw_map = job.get(_EXPECTED_FAILURES_KEY)
    if isinstance(raw_map, Mapping):
        for target, label in raw_map.items():
            out[str(target)] = str(label or "expected")
    raw_list = job.get(_EXPECTED_TARGETS_KEY)
    if isinstance(raw_list, (list, tuple)):
        for target in raw_list:
            out.setdefault(str(target), "expected")
    return out


def _degraded_delivery_verdict(failures, expected=None, reason=None):
    """降级版 delivery_verdict：与真函数**同语义**（按 expected 分流）+ 标记降级。

    降级只该降低可观测性，不该改变判据 —— 否则 O-11 修的东西在降级路径复活。
    """
    expected = expected or {}
    exp = {}
    unexp = {}
    for target, value in (failures or {}).items():
        key = str(target)
        (exp if key in expected else unexp)[key] = str(value)
    return {
        "ok": not unexp,
        "control": sorted(exp),
        "expected": exp,
        "unexpected": unexp,
        "degraded": True,
        "degraded_reason": reason,
    }


def _load_delivery_verdict():
    """返回 (delivery_verdict, expected_failure_map, degraded_reason)。

    import 成功 ⇒ (真函数, 真函数, None)。
    import 失败 ⇒ (降级版, 降级版, 原因串) —— **不抛错**（告警路径铁律），
    但把降级态作为返回值的一部分显式交出去，调用点据此出声。
    """
    try:
        from cron.delivery_alerts import delivery_verdict, expected_failure_map

        return delivery_verdict, expected_failure_map, None
    except Exception as exc:  # 真实 import 失败极窄；测试用 sys.modules 注入
        _reason = "%s: %s" % (type(exc).__name__, exc)

        def _efm(job):
            return _degraded_expected_failure_map(job)

        def _dv(failures, expected=None):
            return _degraded_delivery_verdict(failures, expected, reason=_reason)

        return _dv, _efm, _reason

logger = logging.getLogger(__name__)

# ── P0-A (2026-09-23)：cron 台账「跑失败却记 ok」的仪表修复 ─────────────────
# 事故：agent 型 cron job（P0 chroma 6h / wiki-quality-gate 12h）自 2026-09-22
# 20:00 起 5/5 连续跑失败（provider 402 → 异常退出 → 49 字符「故障明示」文案），
# 但台账仍写 last_status="ok" / last_error=null / last_delivery_ok=true ——
# `mimir cron list` 完全看不出异常。
# 根因：调用点只读 result["error"]，而该键仅在早退分支出现；402/empty_response
# 走主返回路径，携带的是 **failed=True**（agent_mixin 已透传，只是没人看）。
# 取证：~/.mimiraether/notes/2026-09-23-P0-chroma体检-结果与agent型cron执行面假绿.md
_ABNORMAL_EXIT_REASONS = frozenset({
    # 与 agent/core_loop.py 的 _ABNORMAL_EXIT_REASONS 同源。那份是方法内局部量
    # （不可 import）⇒ 此处复制。两处漂移风险已登记，改其一须同步另一处。
    "api_failure", "empty_response", "format_error", "no_choices", "billing_exhausted",
    # T4（2026-09-26）：verify 闸 3/3 耗尽 = 该轮**零落盘 + 未验证**，对 cron 型 job 而言
    # 就是「检查没跑成」——必须记 error，否则重演 P0-A 的假绿（跑失败却记 ok）。
    "verify_exhausted",
    # P0（2026-09-26 · 复读篇）：空正文自然结束——与 core_loop 的 empty_content 同源，
    # cron 台账须记 error（否则「模型交白卷」读成 ok）。
    "empty_content",
})


def cron_run_outcome(result: Optional[Dict[str, Any]]) -> tuple:
    """把一次 agent run 的结果映射成 cron 台账的 ``(status, error)``。**纯函数**。

    优先级：显式 ``error`` 字段 > ``failed=True`` / 异常 ``exit_reason`` > ok。
    单独抽出以便 twin-arm 单元测试（无需起 gateway），并让「旧形态必红」可被
    固化成一条**对照臂**。
    """
    if not isinstance(result, dict):
        return "ok", None
    err = result.get("error")
    if err:
        return "error", str(err)
    exit_reason = str(result.get("exit_reason") or "").strip()
    if result.get("failed") or exit_reason in _ABNORMAL_EXIT_REASONS:
        return "error", f"agent abnormal exit: {exit_reason or 'failed=True'}"
    return "ok", None


# RS20 (2026-09-15): hard cap for cron *script* jobs.
# Previously 600s, and — worse — the wait happened ON the event loop thread
# (bare `subprocess.run` inside `async def execute_cron_job`), so a slow script
# froze the whole gateway: HTTP /health -> 000, Feishu replies stalled, zero log
# output.  py-spy showed MainThread stuck in
#   select <- communicate <- run(subprocess) <- execute_cron_job.
# The script is now executed in a worker thread (`asyncio.to_thread`) and this
# cap is what actually kills a runaway child.  Override via env for tests.
_CRON_SCRIPT_TIMEOUT_S = int(os.getenv("MIMIR_CRON_SCRIPT_TIMEOUT_S", "300"))


class CronMixin:
    """Cron job scheduling, background tasks, and update notifications.

    Designed to be mixed into GatewayRunner. All methods assume the
    host class provides: self.config, self._running_agents,
    self.adapters, self._tracked_task(), etc.
    """

    async def _handle_background_command(self, event: MessageEvent) -> str:
        """Handle /background <prompt> — run a prompt in a separate background session.

        Spawns a new AIAgent in a background thread with its own session.
        When it completes, sends the result back to the same chat without
        modifying the active session's conversation history.
        """
        prompt = event.get_command_args().strip()
        if not prompt:
            return (
                "Usage: /background <prompt>\n"
                "Example: /background Summarize the top HN stories today\n\n"
                "Runs the prompt in a separate session. "
                "You can keep chatting — the result will appear here when done."
            )

        source = event.source
        task_id = f"bg_{datetime.now().strftime('%H%M%S')}_{os.urandom(3).hex()}"

        # Fire-and-forget the background task
        _task = asyncio.create_task(
            self._run_background_task(prompt, source, task_id)
        )
        self._background_tasks.add(_task)
        _task.add_done_callback(self._background_tasks.discard)

        preview = prompt[:60] + ("..." if len(prompt) > 60 else "")
        return f'🔄 Background task started: "{preview}"\nTask ID: {task_id}\nYou can keep chatting — results will appear when done.'

    async def _run_background_task(
        self, prompt: str, source: "SessionSource", task_id: str
    ) -> None:
        """Execute a background agent task and deliver the result to the chat."""
        from run_agent import AIAgent

        adapter = self.adapters.get(source.platform)
        if not adapter:
            logger.warning("No adapter for platform %s in background task %s", source.platform, task_id)
            return

        _thread_metadata = {"thread_id": source.thread_id} if source.thread_id else None

        try:
            from gateway._shared import _load_gateway_config, _platform_config_key; user_config = _load_gateway_config()
            model, runtime_kwargs = self._resolve_session_agent_runtime(
                source=source,
                user_config=user_config,
            )
            if not runtime_kwargs.get("api_key"):
                await adapter.send(
                    source.chat_id,
                    f"❌ Background task {task_id} failed: no provider credentials configured.",
                    metadata=_thread_metadata,
                )
                return

            platform_key = _platform_config_key(source.platform)

            from mimir_cli.tools_config import _get_platform_tools
            enabled_toolsets = sorted(_get_platform_tools(user_config, platform_key))

            pr = self._provider_routing
            # T100: 真源 = config.yaml agent.max_iterations；env 键 deprecated（仅回落）。
            from mimir_constants import resolve_max_iterations as _resolve_max_iterations
            max_iterations = _resolve_max_iterations(caller="gateway.cron_mixin").value
            reasoning_config = self._load_reasoning_config()
            self._reasoning_config = reasoning_config
            self._service_tier = self._load_service_tier()
            turn_route = self._resolve_turn_agent_config(prompt, model, runtime_kwargs)

            def run_sync():
                agent = AIAgent(
                    model=turn_route["model"],
                    **turn_route["runtime"],
                    max_iterations=max_iterations,
                    quiet_mode=True,
                    verbose_logging=False,
                    enabled_toolsets=enabled_toolsets,
                    reasoning_config=reasoning_config,
                    service_tier=self._service_tier,
                    request_overrides=turn_route.get("request_overrides"),
                    providers_allowed=pr.get("only"),
                    providers_ignored=pr.get("ignore"),
                    providers_order=pr.get("order"),
                    provider_sort=pr.get("sort"),
                    provider_require_parameters=pr.get("require_parameters", False),
                    provider_data_collection=pr.get("data_collection"),
                    session_id=task_id,
                    platform=platform_key,
                    user_id=source.user_id,
                    session_db=self._session_db,
                    fallback_model=self._fallback_model,
                )

                return agent.run_conversation(
                    user_message=prompt,
                    task_id=task_id,
                )

            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(None, run_sync)

            response = result.get("final_response", "") if result else ""
            if not response and result and result.get("error"):
                response = f"Error: {result['error']}"

            # Extract media files from the response
            if response:
                media_files, response = adapter.extract_media(response)
                images, text_content = adapter.extract_images(response)

                preview = prompt[:60] + ("..." if len(prompt) > 60 else "")
                header = f'✅ Background task complete\nPrompt: "{preview}"\n\n'

                if text_content:
                    await adapter.send(
                        chat_id=source.chat_id,
                        content=header + text_content,
                        metadata=_thread_metadata,
                    )
                elif not images and not media_files:
                    await adapter.send(
                        chat_id=source.chat_id,
                        content=header + "(No response generated)",
                        metadata=_thread_metadata,
                    )

                # Send extracted images
                for image_url, alt_text in (images or []):
                    try:
                        await adapter.send_image(
                            chat_id=source.chat_id,
                            image_url=image_url,
                            caption=alt_text,
                        )
                    except Exception:
                        pass

                # Send media files
                for media_path in (media_files or []):
                    try:
                        await adapter.send_document(
                            chat_id=source.chat_id,
                            file_path=media_path,
                        )
                    except Exception:
                        pass
            else:
                preview = prompt[:60] + ("..." if len(prompt) > 60 else "")
                await adapter.send(
                    chat_id=source.chat_id,
                    content=f'✅ Background task complete\nPrompt: "{preview}"\n\n(No response generated)',
                    metadata=_thread_metadata,
                )

        except Exception as e:
            logger.exception("Background task %s failed", task_id)
            try:
                await adapter.send(
                    chat_id=source.chat_id,
                    content=f"❌ Background task {task_id} failed: {e}",
                    metadata=_thread_metadata,
                )
            except Exception:
                pass

    async def _handle_btw_command(self, event: MessageEvent) -> str:
        """Handle /btw <question> — ephemeral side question in the same chat."""
        question = event.get_command_args().strip()
        if not question:
            return (
                "Usage: /btw <question>\n"
                "Example: /btw what module owns session title sanitization?\n\n"
                "Answers using session context. No tools, not persisted."
            )

        source = event.source
        session_key = self._session_key_for_source(source)

        # Guard: one /btw at a time per session
        existing = getattr(self, "_active_btw_tasks", {}).get(session_key)
        if existing and not existing.done():
            return "A /btw is already running for this chat. Wait for it to finish."

        if not hasattr(self, "_active_btw_tasks"):
            self._active_btw_tasks: dict = {}

        import uuid as _uuid
        task_id = f"btw_{datetime.now().strftime('%H%M%S')}_{_uuid.uuid4().hex[:6]}"
        _task = asyncio.create_task(self._run_btw_task(question, source, session_key, task_id))
        self._background_tasks.add(_task)
        self._active_btw_tasks[session_key] = _task

        def _cleanup(task):
            self._background_tasks.discard(task)
            if self._active_btw_tasks.get(session_key) is task:
                self._active_btw_tasks.pop(session_key, None)

        _task.add_done_callback(_cleanup)

        preview = question[:60] + ("..." if len(question) > 60 else "")
        return f'💬 /btw: "{preview}"\nReply will appear here shortly.'

    async def _run_btw_task(
        self, question: str, source, session_key: str, task_id: str,
    ) -> None:
        """Execute an ephemeral /btw side question and deliver the answer."""
        from run_agent import AIAgent

        adapter = self.adapters.get(source.platform)
        if not adapter:
            logger.warning("No adapter for platform %s in /btw task %s", source.platform, task_id)
            return

        _thread_meta = {"thread_id": source.thread_id} if source.thread_id else None

        try:
            from gateway._shared import _load_gateway_config, _platform_config_key; user_config = _load_gateway_config()
            model, runtime_kwargs = self._resolve_session_agent_runtime(
                source=source,
                session_key=session_key,
                user_config=user_config,
            )
            if not runtime_kwargs.get("api_key"):
                await adapter.send(
                    source.chat_id,
                    "❌ /btw failed: no provider credentials configured.",
                    metadata=_thread_meta,
                )
                return

            platform_key = _platform_config_key(source.platform)
            reasoning_config = self._load_reasoning_config()
            self._service_tier = self._load_service_tier()
            turn_route = self._resolve_turn_agent_config(question, model, runtime_kwargs)
            pr = self._provider_routing

            # Snapshot history from running agent or stored transcript
            running_agent = self._running_agents.get(session_key)
            if running_agent and running_agent is not _AGENT_PENDING_SENTINEL:
                history_snapshot = list(getattr(running_agent, "_session_messages", []) or [])
            else:
                session_entry = self.session_store.get_or_create_session(source)
                history_snapshot = self.session_store.load_transcript(session_entry.session_id)

            btw_prompt = (
                "[Ephemeral /btw side question. Answer using the conversation "
                "context. No tools available. Be direct and concise.]\n\n"
                + question
            )

            def run_sync():
                agent = AIAgent(
                    model=turn_route["model"],
                    **turn_route["runtime"],
                    max_iterations=8,
                    quiet_mode=True,
                    verbose_logging=False,
                    enabled_toolsets=[],
                    reasoning_config=reasoning_config,
                    service_tier=self._service_tier,
                    request_overrides=turn_route.get("request_overrides"),
                    providers_allowed=pr.get("only"),
                    providers_ignored=pr.get("ignore"),
                    providers_order=pr.get("order"),
                    provider_sort=pr.get("sort"),
                    provider_require_parameters=pr.get("require_parameters", False),
                    provider_data_collection=pr.get("data_collection"),
                    session_id=task_id,
                    platform=platform_key,
                    session_db=None,
                    fallback_model=self._fallback_model,
                    skip_memory=True,
                    skip_context_files=True,
                    persist_session=False,
                )
                return agent.run_conversation(
                    user_message=btw_prompt,
                    conversation_history=history_snapshot,
                    task_id=task_id,
                )

            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(None, run_sync)

            response = (result.get("final_response") or "") if result else ""
            if not response and result and result.get("error"):
                response = f"Error: {result['error']}"
            if not response:
                response = "(No response generated)"

            media_files, response = adapter.extract_media(response)
            images, text_content = adapter.extract_images(response)
            preview = question[:60] + ("..." if len(question) > 60 else "")
            header = f'💬 /btw: "{preview}"\n\n'

            if text_content:
                await adapter.send(
                    chat_id=source.chat_id,
                    content=header + text_content,
                    metadata=_thread_meta,
                )
            elif not images and not media_files:
                await adapter.send(
                    chat_id=source.chat_id,
                    content=header + "(No response generated)",
                    metadata=_thread_meta,
                )

            for image_url, alt_text in (images or []):
                try:
                    await adapter.send_image(chat_id=source.chat_id, image_url=image_url, caption=alt_text)
                except Exception:
                    pass

            for media_path in (media_files or []):
                try:
                    await adapter.send_file(chat_id=source.chat_id, file_path=media_path)
                except Exception:
                    pass

        except Exception as e:
            logger.exception("/btw task %s failed", task_id)
            try:
                await adapter.send(
                    chat_id=source.chat_id,
                    content=f"❌ /btw failed: {e}",
                    metadata=_thread_meta,
                )
            except Exception:
                pass

    def _schedule_update_notification_watch(self) -> None:
        """Ensure a background task is watching for update completion."""
        existing_task = getattr(self, "_update_notification_task", None)
        if existing_task and not existing_task.done():
            return

        try:
            self._update_notification_task = asyncio.create_task(
                self._watch_update_progress()
            )
        except RuntimeError:
            logger.debug("Skipping update notification watcher: no running event loop")

    async def _watch_update_progress(
        self,
        poll_interval: float = 2.0,
        stream_interval: float = 4.0,
        timeout: float = 1800.0,
    ) -> None:
        """Watch ``hermes update --gateway``, streaming output + forwarding prompts.

        Polls ``.update_output.txt`` for new content and sends chunks to the
        user periodically.  Detects ``.update_prompt.json`` (written by the
        update process when it needs user input) and forwards the prompt to
        the messenger.  The user's next message is intercepted by
        ``_handle_message`` and written to ``.update_response``.
        """
        import json
        import re as _re

        pending_path = _hermes_home / ".update_pending.json"
        claimed_path = _hermes_home / ".update_pending.claimed.json"
        output_path = _hermes_home / ".update_output.txt"
        exit_code_path = _hermes_home / ".update_exit_code"
        prompt_path = _hermes_home / ".update_prompt.json"

        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout

        # Resolve the adapter and chat_id for sending messages
        adapter = None
        chat_id = None
        session_key = None
        for path in (claimed_path, pending_path):
            if path.exists():
                try:
                    pending = json.loads(path.read_text())
                    platform_str = pending.get("platform")
                    chat_id = pending.get("chat_id")
                    session_key = pending.get("session_key")
                    if platform_str and chat_id:
                        platform = Platform(platform_str)
                        adapter = self.adapters.get(platform)
                        # Fallback session key if not stored (old pending files)
                        if not session_key:
                            session_key = f"{platform_str}:{chat_id}"
                    break
                except Exception:
                    pass

        if not adapter or not chat_id:
            logger.warning("Update watcher: cannot resolve adapter/chat_id, falling back to completion-only")
            # Fall back to old behavior: wait for exit code and send final notification
            while (pending_path.exists() or claimed_path.exists()) and loop.time() < deadline:
                if exit_code_path.exists():
                    await self._send_update_notification()
                    return
                await asyncio.sleep(poll_interval)
            if (pending_path.exists() or claimed_path.exists()) and not exit_code_path.exists():
                exit_code_path.write_text("124")
                await self._send_update_notification()
            return

        def _strip_ansi(text: str) -> str:
            return _re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', text)

        bytes_sent = 0
        last_stream_time = loop.time()
        buffer = ""

        async def _flush_buffer() -> None:
            """Send buffered output to the user."""
            nonlocal buffer, last_stream_time
            if not buffer.strip():
                buffer = ""
                return
            # Chunk to fit message limits (Telegram: 4096, others: generous)
            clean = _strip_ansi(buffer).strip()
            buffer = ""
            last_stream_time = loop.time()
            if not clean:
                return
            # Split into chunks if too long
            max_chunk = 3500
            chunks = [clean[i:i + max_chunk] for i in range(0, len(clean), max_chunk)]
            for chunk in chunks:
                try:
                    await adapter.send(chat_id, f"```\n{chunk}\n```")
                except Exception as e:
                    logger.debug("Update stream send failed: %s", e)

        while loop.time() < deadline:
            # Check for completion
            if exit_code_path.exists():
                # Read any remaining output
                if output_path.exists():
                    try:
                        content = output_path.read_text()
                        if len(content) > bytes_sent:
                            buffer += content[bytes_sent:]
                            bytes_sent = len(content)
                    except OSError:
                        pass
                await _flush_buffer()

                # Send final status
                try:
                    exit_code_raw = exit_code_path.read_text().strip() or "1"
                    exit_code = int(exit_code_raw)
                    if exit_code == 0:
                        await adapter.send(chat_id, "✅ Hermes update finished.")
                    else:
                        await adapter.send(chat_id, "❌ Hermes update failed (exit code {}).".format(exit_code))
                    logger.info("Update finished (exit=%s), notified %s", exit_code, session_key)
                except Exception as e:
                    logger.warning("Update final notification failed: %s", e)

                # Cleanup
                for p in (pending_path, claimed_path, output_path,
                          exit_code_path, prompt_path):
                    p.unlink(missing_ok=True)
                (_hermes_home / ".update_response").unlink(missing_ok=True)
                self._update_prompt_pending.pop(session_key, None)
                return

            # Check for new output
            if output_path.exists():
                try:
                    content = output_path.read_text()
                    if len(content) > bytes_sent:
                        buffer += content[bytes_sent:]
                        bytes_sent = len(content)
                except OSError:
                    pass

            # Flush buffer periodically
            if buffer.strip() and (loop.time() - last_stream_time) >= stream_interval:
                await _flush_buffer()

            # Check for prompts — only forward if we haven't already sent
            # one that's still awaiting a response.  Without this guard the
            # watcher would re-read the same .update_prompt.json every poll
            # cycle and spam the user with duplicate prompt messages.
            if (prompt_path.exists() and session_key
                    and not self._update_prompt_pending.get(session_key)):
                try:
                    prompt_data = json.loads(prompt_path.read_text())
                    prompt_text = prompt_data.get("prompt", "")
                    default = prompt_data.get("default", "")
                    if prompt_text:
                        # Flush any buffered output first so the user sees
                        # context before the prompt
                        await _flush_buffer()
                        # Try platform-native buttons first (Discord, Telegram)
                        sent_buttons = False
                        if getattr(type(adapter), "send_update_prompt", None) is not None:
                            try:
                                await adapter.send_update_prompt(
                                    chat_id=chat_id,
                                    prompt=prompt_text,
                                    default=default,
                                    session_key=session_key,
                                )
                                sent_buttons = True
                            except Exception as btn_err:
                                logger.debug("Button-based update prompt failed: %s", btn_err)
                        if not sent_buttons:
                            default_hint = f" (default: {default})" if default else ""
                            await adapter.send(
                                chat_id,
                                f"⚕ **Update needs your input:**\n\n"
                                f"{prompt_text}{default_hint}\n\n"
                                f"Reply `/approve` (yes) or `/deny` (no), "
                                f"or type your answer directly."
                            )
                        self._update_prompt_pending[session_key] = True
                        # Remove the prompt file so it isn't re-read on the
                        # next poll cycle.  The update process only needs
                        # .update_response to continue — it doesn't re-check
                        # .update_prompt.json while waiting.
                        prompt_path.unlink(missing_ok=True)
                        logger.info("Forwarded update prompt to %s: %s", session_key, prompt_text[:80])
                except (json.JSONDecodeError, OSError) as e:
                    logger.debug("Failed to read update prompt: %s", e)

            await asyncio.sleep(poll_interval)

        # Timeout
        if not exit_code_path.exists():
            logger.warning("Update watcher timed out after %.0fs", timeout)
            exit_code_path.write_text("124")
            await _flush_buffer()
            try:
                await adapter.send(chat_id, "❌ Hermes update timed out after 30 minutes.")
            except Exception:
                pass
            for p in (pending_path, claimed_path, output_path,
                      exit_code_path, prompt_path):
                p.unlink(missing_ok=True)
            (_hermes_home / ".update_response").unlink(missing_ok=True)
            self._update_prompt_pending.pop(session_key, None)

    async def _send_update_notification(self) -> bool:
        """If an update finished, notify the user.

        Returns False when the update is still running so a caller can retry
        later. Returns True after a definitive send/skip decision.

        This is the legacy notification path used when the streaming watcher
        cannot resolve the adapter (e.g. after a gateway restart where the
        platform hasn't reconnected yet).
        """
        import json
        import re as _re

        pending_path = _hermes_home / ".update_pending.json"
        claimed_path = _hermes_home / ".update_pending.claimed.json"
        output_path = _hermes_home / ".update_output.txt"
        exit_code_path = _hermes_home / ".update_exit_code"

        if not pending_path.exists() and not claimed_path.exists():
            return False

        cleanup = True
        active_pending_path = claimed_path
        try:
            if pending_path.exists():
                try:
                    pending_path.replace(claimed_path)
                except FileNotFoundError:
                    if not claimed_path.exists():
                        return True
            elif not claimed_path.exists():
                return True

            pending = json.loads(claimed_path.read_text())
            platform_str = pending.get("platform")
            chat_id = pending.get("chat_id")

            if not exit_code_path.exists():
                logger.info("Update notification deferred: update still running")
                cleanup = False
                active_pending_path = pending_path
                claimed_path.replace(pending_path)
                return False

            exit_code_raw = exit_code_path.read_text().strip() or "1"
            exit_code = int(exit_code_raw)

            # Read the captured update output
            output = ""
            if output_path.exists():
                output = output_path.read_text()

            # Resolve adapter
            platform = Platform(platform_str)
            adapter = self.adapters.get(platform)

            if adapter and chat_id:
                # Strip ANSI escape codes for clean display
                output = _re.sub(r'\x1b\[[0-9;]*m', '', output).strip()
                if output:
                    if len(output) > 3500:
                        output = "…" + output[-3500:]
                    if exit_code == 0:
                        msg = f"✅ Hermes update finished.\n\n```\n{output}\n```"
                    else:
                        msg = f"❌ Hermes update failed.\n\n```\n{output}\n```"
                else:
                    if exit_code == 0:
                        msg = "✅ Hermes update finished successfully."
                    else:
                        msg = "❌ Hermes update failed. Check the gateway logs or run `hermes update` manually for details."
                await adapter.send(chat_id, msg)
                logger.info(
                    "Sent post-update notification to %s:%s (exit=%s)",
                    platform_str,
                    chat_id,
                    exit_code,
                )
        except Exception as e:
            logger.warning("Post-update notification failed: %s", e)
        finally:
            if cleanup:
                active_pending_path.unlink(missing_ok=True)
                claimed_path.unlink(missing_ok=True)
                output_path.unlink(missing_ok=True)
                exit_code_path.unlink(missing_ok=True)

        return True

    async def _send_restart_notification(self) -> None:
        """Notify the chat that initiated /restart that the gateway is back."""
        import json as _json

        notify_path = _hermes_home / ".restart_notify.json"
        if not notify_path.exists():
            return

        try:
            data = _json.loads(notify_path.read_text())
            platform_str = data.get("platform")
            chat_id = data.get("chat_id")
            thread_id = data.get("thread_id")

            if not platform_str or not chat_id:
                return

            platform = Platform(platform_str)
            adapter = self.adapters.get(platform)
            if not adapter:
                logger.debug(
                    "Restart notification skipped: %s adapter not connected",
                    platform_str,
                )
                return

            metadata = {"thread_id": thread_id} if thread_id else None
            await adapter.send(
                chat_id,
                "♻ Gateway restarted successfully. Your session continues.",
                metadata=metadata,
            )
            logger.info(
                "Sent restart notification to %s:%s",
                platform_str,
                chat_id,
            )
        except Exception as e:
            logger.warning("Restart notification failed: %s", e)
        finally:
            notify_path.unlink(missing_ok=True)

    async def execute_cron_job(self, job: Dict[str, Any]) -> None:
        """Run one due cron job: optional script, else agent prompt; then deliver."""
        import subprocess
        from agent.prompt_builder import PLATFORM_HINTS
        from agent.skill_commands import _build_skill_message, _load_skill_payload
        from cron.jobs import mark_job_delivery, mark_job_run, resolve_script_argv
        from gateway.config import Platform
        from gateway.delivery import DeliveryTarget
        from gateway.session import (
            SessionSource,
            build_session_context,
            build_session_context_prompt,
        )
        from gateway.session_context import clear_session_vars, set_session_vars

        job_id = str(job.get("id") or "")
        job_name = str(job.get("name") or job_id)
        if not job_id:
            return

        logger.info("Cron: executing job %s (%s)", job_id, job_name)

        script_rel = (job.get("script") or "").strip()
        deliver_raw = job.get("deliver", "local")
        if isinstance(deliver_raw, list):
            deliver_targets = deliver_raw
        else:
            deliver_targets = [deliver_raw]

        origin = None
        if job.get("origin"):
            try:
                origin = SessionSource.from_dict(job["origin"])
            except Exception as exc:
                logger.debug("Cron job %s: invalid origin, ignoring: %s", job_id, exc)

        source = SessionSource(
            platform=Platform.LOCAL,
            chat_id=f"cron:{job_id}",
            chat_type="dm",
            user_id="cron",
            user_name="cron",
        )
        session_entry = self.session_store.get_or_create_session(source)
        session_key = session_entry.session_key
        session_id = session_entry.session_id

        tokens = set_session_vars(
            platform=source.platform.value,
            chat_id=source.chat_id,
            user_name=source.user_name or "",
            user_id=source.user_id or "",
            session_key=session_key,
        )
        final_text = ""
        try:
            # S4 (2026-10-06): 失败出声用状态——见本函数末尾 final_text 段。
            _status: Optional[str] = None
            _err: Optional[str] = None
            context = build_session_context(source, self.config, session_entry)
            context_prompt = build_session_context_prompt(context, redact_pii=False)
            cron_hint = PLATFORM_HINTS.get("cron")
            if cron_hint:
                context_prompt = f"{context_prompt}\n\n{cron_hint}"

            message_body = job.get("prompt") or ""
            skills = job.get("skills") or ([] if not job.get("skill") else [job["skill"]])
            if skills:
                try:
                    parts: List[str] = []
                    for sname in skills:
                        loaded = _load_skill_payload(sname, task_id=session_key)
                        if loaded:
                            _ls, _sdir, _dname = loaded
                            note = f'[SYSTEM: The "{_dname}" skill is loaded for this cron job.]'
                            part = _build_skill_message(_ls, _sdir, note)
                            if part:
                                parts.append(part)
                    if parts:
                        message_body = "\n\n".join(parts + ([message_body] if message_body.strip() else []))
                except Exception as exc:
                    logger.warning("Cron job %s: skill load failed: %s", job_id, exc)

            if script_rel:
                scripts_dir = Path(get_hermes_home()) / "scripts"
                scripts_dir.mkdir(parents=True, exist_ok=True)
                script_path = (scripts_dir / script_rel).resolve()
                if not str(script_path).startswith(str(scripts_dir.resolve())):
                    mark_job_run(job_id, "error", "invalid script path")
                    return
                if not script_path.is_file():
                    mark_job_run(job_id, "error", f"script not found: {script_rel}")
                    return
                try:
                    # Q23/Q24 (2026-09-15): pick the real interpreter.
                    # The old hard-coded `/bin/bash` ignored the shebang; a
                    # `.py` job script was parsed by bash, and a backtick in
                    # its docstring spawned util-linux `script`, which waits
                    # forever on a pty -> the 05:37 gateway freeze.  Refuse
                    # loudly now instead of burning the 300s cap.
                    launch_argv, argv_reason = resolve_script_argv(script_path)
                    if launch_argv is None:
                        raise RuntimeError(
                            f"cannot dispatch cron script: {argv_reason}"
                        )
                    logger.info(
                        "Cron job %s: script %s -> %s",
                        job_id,
                        script_rel,
                        " ".join(launch_argv),
                    )

                    def _kill_script_tree(child: "subprocess.Popen") -> None:
                        """SIGKILL the script's whole process group.

                        A bare `proc.kill()` only reaches the /bin/bash wrapper;
                        `mech_checks_cron.py` spawns a grandchild python runner,
                        which would be orphaned and keep working.  Hence
                        start_new_session=True + killpg.
                        """
                        try:
                            os.killpg(os.getpgid(child.pid), signal.SIGKILL)
                        except (ProcessLookupError, PermissionError, OSError):
                            try:
                                child.kill()
                            except Exception:
                                pass

                    # RS20.1 P0（2026-09-16）：显式 stdin=DEVNULL。
                    # 此前不传 stdin => 子进程继承 gateway 的 fd0；现网恰好是
                    # StandardInput=null 所以「交互式阻塞」（脚本调 script/read/ssh
                    # 等命令且 stdin 非 EOF => 永久等待）只是恰好不可达。
                    # 受控复现见 ~/.mimiraether/notes/2026-09-15-RS20.1-方案-sh挂死根治.md：
                    # 带正确 shebang 的脚本照样挂死 => 分派闸 Q23/Q24 防不住，
                    # 必须在执行期把「恰好对的默认」变成不变量。
                    def _run_cron_script() -> "subprocess.CompletedProcess":
                        """Blocking half — runs in a worker thread, never on the loop."""
                        child = subprocess.Popen(
                            launch_argv,
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            text=True,
                            cwd=str(get_hermes_home()),
                            start_new_session=True,
                        )
                        try:
                            out, err = child.communicate(timeout=_CRON_SCRIPT_TIMEOUT_S)
                        except subprocess.TimeoutExpired:
                            _kill_script_tree(child)
                            out, err = child.communicate()
                            raise subprocess.TimeoutExpired(
                                child.args,
                                _CRON_SCRIPT_TIMEOUT_S,
                                output=out,
                                stderr=err,
                            )
                        return subprocess.CompletedProcess(
                            child.args, child.returncode, out, err
                        )

                    # RS20: NEVER wait on a child process on the event loop
                    # thread — that froze the gateway for up to `timeout`
                    # seconds (HTTP /health -> 000, Feishu replies stalled).
                    proc = await asyncio.to_thread(_run_cron_script)
                    final_text = proc.stdout or ""
                    if proc.stderr:
                        final_text = f"{final_text}\n--- stderr ---\n{proc.stderr}"
                    if proc.returncode != 0:
                        mark_job_run(
                            job_id,
                            "error",
                            f"script exit {proc.returncode}",
                        )
                    else:
                        mark_job_run(job_id, "ok", None)
                except subprocess.TimeoutExpired:
                    # RS20: distinct status so a hung script is legible in
                    # `mimir cron list` instead of a generic "error".
                    mark_job_run(
                        job_id,
                        "timeout",
                        f"script timeout ({_CRON_SCRIPT_TIMEOUT_S}s)",
                    )
                    final_text = "(timeout)"
                except Exception as exc:
                    logger.exception("Cron job %s: script failed", job_id)
                    mark_job_run(job_id, "error", str(exc))
                    final_text = str(exc)
            else:
                if not str(message_body).strip():
                    mark_job_run(job_id, "error", "empty prompt and no script")
                    return
                # P0#2: cron jobs are self-contained prompts (job.prompt + skills).
                # Spawn a FRESH AIAgent with NO conversation history — matching the
                # Hermes cron dataflow (fresh AIAgent per run, no history).  Loading
                # the accumulated cron session transcript here made the cron session
                # grow without bound (1500+ msgs) and rehydrated all of it into
                # every cron turn.
                history: List[Dict[str, Any]] = []
                try:
                    result = await self._run_agent(
                        message=message_body,
                        context_prompt=context_prompt,
                        history=history,
                        source=source,
                        session_id=session_id,
                        session_key=session_key,
                        event_message_id=None,
                    )
                    final_text = result.get("final_response") or ""
                    # P0-A (2026-09-23): 失败信号不只在 error —— 判据见 cron_run_outcome()
                    _status, _err = cron_run_outcome(result)
                    if _status == "error":
                        mark_job_run(job_id, "error", _err)
                    else:
                        mark_job_run(job_id, "ok", None)
                except Exception as exc:
                    logger.exception("Cron job %s: agent failed", job_id)
                    mark_job_run(job_id, "error", str(exc))
                    final_text = f"cron error: {exc}"

            # S4 (2026-10-06, AGENTS 规矩 4「出错必须出声」)：旧写法
            #   `if not final_text.strip(): return`
            # ⇒ agent 型 job 跑成 empty_content / api_failure 时 final_response 恒空
            # ⇒ 连投递都不发生：台账记了 error，**没人被告知**（静默失败家族）。
            # 现改为：失败时**合成**一条最小失败播报再投递。
            if _status == "error" and not str(final_text).strip():
                final_text = (
                    f"⚠️ cron「{job_name}」本次未产出（{_err or 'unknown'}）"
                    f"——台账已记 error，请看 cron/jobs.json 的 last_error。"
                )
                logger.warning(
                    "Cron job %s (%s): delivery-on-failure fired (%s)",
                    job_id, job_name, _err,
                )
                # S4: 周报类 job 的 deliver=local ⇒ 仅投 job targets 等于没人被告知。
                # 另推一条到 HOME 通道（复用 N12 冷却 + 台账），不抛异常。
                try:
                    await _alert_job_failure(self, job_id, job_name, _err or "unknown")
                except Exception:
                    logger.debug("Cron job %s: job-failure alert failed", job_id, exc_info=True)
            if not str(final_text).strip():
                return
            # [SILENT] 只对**成功**完成生效：失败不得被 silence 吞掉（否则又一条静默失败）。
            if "[SILENT]" in final_text and _status != "error":
                return

            targets: List[DeliveryTarget] = []
            for d in deliver_targets:
                t = str(d).strip()
                if not t:
                    continue
                try:
                    targets.append(DeliveryTarget.parse(t, origin=origin))
                except Exception as exc:
                    logger.warning("Cron job %s: bad deliver target %r: %s", job_id, t, exc)

            if not targets:
                targets = [DeliveryTarget.parse("local", origin=origin)]

            metadata = {"job_id": job_id, "job_name": job_name}
            self.delivery_router.adapters = self.adapters
            delivery_results: Dict[str, Any] = {}
            try:
                delivery_results = await self.delivery_router.deliver(
                    final_text,
                    targets,
                    job_id=job_id,
                    job_name=job_name,
                    metadata=metadata,
                )
            except Exception as exc:
                logger.warning("Cron job %s: delivery failed: %s", job_id, exc)
                delivery_results = {"<router>": {"success": False, "error": str(exc)}}

            # N8 (2026-09-18): these results used to be discarded => a target that
            # failed on EVERY run (bare "feishu" without a home channel) produced
            # no log line and left last_status="ok". Two real deliveries were
            # lost this way before anyone noticed.
            failures = _delivery_failures(delivery_results)
            # 2026-10-07 第27单（n8 假警报治理）：按 job spec 把「按设计就该失败」
            # 的受控臂与真故障分流。控制臂失败是真的（可听性验证通过），但它
            # **不是事故** —— 见 cron/delivery_alerts.expected_failure_map。
            # B5 (2026-10-09 · A 组审计整改): import 失败不再静默降级 ——
            # 见模块级 _load_delivery_verdict()（降级版仍按 expected 分流，
            # 且把 degraded 原因交回调用点出声）。
            delivery_verdict, expected_failure_map, _degraded = _load_delivery_verdict()
            expected_map = expected_failure_map(job)
            if _degraded:
                logger.warning(
                    "Cron job %s: cron.delivery_alerts unavailable (%s) — "
                    "DEGRADED delivery verdict: control-arm failures stay split "
                    "out, but the expected-failure spec is unreadable; alerting "
                    "as-if nothing is designed to fail. Delivery is NOT lost, "
                    "but this job's control arm is blind until import recovers.",
                    job_id,
                    _degraded,
                )
            detail = ""
            # O-11 (2026-10-09): 判据一律算（failures 为空也要算）—— 下面
            # mark_job_delivery 按「无**意外**失败」定 ok，并把受控臂证据单列。
            verdict = delivery_verdict(failures, expected_map)
            _expected_failures = verdict["expected"]
            _unexpected_failures = verdict["unexpected"]
            if failures:
                detail = "; ".join(f"{k}: {v}" for k, v in failures.items())
                if _unexpected_failures:
                    logger.warning(
                        "Cron job %s: DELIVERY FAILED for %s — %s",
                        job_id,
                        ", ".join(_unexpected_failures),
                        "; ".join(f"{k}: {v}" for k, v in _unexpected_failures.items()),
                    )
                if _expected_failures:
                    # 出声降到 INFO：控制台/日志可查，不进告警面（不推人）。
                    logger.info(
                        "Cron job %s: EXPECTED control failure for %s (control=%s)"
                        " — recorded, not alerted",
                        job_id,
                        ", ".join(_expected_failures),
                        ",".join(
                            sorted(
                                {expected_map.get(t, "expected") for t in _expected_failures}
                            )
                        ),
                    )
                # N12 (2026-09-18): alert on the EVENT. The 12h `n9-report`
                # scanner is paused, so without this a delivery outage is only
                # visible to whoever reads the job list. Never raises.
                try:
                    await _alert_delivery_failure(
                        self, job_id, job_name, failures, expected_map=expected_map
                    )
                except Exception:
                    logger.debug("Cron job %s: delivery alert failed", job_id, exc_info=True)
            try:
                mark_job_delivery(
                    job_id,
                    ok=verdict["ok"],
                    error=detail or None,
                    control_only=verdict["control"] or None,
                )
            except Exception:
                logger.debug("Cron job %s: mark_job_delivery failed", job_id, exc_info=True)
        finally:
            clear_session_vars(tokens)


async def _alert_job_failure(host, job_id: str, job_name, reason: str) -> None:
    """S4 (2026-10-06, 规矩 4)：job **跑失败**（非投递失败）→ 推 HOME 通道。

    存在的理由：周报 job 的 `deliver="local"`（刻意不投递，避免周刊噪音），
    因此只把失败文案投给 job 自己的 targets 等于**没人被告知**。这里复用 N12
    的「事件触发 + 每 job 冷却 + 无论发送成败都写台账」三性质，只换文案。
    不抛异常（由调用点 try/except 兜底）。
    """
    from cron.delivery_alerts import format_job_failure_alert

    await _alert_delivery_failure(
        host, job_id, job_name, {"run": reason or "unknown"},
        text_override=format_job_failure_alert(job_id, job_name, reason),
        platform="feishu",
    )


def _delivery_failures(results) -> Dict[str, str]:
    """N8 (2026-09-18): extract failed targets from `DeliveryRouter.deliver()`.

    `deliver()` never raises — it returns `{target: {"success": bool, ...}}`.
    The caller used to drop that dict on the floor, so a delivery that failed
    every single time was indistinguishable from success (no log line, job still
    `last_status="ok"`). Pure function so it can be tested without a gateway.
    """
    out: Dict[str, str] = {}
    for target, res in (results or {}).items():
        if isinstance(res, dict) and res.get("success"):
            continue
        if isinstance(res, dict):
            out[str(target)] = str(res.get("error") or "delivery failed")
        else:
            out[str(target)] = "delivery failed (malformed result)"
    return out


async def _alert_delivery_failure(
    host, job_id: str, job_name, failures,
    *, text_override: Optional[str] = None, platform: Optional[str] = None,
    expected_map: Optional[Mapping[str, str]] = None,
) -> None:
    """N12 (2026-09-18): push a delivery failure to the HOME channel.

    Event-triggered replacement for a periodic scanner. Properties:

    * resolves the alert destination through the router's **explicit** home
      chat id (`home_channel_chat_id`) -- the target that just failed must not
      be used to announce its own failure;
    * writes the ledger record **regardless** of whether the alert send worked,
      so `delivered=false` is observable rather than silent;
    * rate limited per job (`should_alert`), so a job failing every minute does
      not become a notification storm;
    * bounded by the caller's try/except -- this function does not raise.
    """
    from cron.delivery_alerts import (
        format_alert, record_alert, should_alert, split_failures,
    )
    from gateway.delivery import DeliveryTarget

    # 2026-10-07 第27单：受控失败 = **只记账不出声**（台账可查、日志可见、不推人）。
    # 理由：控制臂的失败是它的设计目的；把它当真事故推给操作者 = 每 12h 一条
    # 形态与真事故完全一样的假警报（2026-10-07T03:59:57Z · job 71ea0213e413）。
    expected_failures, unexpected_failures = split_failures(failures, expected_map)
    if expected_failures:
        _labels = sorted(
            {(expected_map or {}).get(t, "expected") for t in expected_failures}
        )
        record_alert(
            job_id, job_name, expected_failures,
            delivered=False, send_error=None,
            expected=True, control=",".join(_labels),
        )
    if not unexpected_failures:
        # 全为受控失败 ⇒ 到此为止：没人被打扰，但盘上有账。
        return
    failures = unexpected_failures

    if not should_alert(job_id):
        return

    # S4 (2026-10-06): 两个**可选**参数——不传时行为与 N12 完全一致。
    text = text_override or format_alert(job_id, job_name, failures)
    delivered = False
    send_error = None
    router = getattr(host, "delivery_router", None)
    platform_value = str(platform) if platform else (
        str(next(iter(failures), "feishu")).split(":")[0] or "feishu"
    )
    alert_target = None
    if router is None:
        send_error = "no delivery router"
    else:
        try:
            probe = DeliveryTarget.parse(platform_value)
            chat_id = router.home_channel_chat_id(probe.platform)
            if not chat_id:
                send_error = f"no home channel configured for {platform_value}"
            else:
                alert_target = DeliveryTarget.parse(f"{platform_value}:{chat_id}")
        except Exception as exc:  # unknown platform / stub config
            send_error = f"home channel lookup failed: {exc}"

    if alert_target is not None:
        try:
            results = await router.deliver(
                text,
                [alert_target],
                job_id=f"{job_id}:delivery-alert",
                job_name="delivery-alert",
                metadata={"alert_for": job_id},
            )
            residual = _delivery_failures(results)
            delivered = not residual
            if residual:
                send_error = "; ".join(f"{k}: {v}" for k, v in residual.items())
        except Exception as exc:
            send_error = str(exc)

    record_alert(job_id, job_name, failures, delivered=delivered, send_error=send_error)


def _start_cron_ticker(
    stop_event: threading.Event,
    adapters=None,
    loop=None,
    runner=None,
    interval: int = 60,
):
    """
    Background thread that ticks the cron scheduler at a regular interval.
    
    Runs inside the gateway process so cronjobs fire automatically without
    needing a separate `hermes cron daemon` or system cron entry.

    When ``adapters`` and ``loop`` are provided, passes them through to the
    cron delivery path so live adapters can be used for E2EE rooms.

    Also refreshes the channel directory every 5 minutes and prunes the
    image/audio/document cache once per hour.
    """
    from cron.scheduler import tick as cron_tick
    from gateway.platforms.base import cleanup_image_cache, cleanup_document_cache

    IMAGE_CACHE_EVERY = 60   # ticks — once per hour at default 60s interval
    CHANNEL_DIR_EVERY = 5    # ticks — every 5 minutes

    logger.info("Cron ticker started (interval=%ds)", interval)
    tick_count = 0
    while not stop_event.is_set():
        try:
            cron_tick(verbose=False, adapters=adapters, loop=loop, runner=runner)
        except Exception:
            logger.error("Cron tick error", exc_info=True)

        tick_count += 1

        if tick_count % CHANNEL_DIR_EVERY == 0 and adapters:
            try:
                from gateway.channel_directory import build_channel_directory
                build_channel_directory(adapters)
            except Exception as e:
                logger.debug("Channel directory refresh error: %s", e)

        if tick_count % IMAGE_CACHE_EVERY == 0:
            try:
                removed = cleanup_image_cache(max_age_hours=24)
                if removed:
                    logger.info("Image cache cleanup: removed %d stale file(s)", removed)
            except Exception as e:
                logger.debug("Image cache cleanup error: %s", e)
            try:
                removed = cleanup_document_cache(max_age_hours=24)
                if removed:
                    logger.info("Document cache cleanup: removed %d stale file(s)", removed)
            except Exception as e:
                logger.debug("Document cache cleanup error: %s", e)

        # D3-P0-4: Use 1s sub-waits instead of a single <interval>-second
        # wait so the stop signal is noticed within 1 second rather than
        # being blocked for up to the full tick interval.
        for _ in range(interval):
            if stop_event.is_set():
                break
            stop_event.wait(timeout=1)
    logger.info("Cron ticker stopped")


async def start_gateway(config: Optional[GatewayConfig] = None, replace: bool = False, verbosity: Optional[int] = 0) -> bool:
    """
    Start the gateway and run until interrupted.
    
    This is the main entry point for running the gateway.
    Returns True if the gateway ran successfully, False if it failed to start.
    A False return causes a non-zero exit code so systemd can auto-restart.
    
    Args:
        config: Optional gateway configuration override.
        replace: If True, kill any existing gateway instance before starting.
                 Useful for systemd services to avoid restart-loop deadlocks
                 when the previous process hasn't fully exited yet.
    """
    # ── Duplicate-instance guard ──────────────────────────────────────
    # Prevent two gateways from running under the same HERMES_HOME.
    # The PID file is scoped to HERMES_HOME, so future multi-profile
    # setups (each profile using a distinct HERMES_HOME) will naturally
    # allow concurrent instances without tripping this guard.
    import time as _time
    from gateway.status import get_running_pid, remove_pid_file, terminate_pid
    existing_pid = get_running_pid()
    if existing_pid is not None and existing_pid != os.getpid():
        if replace:
            logger.info(
                "Replacing existing gateway instance (PID %d) with --replace.",
                existing_pid,
            )
            try:
                terminate_pid(existing_pid, force=False)
            except ProcessLookupError:
                pass  # Already gone
            except (PermissionError, OSError):
                logger.error(
                    "Permission denied killing PID %d. Cannot replace.",
                    existing_pid,
                )
                return False
            # Wait up to 10 seconds for the old process to exit
            for _ in range(20):
                try:
                    os.kill(existing_pid, 0)
                    _time.sleep(0.5)
                except (ProcessLookupError, PermissionError):
                    break  # Process is gone
            else:
                # Still alive after 10s — force kill
                logger.warning(
                    "Old gateway (PID %d) did not exit after SIGTERM, sending SIGKILL.",
                    existing_pid,
                )
                try:
                    terminate_pid(existing_pid, force=True)
                    _time.sleep(0.5)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            remove_pid_file()
            # Also release all scoped locks left by the old process.
            # Stopped (Ctrl+Z) processes don't release locks on exit,
            # leaving stale lock files that block the new gateway from starting.
            try:
                from gateway.status import release_all_scoped_locks
                _released = release_all_scoped_locks()
                if _released:
                    logger.info("Released %d stale scoped lock(s) from old gateway.", _released)
            except Exception:
                pass
        else:
            hermes_home = str(get_hermes_home())
            logger.error(
                "Another gateway instance is already running (PID %d, HERMES_HOME=%s). "
                "Use 'hermes gateway restart' to replace it, or 'hermes gateway stop' first.",
                existing_pid, hermes_home,
            )
            print(
                f"\n❌ Gateway already running (PID {existing_pid}).\n"
                f"   Use 'hermes gateway restart' to replace it,\n"
                f"   or 'hermes gateway stop' to kill it first.\n"
                f"   Or use 'hermes gateway run --replace' to auto-replace.\n"
            )
            return False

    # Sync bundled skills on gateway start (fast -- skips unchanged)
    try:
        from tools.skills_sync import sync_skills
        sync_skills(quiet=True)
    except Exception:
        pass

    # Centralized logging — agent.log (INFO+), errors.log (WARNING+),
    # and gateway.log (INFO+, gateway-component records only).
    # Idempotent, so repeated calls from AIAgent.__init__ won't duplicate.
    from mimiraether_logging import setup_logging
    setup_logging(hermes_home=_hermes_home, mode="gateway")

    # Optional stderr handler — level driven by -v/-q flags on the CLI.
    # verbosity=None (-q/--quiet): no stderr output
    # verbosity=0    (default):    WARNING and above
    # verbosity=1    (-v):         INFO and above
    # verbosity=2+   (-vv/-vvv):   DEBUG
    if verbosity is not None:
        from agent.redact import RedactingFormatter

        _stderr_level = {0: logging.WARNING, 1: logging.INFO}.get(verbosity, logging.DEBUG)
        _stderr_handler = logging.StreamHandler()
        _stderr_handler.setLevel(_stderr_level)
        _stderr_handler.setFormatter(RedactingFormatter('%(levelname)s %(name)s: %(message)s'))
        logging.getLogger().addHandler(_stderr_handler)
        # Lower root logger level if needed so DEBUG records can reach the handler
        if _stderr_level < logging.getLogger().level:
            logging.getLogger().setLevel(_stderr_level)

    runner = GatewayRunner(config)
    
