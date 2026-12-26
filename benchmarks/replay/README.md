# 回放套件（阶段 3b · R14 基线尺）

零改动基线回放用的分层任务套件。**只构建不回放**：构建脚本只读轨迹，零模型调用、零 token。

## 文件

| 文件 | 是什么 |
|---|---|
| `suite_v1.json` | 套件本体：文件头（fingerprint / counts / sampling）+ `items` 130 条 |
| `build_suite.py` | 构建器（确定性；`--check` 重算对拍指纹；`--selftest` 双向自检） |
| `README.md` | 本页：取法说明 |

## 取法（确定性，重跑指纹必须一致）

1. 扫 `~/.mimiraether/data/trajectories/*/*.jsonl`（真实轨迹，只读）。
2. 候选过滤：`session_start.task_name` 非空且 ≥20 字符；`session_end.exit_reason == "natural"`；
   `session_end.total_steps >= 1`；至少 1 次 `tool_call`。
3. 分层（按 `session_end.total_steps`，R4 规划值）：
   - short `1–20` 轮 → **40** 条
   - mid `21–60` 轮 → **45** 条
   - long `61+` 轮 → **45** 条
   合计 **130** 条。
4. 排序键 `sha256(norm_prompt + "\n" + context_digest)`（与扫描顺序无关）；
   去重键 `sha256(norm_prompt + "|" + trigger_source + "|" + tier)`（同 prompt 同上下文只留一条）。
5. PII/凭据扫描（`sk-…` / `gh[pousr]_…` / `AKIA…` / 邮箱 / 手机号 / 私钥头 / `api_key=…`）：
   命中即丢；终稿命中数 **0**（落 `stats.pii_dropped` 与被扫面计数）。
6. 公开仓 PII 掩码（`mask_personal`）：所有绝对 home 路径 `/home/<本机用户名>` → `~`（prompt / context / assertions 里的路径同掩）；
   掩码在**指纹之前**施加 ⇒ 指纹覆盖的是掩码后 items。掩码前指纹 `df90dbb8…` 作废（那个版本无法过仓内 PII 闸）。
7. 套件指纹 = `sha256(items 规范化 JSON)`，写在 `suite_v1.json` 文件头 `fingerprint`。

## 每条记录五字段

| 字段 | 内容 |
|---|---|
| `prompt` | 原 prompt（`session_start.task_name` 原文） |
| `context` | 入口上下文摘要：trigger_source / model / agent_id / session_id / start_time / total_steps / duration_seconds / tier |
| `tool_surface` | 工具面快照：`tools`（名→次数）/ `n_calls` / `write_calls` |
| `assertions` | 期望产出断言集（结构化、可机检，见下） |
| `trace_id` | 来源 trace id（无则回退 session_id） |

## 断言集（可机检，不收「语义正确」）

每条断言 = `{id, kind, field, op, value}`，`kind ∈ {key_field, output_shape, file_exists}`：

| id | kind | 判据 |
|---|---|---|
| `exit_natural` | key_field | 回放 run 的 `exit_reason == "natural"` |
| `response_nonempty` | output_shape | `final_response_len >= 20` |
| `turns_ge_1` | key_field | `turns_used >= 1` |
| `tool_calls_ge_1` | key_field | 回放 run 的工具调用次数 ≥1 |
| `sandbox_writes_ge_1` | file_exists | 原轨迹用写盘工具 ⇒ 回放须在沙箱内落地 ≥1 文件（越界写被沙箱闸拒绝，不计入） |

## 用法

```
~/src/MimirAether/.venv/bin/python3 benchmarks/replay/build_suite.py            # 重建（覆盖 suite_v1.json）
~/src/MimirAether/.venv/bin/python3 benchmarks/replay/build_suite.py --check    # 重算对拍盘上指纹
~/src/MimirAether/.venv/bin/python3 benchmarks/replay/build_suite.py --selftest # 双向自检（PII/分层/断言）
```

## 当前读数（2026-12-26 构建）

- fingerprint：`ac36fd32425532cb568de1c9b763249a711db00d5c02ad56977265f5d68306c0`
- counts：total 130 / short 40 / mid 45 / long 45
- candidates 1459 · dup_dropped 7 · pii_dropped 0
- 断言条数：key_field 390 / output_shape 130 / file_exists 112
- PII 掩码：绝对 home 路径 180 处（111 条 prompt）已 → `~`；`grep -c 'rayliu' suite_v1.json` = 0

## 边界

- 只构建不回放（3c 另跑）；不改轨迹、不写 `~/.mimiraether/data/trajectories`。
- PII 只扫 `prompt`（其余字段来自结构化元数据，不含自由文本）；扫面口径见 `build_suite.py::_PII_PATTERNS`。
- 套件与轨迹无关地入库（`suite_v1.json` 已进 git）；重建需本机轨迹在场，`--check` 同样。
