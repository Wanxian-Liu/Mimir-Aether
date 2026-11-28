# [DORMANT] mimiraether-empty-content-forensics

**沉寂时间**: 2026-11-28T12:20:16.221903+00:00
**原始分类**: mimiraether
**描述**: runner 层「空正文/截断」类故障取证 SOP——用受控差分（同输入唯一变量）定位是预算截断、真空、还是 gate 误判；含 reasoning_tokens 指纹与关思考修复臂。触发词：empty_content/空正文/空跑/截断/finish_reason/reasoning_tokens/模型没输出。
**触发阈值**: 60天未触碰

---

## 技能要点

# runner 层空正文取证 SOP（MimirAether）

## 何时用
判词类：`empty_content` / 「模型没输出」/ 「回答截断」/ 输出为空但 api 时延很长。

## 核心判据（先分型再动手，禁直接猜「上下文太长」）
| 形态 | 读数指纹 | 归属 |
|---|---|---|
| **预算被思考吃光** | `finish_reason="length"` ∧ `content_len=0` ∧ `completion_tokens == reasoning_tokens == max_tokens` | 输出侧参数（runner 层，我修） |
| 真·真空（provider 侧） | 秒回（<2s）· `completion_tokens≈0` · `stop` | provider/网络 |
| gate 误判 | 有正文但被后处理剥离为空（如 `strip_think_blocks` 全剥） | 判定逻辑 |
| 工具悬挂 | 无 `session_end` 记录 · tool_call 后长时间无结束 | 工具/进程 |

## 步骤（受控差分 · 唯一变量原则）
1. **取证先看盘上有什么**：`data/trajectories/<date>/<session>.jsonl`（只有 `session_start`/`tool_call`/`session_end` 三类）；
   `logs/agent.log` 找 `turn N: api=Xs, no tools (finished)` + `空正文自然结束`。
   **时延是读数**：18-19s ⇒ 生成了 ~4K tokens；<2s ⇒ 秒回真空（用饥饿臂标定：16/64/256 token → 0.8/1.2/1.7s）。
2. **复现（生产同条件）**：`python3 ~/src/MimirAether/scripts/probes/empty_content_diagnosis.py repro`
   （stream=True + `max_tokens=4096` + 长上下文 ≈29K tokens + 重推理任务 ⇒ 期望 `length/0/4096/4096`）。
   **探针条件必须与生产一致**（stream 与否、模型名、max_tokens）——否则结论不可用。
3. **参数定位**：`agent/callers_mixin.py` `_builtin_call_model_with_tokens` 里
   - **2026-10-06 更正（本技能旧文写「两臂等价」，实测不成立）**：关思考臂只有
     `thinking={"type":"disabled"}` 干净（`finish_reason=stop` · content_len 2912）；
     `reasoning_effort="none"` **不够**（有正文 7200 但 `finish_reason` 仍 `=length`）。
     选臂必跑 `bash scripts/probes/empty_content_diagnosis.py fixmode` 看 `finish_reason`，
     别只看 `content_len`（有正文 ≠ 没收顶）。
   - **修复已落地（B1/B2 · commit c3cbc23）**：唯一窄口改为 `_BuiltinLlmBackend.call_model_with_tokens`
     外包健康闸（纯函数 `classify_output_health` / `plan_output_retry`），
     原实现更名 `_builtin_call_model_with_tokens_once`（新增 `max_tokens_override` / `disable_thinking`）。
     回归 `tests/test_output_budget_retry.py`（20 例）。排障时先看 `grep OUTPUT_HEALTH agent.log`。
   `max_output_tokens = ... else 4096`（**非 claude 硬编码 4096**）；`max_tokens = min(max_output_tokens, context_length//4)`。
4. **判定点定位**：`agent/agent_loop.py` 空正文分支（`if not str(content or "").strip()`）——它**不看** `finish_reason/usage`。
5.

... (truncated)

---

> 此胶囊由 Skill Curator 自动生成。原始技能已移入 .dormant/。
> 调用 `skill_view("mimiraether-empty-content-forensics")` 即可自动唤醒。
