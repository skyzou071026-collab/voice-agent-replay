"""语音合成（TTS）：一个模块内置多家供应商，换一家只改环境变量。

    TTS_PROVIDER   minimax（默认）| openai | sapi
    TTS_MODEL      覆盖默认模型
    TTS_BASE_URL   覆盖默认地址（openai 改它就能接任何兼容协议的服务商）
    TTS_API_KEY    通用密钥；没设时按供应商回落 MINIMAX_API_KEY / OPENAI_API_KEY
    TTS_VOICE      覆盖音色（openai 的音色名和 MiniMax 完全不同，换供应商时必填）

旧开关 TTS_BACKEND=sapi 仍然有效，等价于 TTS_PROVIDER=sapi。

统一返回 {"mp3": 音频字节, "first_ms": 首包延迟, "total_ms": 总耗时}，单位都是毫秒。

    minimax  POST {base}/v1/t2a_v2   model=speech-02-turbo   流式，测首包
    openai   POST {base}/audio/speech                        非流式，测首字节
    sapi     本机 Windows SAPI，不联网（配额用尽时兜底）
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import urllib.request
from typing import Any

from agent.ai_common import (credential, describe, env, mp3_ms, ms_since, now,
                             pick, try_urls)

__all__ = ["PROVIDERS", "provider", "model", "tts", "mp3_ms"]

PROVIDERS = ("minimax", "openai", "sapi")

_BASES = {
    "minimax": ["https://api.minimax.chat", "https://api.minimaxi.com"],
    "openai": ["https://api.openai.com/v1"],
    "sapi": [],
}
_MODELS = {"minimax": "speech-02-turbo", "openai": "tts-1", "sapi": "sapi"}
_KEYS = {
    "minimax": ("TTS_API_KEY", "MINIMAX_API_KEY"),
    "openai": ("TTS_API_KEY", "OPENAI_API_KEY"),
    "sapi": (),
}


def provider() -> str:
    """选供应商；TTS_BACKEND 是旧开关，保留是为了不打断已有的用法。"""
    return pick(env("TTS_PROVIDER") or env("TTS_BACKEND", "minimax"),
                PROVIDERS, "TTS_PROVIDER")


def model() -> str:
    """当前供应商实际用的模型名。"""
    return env("TTS_MODEL", _MODELS[provider()])


def _bases(name: str) -> list[str]:
    override = env("TTS_BASE_URL")
    return [override] if override else list(_BASES[name])


def _minimax(text: str, voice_id: str, speed: float) -> dict[str, Any]:
    """流式合成，测首包延迟。

    ⚠️ MiniMax 的流式 TTS 会把音频发两遍：先是增量片段，最后再发一份完整文件。
    直接把所有 data.audio 拼起来，得到的文件就是"同一句话念两遍"——这是实测出来的坑。
    这里用「最后一块单独解码的时长 ≈ 前面拼起来的时长」来判定它是重复，丢掉它。
    """
    key = credential(*_KEYS["minimax"])
    payload = {
        "model": model(),
        "text": text,
        "stream": True,
        "voice_setting": {"voice_id": voice_id, "speed": speed, "vol": 1.0, "pitch": 0},
        "audio_setting": {"sample_rate": 32000, "bitrate": 32000, "format": "mp3", "channel": 1},
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last = ""

    def call(base: str) -> dict[str, Any]:
        nonlocal last
        url = base.rstrip("/") + "/v1/t2a_v2"
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        })
        t0 = now()
        first_ms: int | None = None
        parts: list[bytes] = []
        tail = b""
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                for raw in r:
                    tail = raw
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
                    a = (j.get("data") or {}).get("audio")
                    br = j.get("base_resp") or {}
                    if br.get("status_code") not in (None, 0):
                        last = f"status={br.get('status_code')} {br.get('status_msg')}"
                    if a:
                        if first_ms is None:
                            first_ms = ms_since(t0)
                        parts.append(bytes.fromhex(a))
            if not parts and tail:
                # 有时返回的是一整个 JSON（不是 SSE），错误信息在里面
                try:
                    j = json.loads(tail)
                    br = j.get("base_resp") or {}
                    if br.get("status_code"):
                        last = f"status={br.get('status_code')} {br.get('status_msg')}"
                except Exception:  # noqa: BLE001 - 兜底解析，失败就算了
                    pass
        except Exception as e:  # noqa: BLE001 - 两个域名逐个试
            last = describe(e)
            raise
        if not parts:
            raise RuntimeError(last or "没有收到音频")
        audio = parts[-1] if len(parts) == 1 else b"".join(parts)
        if len(parts) >= 2:
            head, tail_audio = b"".join(parts[:-1]), parts[-1]
            head_ms, tail_ms = mp3_ms(head), mp3_ms(tail_audio)
            # 最后一块和前面拼起来的时长一样长 → 它是完整文件的重复，丢掉
            if head_ms and tail_ms and abs(tail_ms - head_ms) <= max(80, 0.12 * head_ms):
                audio = head
        return {"mp3": audio, "first_ms": first_ms or 0, "total_ms": ms_since(t0)}

    try:
        return try_urls(_bases("minimax"), call)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"TTS 失败（minimax）：{last or describe(e)}") from None


def _openai(text: str, voice_id: str, speed: float) -> dict[str, Any]:
    """OpenAI 兼容协议：一次返回整段音频，首字节时间当作首包延迟。"""
    key = credential(*_KEYS["openai"])
    payload = {
        "model": model(),
        "input": text,
        "voice": env("TTS_VOICE") or voice_id,
        "speed": speed,
        "response_format": "mp3",
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    url = _bases("openai")[0].rstrip("/") + "/audio/speech"
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    })
    t0 = now()
    first_ms: int | None = None
    chunks: list[bytes] = []
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            while True:
                blob = r.read(65536)
                if not blob:
                    break
                if first_ms is None:
                    first_ms = ms_since(t0)
                chunks.append(blob)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"TTS 失败（openai）：{describe(e)}") from None
    audio = b"".join(chunks)
    if not audio:
        raise RuntimeError("TTS 失败（openai）：返回空音频")
    return {"mp3": audio, "first_ms": first_ms or 0, "total_ms": ms_since(t0)}


def _sapi(text: str, voice_id: str, speed: float) -> dict[str, Any]:
    """本机 Windows SAPI：不联网，声音机械但能听。"""
    from agent import tts_local
    out = os.path.join(tempfile.gettempdir(), "sapi_tts.mp3")
    ms = tts_local.synth_mp3(
        text, "zh" if re.search(r"[\u4e00-\u9fff]", text) else "en", out)
    with open(out, "rb") as f:
        return {"mp3": f.read(), "first_ms": 0, "total_ms": ms}


_HANDLERS = {"minimax": _minimax, "openai": _openai, "sapi": _sapi}


def tts(text: str, voice_id: str, speed: float = 1.0) -> dict[str, Any]:
    """合成一句话，返回 {mp3, first_ms, total_ms}。"""
    return _HANDLERS[provider()](text, voice_id, speed)
