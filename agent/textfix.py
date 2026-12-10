"""回复文本的二次清理：自称与称呼。

模型会犯两类毛病，靠提示词约束不住（实测仍会出现）：
1. 用「我」以个人身份说话——电话客服代表公司，应该说「我们」；
2. 从「我姓王」猜出「王女士」——用户没说过性别，不能猜。

所以除了提示词里写清楚，这里再做一遍确定性清理，保证出口的话干净。
"""

from __future__ import annotations

import re

#: 个人自称 → 公司自称（只替换明确的第一人称单数用法，别把"我们"弄成"我们们"）
_SELF = [
    ("我为您", "我们为您"), ("我帮您", "我们帮您"), ("我给您", "我们给您"),
    ("我为您", "我们为您"), ("我这就", "我们这就"), ("我马上", "我们马上"),
    ("我先", "我们先"), ("我会", "我们会"), ("我已经", "我们已经"),
    ("我给", "我们给"), ("我安排", "我们安排"), ("我登记", "我们登记"),
]

#: 性别称呼：中文连前面的姓氏一起去掉（"王女士，"→""），英文保留姓名只去掉称谓
_ZH_HONORIFIC = re.compile(r"[\u4e00-\u9fff]{1,3}(先生|女士|小姐|太太|夫人|帅哥|美女)[，,、]?\s*")
_EN_HONORIFIC = re.compile(r"\b(Mr|Mrs|Ms|Miss|Sir|Madam|Mister)\.?\s+([A-Z][a-zA-Z]+)")


def fix_self_reference(text: str) -> str:
    out = text
    for a, b in _SELF:
        out = out.replace(a, b)
    # 句首单独的「我」也算个人自称
    out = re.sub(r"(^|[。！？；]\s*)我(?![们])", r"\1我们", out)
    return out


def drop_honorific(text: str) -> str:
    """去掉性别称呼，保留句子通顺。

    「王女士，很抱歉…」→「很抱歉…」；「Thank you, Mr. Davis.」→「Thank you, Davis.」
    """
    out = _ZH_HONORIFIC.sub("", text)
    out = _EN_HONORIFIC.sub(r"\2", out)
    # 清掉称呼留下的一串标点/空格
    out = re.sub(r"[，,]\s*[，,]+", "，", out)
    out = re.sub(r"^[，,、\s]+", "", out)
    out = re.sub(r"[，,]\s*([。！？])", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out)
    return out.strip()


def sanitize(text: str) -> str:
    return drop_honorific(fix_self_reference(text or ""))
