# R1 · cron-hygiene 假阳性清理（2026-12-22）

## 问题

健康闸 R1（tier0 cron-hygiene）长期 FAIL，`fail=5`：
- 4 件「已停用但无理由」（`disable_reason`/`paused_reason` 皆空）
- 1 件「启用中但 deliver=local」

## 根因：闸门对一次性任务的假阳性

那 4 件全是 **`repeat.times=1, completed=1, last_status=ok`** 的一次性任务——
**跑完自动停用**，不是人为停用。闸门只看 `enabled=false` 且无 `disable_reason`，
没区分「人为停用」与「一次性跑完自动停用」。

第 5 件 `peer-symmetry-watch` 是**只读监控**，prompt 明写「零输出只回一行 PEER-OK，不投递」
——`deliver=local` 是设计，不是缺陷。

## 处置（只补字段，不改行为）

| job | 补的字段 | 内容 |
|---|---|---|
| 4 件一次性 | `disable_reason` | 四要素格式（谁/何时/为何/可逆转）· 注明「一次性跑完自动停用，非人为停用」 |
| `peer-symmetry-watch` | `local_deliver_reason` | 只读监控设计即零投递，改 feishu 会每小时产生无信息量消息 |

**没有**改 `enabled`、没有改 `deliver`、没有改 schedule/prompt——**零行为变更**。

## 读数

```
改前: [cron-hygiene] jobs=14 fail=5
改后: [cron-hygiene] jobs=14 fail=0 warn=0 legacy=0   (rc=0)
      [cron-hygiene] OK: 记账面 / 投递面 / 通道面 无一 FAIL/WARN/LEGACY
```

备份：`~/.mimiraether/cron/jobs.json.bak-20261222-R1`

## 为什么值得做

健康闸 15 probes 长期挂着 2 个 FAIL（R1 + R6）⇒ Verdict 永远是 NOT READY
⇒ **红失去信号价值**（反正一直红，再多一条红也没人看）。
清掉 R1 后，闸的红才重新有意义。
