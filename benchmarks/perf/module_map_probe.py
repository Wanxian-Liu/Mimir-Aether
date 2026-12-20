"""B2 测绘探针：实测 import 解析到哪个文件（双胞胎模块判定）。"""
import importlib.util, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

NAMES = ["toolsets", "mimir_constants", "checkpoint_manager", "skills_hub"]

def resolve(name):
    try:
        spec = importlib.util.find_spec(name)
    except Exception as e:
        return f"ERR {e}"
    return spec.origin if spec else None

if __name__ == "__main__":
    out = {n: resolve(n) for n in NAMES}
    print(json.dumps(out, ensure_ascii=False, indent=2))
