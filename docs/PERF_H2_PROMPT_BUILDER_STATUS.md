# H2 build_system_prompt 性能刀 · 已完成

## 结论

H2 的「抖动 3.7x」（p50 5.56 / p95 20.6）**不是性能问题，是测量问题**：
bench 没有预热，第 1 次调用的冷启动开销（13.33ms）被算进了 p95。

## 已确证

- bench 测的是 **DEPRECATED 旧接口** `build_system_prompt()`（prompt_builder.py:1546）
- 活体路径走的是 `build_system_prompt_parts()`（callers_mixin.py:532/787，带 (model, text) 缓存）
- 逐次读数：`[13.33, 3.1, 2.38, 2.34, 2.34, ...]` → 首次 13.33ms，稳态 2.38ms（**5.6x 差**）
- cProfile 冷启动 24ms 分布均匀（skills 7 / tool_quality 6 / context_files 6 / cross_session 4）
  ⇒ 不是单一 bug，是多模块首次初始化叠加。**gateway 常驻，冷启动只发生一次**
- `_load_skills_snapshot` 只跑 1 次（6ms）⇒ 已有缓存

## 修法

1. `timed()` 加 `warmup` 参数（默认 2 次，不计入样本）
2. H2 改测活体路径 `build_system_prompt_parts`（parts 分支优先，legacy 作 fallback）
3. 基线 H2 5.561 → 2.397

## 读数

| 项 | 修前 | 修后 |
|---|---|---|
| H2 p50 | 5.561ms | 2.397ms |
| H2 p95 | 20.6ms | **2.435ms**（抖动 1.02x） |
| H1 p95 | 20.6ms | 1.476ms |
| 闸门 verdict | — | **OK**（5/5 项 ok） |

## 回归

`tests/benchmarks/` **5 passed**（新增 2 例：warmup 参数存在性 + H2 测活体路径）。
**负控验过**：去掉 warmup 参数 ⇒ `test_timed_has_warmup_param` FAIL；恢复 ⇒ 5 passed。
