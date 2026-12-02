#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_rename_refs.py — 检测 git rename/mv 之后「旧基名残留引用」（C2/T42 · F2）

背景：文件改名（git mv）后，正文里的 [[旧基名]] 与 [文本](旧名.md) 不会自动跟着改，
      旧引用变成死链 / 静默漂移。本脚本从 git 历史取改名对，再扫工作区当前文件是否仍引旧名。

rc 语义（四值 · 同族于 wiki_deadlinks.py）：
  0 = 无残留（窗口内有改名，且引用已跟改）
  1 = 有残留（命中旧基名引用）
  2 = 用法错（未传 --repo / --repo 不存在 / 不是 git 仓 / 参数缺值 / 未知参数 / 自检失败）
  3 = 量具空转（窗口内 0 个改名 ⇒ 无可判对象，禁止判绿）

设计约束：
  - **禁隐式 ~**：不猜根；--repo 必填，且拒绝以 ~ 开头的路径
  - **只读**：git 只跑 log / ls-files，工作区一个字节不写
  - **0 改名不许绿**：⇒ rc=3
  - **不接钩链**：只建脚本，接线需批（钩链属四方共享面）

用法：
  check_rename_refs.py --repo $HOME/wiki              # 默认看最近 50 个提交的改名
  check_rename_refs.py --repo $HOME/wiki --limit 200 --json /tmp/r.json
  check_rename_refs.py --selftest                           # 两向自检（临时 git 仓）
"""
import json
import os
import re
import subprocess
import sys

SKIP_DIRS = ('.git/', 'node_modules/', '.venv/')
SCAN_EXTS = ('.md',)


def _git(repo, *args):
    # core.quotepath=false：否则 git 会把非 ASCII 路径转成 "\346\227\247..."，名字永远匹配不上
    r = subprocess.run(['git', '-c', 'core.quotepath=false', '-C', repo] + list(args),
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError('git ' + ' '.join(args) + ' 失败：' + r.stderr.strip()[:300])
    return r.stdout


def collect_renames(repo, limit):
    """取窗口内改名对 → [(old_rel, new_rel)]（依赖 git 的 -M 改名检测）"""
    out = _git(repo, 'log', '-n' + str(limit), '-M', '--diff-filter=R',
               '--name-status', '--format=')
    pairs = []
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) == 3 and parts[0].startswith('R'):
            pairs.append((parts[1], parts[2]))
    # 同一对（多次改名）去重保序
    seen, uniq = set(), []
    for pr in pairs:
        if pr not in seen:
            seen.add(pr)
            uniq.append(pr)
    return uniq


def list_files(repo):
    out = _git(repo, 'ls-files')
    return [f for f in out.splitlines()
            if f.endswith(SCAN_EXTS) and not f.startswith(SKIP_DIRS)]


def patterns(old_rel):
    """旧基名的三种引用写法：[[旧基名]] / [x](…/旧名.md) / [x](…/旧基名)"""
    name = os.path.basename(old_rel)
    stem = name[:-3] if name.endswith('.md') else os.path.splitext(name)[0]
    return [
        re.compile(r'\[\[' + re.escape(stem) + r'(?=[\]\|#])'),
        re.compile(r'\]\([^)\n]*' + re.escape(name) + r'\)'),
        re.compile(r'\]\([^)\n]*' + re.escape(stem) + r'(?:\.md)?\)'),
    ]


def scan(repo, limit):
    pairs = collect_renames(repo, limit)
    files = list_files(repo)
    hits = []
    for old_rel, new_rel in pairs:
        pats = patterns(old_rel)
        for f in files:
            try:
                text = open(os.path.join(repo, f), encoding='utf-8', errors='ignore').read()
            except OSError:
                continue
            for pat in pats:
                m = pat.search(text)
                if m:
                    hits.append({'old': old_rel, 'new': new_rel, 'file': f,
                                 'line': text[:m.start()].count('\n') + 1,
                                 'match': m.group(0)[:80]})
                    break
    return {'renames': len(pairs), 'files_scanned': len(files), 'hits': hits}


def _sh(cwd, *args):
    env = dict(os.environ,
               GIT_AUTHOR_NAME='***', GIT_AUTHOR_EMAIL='***',
               GIT_COMMITTER_NAME='selftest', GIT_COMMITTER_EMAIL='selftest@local',
               HOME=os.path.expanduser('~'))
    r = subprocess.run(['git', '-C', cwd] + list(args), capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise RuntimeError('git ' + ' '.join(args) + ' 失败：' + r.stderr[:300])
    return r.stdout


def _setup_repo(root, doc_text):
    _sh(root, 'init', '-q')
    _sh(root, 'config', 'user.email', 'selftest@local')
    _sh(root, 'config', 'user.name', 'selftest')
    open(os.path.join(root, '旧卡.md'), 'w', encoding='utf-8').write('# 旧卡\n')
    open(os.path.join(root, 'doc.md'), 'w', encoding='utf-8').write(doc_text)
    _sh(root, 'add', '-A')
    _sh(root, 'commit', '-q', '-m', 'init')
    _sh(root, 'mv', '旧卡.md', '新卡.md')
    _sh(root, 'commit', '-q', '-m', 'rename 旧卡 -> 新卡')


def selftest():
    """两向自检：正控（改名后残留引用 ⇒ 命中）· 负控（引用跟改 ⇒ 不命中）· 空转 ⇒ 3"""
    import tempfile
    fails = []
    # 正控：doc.md 仍引 [[旧卡]]
    with tempfile.TemporaryDirectory() as td:
        _setup_repo(td, '# doc\n见 [[旧卡]]\n')
        st = scan(td, 50)
        if st['renames'] < 1:
            fails.append(f"正控失败：git mv 后应检出改名对，实测 renames={st['renames']}")
        if not any(h['file'] == 'doc.md' and '旧卡' in h['match'] for h in st['hits']):
            fails.append(f"正控失败：残留 [[旧卡]] 未被命中，hits={st['hits']}")
    # 负控：doc.md 已跟改成 [[新卡]]
    with tempfile.TemporaryDirectory() as td:
        _setup_repo(td, '# doc\n见 [[新卡]]\n')
        st = scan(td, 50)
        if st['renames'] < 1:
            fails.append(f"负控失败：应检出改名对（否则该臂是空转），实测 renames={st['renames']}")
        if st['hits']:
            fails.append(f"负控失败：引用已跟改却报残留，hits={st['hits']}")
    # 负控 2：无改名的仓 ⇒ 空转（禁绿）
    with tempfile.TemporaryDirectory() as td:
        _sh(td, 'init', '-q')
        _sh(td, 'config', 'user.email', 'selftest@local')
        _sh(td, 'config', 'user.name', 'selftest')
        open(os.path.join(td, 'a.md'), 'w', encoding='utf-8').write('# a\n')
        _sh(td, 'add', '-A')
        _sh(td, 'commit', '-q', '-m', 'init')
        st = scan(td, 50)
        if st['renames'] != 0:
            fails.append(f"负控2失败：无改名仓应 renames=0，实测 {st['renames']}")
    if fails:
        print('SELFTEST FAIL:', file=sys.stderr)
        for f in fails:
            print('  -', f, file=sys.stderr)
        return 2
    print('SELFTEST OK: 正控(残留命中) / 负控(引用跟改⇒0命中) / 负控2(无改名⇒空转语义) —— 3/3')
    return 0


def run(repo, limit, out=None):
    st = scan(repo, limit)
    print(f"repo={os.path.realpath(repo)}")
    print(f"[rename-refs] 改名对 {st['renames']} 个 · 扫描 {st['files_scanned']} 个 .md · "
          f"残留引用 {len(st['hits'])} 条")
    for h in st['hits'][:30]:
        print(f"   {h['file']}:{h['line']}  {h['match']}   ← 旧名 {h['old']}（现名 {h['new']}）")
    if out:
        json.dump(st, open(out, 'w'), ensure_ascii=False, indent=1)
    if st['renames'] == 0:
        print('INSTRUMENT_IDLE: 窗口内 0 个改名 ⇒ 无可判对象，禁止判绿（rc=3）', file=sys.stderr)
        return 3
    return 1 if st['hits'] else 0


def main(argv):
    if '--selftest' in argv:
        return selftest()
    if not argv or argv[0] in ('-h', '--help'):
        print(__doc__)
        return 0 if argv else 2
    repo, limit, out = None, 50, None
    i = 0
    while i < len(argv):
        if argv[i] == '--repo':
            if i + 1 >= len(argv):
                print('USAGE_ERROR: --repo 缺少取值', file=sys.stderr)
                return 2
            repo = argv[i + 1]
            i += 2
            continue
        if argv[i] == '--limit':
            if i + 1 >= len(argv):
                print('USAGE_ERROR: --limit 缺少取值', file=sys.stderr)
                return 2
            try:
                limit = int(argv[i + 1])
            except ValueError:
                print(f'USAGE_ERROR: --limit 必须是整数：{argv[i + 1]}', file=sys.stderr)
                return 2
            i += 2
            continue
        if argv[i] == '--json':
            if i + 1 >= len(argv):
                print('USAGE_ERROR: --json 缺少取值', file=sys.stderr)
                return 2
            out = argv[i + 1]
            i += 2
            continue
        print(f'USAGE_ERROR: 未知参数 {argv[i]}', file=sys.stderr)
        return 2
    if repo is None:
        print('USAGE_ERROR: 必须显式传 --repo <path>（禁隐式猜根）。'
              '正确写法：--repo /path/to/repo', file=sys.stderr)
        return 2
    if repo.startswith('~'):
        print(f'USAGE_ERROR: --repo 不得以 ~ 开头（禁隐式 $HOME 依赖）：{repo}', file=sys.stderr)
        return 2
    if not os.path.isdir(repo):
        print(f'USAGE_ERROR: --repo 不是存在的目录：{repo}', file=sys.stderr)
        return 2
    if not os.path.isdir(os.path.join(repo, '.git')):
        print(f'USAGE_ERROR: --repo 不是 git 仓库（无 .git）：{repo}', file=sys.stderr)
        return 2
    try:
        return run(repo, limit, out)
    except RuntimeError as e:
        print(f'USAGE_ERROR: {e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
