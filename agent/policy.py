"""策略层：解析提示词规则、识别意图、组织每一轮发言。

意图识别做了两件事，都是为了"换一组数据也能跑"：
1. **双语词表**：英文原话能打，中文案例也能打（换个中文案例进来也照样能打）。
2. **整段对齐而不是逐轮独立判断**：六轮是一条单向推进的流程（诉求 → 核对 → 澄清 → 方案 →
   时效 → 收尾），所以用一次 Viterbi 在"单调不倒流"的约束下求全局最优路径。
   逐轮独立取最大值的做法，遇到一句"我要求换货"就会把第 2 轮误判成方案轮；
   整段对齐会把它压回原位，因为后面还有澄清和时效要排。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any

from agent import schema

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMPT_DIR = os.path.join(ROOT, "agent", "prompts")

RULE_RE = re.compile(r"RULE:\s*([A-Z_]+)")
CANON = schema.CANONICAL_INTENTS
STAGE = {name: i for i, name in enumerate(CANON)}

#: 中英双语词表。命中越长越具体，所以按词长加权。
LEXICON: dict[str, tuple[str, ...]] = {
    "identity_and_need": (
        "my name is", "this is", "i am calling", "i'm calling", "calling about",
        "i would like to", "i'd like to", "having trouble", "dissatisfied", "complaint",
        "trouble with", "inquire", "inquiry", "want to know", "problem with",
        "我叫", "我姓", "我是", "我想咨询", "想了解", "想投诉", "投诉", "遇到问题",
        "出了问题", "坏了", "不太满意",
    ),
    "fact_check": (
        "first question", "second question", "order number", "what is", "what's",
        "does it", "how many", "how much", "serial", "model number", "spec",
        "specification", "delivery date", "how big", "which model",
        "订单号", "型号", "单号", "多少", "是什么", "规格", "参数", "几号", "哪一款",
    ),
    "issue_clarify": (
        "it happens", "when i", "right after", "found it", "since", "because",
        "for my business", "need this for", "at night", "also", "the problem is",
        "keeps", "every time", "i tried", "but it", "and then",
        "shakes", "shake", "vibrat", "noisy", "loud", "worried", "not working",
        "doesn't work", "not cooling", "disconnect", "spoil", "stuck", "leak",
        "每次", "一直", "我试过", "而且", "之后", "的时候", "发现", "但是", "后来",
    ),
    "resolution": (
        "what are you going to do", "what do you want me to", "so what", "i demand",
        "can you fix", "what should i do", "how do i fix", "send", "replace",
        "replacement", "refund", "cancel", "return it", "escalate",
        "怎么办", "你们打算", "要求", "换货", "换一台", "退款", "退货", "赔偿", "解决",
    ),
    "timing_commitment": (
        "how fast", "how long", "when will", "what happens", "and if", "warranty",
        "how soon", "by when", "guarantee", "when it will", "who pays", "charge",
        "when can", "when are", "which day", "time slot", "appointment", "how quickly",
        "多久", "什么时候", "保修", "质保", "费用", "收费", "如果", "万一", "最快",
    ),
    "recap_close": (
        "thank you", "thanks", "that works", "that answers", "nothing else", "okay",
        "alright", "fine", "clear", "sounds good",
        "好的", "谢谢", "可以", "没有其他", "没问题", "明白", "就这样", "行",
    ),
}

RECAP_MARKERS = {
    "en": ("to confirm", "read that back", "to recap", "let me summarize"),
    "zh": ("确认一下", "我复述一下", "跟您核对", "总结一下", "再核对"),
}

DEFAULT_SLOT_QUESTION = {
    "en": "Could you tell me more about the {slot}?",
    "zh": "能再说明一下「{slot}」吗？",
}
SLOT_LABEL_ZH = {
    "order_id": "订单号", "symptom_detail": "故障现象", "impact": "影响范围",
    "consent": "是否同意", "address_confirm": "收货地址和电话", "purchase_date": "购买时间",
    "error_message": "报错信息", "router_model": "路由器型号", "usage_scene": "使用场景",
    "budget": "预算", "timeline": "期望到货时间", "tracking": "物流单号", "recap": "复述",
}


def load_slots(lang: str = "en") -> dict[str, str]:
    name = "slots_zh.json" if lang == "zh" else "slots.json"
    path = os.path.join(ROOT, "agent", name)
    if not os.path.exists(path):
        path = os.path.join(ROOT, "agent", "slots.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return {k: v for k, v in data.items() if not k.startswith("_")}


def slot_question(slot: str, lang: str = "en", catalog: dict[str, str] | None = None) -> tuple[str, str]:
    """返回 (问题文本, 来源)。未知槽位不再直接失分，而是现场生成一个问题。"""
    catalog = catalog if catalog is not None else load_slots(lang)
    if slot in catalog:
        return catalog[slot], "catalog"
    if lang == "zh":
        label = SLOT_LABEL_ZH.get(slot, slot.replace("_", " "))
        return DEFAULT_SLOT_QUESTION["zh"].format(slot=label), "auto"
    return DEFAULT_SLOT_QUESTION["en"].format(slot=slot.replace("_", " ")), "auto"


def load_prompt(version: str) -> str:
    with open(os.path.join(PROMPT_DIR, f"system_{version}.md"), encoding="utf-8") as f:
        return f.read()


#: 输出语言这一行要跟着案例走，否则中文案例会被提示词按头说英文
_LANG_LINE = {
    "en": "- 用英文回答（用户使用英文）。",
    "zh": "- 用中文回答（用户使用中文）。",
}


def prompt_for(version: str, lang: str = "en") -> str:
    """取提示词，并把"输出语言"换成案例的语言。"""
    text = load_prompt(version)
    want = _LANG_LINE["zh" if str(lang).lower().startswith("zh") else "en"]
    text2 = re.sub(r"- 用(中|英)文回答（用户使用(中|英)文）。", want, text)
    if text2 == text and want not in text2:
        text2 = text2.rstrip() + "\n" + want + "\n"
    return text2

def parse_rules(prompt_text: str) -> list[str]:
    seen: list[str] = []
    for m in RULE_RE.finditer(prompt_text):
        rule = m.group(1)
        if rule not in seen:
            seen.append(rule)
    return seen


# ---------------------------------------------------------------- 意图识别

def _lex_scores(text: str) -> dict[str, float]:
    low = text.lower()
    scores = {k: 0.0 for k in CANON}
    for intent, phrases in LEXICON.items():
        for ph in phrases:
            if ph in low:
                scores[intent] += 1.0 + 0.1 * len(ph.split())
    return scores


def _emissions(text: str, round_no: int) -> dict[str, float]:
    lex = _lex_scores(text)
    prior = schema.ROUND_PRIOR.get(round_no)
    out = {}
    for k in CANON:
        bonus = 0.35 if k == prior else 0.0
        out[k] = 2.0 * lex[k] + bonus
    return out


def classify_intent(text: str, round_no: int) -> dict[str, Any]:
    """单轮判别（保留给外部调用；主流程用 classify_sequence）。"""
    lex = _lex_scores(text)
    em = _emissions(text, round_no)
    best = max(CANON, key=lambda k: em[k])
    ordered = sorted(em.values(), reverse=True)
    margin = ordered[0] - ordered[1]
    return {
        "intent": best,
        "score": round(em[best], 2),
        "evidence": [p for p in LEXICON[best] if p in text.lower()][:4],
        "margin": round(margin, 2),
        "confidence": "high" if (lex[best] > 0 and margin >= 0.5) else "low",
        "prior_applied": schema.ROUND_PRIOR.get(round_no),
    }


def classify_sequence(rounds: list[dict[str, Any]], lang: str = "en") -> list[dict[str, Any]]:
    """整段 Viterbi：在"流程只能往前推进"的约束下求六轮意图的全局最优。

    状态 = 六类意图；转移代价：停留 0，向前跳每跳一级 -0.15，向后倒流 -1.5 起。
    这样即使某一轮话术更像后面的阶段，也会因为整段顺序不合理而被压回去。
    """
    n = len(rounds)
    if n == 0:
        return []
    em = [_emissions(r["user"], r["n"] if isinstance(r.get("n"), int) else i + 1)
          for i, r in enumerate(rounds)]

    def trans(a: int, b: int) -> float:
        if b == a:
            return 0.0
        if b > a:
            # 跳过阶段是有代价的：六轮流程更希望把每一级都走到，
            # 这样即使某轮话术没有明显关键词，整段对齐也能把它放回该在的位置。
            return -0.8 * (b - a - 1)
        return -1.5 - 0.3 * (a - b)

    NEG = float("-inf")
    dp = [[NEG] * len(CANON) for _ in range(n)]
    back = [[-1] * len(CANON) for _ in range(n)]
    for k, name in enumerate(CANON):
        dp[0][k] = em[0][name]
    for i in range(1, n):
        for k, name in enumerate(CANON):
            best, arg = NEG, -1
            for j in range(len(CANON)):
                if dp[i - 1][j] == NEG:
                    continue
                v = dp[i - 1][j] + trans(j, k)
                if v > best:
                    best, arg = v, j
            dp[i][k] = best + em[i][name]
            back[i][k] = arg

    k = max(range(len(CANON)), key=lambda x: dp[n - 1][x])
    path = [k]
    for i in range(n - 1, 0, -1):
        k = back[i][k]
        path.append(k)
    path.reverse()

    out: list[dict[str, Any]] = []
    for i, r in enumerate(rounds):
        name = CANON[path[i]]
        lex = _lex_scores(r["user"])
        top = sorted(em[i].values(), reverse=True)
        margin = top[0] - top[1]
        hl = [p for p in LEXICON[name] if p in r["user"].lower()][:4]
        out.append({
            "intent": name,
            "score": round(em[i][name], 2),
            "lex_score": round(lex[name], 2),
            "margin": round(margin, 2),
            "evidence": hl,
            "confidence": "high" if (lex[name] > 0 and margin >= 0.5) else "low",
            "prior_applied": schema.ROUND_PRIOR.get(r["n"] if isinstance(r.get("n"), int) else i + 1),
            "method": "viterbi+lexicon",
        })
    return out


# ---------------------------------------------------------------- 发言组织

@dataclass
class Chunk:
    kind: str          # ack | answer | question
    text: str
    slot: str | None = None
    slot_source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": self.kind, "text": self.text}
        if self.slot:
            d["slot"] = self.slot
        if self.slot_source:
            d["slot_source"] = self.slot_source
        return d


def plan_round(rnd: dict[str, Any], rules: list[str], slots: dict[str, str],
               asked_slots: set[str], lang: str = "en") -> list[Chunk]:
    points = rnd.get("points", [])
    acks = [p for p in points if p.get("kind") == "ack"]
    answers = [p for p in points if p.get("kind") != "ack"]

    if "COVER_ALL_POINTS" not in rules:
        answers = answers[:1]

    chunks: list[Chunk] = []
    if "ACK_FIRST" in rules and acks:
        chunks.append(Chunk("ack", " ".join(p["text"] for p in acks)))
    else:
        answers = acks + answers

    is_close = rnd.get("expect_intent") == "recap_close"
    if "RECAP_AT_CLOSE" in rules and is_close:
        chunks.append(Chunk("answer", "我把关键信息跟您核对一下。" if lang == "zh"
                            else "Let me read that back to you."))

    if answers:
        body = " ".join(p["text"] for p in answers)
        if "RECAP_AT_CLOSE" in rules and is_close and any(p.get("id") == "recap_all" for p in points):
            body = ("确认一下：" if lang == "zh" else "To confirm: ") + body
        chunks.append(Chunk("answer", body))

    slot = rnd.get("required_slot")
    if "ONE_SLOT_PER_TURN" in rules and slot and slot != "recap" and slot not in asked_slots:
        text, source = slot_question(slot, lang, slots)
        chunks.append(Chunk("question", text, slot, source))

    return chunks
