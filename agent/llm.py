"""对话模型客户端：默认 DeepSeek，可切回 MiniMax-M4。

为什么默认 DeepSeek
-------------------
电话客服要的是"快开口"。MiniMax-M4 是推理模型，会先吐 reasoning_content，
实测首字 2–10 秒；DeepSeek（deepseek-chat）是直出模型，首字通常 0.5–1 秒。
语音识别与语音合成仍然用 MiniMax（asr-1.0 / speech-02-turbo），
分工是：**听说用 MiniMax，想用 DeepSeek**。

切换：环境变量 LLM_PROVIDER=minimax 即可回到 M4。

    DeepSeek  POST https://api.deepseek.com/chat/completions   model=deepseek-chat
    MiniMax   POST /v1/text/chatcompletion_v2                  model=MiniMax-M4
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from agent import minimax

CRED_PATHS = [os.path.expanduser("~/.dsh/.credentials.yaml")]
DEEPSEEK_MODEL = "deepseek-chat"


def _credential(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if v:
        return v
    for p in CRED_PATHS:
        if not os.path.exists(p):
            continue
        for line in open(p, encoding="utf-8"):
            m = re.search(rf"{name}\s*:\s*(.+)$", line)
            if m:
                return m.group(1).strip().strip('"').strip("'")
    raise RuntimeError(f"找不到 {name}")


def provider() -> str:
    return (os.environ.get("LLM_PROVIDER") or "deepseek").strip().lower()


def _deepseek(system: str, messages: list[dict], max_tokens: int,
              temperature: float) -> dict[str, Any]:
    key = _credential("DEEPSEEK_API_KEY")
    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [{"role": "system", "content": system}] + messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", data=body,
                                 method="POST", headers={
                                     "Authorization": f"Bearer {key}",
                                     "Content-Type": "application/json",
                                     "Accept": "text/event-stream",
                                 })
    t0 = time.perf_counter()
    ttft = None
    parts: list[str] = []
    with urllib.request.urlopen(req, timeout=120) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                j = json.loads(data)
            except json.JSONDecodeError:
                continue
            ch = (j.get("choices") or [{}])[0]
            delta = (ch.get("delta") or {}).get("content") or ""
            if delta:
                if ttft is None:
                    ttft = int((time.perf_counter() - t0) * 1000)
                parts.append(delta)
    return {"text": "".join(parts).strip(), "ttft_ms": ttft or 0,
            "total_ms": int((time.perf_counter() - t0) * 1000), "model": DEEPSEEK_MODEL}


def chat(system: str, messages: list[dict], max_tokens: int = 700,
         temperature: float = 0.3) -> dict[str, Any]:
    """统一入口：DeepSeek 直出，或回退到 MiniMax-M4（推理模型，慢）。"""
    if provider() == "minimax":
        r = minimax.chat(system, messages, max_tokens=max_tokens, temperature=temperature)
        return {**r, "model": minimax.LLM_MODEL}
    r = _deepseek(system, messages, max_tokens, temperature)
    return r
