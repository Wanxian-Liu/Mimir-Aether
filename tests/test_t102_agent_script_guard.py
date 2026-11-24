"""T102 · agent/ 脚本式直跑护栏（rc=2 + 提示）两向判据。"""
from __future__ import annotations

import pathlib
import sys
import types

import pytest

import agent as agent_pkg


def _fake_main(file_path: str, spec=None):
    return types.SimpleNamespace(__spec__=spec, __file__=file_path)


PKG_DIR = pathlib.Path(agent_pkg.__file__).resolve().parent


def test_positive_script_style_inside_agent_refused(monkeypatch):
    """正控：文件路径方式直跑 agent/ 内模块 ⇒ SystemExit(2)。"""
    target = PKG_DIR / "title_generator.py"
    monkeypatch.setitem(sys.modules, "__main__", _fake_main(str(target), spec=None))
    with pytest.raises(SystemExit) as ei:
        agent_pkg.refuse_script_style_entry()
    assert ei.value.code == 2, f"正控失败：rc={ei.value.code}，应为 2"


def test_negative_module_form_allowed(monkeypatch):
    """负控1：模块方式运行（__spec__ 非 None）⇒ 放行。"""
    target = PKG_DIR / "title_generator.py"
    monkeypatch.setitem(sys.modules, "__main__", _fake_main(str(target), spec=object()))
    agent_pkg.refuse_script_style_entry()


def test_negative_entry_outside_package_allowed(monkeypatch):
    """负控2：入口在包外（gateway/run.py / 脚本）⇒ 放行。"""
    outside = pathlib.Path(__file__).resolve().parents[1] / "gateway" / "run.py"
    monkeypatch.setitem(sys.modules, "__main__", _fake_main(str(outside), spec=None))
    agent_pkg.refuse_script_style_entry()


def test_negative_package_init_itself_allowed(monkeypatch):
    """负控3：入口是 agent/__init__.py 本身 ⇒ 放行（防自锁）。"""
    monkeypatch.setitem(sys.modules, "__main__", _fake_main(str(PKG_DIR / "__init__.py"), spec=None))
    agent_pkg.refuse_script_style_entry()


def test_negative_no_file_entry_allowed(monkeypatch):
    """负控4：入口无 __file__（交互式/解释器表达式方式）⇒ 放行。"""
    monkeypatch.setitem(sys.modules, "__main__", _fake_main("", spec=None))
    agent_pkg.refuse_script_style_entry()
