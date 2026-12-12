"""对话模型（LLM）：一个模块内置多家供应商，换一家只改环境变量。

    LLM_PROVIDER   deepseek（默认）| minimax | openai
    LLM_MODEL      覆盖默认模型
    LLM_BASE_URL   覆盖默认地址（openai 改它就能接任何兼容协议的服务商）
    LLM_API_KEY    通用密钥；没设时按供应商回落
                   DEEPSEEK_API_KEY / MINIMAX_API_KEY / OPENAI_API_KEY

统一返回 {"text", "ttft_ms", "total_ms", "model"}：ttft_ms 是首字延迟，
total_ms 是整段生成耗时，单位都是毫秒。

    deepseek  POST {base}/chat/completions           model=deepseek-chat   直出，快
    minimax   POST {base}/v1/text/chatcompletion_v2 model=MiniMax-M4      推理模型，慢
    openai    POST {base}/chat/completions           OpenAI 兼容协议

为什么默认 deepseek：电话客服要的是"快开口"。MiniMax-M4 会先吐 reasoning_content，
实测首字 2–10 秒；deepseek-chat 是直出模型，首字通常 0.5–1 秒。
"""

from __future__ import annotations

import re
from typing import Any

from agent.ai_common import (credential, describe, env, pick, stream_chat,
                             try_urls)

PROVIDERS = ("deepseek", "minimax", "openai")

_BASES = {
    "deepseek": ["https://api.deepseek.com"],
    "minimax": ["https://api.minimax.chat", "https://api.minimaxi.com"],
    "openai": ["https://api.openai.com/v1"],
}
_MODELS = {"deepseek": "deepseek-chat", "minimax": "MiniMax-M4", "openai": "gpt-4o-mini"}
_KEYS = {
    "deepseek": ("LLM_API_KEY", "DEEPSEEK_API_KEY"),
    "minimax": ("LLM_API_KEY", "MINIMAX_API_KEY"),
    "openai": ("LLM_API_KEY", "OPENAI_API_KEY"),
}


def provider() -> str:
    return pick(env("LLM_PROVIDER", "deepseek"), PROVIDERS, "LLM_PROVIDER")


def model() -> str:
    """当前供应商实际用的模型名。"""
    return env("LLM_MODEL", _MODELS[provider()])


def _bases(name: str) -> list[str]:
    override = env("LLM_BASE_URL")
    return [override] if override else list(_BASES[name])


def _chat(url: str, key: str, payload: dict, on_delta=None) -> dict[str, Any]:
    return stream_chat(url, payload, {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }, on_delta=on_delta)


def _openai_like(name: str, path: str, system: str, messages: list[dict],
                 max_tokens: int, temperature: float, on_delta=None) -> dict[str, Any]:
    key = credential(*_KEYS[name])
    payload = {
        "model": model(),
        "messages": [{"role": "system", "content": system}] + messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }
    last = ""

    def call(base: str) -> dict[str, Any]:
        nonlocal last
        try:
            return _chat(base.rstrip("/") + path, key, payload, on_delta)
        except Exception as e:  # noqa: BLE001 - 逐个地址重试
            last = describe(e) if not isinstance(e, RuntimeError) else str(e)
            raise

    try:
        r = try_urls(_bases(name), call)
    except Exception:
        raise RuntimeError(f"LLM 失败（{name}）：{last}") from None
    return {**r, "model": model()}


def _minimax(system: str, messages: list[dict], max_tokens: int,
             temperature: float, reasoning_effort: str, on_delta=None) -> dict[str, Any]:
    key = credential(*_KEYS["minimax"])
    payload: dict[str, Any] = {
        "model": model(),
        "messages": [{"role": "system", "content": system}] + messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }
    # M4 是推理模型：思考本身占掉首字延迟（实测不加限制 3.6s，minimal 约 2.1s），
    # 而且 max_tokens 同时覆盖思考，给少了会出现「只有思考、没有内容」。
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    last = ""

    def call(base: str) -> dict[str, Any]:
        nonlocal last
        try:
            return _chat(base.rstrip("/") + "/v1/text/chatcompletion_v2", key, payload,
                         on_delta)
        except Exception as e:  # noqa: BLE001 - 两个域名逐个试
            last = describe(e) if not isinstance(e, RuntimeError) else str(e)
            raise

    try:
        r = try_urls(_bases("minimax"), call)
    except Exception:
        raise RuntimeError(f"LLM 失败（minimax）：{last}") from None
    return {**r, "model": model()}


def chat(system: str, messages: list[dict], max_tokens: int = 700,
         temperature: float = 0.3, reasoning_effort: str = "minimal",
         on_delta=None) -> dict[str, Any]:
    """统一入口：按 LLM_PROVIDER 派发到具体供应商。"""
    name = provider()
    if name == "minimax":
        return _minimax(system, messages, max_tokens, temperature, reasoning_effort, on_delta)
    path = "/chat/completions"
    return _openai_like(name, path, system, messages, max_tokens, temperature, on_delta)


# ------------------------------------------------------------------ 切句

_SENT_RE = re.compile(r"(?<=[.!?。！？])\s*")
#: 这些缩写里的点不是句号，先换成占位符再切
_ABBR = ("Mr.", "Mrs.", "Ms.", "Dr.", "St.", "Jr.", "vs.", "e.g.", "i.e.", "No.")


def _split_long(sentence: str, limit: int = 22) -> list[str]:
    """中文长句在逗号处再切一刀，保证每段不超过 limit 字。

    模型不一定听话（实测出现过 91 字一句），所以在切分环节兜底，
    否则时间线上一整段会是一根长条。
    """
    s = sentence.strip()
    if len(s) <= limit:
        return [s] if s else []
    pieces, buf = [], ""
    for ch in s:
        buf += ch
        if ch in "，、；," and len(buf) >= limit * 0.6:
            pieces.append(buf.strip("，、；, "))
            buf = ""
    if buf.strip():
        pieces.append(buf.strip("，、；, "))
    return [p for p in pieces if p]


def split_sentences(text: str) -> list[str]:
    """把回复切成句子；中文长句再按逗号切短，保证时间线分段正确。"""
    text = (text or "").strip()
    if not text:
        return []
    protected = text
    for i, a in enumerate(_ABBR):
        protected = protected.replace(a, a.replace(".", f"@@{i}@@"))
    parts = [p.strip() for p in _SENT_RE.split(protected) if p and p.strip()]
    out: list[str] = []
    for p in parts:
        for i, a in enumerate(_ABBR):
            p = p.replace(f"@@{i}@@", ".")
        p = p.strip()
        if not p:
            continue
        if re.search(r"[\u4e00-\u9fff]", p) and len(p) > 22:
            out.extend(_split_long(p))
        else:
            out.append(p)
    return out or [text]
