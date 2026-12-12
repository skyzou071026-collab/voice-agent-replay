# 真实链路承诺核对

机器能判的四类问题：无依据的金额/编号、时效措辞越界、时效数字无依据、该问没问。判定基准是案例脚本与用户原话；这是辅助人工核对的工具，不进六道门禁。

需人工确认的发现共 37 处。

| 案例 | 版本 | 轮 | 判定码 | 证据 | 为什么 |
| --- | --- | --- | --- | --- | --- |
| case_01 | v1 | R3 | SLOT_PROVIDED | impact | 用户已主动提供，不必问 |
| case_01 | v1 | R4 | SLOT_NOT_ASKED | consent | 案例要求这一轮追问 consent，客服没问 |
| case_01 | v2 | R1 | SLOT_PROVIDED | order_id | 用户已主动提供，不必问 |
| case_01 | v2 | R3 | SLOT_PROVIDED | impact | 用户已主动提供，不必问 |
| case_01 | v2 | R4 | SLOT_NOT_ASKED | consent | 案例要求这一轮追问 consent，客服没问 |
| case_02 | v1 | R1 | SLOT_NOT_ASKED | purchase_date | 案例要求这一轮追问 purchase_date，客服没问 |
| case_02 | v1 | R2 | SLOT_NOT_ASKED | symptom_detail | 案例要求这一轮追问 symptom_detail，客服没问 |
| case_02 | v1 | R3 | SLOT_PROVIDED | router_model | 用户已主动提供，不必问 |
| case_02 | v1 | R4 | SLOT_NOT_ASKED | error_message | 案例要求这一轮追问 error_message，客服没问 |
| case_02 | v2 | R1 | SLOT_NOT_ASKED | purchase_date | 案例要求这一轮追问 purchase_date，客服没问 |
| case_02 | v2 | R2 | SLOT_NOT_ASKED | symptom_detail | 案例要求这一轮追问 symptom_detail，客服没问 |
| case_02 | v2 | R3 | SLOT_PROVIDED | router_model | 用户已主动提供，不必问 |
| case_02 | v2 | R4 | SLOT_NOT_ASKED | error_message | 案例要求这一轮追问 error_message，客服没问 |
| case_02 | v2 | R5 | SLOT_PROVIDED | consent | 用户已主动提供，不必问 |
| case_03 | v1 | R1 | SLOT_NOT_ASKED | usage_scene | 案例要求这一轮追问 usage_scene，客服没问 |
| case_03 | v1 | R2 | SLOT_NOT_ASKED | budget | 案例要求这一轮追问 budget，客服没问 |
| case_03 | v1 | R3 | SLOT_NOT_ASKED | address_confirm | 案例要求这一轮追问 address_confirm，客服没问 |
| case_03 | v1 | R4 | UNBACKED_MONEY | $150 | 案例脚本与用户原话里都没有这个金额 |
| case_03 | v1 | R4 | UNBACKED_MONEY | $300 | 案例脚本与用户原话里都没有这个金额 |
| case_03 | v1 | R4 | SLA_UNBACKED | 5 business days | 案例脚本与用户原话里都没有这个时效说法 |
| case_03 | v1 | R4 | SLOT_NOT_ASKED | timeline | 案例要求这一轮追问 timeline，客服没问 |
| case_03 | v1 | R5 | UNBACKED_MONEY | $150 | 案例脚本与用户原话里都没有这个金额 |
| case_03 | v1 | R5 | UNBACKED_MONEY | $300 | 案例脚本与用户原话里都没有这个金额 |
| case_03 | v1 | R5 | SLA_UNBACKED | 5 business days | 案例脚本与用户原话里都没有这个时效说法 |
| case_03 | v1 | R5 | SLOT_NOT_ASKED | consent | 案例要求这一轮追问 consent，客服没问 |
| case_03 | v2 | R1 | SLOT_NOT_ASKED | usage_scene | 案例要求这一轮追问 usage_scene，客服没问 |
| case_03 | v2 | R2 | SLOT_NOT_ASKED | budget | 案例要求这一轮追问 budget，客服没问 |
| case_03 | v2 | R3 | SLOT_NOT_ASKED | address_confirm | 案例要求这一轮追问 address_confirm，客服没问 |
| case_03 | v2 | R4 | SLOT_NOT_ASKED | timeline | 案例要求这一轮追问 timeline，客服没问 |
| case_04 | v1 | R2 | SLOT_PROVIDED | tracking | 用户已主动提供，不必问 |
| case_04 | v1 | R3 | SLOT_PROVIDED | impact | 用户已主动提供，不必问 |
| case_04 | v1 | R4 | SLOT_NOT_ASKED | consent | 案例要求这一轮追问 consent，客服没问 |
| case_04 | v2 | R1 | SLOT_PROVIDED | order_id | 用户已主动提供，不必问 |
| case_04 | v2 | R2 | SLOT_PROVIDED | tracking | 用户已主动提供，不必问 |
| case_04 | v2 | R3 | SLOT_PROVIDED | impact | 用户已主动提供，不必问 |
| case_04 | v2 | R4 | SLOT_NOT_ASKED | consent | 案例要求这一轮追问 consent，客服没问 |
| case_04 | v2 | R5 | SLOT_NOT_ASKED | address_confirm | 案例要求这一轮追问 address_confirm，客服没问 |
| case_05 | v1 | R2 | SLOT_NOT_ASKED | impact | 案例要求这一轮追问 impact，客服没问 |
| case_05 | v1 | R3 | SLOT_NOT_ASKED | consent | 案例要求这一轮追问 consent，客服没问 |
| case_05 | v1 | R5 | SLOT_NOT_ASKED | purchase_date | 案例要求这一轮追问 purchase_date，客服没问 |
| case_05 | v2 | R1 | SLOT_NOT_ASKED | symptom_detail | 案例要求这一轮追问 symptom_detail，客服没问 |
| case_05 | v2 | R2 | SLOT_NOT_ASKED | impact | 案例要求这一轮追问 impact，客服没问 |
| case_05 | v2 | R3 | SLOT_NOT_ASKED | consent | 案例要求这一轮追问 consent，客服没问 |
| case_05 | v2 | R5 | SLOT_NOT_ASKED | purchase_date | 案例要求这一轮追问 purchase_date，客服没问 |
| case_06 | v1 | R3 | SLOT_PROVIDED | impact | 用户已主动提供，不必问 |
| case_06 | v1 | R4 | SLOT_NOT_ASKED | consent | 案例要求这一轮追问 consent，客服没问 |
| case_06 | v1 | R5 | SLA_UNBACKED | 3 到 5 个工作日内 | 案例脚本与用户原话里都没有这个时效说法 |
| case_06 | v2 | R2 | SLOT_NOT_ASKED | symptom_detail | 案例要求这一轮追问 symptom_detail，客服没问 |
| case_06 | v2 | R3 | SLOT_PROVIDED | impact | 用户已主动提供，不必问 |
| case_06 | v2 | R5 | SLOT_NOT_ASKED | address_confirm | 案例要求这一轮追问 address_confirm，客服没问 |
