# R6 · mixin 测试文件判据路径过时（2026-12-22）

## 问题

健康闸 R6 长期 FAIL：`only 0 mixin test files found (expect ≥3)`。

## 根因：判据路径停留在旧布局

```bash
# 旧判据（错）
find "$REPO_ROOT/agent" -name 'test_*mixin*.py' -not -path '*__pycache__*' | wc -l
```

测试文件**已迁到 `tests/` 下**，`agent/` 目录里已无测试文件 ⇒ 数到 0。

实测（改后口径）：
```
$ find tests -name 'test_*mixin*.py' -not -path '*__pycache__*'
tests/gateway/test_router_mixin_reload_matrix.py
tests/agent/test_recovery_mixin_code_errors.py
tests/agent/test_exec_mixin_imports.py
tests/agent/test_gateway_mixin_import_smoke.py
→ 4 个
```

**测试没丢，是闸门看错了地方。**

## 改法

判据路径 `$REPO_ROOT/agent` → `$REPO_ROOT/tests`（一行）。

## 读数

```
改前: only 0 mixin test files found (expect ≥3)   → FAIL
改后: found 4 mixin import test files             → PASS
```

## 为什么值得做

与 R1 同源：健康闸长期挂红 ⇒ 红失去信号价值。
清掉 R1 + R6 后，15 probes 的 Verdict 才可能回到 READY。
