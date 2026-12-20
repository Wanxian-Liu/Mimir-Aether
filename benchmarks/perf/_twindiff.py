
import ast, sys, json, os
ROOT = "~/src/MimirAether"
pairs = [
    ("toolsets", "toolsets.py", "tools/toolsets.py"),
    ("mimir_constants", "mimir_constants.py", "agent/mimir_constants.py"),
    ("checkpoint_manager", "checkpoint_manager.py", "tools/checkpoint_manager.py"),
]
def funcs(path):
    try:
        src = open(path, encoding="utf-8").read()
        tree = ast.parse(src)
    except Exception as e:
        return {}, str(e)
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            seg = ast.get_source_segment(src, node) or ""
            out[node.name] = (node.lineno, len(seg), hash(seg))
    return out, None

for name, live, shadow in pairs:
    lp = os.path.join(ROOT, live)
    sp = os.path.join(ROOT, shadow)
    lf, le = funcs(lp)
    sf, se = funcs(sp)
    only_live = sorted(set(lf) - set(sf))
    only_shadow = sorted(set(sf) - set(lf))
    both = sorted(set(lf) & set(sf))
    diff = [f for f in both if lf[f][2] != sf[f][2]]
    same = [f for f in both if lf[f][2] == sf[f][2]]
    print(f"=== {name} ===")
    print(f"  live={live} ({os.path.getsize(lp)}B, {len(lf)} funcs)")
    print(f"  shadow={shadow} ({os.path.getsize(sp)}B, {len(sf)} funcs)")
    print(f"  only_live ({len(only_live)}): {only_live[:30]}")
    print(f"  only_shadow ({len(only_shadow)}): {only_shadow[:30]}")
    print(f"  both_diff ({len(diff)}): {diff[:30]}")
    print(f"  both_same ({len(same)})")
    print()
