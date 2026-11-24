#!/usr/bin/env python3
"""闸 A：SLO 看板 ② 与 ⑤ 两段必须数到同一批 turn（2026-11-08）

## 为什么要有这道闸

看板同一个窗口印出两个不同的 turn 数。实证定位到两个轴各差一处：

| 段 | 读数函数 | 数据源（改前） | 窗口边界（改前） |
|:--|:--|:--|:--|
| ② 滚动窗口 | parse_log(days) | open(LOG_FILE) 单文件 | ts >= now - days*24h（168h 滚动）|
| ⑤ 效率段 | _efficiency_stats(days) | glob(LOG_GLOB) 含 agent.log.1/2/3 轮转档 | day >= (now-days).strftime('%Y-%m-%d')（日历日字符串）|

两个轴都不一致 => 两个数不可比，但看板把它们并列在同一份报告里，读者会当成同口径。

## 2026-11-08 D1/D2 修法（裁决后执行）

- D2 数据源：② 改为与 ⑤ 同为 `agent.log*`（含轮转档）
- D1 窗口：⑤ 改为滚动小时窗（与 ② 同界 168h），不再按日历日字符串比
=> 两轴收敛后，两段读数**应当逐字相等**，本闸才有鉴别力。

## 判据存活性

TURN_RE 与 EFF_TURN_RE 实测命中同一批行（168h 窗口内 turn=1746 / eff=1746 / both=1746）
=> 「两数应当相等」成立。若两条正则分家，probe_same_line_class() 会先红，
不会把「指标不同」误报成「漂移」。

## rc 语义（四态 · D3 2026-11-08 三态 + D4 2026-11-08 拆出仪表故障）

- `0` 一致（含「数据源存在但窗口内无采样点」⇒ 两边同为 0）
- `1` 不一致 = 口径漂移
- `2` **数据缺失**：空目录 / 日志真空（0 行）
- `3` **仪表故障**：枚举/读盘/导入/读数过程抛异常 —— 仪表坏了 != 没数据

**为什么把 2 拆成 2/3**：三态时「日志还没生成」（等一个 cron 周期就好）与「探针自身抛异常」
（要去改代码）报同一个 rc ⇒ 看板/巡检按 rc 分不出「等」还是「修」。拆开后 2 = 数据侧等待，
3 = 代码侧必修。

**数据缺失禁落 0**：无文件、无行都必须 rc=2 —— 旧实现下「两边都是 0」会被印成 PASS，
把「仪表没接上数据」读成「口径一致」（假绿），这正是本闸要防的主要事故。
**故障禁落 1**：异常不是漂移 —— 落 1 会把人引去查口径（查不出东西），落 0 会假绿。
"""
import importlib.util
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load_slo():
    spec = importlib.util.spec_from_file_location(
        "slo_dashboard", REPO / "scripts" / "slo_dashboard.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["slo_dashboard"] = mod
    spec.loader.exec_module(mod)
    return mod


slo = _load_slo()


@contextmanager
def _frozen_lines():
    """一次性快照：本次判定只读一遍日志，两段各在**同一份**行上计数。

    为什么必须有它（2026-11-08 复跑反馈实证）：闸不是原子快照 —— ② 与 ⑤ 各自
    重新 `_iter_log_lines()`，两段之间 gateway 若又写进一条 turn，⑤ 就比 ② 多一条
    ⇒ delta=+1 ⇒ 报 DRIFT（假红）。同一天里同一检查器一会儿红一会儿绿，红的时候
    说明不了任何事。只共享 anchor 只封得住「窗口边界滑移」，封不住「运行期追加」；
    封追加只能靠**读一份**。
    """
    lines = list(slo._iter_log_lines())
    saved = slo._iter_log_lines
    slo._iter_log_lines = lambda: iter(lines)
    try:
        yield lines
    finally:
        slo._iter_log_lines = saved


def measure(days=7, anchor=None, between=None):
    """返回 (② 数到的 turn 数, ⑤ 数到的 turn 数)。

    两条不变量（假红的两个来源，逐条封死）：
    1. **单锚点**：一次运行只取一次 now()，显式传给两段 —— 两段 cutoff 同界；
    2. **单快照**：两段读同一份行列表 —— 两段之间新写入的 turn 不参与本次判定。

    `between` 仅供控制组打桩：第一段算完、第二段算之前执行（模拟「两段之间插入
    一条 turn」），真实路径传 None。
    """
    if anchor is None:
        anchor = slo.datetime.now()   # ← 全函数只有这一处取 now()
    with _frozen_lines():
        turns, _sessions = slo.parse_log(days, anchor=anchor)
        if between is not None:
            between()
        eff_turns, _single, _ptok = slo._efficiency_stats(days, anchor=anchor)
    return len(turns), sum(eff_turns.values())


def source_presence():
    """数据源在场判据——返回 (文件数, 总行数)。D3：任一为 0 = 无法判定。"""
    files = slo._log_source_files()
    lines = 0
    for _ in slo._iter_log_lines():
        lines += 1
    return len(files), lines


def evaluate(days=7, between=None):
    """单点判定（main 与 selftest 共用）——返回 (rc, n_rolling, n_bucket, detail)。

    四态：`0` 一致 / `1` 漂移 / `2` 数据缺失 / `3` 仪表故障。
    异常一律落 3：落 2 会把「探针坏了」说成「没数据」（等就有了），落 1 会把人引去查口径。
    """
    try:
        n_files, n_lines = source_presence()
    except Exception as exc:  # 枚举/读盘故障 = 探针自身坏了，不是没数据
        return (3, None, None,
                "仪表故障：数据源枚举/读盘异常 %s: %s" % (type(exc).__name__, exc))
    if n_files == 0:
        return (2, None, None,
                "数据缺失：空目录（glob 无文件——日志未生成或被清理）")
    if n_lines == 0:
        return (2, None, None,
                "数据缺失：日志真空（%d 个文件 0 行——无采样点可比）" % n_files)
    try:
        n_rolling, n_bucket = measure(days, between=between)
    except Exception as exc:  # 仪表故障 != 漂移 != 数据缺失
        return (3, None, None,
                "仪表故障：读数过程异常 %s: %s" % (type(exc).__name__, exc))
    if n_rolling == n_bucket:
        detail = "一致" if n_rolling else "一致（数据源存在，但窗口内无采样点）"
        return (0, n_rolling, n_bucket, detail)
    return (1, n_rolling, n_bucket, "偏离")


def _turn_line(ts, tid="aaaaaaaa", n=1):
    """造一行能被 TURN_RE 与 EFF_TURN_RE 同时命中的日志行。"""
    return (f"{ts.strftime('%Y-%m-%d %H:%M:%S')},000 INFO agent.agent_loop: "
            f"[{tid}] turn {n}: api=1.0s, 1 tools, total=2.0s\n")


class _FakeDatetime(datetime):
    """冻结 now()，否则控制组判别力随跑测试的钟点漂移。"""

    _frozen = datetime(2026, 11, 8, 10, 0, 0)

    @classmethod
    def now(cls, tz=None):
        return cls._frozen


_HERMETIC_ATTRS = ("LOG_FILE", "LOG_GLOB", "LOG_DIR", "OUT_DIR", "BASELINE_LOG", "SRC_REPO")


def _apply_root(root):
    """G2：把 slo 的全部路径面指到显式根（不隐式读 ~/）。

    供 `--root` 与夹具复用：根下约定 `logs/`（agent.log*）、`slo/`、
    `data/context_baseline.jsonl`。
    """
    root = os.path.abspath(os.path.expanduser(root))
    if hasattr(slo, "LOG_DIR"):
        slo.LOG_DIR = os.path.join(root, "logs")
    if hasattr(slo, "LOG_FILE"):
        slo.LOG_FILE = os.path.join(root, "logs", "agent.log")
    if hasattr(slo, "LOG_GLOB"):
        slo.LOG_GLOB = os.path.join(root, "logs", "agent.log*")
    if hasattr(slo, "OUT_DIR"):
        slo.OUT_DIR = os.path.join(root, "slo")
    if hasattr(slo, "BASELINE_LOG"):
        slo.BASELINE_LOG = os.path.join(root, "data", "context_baseline.jsonl")
    if hasattr(slo, "SRC_REPO"):
        # 导入期 expanduser("~") 快照 —— 双 HOME 下会指到别处（H1 实测到）
        slo.SRC_REPO = root
    return root


def hermeticity_probe(tmp):
    """夹具是否真的「关起门来」——返回 (ok, 越线清单)。

    G2 判据（2026-11-19 审计 · 双 HOME 复现）：路径面任一属性或数据源文件
    落在 tmp 之外，或 HOME 未注入 tmp，即判非 hermetic。
    """
    def _inside(path):
        ap, tp = os.path.abspath(path), os.path.abspath(tmp)
        return ap == tp or ap.startswith(tp + os.sep)

    outside = []
    try:
        for p in slo._log_source_files():
            if not _inside(p):
                outside.append("source=%s" % p)
    except Exception as exc:  # noqa: BLE001 — 探针自身故障也须出声
        outside.append("probe_error=%r" % (exc,))
    for key in _HERMETIC_ATTRS:
        val = getattr(slo, key, None)
        if isinstance(val, str) and val and not _inside(val):
            outside.append("%s=%s" % (key, val))
    if not _inside(os.path.expanduser("~")):
        outside.append("HOME=%s" % os.path.expanduser("~"))
    return (not outside), outside


@contextmanager
def _fixture(files, frozen_now=None, inject_home=True):
    """把 slo 的**全部路径面**指到临时目录 + 注入临时 HOME，跑完逐键还原。

    旧夹具只换 LOG_FILE / LOG_GLOB —— LOG_DIR / OUT_DIR / BASELINE_LOG 仍是
    导入期 `expanduser("~")` 的快照，于是同一份夹具在两台 HOME 下读到的兜底面
    不同 ⇒ 判据读数不可复现（G2 审计：双 HOME 复现）。这里一次换全 + HOME 注入。
    """
    saved = {k: getattr(slo, k) for k in _HERMETIC_ATTRS if hasattr(slo, k)}
    saved_dt = slo.datetime
    saved_home = os.environ.get("HOME")
    tmp = tempfile.mkdtemp(prefix="slo_parity_")
    try:
        for name, content in files.items():
            Path(tmp, name).write_text(content, encoding="utf-8")
        for sub in ("logs", "slo", "data"):
            os.makedirs(os.path.join(tmp, sub), exist_ok=True)
        # 主档在 tmp 根与 logs/ 各放一份（两种读法都覆盖）
        for sub in ("", "logs"):
            for name, content in files.items():
                Path(tmp, sub, name).write_text(content, encoding="utf-8")
        if inject_home:
            os.environ["HOME"] = tmp
        _apply_root(tmp)
        if frozen_now is not None:
            _FakeDatetime._frozen = frozen_now
            slo.datetime = _FakeDatetime
        yield tmp
    finally:
        for key, val in saved.items():
            setattr(slo, key, val)
        slo.datetime = saved_dt
        if saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved_home


def probe_same_line_class():
    """判据存活性：两条正则必须命中同一批行，否则「应相等」前提不成立。"""
    n_turn = n_eff = n_both = 0
    for line in slo._iter_log_lines():
        a = bool(slo.TURN_RE.search(line))
        b = bool(slo.EFF_TURN_RE.match(line))
        n_turn += a
        n_eff += b
        n_both += (a and b)
    return n_turn, n_eff, n_both


def selftest():
    """四态 + 两向自检（11 例）。返回 rc（0 全过 / 1 有控制组不符预期）。"""
    now = datetime(2026, 11, 8, 10, 0, 0)
    results = []  # (名字, 期望 rc, 实得 rc, 期望 n 对, 实得 n 对)

    # 正控：单文件 + turn 在窗口内 => 两段一致，rc=0
    with _fixture({"agent.log": _turn_line(now - timedelta(hours=3))}, now):
        rc, a, b, _d = evaluate(7)
    results.append(("正控 单文件+窗口内 应一致 rc=0", 0, rc, (1, 1), (a, b)))

    # 抖动负控一（2026-11-08 复跑反馈 · 你抓到的那次假红）：两段之间插入一条新 turn
    # 快照不成立时 ⑤ 会比 ② 多一条 => delta=+1 => 假 DRIFT。修后仍须 rc=0。
    with _fixture({"agent.log": _turn_line(now - timedelta(hours=3))}, now) as _tmp:
        def _inject(_d=_tmp):
            # 注入口 = 当前读路径（LOG_FILE），否则夹具换了根这条负控就是空跑
            with open(slo.LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(_turn_line(now - timedelta(hours=1), tid="cccccccc"))
        rc, a, b, _d = evaluate(7, between=_inject)
    results.append(("抖动负控 两段间插入 1 条 turn 应仍一致 rc=0", 0, rc, (1, 1), (a, b)))

    # 抖动负控二：让 now() 每次调用前进 2h（模拟两次独立取锚）。
    # 一行落在 now-167h：对 anchor=now 在窗内、对 anchor=now+2h 已在窗外
    # => 两段各取现在时 delta=-1（假 DRIFT）。单锚点后两段同界 => 一致。
    class _AdvancingDatetime(datetime):
        _n = 0

        @classmethod
        def now(cls, tz=None):
            cls._n += 1
            return now + timedelta(hours=(cls._n - 1) * 2)

    with _fixture({"agent.log": _turn_line(now - timedelta(hours=167))}, None):
        slo.datetime = _AdvancingDatetime
        rc, a, b, _d = evaluate(7)
    results.append(("抖动负控 两次取锚各不同 应仍一致 rc=0", 0, rc, (1, 1), (a, b)))

    # D2 收档正控：主档 + 轮转档都在窗口内 => 两边都要数到 2（改前 ② 只数 1）
    with _fixture({
        "agent.log": _turn_line(now - timedelta(hours=3)),
        "agent.log.1": _turn_line(now - timedelta(hours=4), tid="bbbbbbbb"),
    }, now):
        rc, a, b, _d = evaluate(7)
    results.append(("D2 收档同源 应一致 rc=0", 0, rc, (2, 2), (a, b)))

    # 负控（造 1 条偏差）：大写 tid 行 => TURN_RE 不命中，EFF_TURN_RE 命中 => 偏离 rc=1
    with _fixture({
        "agent.log": _turn_line(now - timedelta(hours=3)),
        "agent.log.1": _turn_line(now - timedelta(hours=4), tid="AAAAAAAA"),
    }, now):
        rc, a, b, _d = evaluate(7)
    delta = None if (a is None or b is None) else b - a
    results.append(("负控 造 1 条偏差 应 rc=1", 1, rc, 1, delta))

    # D3 负控一：空目录（无文件）=> 无法判定 rc=2，绝不是 0
    with _fixture({}, now):
        rc, a, b, _d = evaluate(7)
    results.append(("D3 负控 空目录 应 rc=2", 2, rc, (None, None), (a, b)))

    # D3 负控二：日志真空（文件存在但 0 行）=> 无法判定 rc=2
    with _fixture({"agent.log": ""}, now):
        rc, a, b, _d = evaluate(7)
    results.append(("D3 负控 日志真空 应 rc=2", 2, rc, (None, None), (a, b)))

    # D4 负控一：仪表故障——数据源枚举抛异常 ⇒ rc=3（不是 2「没数据」，也不是 1「漂移」）
    with _fixture({"agent.log": _turn_line(now - timedelta(hours=3))}, now):
        _saved_lsf = slo._log_source_files

        def _boom_lsf():
            raise OSError("stub: 数据源枚举故障")

        slo._log_source_files = _boom_lsf
        try:
            rc, a, b, _d = evaluate(7)
        finally:
            slo._log_source_files = _saved_lsf
    results.append(("D4 负控 源枚举故障 应 rc=3", 3, rc, (None, None), (a, b)))

    # D4 负控二：读数过程抛异常 ⇒ rc=3
    with _fixture({"agent.log": _turn_line(now - timedelta(hours=3))}, now):
        _saved_pl = slo.parse_log

        def _boom_pl(*_args, **_kwargs):
            raise RuntimeError("stub: 读数故障")

        slo.parse_log = _boom_pl
        try:
            rc, a, b, _d = evaluate(7)
        finally:
            slo.parse_log = _saved_pl
    results.append(("D4 负控 读数异常 应 rc=3", 3, rc, (None, None), (a, b)))

    # 边界：数据存在但窗口内无采样点 => 两边同为 0，判一致 rc=0（不是无法判定）
    with _fixture({"agent.log": _turn_line(datetime(2020, 1, 1, 0, 0, 0))}, now):
        rc, a, b, _d = evaluate(7)
    results.append(("边界 窗口内无采样点 应一致 rc=0", 0, rc, (0, 0), (a, b)))

    # 判据存活性：两条正则须命中同一批行。
    # G2：旧实现读**真实** ~/.mimiraether/logs ⇒ 判据随环境漂移（且 H2 那类双 HOME
    # 复现下结论相反）。现改为①夹具内断言（可复现）②真实日志只打 [OBS] 观察值。
    _obs_real = probe_same_line_class()
    with _fixture({"agent.log": _turn_line(now - timedelta(hours=3))}, now):
        n_turn, n_eff, n_both = probe_same_line_class()
    same = (n_turn == n_eff == n_both) and n_turn > 0
    results.append(("判据 两正则同行类（夹具内 · 可复现）", True, same, True, same))
    if _obs_real != (same, same, same):
        print("[OBS] 真实日志 两正则同行类: TURN=%s EFF=%s BOTH=%s"
              "（环境依赖观察值，不作判据）" % _obs_real)

    # G2 判据：夹具必须真 hermetic（路径面 + HOME），且负控能抓越线
    with _fixture({"agent.log": _turn_line(now - timedelta(hours=3))}, now) as _t:
        h_ok, h_out = hermeticity_probe(_t)
    results.append(("H1 夹具 hermetic（路径面+HOME 全落 tmp）",
                    0, 0 if h_ok else 1, (True, []), (h_ok, h_out)))

    with _fixture({"agent.log": _turn_line(now - timedelta(hours=3))}, now,
                  inject_home=False) as _t2:
        h_ok2, h_out2 = hermeticity_probe(_t2)
    results.append(("H2 负控 撤掉 HOME 注入 必报越线",
                    0, 0 if not h_ok2 else 1, (False,), (h_ok2,)))

    ok = True
    for name, want_rc, got_rc, want_n, got_n in results:
        passed = (want_rc == got_rc) and (want_n == got_n)
        flag = "PASS" if passed else "FAIL"
        print(f"[{flag}] {name}: want_rc={want_rc} rc={got_rc} want_n={want_n} n={got_n}")
        ok = ok and passed
    print(f"selftest: {sum(1 for r in results if r[1] == r[2] and r[3] == r[4])}/{len(results)} PASS")
    return 0 if ok else 1


def main(argv):
    if "--selftest" in argv:
        return selftest()
    days = 7
    for i, a in enumerate(argv):
        if a == "--days" and i + 1 < len(argv):
            days = int(argv[i + 1])
        if a == "--root" and i + 1 < len(argv):
            # G2：显式读数根（logs/ 下取 agent.log*），不隐式依赖调用方 HOME
            print("[口径一致闸] root=%s" % _apply_root(argv[i + 1]))
    rc, n_rolling, n_bucket, detail = evaluate(days)
    if rc == 2:
        print(f"[口径一致闸] rc=2 {detail}")
        return 2
    if rc == 3:
        print(f"[口径一致闸] rc=3 {detail}")
        return 3
    print(f"[口径一致闸] ② parse_log({days}) n={n_rolling}")
    print(f"[口径一致闸] ⑤ _efficiency_stats({days}) n={n_bucket}")
    print(f"[口径一致闸] delta={n_bucket - n_rolling:+d}")
    if rc == 0:
        print(f"[口径一致闸] PASS 两段同源同界（{detail}）")
        return 0
    print("[口径一致闸] DRIFT 两段读数不等 —— 数据源或窗口边界不一致"
          "（② agent.log* + 168h 滚动 / ⑤ agent.log* + 168h 滚动）")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
