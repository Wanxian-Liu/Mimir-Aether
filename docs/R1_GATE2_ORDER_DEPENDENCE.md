# R1 Gate2 · 顺序污染定位进展（2026-12-22 · 收尾半段）

## 已定位到目录

| 命令 | 结果 |
|---|---|
| `pytest tests/test_config_single_source.py -q` | **5 passed**（全文件） |
| `pytest tests/test_config_single_source.py -q -k test_gateway_reader_agrees_with_agent_reader` | **1 passed**（单文件挑跑） |
| `pytest tests/agent tests/test_config_single_source.py -q -k ...` | **1 passed** |
| `pytest tests/gateway tests/test_config_single_source.py -q -k ...` | **1 failed** ← 污染源在 tests/gateway |
| `pytest tests/gateway/*.py 前 22 个 + 该测试` | **1 failed** ← 在前 22 个里 |

⇒ **污染源在 `tests/gateway/` 前 22 个文件中**（共 45 个）。

## 下一步（二分继续）

前 22 个文件里再二分（11 / 11），继续缩到单个文件。

## 未闭项

- [ ] 二分定位到具体污染文件（前 22 → 11 → 5 → 1）
- [ ] 看污染机理（哪个测试改了 `MIMIR_AETHER_HOME` / `mimir_constants` 模块级状态没恢复）
- [ ] 修法：给污染测试加 monkeypatch 清理，或给被测测试加自足 fixture
- [ ] 全量 pytest 还剩 6 个 failed 未看（8 failed 中只看了 2 个）

## 已提交（本轮）

- `eaf7532` fix(dead_refs): 扫描面与索引面分开 — Issues 18→0，测试 3 passed
- `85f552c` fix(R1): cron-hygiene 假阳性清理 — fail 5→0
- `8a3d519` fix(R6): mixin 判据路径 agent/→tests/ — 0→4 个

健康闸：**13 PASS / 1 FAIL**（清理前 12/2）。

重跑命令: cd ~/src/MimirAether && .venv/bin/python3 -m pytest tests/gateway tests/test_config_single_source.py -q -k test_gateway_reader_agrees_with_agent_reader 2>&1 | tail -3
复算数字: 期望 `1 failed`（复现污染）；去掉 tests/gateway 则 `1 passed`
