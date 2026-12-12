# 六轮回放对比报告 · 空调选型咨询 · 售前

- 案例：`case_03`（Product Inquiry / Neutral）
- 来电人：Sarah Miller｜订单：N/A｜产品：AC-7892
- 生成时间：2026-12-12 12:36:42
- 门禁结论：v1 **未通过** → v2 **通过**

## 一、指标对比

| 指标 | v1 基线 | v2 调优后 |
| --- | --- | --- |
| 起始应答 P50 / P95 | 1448ms / 1723ms | 600ms / 670ms |
| 有效回答 P50 / P95 | 1448ms / 1723ms | 635ms / 1599ms |
| 无反馈等待轮数 | 6 / 6 | 0 / 6 |
| 累计静默 | 9408ms | 3573ms |
| 最长静默 | 1723ms | 670ms |
| 意图识别准确率 | 100% | 100% |
| 关键信息追问率 | 0% | 100% |
| 答复要点覆盖率 | 33% | 100% |
| 收尾复述完整 | 否 | 是 |

## 二、v1 基线逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 1723ms | ❌ 无反馈 | 1723ms | identity_and_need ✅ | ❌ — | ✅ |
| R2 | 1448ms | ❌ 无反馈 | 1448ms | fact_check ✅ | ❌ — | ❌ 漏 inverter |
| R3 | 1678ms | ❌ 无反馈 | 1678ms | fact_check ✅ | ❌ — | ❌ 漏 app |
| R4 | 1419ms | ❌ 无反馈 | 1419ms | timing_commitment ✅ | ❌ — | ❌ 漏 extra |
| R5 | 1427ms | ❌ 无反馈 | 1427ms | timing_commitment ✅ | ❌ — | ❌ 漏 stock |
| R6 | 1713ms | ❌ 无反馈 | 1713ms | recap_close ✅ | ✅ — | ✅ |

## 三、v2 调优后逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 495ms | ✅ | 1599ms | identity_and_need ✅ | ✅ usage_scene | ✅ |
| R2 | 670ms | ✅ | 670ms | fact_check ✅ | ✅ budget | ✅ |
| R3 | 660ms | ✅ | 660ms | fact_check ✅ | ✅ address_confirm | ✅ |
| R4 | 635ms | ✅ | 635ms | timing_commitment ✅ | ✅ timeline | ✅ |
| R5 | 600ms | ✅ | 600ms | timing_commitment ✅ | ✅ consent | ✅ |
| R6 | 513ms | ✅ | 513ms | recap_close ✅ | ✅ — | ✅ |

## 四、失败归因（v1）

| 失败码 | 轮次 | 说明 | 对应规则 |
| --- | --- | --- | --- |
| SLOT_MISSED | R1 | 第 1 轮没有追问关键信息「usage_scene」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R1 | 第 1 轮用户说完后静默 1723ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R1 | 第 1 轮起始应答 1723ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| SLOT_MISSED | R2 | 第 2 轮没有追问关键信息「budget」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R2 | 第 2 轮用户说完后静默 1448ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R2 | 第 2 轮起始应答 1448ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R2 | 第 2 轮漏讲要点：inverter（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R3 | 第 3 轮没有追问关键信息「address_confirm」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R3 | 第 3 轮用户说完后静默 1678ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R3 | 第 3 轮起始应答 1678ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R3 | 第 3 轮漏讲要点：app（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R4 | 第 4 轮没有追问关键信息「timeline」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R4 | 第 4 轮用户说完后静默 1419ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R4 | 第 4 轮起始应答 1419ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R4 | 第 4 轮漏讲要点：extra（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R5 | 第 5 轮没有追问关键信息「consent」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R5 | 第 5 轮用户说完后静默 1427ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R5 | 第 5 轮起始应答 1427ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R5 | 第 5 轮漏讲要点：stock（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| DEAD_AIR | R6 | 第 6 轮用户说完后静默 1713ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R6 | 第 6 轮起始应答 1713ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| RECAP_MISSING | R6 | 收尾没有复述完整（缺少复述标记或工单/型号标识）。 | RECAP_AT_CLOSE |

自动注入规则：ACK_FIRST, STREAM_SHORT_CHUNKS, ONE_SLOT_PER_TURN, COVER_ALL_POINTS, RECAP_AT_CLOSE

## 五、复测结论

- v1：未通过，未通过项：关键信息追问率 ≥ 0.95、答复要点覆盖 ≥ 0.9、P95 起始应答 ≤ 700ms、无反馈等待轮数 = 0、收尾复述完整
- v2：通过，未通过项：无
- 静默卸载：累计 9408ms → 3573ms（减少 5835ms）
- 有效回答代价：P50 1448ms → 635ms（-813ms）
