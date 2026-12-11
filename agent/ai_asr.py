"""语音识别（ASR）：一个模块内置多家供应商，换一家只改环境变量。

    ASR_PROVIDER   minimax（默认）| openai | azure
    ASR_MODEL      覆盖默认模型
    ASR_BASE_URL   覆盖默认地址（openai 换服务商、azure 填资源地址）
    ASR_API_KEY    通用密钥；没设时按供应商回落
                   MINIMAX_API_KEY / OPENAI_API_KEY / AZURE_API_KEY

统一返回 {"text": 识别文本, "ms": 识别耗时, "dur_ms": 音频时长}，单位全是毫秒。

    minimax  POST {base}/v1/speech_to_text            multipart，model=asr-1.0
    openai   POST {base}/audio/transcriptions         OpenAI 兼容协议，
                                                      改 ASR_BASE_URL 即可接别的服务商
    azure    POST {base}/openai/deployments/{model}/audio/transcriptions
                                                      Azure OpenAI，地址与部署名必填
"""

from __future__ import annotations

import json
import mimetypes
import os
import urllib.request
from typing import Any

from agent.ai_common import (audio_ms, credential, describe, env, ms_since,
                             multipart_body, now, pick, sec_to_ms, try_urls)

PROVIDERS = ("minimax", "openai", "azure")

_BASES = {
    "minimax": ["https://api.minimax.chat", "https://api.minimaxi.com"],
    "openai": ["https://api.openai.com/v1"],
    "azure": [],
}
_MODELS = {"minimax": "asr-1.0", "openai": "whisper-1", "azure": "whisper"}
_KEYS = {
    "minimax": ("ASR_API_KEY", "MINIMAX_API_KEY"),
    "openai": ("ASR_API_KEY", "OPENAI_API_KEY"),
    "azure": ("ASR_API_KEY", "AZURE_API_KEY"),
}


def provider() -> str:
    return pick(env("ASR_PROVIDER", "minimax"), PROVIDERS, "ASR_PROVIDER")


def model() -> str:
    """当前供应商实际用的模型名。"""
    return env("ASR_MODEL", _MODELS[provider()])


def _bases(name: str) -> list[str]:
    override = env("ASR_BASE_URL")
    return [override] if override else list(_BASES[name])


def _upload(url: str, body: bytes, boundary: str, headers: dict) -> dict:
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}", **headers})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def _minimax(path: str) -> tuple[str, int]:
    key = credential(*_KEYS["minimax"])
    with open(path, "rb") as f:
        blob = f.read()
    body, boundary = multipart_body(
        {"model": model()}, "file", os.path.basename(path),
        mimetypes.guess_type(path)[0] or "application/octet-stream", blob)
    last = ""

    def call(base: str) -> dict:
        nonlocal last
        try:
            return _upload(base.rstrip("/") + "/v1/speech_to_text", body, boundary,
                            {"Authorization": f"Bearer {key}"})
        except Exception as e:  # noqa: BLE001 - 两个域名逐个试
            last = describe(e)
            raise

    try:
        data = try_urls(_bases("minimax"), call)
    except Exception:
        raise RuntimeError(f"ASR 失败（minimax）：{last}") from None
    return (data.get("text") or ""), sec_to_ms(data.get("duration"))


def _openai(path: str) -> tuple[str, int]:
    key = credential(*_KEYS["openai"])
    with open(path, "rb") as f:
        blob = f.read()
    body, boundary = multipart_body(
        {"model": model(), "response_format": "json"}, "file", os.path.basename(path),
        mimetypes.guess_type(path)[0] or "application/octet-stream", blob)
    url = _bases("openai")[0].rstrip("/") + "/audio/transcriptions"
    try:
        data = _upload(url, body, boundary, {"Authorization": f"Bearer {key}"})
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"ASR 失败（openai）：{describe(e)}") from None
    return (data.get("text") or ""), sec_to_ms(data.get("duration"))


def _azure(path: str) -> tuple[str, int]:
    endpoint = env("ASR_BASE_URL")
    if not endpoint:
        raise RuntimeError("ASR_PROVIDER=azure 需要 ASR_BASE_URL"
                           "（形如 https://xxx.openai.azure.com）")
    key = credential(*_KEYS["azure"])
    with open(path, "rb") as f:
        blob = f.read()
    body, boundary = multipart_body(
        {"response_format": "json"}, "file", os.path.basename(path),
        mimetypes.guess_type(path)[0] or "application/octet-stream", blob)
    api_ver = env("ASR_API_VERSION", "2024-06-01")
    url = (f"{endpoint.rstrip('/')}/openai/deployments/{model()}"
           f"/audio/transcriptions?api-version={api_ver}")
    try:
        data = _upload(url, body, boundary, {"api-key": key})
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"ASR 失败（azure）：{describe(e)}") from None
    return (data.get("text") or ""), sec_to_ms(data.get("duration"))


_HANDLERS = {"minimax": _minimax, "openai": _openai, "azure": _azure}


def asr(path: str) -> dict[str, Any]:
    """把一段音频转写成文本，返回 {text, ms, dur_ms}。

    ms      这次识别本身花了多久（实测）
    dur_ms  这段音频有多长：供应商给了就用，没给就在本地量
    """
    name = provider()
    t0 = now()
    text, dur_ms = _HANDLERS[name](path)
    return {"text": text.strip(), "ms": ms_since(t0),
            "dur_ms": dur_ms or audio_ms(path)}
