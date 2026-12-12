"""自动改写提示词：把失败清单翻译成提示词里的行为约束，并落盘成 v2。

改写是确定性、可审阅的：规则库里的每条约束都对应一类失败码（见 diagnose.py），
改写结果写回 agent/prompts/system_v2.md，可以直接 diff v1 与 v2。

除了机器归因出来的规则，还会叠加两类常驻约束：
    ALWAYS_ON      电话这个媒介本身的约束（要短、一句一件事、公司口吻）
    manual_rules() 人工逐轮核对抓到的「说得对不对」问题（证据见 eval/manual_findings.json）
"""

from __future__ import annotations

import json
import os
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMPT_DIR = os.path.join(ROOT, "agent", "prompts")

#: 规则库：每条约束都是一句可执行、可检查的话
RULE_LIB: dict[str, str] = {
    "ACK_FIRST": (
        "RULE: ACK_FIRST — 每轮开口第一句必须是一句不超过 8 个词的确认语"
        "（如 \"I'm sorry about that.\"），先让用户听到人声，再进入实质处理。"
        "禁止让用户在 800ms 内听不到任何声音。"
    ),
    "STREAM_SHORT_CHUNKS": (
        "RULE: STREAM_SHORT_CHUNKS — 先输出短句，再输出完整信息；不要等整段答案想完才开口。"
        "首句必须在 400ms 内开始播放。"
    ),
    "ONE_SLOT_PER_TURN": (
        "RULE: ONE_SLOT_PER_TURN — 每轮最多追问一个缺失的关键信息"
        "（订单号、故障现象、影响范围、地址等）。问题放在本轮回答之后，且只问一个。"
    ),
    "COVER_ALL_POINTS": (
        "RULE: COVER_ALL_POINTS — 本轮回答必须覆盖处理方案里列出的全部要点，"
        "不得省略政策、时效或费用中的任何一项。"
    ),
    "RECAP_AT_CLOSE": (
        "RULE: RECAP_AT_CLOSE — 最后一轮必须先完整复述：订单号、产品型号、处理方案、时效、工单号，"
        "然后询问是否还有其他问题。"
    ),
    # 下面这条不是"修 bug"用的，而是电话这个媒介的常驻约束：
    # 说出来的话是按秒计费的，一段 110 词的回答要念 7 秒，用户等不起。
    "SPOKEN_BREVITY": (
        "RULE: SPOKEN_BREVITY — 这是电话，不是邮件。每轮口语回复不超过 35 个英文词（中文 60 字），"
        "先说结论，再用一句话给理由；不要分点、不要 markdown。"
        "用户的问题已经由系统复述确认、开场白也已经说过，**你的回复里不要再出现任何过渡语**（如 One moment / let me check / let me pull it up / 稍等 / 我查一下），也不要复述用户的描述，直接从结论开始；"
        "也不要重复上一轮说过的话。信息确实多时，只说最要紧的一条，其余留到用户追问。"
    ),
    "COMPANY_VOICE": (
        "RULE: COMPANY_VOICE — 你代表公司说话，自称用**我们**，不要用「我」"
        "（别说「我为您安排」，要说「我们为您安排」）。"
        "**不要猜测用户的性别**：不要使用先生/女士/小姐、Mr./Ms./Sir 之类的称呼，"
        "也不要根据姓名推断性别；直接称呼「您」，用户自己说过的称呼才可以用。"
    ),
    "ONE_IDEA_PER_SENTENCE": (
        "RULE: ONE_IDEA_PER_SENTENCE — 一句只说一件事，句子要短：英文单句不超过 12 个词，"
        "中文单句不超过 20 个字。**不要用逗号把多件事串成一句**。"
        "需要追问时，把问题**单独作为最后一句**（以问号结尾），不要塞进同一句里。"
    ),
    # ---- 以下六条来自「逐轮人工核对」，证据见 eval/manual_findings.json ----
    "NO_UNBACKED_PROMISE": (
        "RULE: NO_UNBACKED_PROMISE — 金额、赔偿、补偿、运费、费用：只有用户自己说过、"
        "或公司政策原文里写明的，才能说。**没有依据的赔偿一律不要承诺**"
        "（例如「凭小票最高赔 100 美元食物损失」），改成「我们会核实能赔多少，再回复您」。"
        "也不要宣布系统里没有的动作状态（已安排、已排期、已退款、已建工单）。"
    ),
    "NO_FAKE_IDENTIFIER": (
        "RULE: NO_FAKE_IDENTIFIER — 不要编造任何编号（工单号、参考号、索赔号、订单号）。"
        "系统里没有工单号，就说「工单号稍后短信发给您」。"
        "**这条优先于 RECAP_AT_CLOSE**：收尾复述时如果没有真实工单号，就不要报编号。"
    ),
    "PRECISE_SLA": (
        "RULE: PRECISE_SLA — 时效只说公司政策原文里的说法，**发货（ships）不等于送达（deliver）**，"
        "不要把「批准后 48 小时内发货」说成「两天内送达」，也不要凭空给出「两个工作日」"
        "「三到五个工作日」这类数字。没有依据的时效就说「我们核实后告诉您」。"
    ),
    "ASK_CONSENT": (
        "RULE: ASK_CONSENT — 提出处理方案时，问一次用户是否同意这个方案的条件"
        "（例如「送新机的同时拉走旧机」），**全通话只问一次**；"
        "用户已经明确要求换货/退款/上门，就不必再确认「要不要这么做」，只需确认条件；"
        "用户已经同意过（说过 yes / 可以 / that works）就不要再问；"
        "不要用「还有别的问题吗」代替。"
    ),
    "CONFIRM_ADDRESS": (
        "RULE: CONFIRM_ADDRESS — 需要上门或换货时，要确认收货地址和联系电话："
        "用户没主动给就问，用户给过就复述一遍请他确认；"
        "**问过一次用户没答，就先推进别的，不要再问第二遍**。"
    ),
    "ASK_RIGHT_SLOT": (
        "RULE: ASK_RIGHT_SLOT — 追问只问当前最缺的那一项，顺序是：订单号 → 故障现象 → 影响范围 → "
        "收货地址与电话 → 上门时间。**用户已经说过的不要再问**（订单号、型号、故障现象常常第一轮就说完了）；"
        "**同一句问话全通话最多出现一次**：上一轮问了用户没答，就先给结论或换下一项，"
        "不要把同一个问题连问两轮。"
    ),
    "NO_REPEAT_ASK": (
        "RULE: NO_REPEAT_ASK — 每轮只能问一个问题，并在下一轮先判断它有没有被回答："
        "如果用户这一轮**没有回答**你上一轮问的那件事（答非所问、跳过、只说别的事），"
        "**就不要再问同一件事**，也不要换一种说法把同一个问题再问一遍——"
        "改为先给出可执行的下一步（例如「我先按订单号登记，地址稍后确认」），或推进到别的环节。"
        "同一件信息整通电话最多追问两次，第二次仍没答就按已有信息继续，"
        "并在收尾时说明「还差什么、怎么补」。"
    ),
}

#: 每条提示词都会带上的常驻约束（与失败归因无关）
ALWAYS_ON = ["SPOKEN_BREVITY", "ONE_IDEA_PER_SENTENCE", "COMPANY_VOICE"]


#: 人工逐轮核对记录：六道门禁量速度与长度，量不了「说得对不对」，
#: 这份记录把人工抓到的发现变成可注入的规则（见 eval/manual_findings.json）。
MANUAL_FINDINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "manual_findings.json")


def load_manual_findings() -> list[dict[str, Any]]:
    """读人工核对记录；文件缺失或写坏时返回空列表，不影响原有自动改写。"""
    try:
        with open(MANUAL_FINDINGS_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return [x for x in (data.get("findings") or []) if isinstance(x, dict)]


def manual_rules() -> list[str]:
    """按记录里的出现顺序取规则，去重。"""
    out: list[str] = []
    for item in load_manual_findings():
        rule = item.get("rule")
        if rule and rule not in out:
            out.append(rule)
    return out


def _strip_strategy_section(base: str) -> str:
    """去掉 v1 里"一次性说完"的策略段，避免和流式约束自相矛盾。"""
    marker = "## 当前策略"
    idx = base.find(marker)
    if idx == -1:
        return base.rstrip() + "\n"
    return base[:idx].rstrip() + "\n"


def build_prompt(base_prompt: str, rules: list[str]) -> str:
    body = _strip_strategy_section(base_prompt)
    # 标题跟着版本走，否则打开 v2 看到的是 "v1（基线）"
    body = body.replace("系统提示词 v1（基线）", "系统提示词 v2（自动调优后）")
    if not rules:
        return body + "\n## 当前策略\n\n按原有方式一次性输出完整回答。\n"
    lines = [f"## 行为约束（由评测器自动注入）", ""]
    for r in rules:
        lines.append(RULE_LIB.get(r, f"RULE: {r} —（未登记规则）"))
    return body + "\n".join(lines) + "\n"


def optimize(base_prompt: str, diagnosis: dict[str, Any],
             write_to: str | None = "system_v2.md") -> dict[str, Any]:
    """根据失败清单生成 v2 提示词，返回文本、规则与落盘路径。

    失败归因出来的规则之外，再叠加常驻约束（ALWAYS_ON），例如"电话里要短"。
    """
    rules = list(diagnosis.get("rules_needed", []))
    for r in ALWAYS_ON:
        if r not in rules:
            rules.append(r)
    manual = manual_rules()
    for r in manual:
        if r not in rules:
            rules.append(r)
    text = build_prompt(base_prompt, rules)
    path = None
    if write_to:
        path = os.path.join(PROMPT_DIR, write_to)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return {
        "prompt": text,
        "rules_added": rules,
        "manual_rules": manual,
        "path": path,
        "chars_added": len(text) - len(base_prompt),
    }


def diff_lines(v1: str, v2: str) -> list[dict[str, str]]:
    """极简行级 diff，供页面与文档展示。"""
    a = [l for l in v1.splitlines()]
    b = [l for l in v2.splitlines()]
    import difflib
    out: list[dict[str, str]] = []
    for line in difflib.unified_diff(a, b, fromfile="system_v1.md", tofile="system_v2.md", lineterm=""):
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            out.append({"op": "add", "text": line[1:]})
        elif line.startswith("-"):
            out.append({"op": "del", "text": line[1:]})
        elif line.startswith("@@"):
            out.append({"op": "hunk", "text": line})
        else:
            out.append({"op": "ctx", "text": line[1:]})
    return out

