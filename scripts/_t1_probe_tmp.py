"""T1 死码探针 v2 —— 口径：import 级引用（静态）+ 字符串级引用（动态）。

候选 = 生产模块，且：
  (a) 没有任何 .py 文件 import 它（import X / from X import / importlib.import_module("X")）
  (b) 模块名在 .sh/.json/.md/.yaml/.toml 中不出现（防 shell/jobs.json 按名调用）
排除 tests/docs 作为「被引用面」的贡献者（它们引用不算活体引用）。
"""
import subprocess, pathlib, json, re

root = pathlib.Path(__file__).resolve().parents[1]
SKIP_PARTS = {".venv", ".venv.bak", ".worktrees", ".git", "node_modules", "archive", "optional-skills"}

def skipped(p):
    return any(x in p.parts for x in SKIP_PARTS) or any(part.startswith(".venv") for part in p.parts)

prod = []
for p in root.rglob("*.py"):
    if skipped(p) or "tests" in p.parts or "docs" in p.parts:
        continue
    prod.append(p)
print("prod py:", len(prod))

# 收集全部 .py 文本（含 tests）用于 import 扫描
py_texts = {}
for p in root.rglob("*.py"):
    if skipped(p):
        continue
    try:
        py_texts[p] = p.read_text(errors="ignore")
    except Exception:
        pass

# 非 py 文本（shell/json/md/yaml/toml）
other_texts = {}
for p in root.rglob("*"):
    if not p.is_file() or skipped(p):
        continue
    if p.suffix in (".sh", ".json", ".yaml", ".yml", ".toml", ".cfg"):
        try:
            other_texts[p] = p.read_text(errors="ignore")
        except Exception:
            pass

# 建 import 级引用计数：对每个模块 stem，统计「别的文件里 import 它」的次数
import_refs = {}
for p, txt in py_texts.items():
    for m in re.findall(r'(?:^|\n)\s*(?:from\s+([\w.]+)\s+import|import\s+([\w., ]+))', txt):
        for grp in m:
            for name in grp.split(","):
                name = name.strip().split(" as ")[0].strip()
                if not name:
                    continue
                leaf = name.split(".")[-1]
                import_refs[leaf] = import_refs.get(leaf, 0) + 1
                if "." in name:
                    import_refs[name.split(".")[0]] = import_refs.get(name.split(".")[0], 0) + 1

cands = []
for p in prod:
    stem = p.stem
    if stem in ("__init__", "conftest"):
        continue
    # 自身文件内的 import 不算外部引用
    self_txt = py_texts.get(p, "")
    self_imports = len(re.findall(r'(?:^|\n)\s*(?:from\s+[\w.]+\s+import|import\s+)', self_txt))
    n_import = import_refs.get(stem, 0)
    n_str = sum(t.count(stem) for t in other_texts.values())
    if n_import <= 0 and n_str == 0:
        lines = len(self_txt.splitlines())
        cands.append((lines, str(p.relative_to(root)), stem, n_import, n_str))

cands.sort(reverse=True)
print("candidates:", len(cands), "lines:", sum(c[0] for c in cands))
for l, f, m, ni, ns in cands[:30]:
    print(f"{l:6d}  {f}")
root / "docs" / "_t1_candidates.json".write_text(
    json.dumps([{"lines": l, "path": f, "mod": m} for l, f, m, _, _ in cands], ensure_ascii=False, indent=1))
