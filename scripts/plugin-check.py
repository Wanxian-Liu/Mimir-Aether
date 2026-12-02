#!/usr/bin/env python3
"""plugin-check.py — 宿主插件 manifest 校验器.

三步校验（Platform Engineer 条件 1-3 + 6）：
  1) 按 wiki/.contracts/plugin-manifest.schema.json 校验字段（jsonschema）
  2) owns[] 声明的目录前缀真实存在（去掉 ** 通配）
  3) provides[].schema 指向的契约文件存在且是合法 JSON
退出码: 0=全过 / 1=有失败 / 2=用法/依赖错
LOC: <100（任务硬约束）
"""
import json, os, sys

try:
    import jsonschema
except ImportError:
    sys.stderr.write("ERR: pip install jsonschema\n")
    sys.exit(2)

# 知识库根：本件已迁入主仓（~/src/MimirAether/scripts/），不能再按 __file__ 上溯两级
# 推断 wiki 根（那会指到主仓根，.contracts 不存在）。改为显式指向知识库，可用
# MIMIR_WIKI_ROOT 覆盖（测试/他机用）。
WIKI = os.environ.get("MIMIR_WIKI_ROOT") or os.path.expanduser("~/wiki")
CONTRACTS = os.path.join(WIKI, ".contracts")
SCHEMA = os.path.join(CONTRACTS, "plugin-manifest.schema.json")
errs = []


def fail(msg):
    errs.append(msg)
    sys.stderr.write(f"  FAIL: {msg}\n")


def main():
    if len(sys.argv) != 2:
        sys.stderr.write("usage: plugin-check.py <manifest.json>\n")
        return 2
    mpath = sys.argv[1]
    if not os.path.isfile(mpath):
        fail(f"manifest not found: {mpath}")
        return 1
    # 1) 加载
    try:
        with open(mpath, encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception as e:
        fail(f"manifest load: {e}")
        return 1
    try:
        with open(SCHEMA, encoding="utf-8") as f:
            schema = json.load(f)
    except Exception as e:
        fail(f"schema load: {e}")
        return 1
    # 2) schema 校验
    try:
        jsonschema.validate(manifest, schema)
        print("  ok   schema-validate")
    except jsonschema.ValidationError as e:
        fail(f"schema-validate: {e.message} @ {list(e.absolute_path)}")
    # 3) owns[] 目录存在 + 子目录精确断言(Loki条件1: 防父目录误命中——owns必须精确到本插件专属子目录)
    TOP_LEVEL_PLUGIN_DIRS = {"learning", "readings"}  # 宿主已注册的插件顶层命名空间
    for own in manifest.get("owns", []):
        prefix = own.split("**", 1)[0].rstrip("/")
        if not prefix:
            fail(f"owns[{own!r}] 不能是空根——必须精确到插件专属子目录(v2.1 Loki条件1)")
            continue
        # 父目录断言: owns 前缀不得是其他插件的顶层命名空间本身(如 reading 插件 owns 'readings' 会吞并 learning 区)
        top = prefix.split("/", 1)[0]
        name = manifest.get("name", "")
        if top in TOP_LEVEL_PLUGIN_DIRS and prefix == top and name != top:
            fail(f"owns[{own!r}] 是共享顶层命名空间'{top}'本身——必须精确到子目录(如 {top}/learning/)")
        full = os.path.join(WIKI, prefix)
        if os.path.isdir(full):
            print(f"  ok   owns[{own!r}] exists ({prefix})")
        else:
            fail(f"owns[{own!r}] missing dir: {full}")
    # 4) provides[].schema 契约文件存在且合法 JSON
    for i, p in enumerate(manifest.get("provides", [])):
        ref = p.get("schema", "")
        # 相对路径 → wiki/.contracts/；绝对或 wiki 开头 → 原样
        if os.path.isabs(ref) or ref.startswith(WIKI + os.sep):
            full = ref
        else:
            full = os.path.join(CONTRACTS, ref)
        if not os.path.isfile(full):
            fail(f"provides[{i}].schema={ref!r} missing: {full}")
            continue
        try:
            with open(full, encoding="utf-8") as f:
                json.load(f)
            print(f"  ok   provides[{i}].schema={ref!r} valid JSON")
        except Exception as e:
            fail(f"provides[{i}].schema={ref!r} invalid JSON: {e}")
    # 结论
    if errs:
        sys.stderr.write(f"\nFAIL: {len(errs)} error(s)\n")
        return 1
    print("\nPASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())