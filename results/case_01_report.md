# 六轮回放对比报告 · 破损冰箱理赔 · 愤怒投诉

- 案例：`case_01`（Complaint / Angry）
- 来电人：John Davis｜订单：123456｜产品：FR-4401
- 生成时间：2026-12-12 12:36:42
- 门禁结论：v1 **未通过** → v2 **通过**

## 一、指标对比

| 指标 | v1 基线 | v2 调优后 |
| --- | --- | --- |
| 起始应答 P50 / P95 | 1515ms / 2076ms | 516ms / 645ms |
| 有效回答 P50 / P95 | 1515ms / 2076ms | 645ms / 2019ms |
| 无反馈等待轮数 | 6 / 6 | 0 / 6 |
| 累计静默 | 9857ms | 3314ms |
| 最长静默 | 2076ms | 645ms |
| 意图识别准确率 | 100% | 100% |
| 关键信息追问率 | 0% | 100% |
| 答复要点覆盖率 | 50% | 100% |
| 收尾复述完整 | 否 | 是 |

## 二、v1 基线逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 1515ms | ❌ 无反馈 | 1515ms | identity_and_need ✅ | ❌ — | ✅ |
| R2 | 1322ms | ❌ 无反馈 | 1322ms | fact_check ✅ | ❌ — | ❌ 漏 doa_policy |
| R3 | 1916ms | ❌ 无反馈 | 1916ms | issue_clarify ✅ | ❌ — | ❌ 漏 photo |
| R4 | 2076ms | ❌ 无反馈 | 2076ms | resolution ✅ | ❌ — | ✅ |
| R5 | 1539ms | ❌ 无反馈 | 1539ms | timing_commitment ✅ | ❌ — | ❌ 漏 no_fee |
| R6 | 1489ms | ❌ 无反馈 | 1489ms | recap_close ✅ | ✅ — | ✅ |

## 三、v2 调优后逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 516ms | ✅ | 1899ms | identity_and_need ✅ | ✅ order_id | ✅ |
| R2 | 645ms | ✅ | 645ms | fact_check ✅ | ✅ symptom_detail | ✅ |
| R3 | 525ms | ✅ | 2019ms | issue_clarify ✅ | ✅ impact | ✅ |
| R4 | 510ms | ✅ | 1650ms | resolution ✅ | ✅ consent | ✅ |
| R5 | 624ms | ✅ | 624ms | timing_commitment ✅ | ✅ address_confirm | ✅ |
| R6 | 494ms | ✅ | 494ms | recap_close ✅ | ✅ — | ✅ |

## 四、失败归因（v1）

| 失败码 | 轮次 | 说明 | 对应规则 |
| --- | --- | --- | --- |
| SLOT_MISSED | R1 | 第 1 轮没有追问关键信息「order_id」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R1 | 第 1 轮用户说完后静默 1515ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R1 | 第 1 轮起始应答 1515ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| SLOT_MISSED | R2 | 第 2 轮没有追问关键信息「symptom_detail」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R2 | 第 2 轮用户说完后静默 1322ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R2 | 第 2 轮起始应答 1322ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R2 | 第 2 轮漏讲要点：doa_policy（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R3 | 第 3 轮没有追问关键信息「impact」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R3 | 第 3 轮用户说完后静默 1916ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R3 | 第 3 轮起始应答 1916ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R3 | 第 3 轮漏讲要点：photo（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R4 | 第 4 轮没有追问关键信息「consent」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R4 | 第 4 轮用户说完后静默 2076ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R4 | 第 4 轮起始应答 2076ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| SLOT_MISSED | R5 | 第 5 轮没有追问关键信息「address_confirm」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R5 | 第 5 轮用户说完后静默 1539ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R5 | 第 5 轮起始应答 1539ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R5 | 第 5 轮漏讲要点：no_fee（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| DEAD_AIR | R6 | 第 6 轮用户说完后静默 1489ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R6 | 第 6 轮起始应答 1489ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| RECAP_MISSING | R6 | 收尾没有复述完整（缺少复述标记或工单/型号标识）。 | RECAP_AT_CLOSE |

自动注入规则：ACK_FIRST, STREAM_SHORT_CHUNKS, ONE_SLOT_PER_TURN, COVER_ALL_POINTS, RECAP_AT_CLOSE

## 五、复测结论

- v1：未通过，未通过项：关键信息追问率 ≥ 0.95、答复要点覆盖 ≥ 0.9、P95 起始应答 ≤ 700ms、无反馈等待轮数 = 0、收尾复述完整
- v2：通过，未通过项：无
- 静默卸载：累计 9857ms → 3314ms（减少 6543ms）
- 有效回答代价：P50 1515ms → 645ms（-870ms）
