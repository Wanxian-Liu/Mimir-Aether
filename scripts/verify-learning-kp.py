#!/usr/bin/env python3
"""knowledge-points 能力契约校验（.contracts/knowledge-points.v1.schema.json）。

范围口径（2026-11-14 修）：只校验「卡 payload」文件（capability=knowledge_points）。
progress.json 是状态台账（track / lesson / cards 真源），不是能力 payload，
此前被 *.json glob 一并扫入 → 恒有 1 条红（'capability' is a required property），
属校验器作用域 bug，非卡片缺陷。
退出码：0=全过 / 1=有 FAIL（原来恒为 0，红项无法被机器判读）。
"""
import glob
import os
import json
import sys

import jsonschema

SCHEMA = os.path.expanduser('~/wiki/.contracts/knowledge-points.v1.schema.json')
KP_DIR = os.path.expanduser('~/wiki/learning/knowledge-points')

schema = json.load(open(SCHEMA))
files = [f for f in sorted(glob.glob(KP_DIR + '/*.json'))
         if not f.endswith('/progress.json')]

ok = fail = 0
for f in files:
    try:
        data = json.load(open(f))
        jsonschema.validate(data, schema)
        print(f'  ok   {f} (capability={data["capability"]}, points={len(data["points"])})')
        ok += 1
    except Exception as e:
        print(f'  FAIL {f}: {e}')
        fail += 1

print(f'TOTAL: {ok} files OK, {fail} FAIL')
sys.exit(1 if fail else 0)
