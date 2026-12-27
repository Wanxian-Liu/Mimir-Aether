# Ralph tiers (MimirAether)

Single entrypoint: `./run_ralph_tier0.sh` runs Gate1–Gate3 in order.

| Gate | What it proves | Files |
|------|----------------|--------|
| **Gate1** | Syntax/import smoke for CLI, core loop, tools | `run_ralph_tier0.sh` (py_compile + import) |
| **Gate2** | Hermes-parity unit/integration harness (loops, CLI edges, tools) + **M3 垂直切片**（CLI + API） | `run_ralph_tier0.sh` 列表（含 `test_m3_cli_quick_task_slice`, **`test_m3_api_chat_slice`**, `test_code_execution_tool_schema`, `test_tool_registry_api` 等） |
| **Gate3 (Tier-1)** | One full `MimirAetherAgent.run_conversation` path with **stubbed** `_call_model_with_tokens` (no network, no API keys); checkpoints isolated under pytest `tmp_path` | `agent/test_tier1_e2e_agent.py` |

## Tier-1 scope (intentionally narrow)

- **Plain reply**: user message → mocked assistant text → same string returned from `run_conversation`.
- **Tool round-trip**: first mock turn returns `tool_calls`; `_execute_tools` is stubbed; second turn returns final text.

Out of scope for Tier-1: real HTTP to providers, gateway/WebSocket, or Hermes binary parity. Extend Tier-1 with additional tests in the same file as behaviors are locked in `docs/ralph_parity_contract_v1.md`.

## CI 与本地的一处有意差异：运行时数据面

CI 跑的 `./run_ralph_tier0.sh` 与本地同源，但**运行时数据面**由 `.github/workflows/ralph.yml` 的
*Bootstrap local data surface for tests* 步自举：源在 `deploy/data-surface/` + `tests/fixtures/mech_checks.json`，
部署到 `$HOME/.mimiraether/{scripts,data/ops,logs}`。因此依赖该面的 live 闸
（`scripts/check_window_parity.py` / `tests/test_window_parity.py`）在 CI 上**真跑**而不是 skip。

新增依赖运行面数据的测试时，把它的**受控输入源**一并放进 `deploy/data-surface/`（例：
`deploy/data-surface/gen_ci_agent_log.py` 生成 CI 用的 `agent.log`）。

## Related

- Milestones & completion criteria: `docs/ralph_roadmap_milestones.md`
- Parity contract (behavior targets): `docs/ralph_parity_contract_v1.md`
- Contract → pytest mapping: `docs/ralph_parity_testmap.md`
- Tier-0 case matrix: `docs/ralph_tier0_case_matrix.md`
