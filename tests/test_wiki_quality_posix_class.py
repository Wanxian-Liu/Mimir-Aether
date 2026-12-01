"""回归：wiki 质量门禁的 POSIX 字符类误判（2026-12-01 · R2 · 两向）。

背景：`[[:space:]]` 这类 shell POSIX 字符类被 `LINK_RE` 当成 wikilink 目标
（捕获出 `:space:`）⇒ 报假死链。判定真源 = `scripts/wiki_quality_report.py`。

正确判据不是「以 `:` 开头就跳过」（那会把 `[[memory:ID]]` / `[[tts:text]]` 这类
真语法永久挡在量具之外），而是「`[[` 后紧跟 `:name:` + `]` 的字符类形态」。

本文件四条：正控（假死链必须消失）· 负控（真死链必须仍报）·
正则级正控 · 正则级负控（真语法不受伤）。
"""
import contextlib
import io
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import wiki_quality_report as wqr  # noqa: E402


def _mk_wiki(root: Path, body: str) -> Path:
    d = root / "concepts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "probe.md").write_text(
        "---\ntitle: probe\ntype: concept\nstatus: active\ncreated: 2026-12-01\n---\n\n"
        "# probe\n\n" + body,
        encoding="utf-8",
    )
    return root


def _run(root: Path, tmp_path: Path) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        wqr.main(["--wiki", str(root), "--paths", "concepts",
                  "--json", str(tmp_path / "out.json")])
    return buf.getvalue()


# ── 正控（量具端到端）：裸文本 POSIX 类不再被报死链 ──────────────────────────
def test_posix_class_bare_prose_not_flagged(tmp_path):
    root = _mk_wiki(tmp_path / "w", "命令写作 grep -c '[[:space:]]' file 这一形态。\n")
    out = _run(root, tmp_path)
    assert "\u2705 \u65e0\u95ee\u9898" in out, out      # ✅ 无问题
    assert "\u6b7b\u94fe" not in out, out                 # 死链


# ── 负控（量具端到端）：真死链必须仍然报出来（防「关掉整条判据」）───────────
def test_real_dead_wikilink_still_flagged(tmp_path):
    root = _mk_wiki(tmp_path / "w", "见 [[不存在的页]] 与 [[另一个不存在的页]]。\n")
    out = _run(root, tmp_path)
    assert "\u6b7b\u94fe" in out, out                     # 死链
    assert "\u2705 \u65e0\u95ee\u9898" not in out, out  # 不得报「无问题」


# ── 正则级正控：四种 POSIX 类全部不匹配 ────────────────────────────────────
def test_link_re_skips_posix_classes():
    for s in ("[[:space:]]", "[[:alpha:]]", "[[:digit:]]", "[[:alnum:]]"):
        assert wqr.LINK_RE.findall(s) == [], f"{s} 仍被当成 wikilink"


# ── 正则级负控：`:` 开头的真语法与普通页名照旧匹配 ─────────────────────────
def test_link_re_keeps_colon_syntax_and_plain_names():
    assert wqr.LINK_RE.findall("[[memory:ID]]") == ["memory:ID"]
    assert wqr.LINK_RE.findall("[[tts:text]]") == ["tts:text"]
    assert wqr.LINK_RE.findall("[[正常页]]") == ["正常页"]
    assert wqr.LINK_RE.findall("[[a/b\u00b7c]]") == ["a/b\u00b7c"]
