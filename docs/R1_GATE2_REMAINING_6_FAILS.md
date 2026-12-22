# R1 Gate2 剩余 6 failed — 已全部清除

## 结论

`tests/agent` 全量：**6 failed → 0 failed**（1423 passed, 90 skipped）。

## 6 个 failed 逐个定性（全部 = 测试过期，非行为回归）

| 测试 | 根因 | 修法 |
|---|---|---|
| `test_a1::test_armD_interrupted_not_overridden_by_notice` | 断言源码含 `return f"对话已被中断。`，源码已改成 `return "对话已被中断。" + (...)`（拼接式，无 f-string 前缀），行为等价 | 断言改为两种写法都接受 |
| `test_a2::test_arm_c_natural_takes_current_reply` | 断言块内 `reversed(` 代码调用 == 2；2026-12-10 B4 观测段在块首新增 1 处（只算 content_len，不产出 `_final_content`） | 判据排除 `_rh_md` 观测行后仍 == 2 |
| `test_code_execution_tool_env` ×3 | 变量名末段 `KEY` 被 2026-12-10「deny 优先于 allow」拦下（`0d67dc7` 加规则未同步测试） | 测试变量名改用非密钥族 `_ENDPOINT` |
| `test_parallel_elig_observe::test_pi_trigger_logs_observation_fields` | 顺序污染：`hook_observe.obs_path()` 有模块级缓存 `_path_resolved`，全量跑时已被前面的测试固定成默认路径 ⇒ 测试里 `monkeypatch.setenv` 失效 | 测试设 env 后调 `reset_path_cache()` |

## 顺序污染二分定位过程

二分 `tests/agent/test_*.py`（172 个文件）→ 前 86 → 前 43 → 前 22 → 前 11 → 前 6 → 前 3 → 前 1
⇒ 污染源 = `tests/agent/test_400b_orphan_sanitize.py`（它触发了 `observe()` 把路径缓存固定）。

## 读数

- 修前：`pytest tests/agent -q` → 6 failed, 1417 passed
- 修后：`pytest tests/agent -q` → 1423 passed, 0 failed
- 非 gateway/agent 面：`pytest tests/ --ignore=tests/gateway --ignore=tests/agent -q` → 1601 passed

## 边界

改了 4 个测试文件；**未动任何生产代码**（`agent/` `tools/` `gateway/` 零改动）。
