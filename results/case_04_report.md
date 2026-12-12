# 六轮回放对比报告 · 硬盘延迟三天未到 · 物流投诉

- 案例：`case_04`（Complaint / Angry）
- 来电人：Linda Garcia｜订单：654321｜产品：HD-2771
- 生成时间：2026-12-12 18:59:10
- 门禁结论：v1 **未通过** → v2 **通过**

## 一、指标对比

| 指标 | v1 基线 | v2 调优后 |
| --- | --- | --- |
| 起始应答 P50 / P95 | 1660ms / 1811ms | 498ms / 671ms |
| 有效回答 P50 / P95 | 1660ms / 1811ms | 642ms / 1902ms |
| 无反馈等待轮数 | 6 / 6 | 0 / 6 |
| 累计静默 | 9871ms | 3424ms |
| 最长静默 | 1811ms | 671ms |
| 意图识别准确率 | 100% | 100% |
| 关键信息追问率 | 0% | 100% |
| 答复要点覆盖率 | 50% | 100% |
| 收尾复述完整 | 否 | 是 |

## 二、v1 基线逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 1699ms | ❌ 无反馈 | 1699ms | identity_and_need ✅ | ❌ — | ✅ |
| R2 | 1462ms | ❌ 无反馈 | 1462ms | fact_check ✅ | ❌ — | ❌ 漏 stuck |
| R3 | 1811ms | ❌ 无反馈 | 1811ms | issue_clarify ✅ | ❌ — | ✅ |
| R4 | 1782ms | ❌ 无反馈 | 1782ms | resolution ✅ | ❌ — | ❌ 漏 refund |
| R5 | 1660ms | ❌ 无反馈 | 1660ms | timing_commitment ✅ | ❌ — | ❌ 漏 credit |
| R6 | 1457ms | ❌ 无反馈 | 1457ms | recap_close ✅ | ✅ — | ✅ |

## 三、v2 调优后逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 489ms | ✅ | 1888ms | identity_and_need ✅ | ✅ order_id | ✅ |
| R2 | 642ms | ✅ | 642ms | fact_check ✅ | ✅ tracking | ✅ |
| R3 | 490ms | ✅ | 1902ms | issue_clarify ✅ | ✅ impact | ✅ |
| R4 | 671ms | ✅ | 671ms | resolution ✅ | ✅ consent | ✅ |
| R5 | 634ms | ✅ | 634ms | timing_commitment ✅ | ✅ address_confirm | ✅ |
| R6 | 498ms | ✅ | 498ms | recap_close ✅ | ✅ — | ✅ |

## 四、失败归因（v1）

| 失败码 | 轮次 | 说明 | 对应规则 |
| --- | --- | --- | --- |
| SLOT_MISSED | R1 | 第 1 轮没有追问关键信息「order_id」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R1 | 第 1 轮用户说完后静默 1699ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R1 | 第 1 轮起始应答 1699ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| SLOT_MISSED | R2 | 第 2 轮没有追问关键信息「tracking」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R2 | 第 2 轮用户说完后静默 1462ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R2 | 第 2 轮起始应答 1462ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R2 | 第 2 轮漏讲要点：stuck（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R3 | 第 3 轮没有追问关键信息「impact」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R3 | 第 3 轮用户说完后静默 1811ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R3 | 第 3 轮起始应答 1811ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| SLOT_MISSED | R4 | 第 4 轮没有追问关键信息「consent」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R4 | 第 4 轮用户说完后静默 1782ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R4 | 第 4 轮起始应答 1782ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R4 | 第 4 轮漏讲要点：refund（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R5 | 第 5 轮没有追问关键信息「address_confirm」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R5 | 第 5 轮用户说完后静默 1660ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R5 | 第 5 轮起始应答 1660ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R5 | 第 5 轮漏讲要点：credit（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| DEAD_AIR | R6 | 第 6 轮用户说完后静默 1457ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R6 | 第 6 轮起始应答 1457ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| RECAP_MISSING | R6 | 收尾没有复述完整（缺少复述标记或工单/型号标识）。 | RECAP_AT_CLOSE |

自动注入规则：ACK_FIRST, STREAM_SHORT_CHUNKS, ONE_SLOT_PER_TURN, COVER_ALL_POINTS, RECAP_AT_CLOSE

## 五、复测结论

- v1：未通过，未通过项：关键信息追问率 ≥ 0.95、答复要点覆盖 ≥ 0.9、P95 起始应答 ≤ 700ms、无反馈等待轮数 = 0、收尾复述完整
- v2：通过，未通过项：无
- 静默卸载：累计 9871ms → 3424ms（减少 6447ms）
- 有效回答代价：P50 1660ms → 642ms（-1018ms）
