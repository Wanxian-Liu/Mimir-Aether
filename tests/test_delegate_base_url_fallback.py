"""B · delegate_task base_url 回退链（2026-11-26）。

背景：``providers.deepseek`` 当初只写了 ``api_key``，没有 ``base_url``，
``delegation.provider: deepseek`` 解析出 ``base_url=None`` ⇒ 每次
``delegate_task`` 都在派发点抛 ``DelegateBaseUrlMissingError``。

修法 B = 把「拿到 base_url」变成有序回退链（纯函数 ``_resolve_effective_base_url``）：
delegation 侧 → parent_agent → ``providers.<provider>.base_url`` →
``smart_model_routing.cheap_model.base_url``（仅同 provider）。两处都缺才 raise。

正控 / 负控都在这份用例里（无网络、无 config 依赖）。
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.delegate_tool import (  # noqa: E402
    DelegateBaseUrlMissingError,
    _resolve_effective_base_url,
)


# ── 正控 ────────────────────────────────────────────────────────────────


def test_positive_delegation_side_wins():
    url, source = _resolve_effective_base_url(
        delegation_base_url="https://api.deepseek.com",
        parent_base_url="https://parent.example",
        providers_base_url="https://providers.example",
        provider="deepseek",
    )
    assert url == "https://api.deepseek.com"
    assert source.startswith("delegation.base_url")


def test_positive_providers_base_url_rescues_missing_delegation_side():
    """正控（本单根因）：delegation 侧为空 ⇒ 取 providers.<provider>.base_url。"""
    url, source = _resolve_effective_base_url(
        delegation_base_url=None,
        parent_base_url=None,
        providers_base_url="https://api.deepseek.com",
        provider="deepseek",
    )
    assert url == "https://api.deepseek.com"
    assert source == "providers.deepseek.base_url"


def test_positive_parent_inherit():
    url, source = _resolve_effective_base_url(
        delegation_base_url=None,
        parent_base_url="https://parent.example",
        providers_base_url=None,
        provider="deepseek",
    )
    assert url == "https://parent.example"
    assert source == "parent_agent.base_url"


def test_positive_cheap_model_same_provider():
    url, source = _resolve_effective_base_url(
        delegation_base_url=None,
        parent_base_url=None,
        providers_base_url=None,
        cheap_model_base_url="https://api.deepseek.com",
        cheap_model_provider="deepseek",
        provider="deepseek",
    )
    assert url == "https://api.deepseek.com"
    assert "cheap_model.base_url" in source


def test_whitespace_only_values_do_not_count():
    """空白不算值——否则会把 raise 吞掉变成一个空 endpoint。"""
    url, source = _resolve_effective_base_url(
        delegation_base_url="   ",
        parent_base_url="",
        providers_base_url="  \n ",
        provider="deepseek",
    )
    assert url is None
    assert source == ""


# ── 负控 ────────────────────────────────────────────────────────────────


def test_negative_both_missing_returns_none():
    """负控：delegation 侧与 providers 侧都缺 ⇒ 不编造默认 URL。"""
    url, source = _resolve_effective_base_url(
        delegation_base_url=None,
        parent_base_url=None,
        providers_base_url=None,
        provider="deepseek",
    )
    assert url is None
    assert source == ""


def test_negative_cheap_model_different_provider_ignored():
    """负控：cheap_model 属于别的 provider ⇒ 不得借用它的 endpoint。"""
    url, source = _resolve_effective_base_url(
        delegation_base_url=None,
        parent_base_url=None,
        providers_base_url=None,
        cheap_model_base_url="https://api.openai.com/v1",
        cheap_model_provider="openai",
        provider="deepseek",
    )
    assert url is None
    assert source == ""


def test_negative_no_provider_no_cheap_borrow():
    """负控：provider 未知时不借 cheap_model（无法证明同一端点）。"""
    url, source = _resolve_effective_base_url(
        delegation_base_url=None,
        parent_base_url=None,
        providers_base_url=None,
        cheap_model_base_url="https://api.deepseek.com",
        cheap_model_provider="deepseek",
        provider=None,
    )
    assert url is None
    assert source == ""


def test_raise_class_still_exists():
    """raise 语义未被打松：两处都缺时调用点仍必须抛 DelegateBaseUrlMissingError。"""
    assert issubclass(DelegateBaseUrlMissingError, RuntimeError)
    call_site = (ROOT / "tools" / "delegate_tool.py").read_text(encoding="utf-8")
    assert "raise DelegateBaseUrlMissingError(" in call_site
    # 回退链必须在 raise 之前跑过（同函数内 anchor）
    assert "_resolve_effective_base_url(" in call_site
    assert call_site.index("base_url fallback config read failed") < call_site.index(
        "raise DelegateBaseUrlMissingError("
    )
