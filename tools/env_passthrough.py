"""Environment variable passthrough registry.

Skills that declare ``required_environment_variables`` in their frontmatter
need those vars available in sandboxed execution environments (execute_code,
terminal).  By default both sandboxes strip secrets from the child process
environment for security.  This module provides a session-scoped allowlist
so skill-declared vars (and user-configured overrides) pass through.

Two sources feed the allowlist:

1. **Skill declarations** — when a skill is loaded via ``skill_view``, its
   ``required_environment_variables`` are registered here automatically.
2. **User config** — ``terminal.env_passthrough`` in config.yaml lets users
   explicitly allowlist vars for non-skill use cases.

Both ``code_execution_tool.py`` and ``tools/environments/local.py`` consult
:func:`is_env_passthrough` before stripping a variable.
"""

from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)

# ── 密钥名排除（2026-12-10 自改第二批第 5 条 · 琬弦放行）──
# deny 优先于 allow：**即使技能 frontmatter 声明 / 用户 config 列了白名单**，名字末段属
# 密钥族的变量也不传进沙箱子进程。判据是「末段」而非「子串」——避免误伤
# `TOKENIZERS_PARALLELISM` 这类合法配置项（无下划线段），也不拦 `PUBLIC_KEY_PATH`
# （末段 PATH）与 `SECRET_NAME`（末段 NAME）。
_SECRET_LAST_SEGMENTS = frozenset({
    "KEY", "TOKEN", "SECRET", "SECRETS", "PASSWORD", "PASSWD", "PWD", "PASSPHRASE",
    "CREDENTIAL", "CREDENTIALS", "AUTH", "BEARER", "COOKIE", "SALT", "JWT", "CERT",
})
# 连写形态（无分隔符）也要拦
_SECRET_SUFFIXES = ("APIKEY", "ACCESSKEY", "PRIVATEKEY", "SECRETKEY", "KEYMATERIAL")

_SEG_RE = re.compile(r"[^A-Za-z0-9]+")


def is_secret_env_name(var_name: str) -> bool:
    """变量名是否属密钥族（True = 不许 passthrough）。

    纯函数、无 IO，判据脚本与单测共用同一口径。
    """
    name = (var_name or "").strip()
    if not name:
        return False
    upper = name.upper()
    if any(upper.endswith(sfx) for sfx in _SECRET_SUFFIXES):
        return True
    segs = [s for s in _SEG_RE.split(upper) if s]
    return bool(segs) and segs[-1] in _SECRET_LAST_SEGMENTS


# Session-scoped set of env var names that should pass through to sandboxes.
# Backed by ContextVar to prevent cross-session data bleed in the gateway pipeline.
_allowed_env_vars_var: ContextVar[set[str]] = ContextVar("_allowed_env_vars")


def _get_allowed() -> set[str]:
    """Get or create the allowed env vars set for the current context/session."""
    try:
        return _allowed_env_vars_var.get()
    except LookupError:
        val: set[str] = set()
        _allowed_env_vars_var.set(val)
        return val


# Cache for the config-based allowlist (loaded once per process).
_config_passthrough: frozenset[str] | None = None


def register_env_passthrough(var_names: Iterable[str]) -> None:
    """Register environment variable names as allowed in sandboxed environments.

    Typically called when a skill declares ``required_environment_variables``.
    """
    for name in var_names:
        name = name.strip()
        if not name:
            continue
        if is_secret_env_name(name):
            # deny 优先：声明也白搭，并出声（审计可 grep，不静默丢）
            logger.warning("env passthrough: 拒绝密钥族变量 %s（deny 优先于 allow）", name)
            continue
        _get_allowed().add(name)
        logger.debug("env passthrough: registered %s", name)


def _get_config_path() -> Path:
    """Get the config.yaml path (mirrors hermes_cli.config.get_config_path)."""
    from mimir_constants import get_config_path

    return get_config_path()


def _load_config_passthrough() -> frozenset[str]:
    """Load ``terminal.env_passthrough`` from config.yaml (cached)."""
    global _config_passthrough
    if _config_passthrough is not None:
        return _config_passthrough

    import yaml
    result: set[str] = set()
    try:
        config_path = _get_config_path()
        if config_path.exists():
            with open(config_path, encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            passthrough = cfg.get("terminal", {}).get("env_passthrough")
            if isinstance(passthrough, list):
                for item in passthrough:
                    if isinstance(item, str) and item.strip():
                        result.add(item.strip())
    except Exception as e:
        logger.debug("Could not read terminal.env_passthrough from config: %s", e)

    _config_passthrough = frozenset(result)
    return _config_passthrough


def is_env_passthrough(var_name: str) -> bool:
    """Check whether *var_name* is allowed to pass through to sandboxes.

    Returns ``True`` if the variable was registered by a skill or listed in
    the user's ``tools.env_passthrough`` config.
    """
    if is_secret_env_name(var_name):
        return False
    if var_name in _get_allowed():
        return True
    return var_name in _load_config_passthrough()


def get_all_passthrough() -> frozenset[str]:
    """Return the union of skill-registered and config-based passthrough vars."""
    return frozenset(n for n in (frozenset(_get_allowed()) | _load_config_passthrough())
                     if not is_secret_env_name(n))


def clear_env_passthrough() -> None:
    """Reset the skill-scoped allowlist (e.g. on session reset)."""
    _get_allowed().clear()


