# 六轮回放对比报告 · 洗衣机剧烈震动 · 上门维修

- 案例：`case_05`（Complaint / Angry）
- 来电人：Angela Ramirez｜订单：765432｜产品：WASHER-DRYER-COMBO
- 生成时间：2026-12-12 12:36:42
- 门禁结论：v1 **未通过** → v2 **通过**

## 一、指标对比

| 指标 | v1 基线 | v2 调优后 |
| --- | --- | --- |
| 起始应答 P50 / P95 | 1631ms / 1866ms | 621ms / 685ms |
| 有效回答 P50 / P95 | 1631ms / 1866ms | 639ms / 1935ms |
| 无反馈等待轮数 | 6 / 6 | 0 / 6 |
| 累计静默 | 10048ms | 3668ms |
| 最长静默 | 1866ms | 685ms |
| 意图识别准确率 | 100% | 100% |
| 关键信息追问率 | 0% | 100% |
| 答复要点覆盖率 | 33% | 100% |
| 收尾复述完整 | 否 | 是 |

## 二、v1 基线逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 1676ms | ❌ 无反馈 | 1676ms | identity_and_need ✅ | ❌ — | ✅ |
| R2 | 1866ms | ❌ 无反馈 | 1866ms | issue_clarify ✅ | ❌ — | ❌ 漏 cause |
| R3 | 1854ms | ❌ 无反馈 | 1854ms | resolution ✅ | ❌ — | ❌ 漏 offer |
| R4 | 1493ms | ❌ 无反馈 | 1493ms | timing_commitment ✅ | ❌ — | ❌ 漏 parts |
| R5 | 1528ms | ❌ 无反馈 | 1528ms | timing_commitment ✅ | ❌ — | ❌ 漏 backup |
| R6 | 1631ms | ❌ 无反馈 | 1631ms | recap_close ✅ | ✅ — | ✅ |

## 三、v2 调优后逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 532ms | ✅ | 1935ms | identity_and_need ✅ | ✅ symptom_detail | ✅ |
| R2 | 685ms | ✅ | 685ms | issue_clarify ✅ | ✅ impact | ✅ |
| R3 | 653ms | ✅ | 653ms | resolution ✅ | ✅ consent | ✅ |
| R4 | 639ms | ✅ | 639ms | timing_commitment ✅ | ✅ address_confirm | ✅ |
| R5 | 621ms | ✅ | 621ms | timing_commitment ✅ | ✅ purchase_date | ✅ |
| R6 | 538ms | ✅ | 538ms | recap_close ✅ | ✅ — | ✅ |

## 四、失败归因（v1）

| 失败码 | 轮次 | 说明 | 对应规则 |
| --- | --- | --- | --- |
| SLOT_MISSED | R1 | 第 1 轮没有追问关键信息「symptom_detail」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R1 | 第 1 轮用户说完后静默 1676ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R1 | 第 1 轮起始应答 1676ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| SLOT_MISSED | R2 | 第 2 轮没有追问关键信息「impact」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R2 | 第 2 轮用户说完后静默 1866ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R2 | 第 2 轮起始应答 1866ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R2 | 第 2 轮漏讲要点：cause（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R3 | 第 3 轮没有追问关键信息「consent」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R3 | 第 3 轮用户说完后静默 1854ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R3 | 第 3 轮起始应答 1854ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R3 | 第 3 轮漏讲要点：offer（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R4 | 第 4 轮没有追问关键信息「address_confirm」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R4 | 第 4 轮用户说完后静默 1493ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R4 | 第 4 轮起始应答 1493ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R4 | 第 4 轮漏讲要点：parts（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R5 | 第 5 轮没有追问关键信息「purchase_date」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R5 | 第 5 轮用户说完后静默 1528ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R5 | 第 5 轮起始应答 1528ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R5 | 第 5 轮漏讲要点：backup（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| DEAD_AIR | R6 | 第 6 轮用户说完后静默 1631ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R6 | 第 6 轮起始应答 1631ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| RECAP_MISSING | R6 | 收尾没有复述完整（缺少复述标记或工单/型号标识）。 | RECAP_AT_CLOSE |

自动注入规则：ACK_FIRST, STREAM_SHORT_CHUNKS, ONE_SLOT_PER_TURN, COVER_ALL_POINTS, RECAP_AT_CLOSE

## 五、复测结论

- v1：未通过，未通过项：关键信息追问率 ≥ 0.95、答复要点覆盖 ≥ 0.9、P95 起始应答 ≤ 700ms、无反馈等待轮数 = 0、收尾复述完整
- v2：通过，未通过项：无
- 静默卸载：累计 10048ms → 3668ms（减少 6380ms）
- 有效回答代价：P50 1631ms → 639ms（-992ms）
