# 六轮回放对比报告 · 笔记本 Wi-Fi 反复掉线 · 技术排障

- 案例：`case_02`（Technical Issue / Frustrated）
- 来电人：Maria Rodriguez｜订单：987654｜产品：LAP-2110
- 生成时间：2026-12-12 18:59:10
- 门禁结论：v1 **未通过** → v2 **通过**

## 一、指标对比

| 指标 | v1 基线 | v2 调优后 |
| --- | --- | --- |
| 起始应答 P50 / P95 | 1761ms / 1951ms | 621ms / 665ms |
| 有效回答 P50 / P95 | 1761ms / 1951ms | 637ms / 2221ms |
| 无反馈等待轮数 | 6 / 6 | 0 / 6 |
| 累计静默 | 10399ms | 3612ms |
| 最长静默 | 1951ms | 665ms |
| 意图识别准确率 | 100% | 100% |
| 关键信息追问率 | 0% | 100% |
| 答复要点覆盖率 | 33% | 100% |
| 收尾复述完整 | 否 | 是 |

## 二、v1 基线逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 1951ms | ❌ 无反馈 | 1951ms | identity_and_need ✅ | ❌ — | ✅ |
| R2 | 1823ms | ❌ 无反馈 | 1823ms | fact_check ✅ | ❌ — | ❌ 漏 first_test |
| R3 | 1535ms | ❌ 无反馈 | 1535ms | issue_clarify ✅ | ❌ — | ❌ 漏 band |
| R4 | 1508ms | ❌ 无反馈 | 1508ms | resolution ✅ | ❌ — | ❌ 漏 collect |
| R5 | 1821ms | ❌ 无反馈 | 1821ms | timing_commitment ✅ | ❌ — | ❌ 漏 window |
| R6 | 1761ms | ❌ 无反馈 | 1761ms | recap_close ✅ | ✅ — | ✅ |

## 三、v2 调优后逐轮明细

| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | 503ms | ✅ | 2221ms | identity_and_need ✅ | ✅ purchase_date | ✅ |
| R2 | 665ms | ✅ | 665ms | fact_check ✅ | ✅ symptom_detail | ✅ |
| R3 | 637ms | ✅ | 637ms | issue_clarify ✅ | ✅ router_model | ✅ |
| R4 | 664ms | ✅ | 664ms | resolution ✅ | ✅ error_message | ✅ |
| R5 | 621ms | ✅ | 621ms | timing_commitment ✅ | ✅ consent | ✅ |
| R6 | 522ms | ✅ | 522ms | recap_close ✅ | ✅ — | ✅ |

## 四、失败归因（v1）

| 失败码 | 轮次 | 说明 | 对应规则 |
| --- | --- | --- | --- |
| SLOT_MISSED | R1 | 第 1 轮没有追问关键信息「purchase_date」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R1 | 第 1 轮用户说完后静默 1951ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R1 | 第 1 轮起始应答 1951ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| SLOT_MISSED | R2 | 第 2 轮没有追问关键信息「symptom_detail」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R2 | 第 2 轮用户说完后静默 1823ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R2 | 第 2 轮起始应答 1823ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R2 | 第 2 轮漏讲要点：first_test（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R3 | 第 3 轮没有追问关键信息「router_model」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R3 | 第 3 轮用户说完后静默 1535ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R3 | 第 3 轮起始应答 1535ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R3 | 第 3 轮漏讲要点：band（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R4 | 第 4 轮没有追问关键信息「error_message」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R4 | 第 4 轮用户说完后静默 1508ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R4 | 第 4 轮起始应答 1508ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R4 | 第 4 轮漏讲要点：collect（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| SLOT_MISSED | R5 | 第 5 轮没有追问关键信息「consent」，用户说完就直接下结论。 | ONE_SLOT_PER_TURN |
| DEAD_AIR | R5 | 第 5 轮用户说完后静默 1821ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R5 | 第 5 轮起始应答 1821ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| ANSWER_INCOMPLETE | R5 | 第 5 轮漏讲要点：window（政策/时效/费用没交代清楚）。 | COVER_ALL_POINTS |
| DEAD_AIR | R6 | 第 6 轮用户说完后静默 1761ms，超过 800ms 无反馈阈值。 | ACK_FIRST |
| LATENCY_HIGH | R6 | 第 6 轮起始应答 1761ms，超过 700ms 目标。 | STREAM_SHORT_CHUNKS |
| RECAP_MISSING | R6 | 收尾没有复述完整（缺少复述标记或工单/型号标识）。 | RECAP_AT_CLOSE |

自动注入规则：ACK_FIRST, STREAM_SHORT_CHUNKS, ONE_SLOT_PER_TURN, COVER_ALL_POINTS, RECAP_AT_CLOSE

## 五、复测结论

- v1：未通过，未通过项：关键信息追问率 ≥ 0.95、答复要点覆盖 ≥ 0.9、P95 起始应答 ≤ 700ms、无反馈等待轮数 = 0、收尾复述完整
- v2：通过，未通过项：无
- 静默卸载：累计 10399ms → 3612ms（减少 6787ms）
- 有效回答代价：P50 1761ms → 637ms（-1124ms）
