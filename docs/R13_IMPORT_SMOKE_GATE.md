# R13 · import 冒烟闸（2026-12-22）

## 为什么建

`scripts/import_smoke_all.py` 的 306/310 读数一直靠**手工跑**。健康闸 13 个 probe 里没有它
⇒ 谁改坏了 import（比如删了某个 re-export、动了模块级 import 副作用），**没有任何东西会知道**。
与 R12 同源：**有尺不挂闸 = 尺白立**。

## 判据

| 项 | 取值 |
|---|---|
| 基线 | `benchmarks/perf/import_smoke_baseline.json` · `fail_count = 4` |
| 过闸 | `fail <= 基线` ⇒ PASS |
| 拦 | `fail > 基线` ⇒ FAIL（并贴前 3 条 FAIL 明细） |
| 模式 | 仅 `full` 模式跑（quick 不跑，冒烟要 4s） |

4 条基线失败**全部是环境缺包**，非代码问题：
- `tools.image_generation_tool` → 无 `fal_client`
- `tools.mcp_tool` → 无 `_select_utility_schemas`
- `gateway.platforms.wecom_callback` / `wecom_crypto` → 无 `cryptography`

## 两向实测

```
正控（基线 4，实际 fail=4）: [PASS] R13 — import 冒烟: fail=4 (基线 4)
负控（基线改 0，实际 fail=4）: [FAIL] R13 — import 冒烟退化: fail=4 > 基线 0 — FAIL tools.image_generation_tool: ...
```

健康闸 Summary：**14 probes → 15 probes**（12 PASS / 2 FAIL / 0 WARN / 1 MANUAL）。
那 2 个 FAIL 是既有的 R1（cron 停用无理由）和 R6（mixin 测试文件），与本次改动无关。

## 边界

改了：`scripts/mimir_health_check.sh`（加 check_r13 + full 模式调用）、
`benchmarks/perf/import_smoke_baseline.json`（新建）。
未动：`scripts/import_smoke_all.py`（读数口径不变）、其他 probe。
