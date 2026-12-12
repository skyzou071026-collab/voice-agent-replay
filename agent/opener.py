"""开场白（复述确认）的模板与生成规则。

开场白是"不经过模型"的那句话：用识别文本套模板，300ms 内就能出声，
正好盖住模型思考 + 首包 TTS 的时间。

模板按「案例 + 轮次」确定性轮转：同一案例同一轮永远选到同一句，
六轮之内不会重复（8 个模板、步长 3 互质）。
"""

from __future__ import annotations

import hashlib
import re

ECHO_TEMPLATES = {
    "en": [
        "So — {echo}? Let me check.",
        "Got it — {echo}. Give me a second.",
        "Okay, so {echo}? I'll look into it.",
        "{echo} — right? Pulling that up now.",
        "Let me make sure — {echo}?",
        "Understood. {echo}? I'll take a look.",
        "Right — {echo}. Bear with me.",
        "So, {echo}? Let me see what I can do.",
    ],
    "zh": [
        "{echo}，对吗？我这就查。",
        "好的，{echo}，我看一下。",
        "确认一下，{echo}？",
        "{echo}，是吧？我马上查。",
        "明白了，{echo}，稍等。",
        "{echo}，我确认一下，马上帮您查。",
        "好，{echo}，我这就处理。",
        "{echo}？我看下记录。",
    ],
}

#: 开场白太长会把实质回答推后，超过时长上限时改用这组短模板：
#: 只保留「复述 + 反问」，不带 "I'll take a look" 这类尾巴。
SHORT_TEMPLATES = {
    "en": ["{echo} — right?", "Got it — {echo}.", "{echo}?"],
    "zh": ["{echo}，对吗？", "好的，{echo}。", "{echo}？"],
}

VOICES = {
    # 客服换成更利落的女声；中文用 Warm_Girl（和之前的 yujie 明显不同）
    "agent": {"en": "English_ConfidentWoman", "zh": "Chinese (Mandarin)_Warm_Girl"},
    "agent_speed": {"en": 1.0, "zh": 1.0},
    # 客户侧要跟客服音色区分开，否则一通电话里两个人声音一样
    "customer": {
        "case_01": "English_Trustworth_Man", "case_02": "English_Graceful_Lady",
        "case_03": "English_CalmWoman", "case_04": "English_Graceful_Lady",
        "case_05": "English_CalmWoman", "case_06": "male-qn-qingse",
    },
}


def pick_template(lang: str, seed: str) -> str:
    options = ECHO_TEMPLATES.get(lang) or ECHO_TEMPLATES["en"]
    case_part, _, round_part = seed.partition("-r")
    try:
        n = int(round_part)
    except ValueError:
        n = 0
    h = int(hashlib.sha256(case_part.encode("utf-8")).hexdigest()[:8], 16)
    return options[(h + max(n - 1, 0) * 3) % len(options)]


_EN_2ND = [
    ("I'm ", "you're "), ("I am ", "you are "), ("I've ", "you've "),
    ("I'd ", "you'd "), ("I'll ", "you'll "), ("I ", "you "),
    ("my ", "your "), ("My ", "Your "), (" me ", " you "),
    (" mine", " yours"), ("myself", "yourself"),
]

#: 用户话里指代「客服」的第二人称。复述时这些话是客服在说，
#: 必须换成第一人称「我们」，否则会出现「我们」问自己「你们打算怎么处理」。
_ZH_AGENT = (("你们", "\x01"), ("你", "\x02"))          # 长的先换
_ZH_BACK = {"\x01": "我们", "\x02": "我们"}

_EN_AGENT_RE = re.compile(r"\b(yourselves|yourself|yours|your|you)\b", re.I)
_EN_AGENT = {"yourselves": "\x01", "yourself": "\x02", "yours": "\x03",
             "your": "\x04", "you": "\x05"}
_EN_BACK = {"\x01": "ourselves", "\x02": "ourselves", "\x03": "ours",
            "\x04": "our", "\x05": "we"}


def to_second_person(text: str, lang: str) -> str:
    """复述用的双向人称转换：用户的「我」→「您」，用户话里的「客服」→「我们」。

    两个方向必须分开做，否则会互相串：
    先占位保护「指代客服」的第二人称，再把用户的「我」改成「您」，
    最后把占位还原成第一人称「我们」——这样「我→您」新造出来的「您」
    不会被误当成「客服」再改一遍。
    """
    if lang == "zh":
        out = text
        for a, mark in _ZH_AGENT:          # 1) 占位：你们/你
            out = out.replace(a, mark)
        out = out.replace("我们", "您").replace("我", "您")   # 2) 用户自称 → 您
        out = out.replace("您的的", "您的")
        for mark, word in _ZH_BACK.items():  # 3) 还原：客服自称 → 我们
            out = out.replace(mark, word)
        return out

    out = _EN_AGENT_RE.sub(lambda m: _EN_AGENT[m.group(1).lower()], text)  # 1) 占位
    out = f" {out} "
    for a, b in _EN_2ND:                   # 2) I/my/me → you/your
        out = out.replace(a, b)
    out = out.strip()
    for mark, word in _EN_BACK.items():    # 3) 还原 → we/our
        out = out.replace(mark, word)
    if out and out[0].islower():           # 句首大写
        out = out[0].upper() + out[1:]
    return out

_CLAUSE_RE = re.compile(r"(?<=[,，、;；:：])\s*|(?<=[.!?。！？])\s*")
_EN_TAIL = ("and", "but", "or", "because", "so", "that", "which", "with", "of", "the", "a", "an")
_ZH_TAIL = ("，", "、", "的", "和", "跟", "因为", "所以", "而且", "但是")


def _clauses(text: str) -> list[str]:
    """按标点切成小句，保留标点。"""
    out = [c.strip() for c in _CLAUSE_RE.split(text) if c and c.strip()]
    return out or [text.strip()]


def _fit_clauses(text: str, lang: str, budget: int) -> str:
    """在"不切断关键词"的前提下复述尽可能多。

    做法是整句整句地拿，直到超出预算就停手；绝不会从词/字的中间截断，
    所以不会出现「型号W…」「I found it right…」这种断在半截的样子。
    第一句本身超预算时也整句保留——完整比短更重要。
    """
    clauses = _clauses(text)
    picked: list[str] = []
    for c in clauses:
        candidate = "".join(picked) + c if lang == "zh" else " ".join(picked + [c])
        if picked and (len(candidate) > budget if lang == "zh" else len(candidate.split()) > budget):
            break
        picked.append(c)
        if lang != "zh" and len(" ".join(picked).split()) >= budget:
            break
        if lang == "zh" and len("".join(picked)) >= budget:
            break
    out = "".join(picked) if lang == "zh" else " ".join(picked)
    # 去掉句末的连接词，避免"……而且"这种悬空结尾
    if lang == "zh":
        for t in _ZH_TAIL:
            while out.endswith(t):
                out = out[: -len(t)]
    else:
        words = out.split()
        while words and words[-1].lower().strip(",.") in _EN_TAIL:
            words.pop()
        out = " ".join(words)
    return out.strip(" ,.!?;，。！？；：、")


_EN_DANGLING = {"my", "your", "our", "his", "her", "its", "their", "the", "a", "an",
                "this", "that", "these", "those", "in", "on", "at", "for", "from", "by",
                "to", "of", "and", "but", "or", "with", "is", "are", "was", "were", "do",
                "does", "did", "will", "would", "can", "could", "have", "has", "had", "not"}
_EN_STOP = {"i", "you", "we", "it", "is", "are", "was", "were", "the", "a", "an", "and",
            "but", "or", "to", "of", "in", "on", "at", "for", "that", "this", "my", "your",
            "do", "does", "not", "be", "so", "if", "about"}
_ZH_DANGLING = ("的", "和", "跟", "因为", "所以", "而且", "但是", "我", "你", "您", "是")


def _strip_tail(text: str, lang: str) -> str:
    """去掉句末悬空的虚词：「with my.」→「with」。"""
    if lang == "zh":
        s, changed = text, True
        while changed and len(s) > 4:
            changed = False
            for w in _ZH_DANGLING:
                if s.endswith(w):
                    s, changed = s[:-len(w)], True
        return s
    words = text.split()
    while words and words[-1].lower().strip(",.;:!?") in _EN_DANGLING:
        words.pop()
    return " ".join(words)


def _content_score(text: str, lang: str) -> int:
    if lang == "zh":
        return len([c for c in text if c not in "，。？！、；： "])
    return sum(1 for w in (text or "").lower().split()
               if w.strip(",.;:!?") not in _EN_STOP)


def _informative(pick: str, sentences: list[str], lang: str, budget: int):
    """选信息量最大的那一段：当前这句太短就换句中更有内容的小句。

    流式识别会把一句话切成几块，拼回来常有「with my.」「Good,」这种半截小句，
    直接复述会得到「Good?」——这里改成挑内容最多的小句，太短就返回 None。
    """
    cand = _strip_tail(pick, lang)
    best, best_score = cand, _content_score(cand, lang)
    if best_score >= (5 if lang == "zh" else 3):
        return best
    for s in sentences:
        for c in _clauses(to_second_person(s, lang)):
            c = _strip_tail(c.strip(" ,.!?;，。！？；：、"), lang)
            words = len(c.replace(" ", "")) if lang == "zh" else len(c.split())
            if words > budget:
                continue
            score = _content_score(c, lang)
            if score > best_score:
                best, best_score = c, score
    return best if best_score >= (5 if lang == "zh" else 2) else None


def pick_short_template(lang: str, seed: str) -> str:
    options = SHORT_TEMPLATES.get(lang) or SHORT_TEMPLATES["en"]
    case_part, _, round_part = seed.partition("-r")
    try:
        n = int(round_part)
    except ValueError:
        n = 0
    h = int(hashlib.sha256(case_part.encode("utf-8")).hexdigest()[:8], 16)
    return options[(h + max(n - 1, 0)) % len(options)]


def echo_of(asr_text: str, lang: str, max_words: int = 18, seed: str = "",
            budget: int | None = None, short: bool = False) -> str:
    """复述确认：尽量完整地复述用户这句话，按小句边界停，不从中间截断。

    budget 是复述部分的预算（中文按字数、英文按词数）。不给就用默认值，
    给的话会被调用方用来压短开场白——开场白太长会把实质回答推后。
    """
    text = (asr_text or "").strip()
    sentences = [p.strip() for p in re.split(r"(?<=[.!?。！？])\s*", text) if p.strip()]
    pick = sentences[0] if sentences else text
    lower = pick.lower()
    for lead in ("hi, ", "hello, ", "hey, ", "um, ", "so, ", "i am ", "i'm ", "this is "):
        if lower.startswith(lead):
            pick = pick[len(lead):]
            break
    if pick and pick[0].islower():
        pick = pick[0].upper() + pick[1:]
    pick = to_second_person(pick, lang)

    # 中文按字数、英文按词数给预算；整句拿，不切词
    if budget is None:
        budget = 26 if lang == "zh" else 18
    pick = _fit_clauses(pick, lang, budget)
    if short:
        pick = _informative(pick, sentences, lang, budget)
        if not pick:                       # 复述不出有内容的一句，就退回一句通用确认
            return "Let me check that for you." if lang != "zh" else "我查一下，好吗？"
    if not pick:
        pick = sentences[0] if sentences else text

    tpl = (pick_short_template(lang, seed or pick) if short
           else pick_template(lang, seed or pick))
    prefix = tpl.split("{echo}")[0]
    mid_sentence = bool(prefix) and not prefix.rstrip().endswith(".")
    if mid_sentence and pick[:1].isupper() and pick.split()[0] not in ("I", "I'm"):
        pick = pick[0].lower() + pick[1:]
    for lead in ("好的，", "好的,", "好，", "嗯，", "是的，", "对，"):
        if pick.startswith(lead):
            pick = pick[len(lead):]
            break
    return tpl.format(echo=pick.strip(" ,.!?;，。！？；：、"))
