"""三个 AI 模块（ai_asr / ai_llm / ai_tts）共用的底座。

只做四件事：读配置、拿密钥、发请求、量时间。所有耗时一律是**毫秒**。

配置只走环境变量，密钥不进仓库：

    <X>_PROVIDER   选供应商（X = ASR / LLM / TTS）
    <X>_MODEL      覆盖默认模型
    <X>_BASE_URL   覆盖默认地址
    <X>_API_KEY    通用密钥；没设时按供应商回落各自的专用变量

本机遗留的 ~/.dsh/.credentials.yaml 只在**环境变量都没配**时作为只读回落，
这样不设任何环境变量，原来的「实时生成」照旧能用。
"""

from __future__ import annotations

import json
import os
import re
import struct
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable, Iterable, Iterator

CRED_PATHS = [os.path.expanduser("~/.dsh/.credentials.yaml")]

# /models 界面存下来的选择：config/models.local.json（已进 .gitignore，密钥不进仓库）
LOCAL_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config", "models.local.json")

_FIELD_ENV = {"provider": "PROVIDER", "model": "MODEL", "base_url": "BASE_URL",
              "api_key": "API_KEY", "voice": "VOICE"}


def apply_local_config(path: str = LOCAL_CONFIG_PATH) -> dict:
    """把界面存的选择写进环境变量；界面存的值优先于环境变量。

    只认 ASR / LLM / TTS 三类和五个字段。空值表示"用回默认"，会把对应变量删掉。
    三个模块每次调用都实时读环境变量，所以这里一写完就立刻生效。
    """
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(cfg, dict):
        return {}
    for kind, vals in cfg.items():
        k = str(kind).upper()
        if k not in ("ASR", "LLM", "TTS") or not isinstance(vals, dict):
            continue
        for field, suffix in _FIELD_ENV.items():
            if field not in vals:
                continue
            name = f"{k}_{suffix}"
            v = vals.get(field)
            v = v.strip() if isinstance(v, str) else ""
            if v:
                os.environ[name] = v
            else:
                os.environ.pop(name, None)
    return cfg


apply_local_config()


# ------------------------------------------------------------------ 配置与密钥

def env(name: str, default: str = "") -> str:
    """读环境变量；空串和纯空白都当成没设。"""
    v = os.environ.get(name)
    return v.strip() if isinstance(v, str) and v.strip() else default


def credential(*names: str) -> str:
    """按顺序找密钥：先环境变量，再本机凭据文件；都没有就报错。"""
    for n in names:
        v = env(n)
        if v:
            return v
    for path in CRED_PATHS:
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for line in lines:
            for n in names:
                m = re.search(rf"(?:^|\s){re.escape(n)}\s*:\s*(.+)$", line)
                if m:
                    v = m.group(1).strip().strip('"').strip("'")
                    if v:
                        return v
    raise RuntimeError("缺少密钥：" + " / ".join(names) + "（设成环境变量即可）")


def pick(value: str, allowed: Iterable[str], what: str) -> str:
    """供应商名必须落在白名单里，写错了要立刻说清楚，而不是静默回落到默认。"""
    v = (value or "").strip().lower()
    if v not in allowed:
        raise RuntimeError(f"{what} 不认识：{value!r}，可选 {' / '.join(allowed)}")
    return v


# ------------------------------------------------------------------ 时间

def now() -> float:
    return time.perf_counter()


def ms_since(t0: float) -> int:
    """从 t0 到现在的毫秒数。"""
    return int((time.perf_counter() - t0) * 1000)


def sec_to_ms(value: Any) -> int:
    """供应商给的是秒就换算成毫秒；拿不到返回 0。"""
    try:
        return int(round(float(value) * 1000))
    except (TypeError, ValueError):
        return 0


# ------------------------------------------------------------------ HTTP

def describe(e: BaseException) -> str:
    """把异常压成一行，HTTP 错误带上响应体前 200 字。"""
    if isinstance(e, urllib.error.HTTPError):
        try:
            body = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            body = ""
        return f"HTTP {e.code}: {body}"
    return f"{type(e).__name__}: {e}"


def post_json(urls: str | list[str], payload: dict, headers: dict,
              timeout: int = 90) -> dict:
    """POST JSON，按顺序试每个地址，全部失败才抛错。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last = ""
    for url in (urls if isinstance(urls, (list, tuple)) else [urls]):
        req = urllib.request.Request(url, data=body, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001 - 逐个地址重试
            last = describe(e)
    raise RuntimeError(f"POST {urls} 失败：{last}")


def multipart_body(fields: dict[str, str], file_field: str, filename: str,
                   ctype: str, blob: bytes,
                   boundary: str | None = None) -> tuple[bytes, str]:
    """手搓 multipart/form-data（纯标准库，不引 requests）。"""
    boundary = boundary or ("----mcode" + uuid.uuid4().hex)
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; "
                      f"name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; "
                  f"name=\"{file_field}\"; filename=\"{filename}\"\r\n"
                  f"Content-Type: {ctype}\r\n\r\n".encode("utf-8"))
    chunks.append(blob)
    chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), boundary


def try_urls(urls: list[str], fn: Callable[[str], Any]) -> Any:
    """按顺序试每个地址（例如国内/海外两个域名），全部失败才抛错。"""
    last: BaseException | None = None
    for url in urls:
        try:
            return fn(url)
        except Exception as e:  # noqa: BLE001 - 逐个地址重试
            last = e
    raise last if last else RuntimeError("没有可用地址")


# ------------------------------------------------------------------ 流式

def sse_events(resp: Any) -> Iterator[dict]:
    """从 SSE 响应里逐条吐 JSON；非 data: 行、[DONE]、坏 JSON 一律跳过。"""
    for raw in resp:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            yield json.loads(data)
        except json.JSONDecodeError:
            continue


def stream_chat(url: str, payload: dict, headers: dict,
                timeout: int = 120, on_delta=None) -> dict[str, Any]:
    """流式对话，测「首字延迟」和「总耗时」，返回 {text, ttft_ms, total_ms}。

    OpenAI 兼容协议和 MiniMax 的 chatcompletion_v2 走同一个循环：
    只认 choices[0].delta.content，思考过程（reasoning_content）不算首字。
    """
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    t0 = now()
    ttft: int | None = None
    parts: list[str] = []
    last = ""
    seen = 0
    tail = b""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                seen += 1
                tail = raw
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    if line and len(last) < 200:
                        last = (last + " " + line)[:200].strip()
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    j = json.loads(data)
                except json.JSONDecodeError:
                    continue
                br = j.get("base_resp") or {}
                if br.get("status_code") not in (None, 0):
                    last = f"status={br.get('status_code')} {br.get('status_msg')}"
                    break
                ch = (j.get("choices") or [{}])[0]
                delta = (ch.get("delta") or {}).get("content") or ""
                if delta:
                    if ttft is None:
                        ttft = ms_since(t0)
                    parts.append(delta)
                    if on_delta is not None:
                        try:
                            on_delta("".join(parts), ms_since(t0))
                        except Exception:      # 回调出错不能打断生成
                            pass
        if not parts and tail:
            # 有时返回的是一整个 JSON（不是 SSE），错误信息在里面
            try:
                j = json.loads(tail)
                br = j.get("base_resp") or {}
                if br.get("status_code"):
                    last = f"status={br.get('status_code')} {br.get('status_msg')}"
            except Exception:  # noqa: BLE001 - 兜底解析，失败就算了
                pass
        if parts:
            return {"text": "".join(parts).strip(), "ttft_ms": ttft or 0,
                    "total_ms": ms_since(t0)}
    except Exception as e:  # noqa: BLE001 - 统一成一行报错
        last = describe(e)
    raise RuntimeError(f"{last} | 读到 {seen} 行，收到 {len(parts)} 段内容")


# ------------------------------------------------------------------ 音频时长

_BR_V1L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_BR_V2L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def mp3_ms(data: bytes) -> int:
    """粗算 mp3 时长（按帧头），用于识别"重复下发"的整段音频。"""
    off = 0
    if data[:3] == b"ID3":
        off = 10 + (((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14) |
                    ((data[8] & 0x7F) << 7) | (data[9] & 0x7F))
    total, n = 0.0, 0
    while off + 4 <= len(data) and n < 200000:
        if data[off] != 0xFF or (data[off + 1] & 0xE0) != 0xE0:
            off += 1
            continue
        b1, b2 = data[off + 1], data[off + 2]
        ver, layer = (b1 >> 3) & 3, (b1 >> 1) & 3
        br_i, sr_i, pad = (b2 >> 4) & 0xF, (b2 >> 2) & 3, (b2 >> 1) & 1
        if layer != 1 or br_i in (0, 15) or sr_i == 3:
            off += 1
            continue
        br = (_BR_V1L3 if ver == 3 else _BR_V2L3)[br_i] * 1000
        sr = _SR[ver][sr_i]
        samples, flen = (1152, int(144 * br / sr) + pad) if ver == 3 else (576, int(72 * br / sr) + pad)
        total += samples / sr * 1000
        off += flen
        n += 1
    return int(total)


def wav_ms(path: str) -> int:
    """从 WAV 头算时长（毫秒）。

    录音工具常把 RIFF/data 的长度写成 0xFFFFFFFF（边录边写），这时按实际字节数算。
    """
    with open(path, "rb") as f:
        blob = f.read()
    if blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
        return 0
    pos, byte_rate = 12, 0
    while pos + 8 <= len(blob):
        cid = blob[pos:pos + 4]
        size = struct.unpack("<I", blob[pos + 4:pos + 8])[0]
        if cid == b"fmt ":
            byte_rate = struct.unpack("<I", blob[pos + 16:pos + 20])[0]
        elif cid == b"data":
            real = min(size, len(blob) - (pos + 8))
            return int(real * 1000 / byte_rate) if byte_rate else 0
        pos += 8 + size + (size & 1)
    return 0


def audio_ms(path: str) -> int:
    """本地量音频时长（毫秒）：wav 读头，mp3 扫帧头。"""
    with open(path, "rb") as f:
        head = f.read(12)
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return wav_ms(path)
    with open(path, "rb") as f:
        return mp3_ms(f.read())
