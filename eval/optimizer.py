"""自动改写提示词：把失败清单翻译成提示词里的行为约束，并落盘成 v2。

改写是确定性、可审阅的：规则库里的每条约束都对应一类失败码（见 diagnose.py），
改写结果写回 agent/prompts/system_v2.md，可以直接 diff v1 与 v2。
"""

from __future__ import annotations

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
}

#: 每条提示词都会带上的常驻约束（与失败归因无关）
ALWAYS_ON = ["SPOKEN_BREVITY", "ONE_IDEA_PER_SENTENCE", "COMPANY_VOICE"]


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
    text = build_prompt(base_prompt, rules)
    path = None
    if write_to:
        path = os.path.join(PROMPT_DIR, write_to)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return {
        "prompt": text,
        "rules_added": rules,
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

