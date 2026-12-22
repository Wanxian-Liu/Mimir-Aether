"""M5: bundle optional kernel backends for one-shot agent construction.

Use when tests or harnesses inject several :class:`~agent.llm_port.LlmInvocationPort` /
:class:`~agent.tool_port.ToolInvocationPort` / … implementations together without
long keyword lists.

Precedence on :class:`~agent.core_loop.MimirAetherAgent`: explicit constructor
arguments override bundle fields; see ``AgentManager.get_agent`` for API layering.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


@dataclass
class AgentKernelOverrides:
    """Optional replaceability backends (any field may be omitted)."""

    llm_backend: Any | None = None
    tool_backend: Any | None = None
    session_backend: Any | None = None
    session_db_factory: Any | None = None
    checkpoint_backend: Any | None = None
