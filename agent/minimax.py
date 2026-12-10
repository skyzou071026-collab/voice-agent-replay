"""MiniMax 三个接口的薄客户端：语音识别、对话、语音合成。

全部是标准库实现，并且**每个调用都返回真实耗时**——这套耗时就是页面上
「用户说完 → 客服开口」的原始数据，不再有任何模型估算。

    ASR   POST /v1/speech_to_text          model=asr-1.0        multipart 上传音频
    LLM   POST /v1/text/chatcompletion_v2  model=MiniMax-M4     流式，测首字延迟
    TTS   POST /v1/t2a_v2                  model=speech-02-turbo 流式，测首包延迟
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

CRED_PATHS = [os.path.expanduser("~/.dsh/.credentials.yaml")]
BASES = ["https://api.minimax.chat", "https://api.minimaxi.com"]

ASR_MODEL = "asr-1.0"
LLM_MODEL = "MiniMax-M4"
TTS_MODEL = "speech-02-turbo"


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


_K = None


def api_key() -> str:
    global _K
    if _K is None:
        _K = _credential("MINIMAX_API_KEY")
    return _K


def _post_json(path: str, payload: dict, timeout: int = 90) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last = ""
    for base in BASES:
        req = urllib.request.Request(base + path, data=body, method="POST", headers={
            "Authorization": f"Bearer {api_key()}",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
    raise RuntimeError(f"{path} 失败：{last}")


# ---------------------------------------------------------------- ASR

def asr(path: str) -> dict[str, Any]:
    """把一段音频转写成文本，返回 {text, dur_s, ms}。"""
    boundary = "----dsh" + uuid.uuid4().hex
    fn = os.path.basename(path)
    ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
    chunks: list[bytes] = []
    chunks.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{ASR_MODEL}\r\n".encode())
    chunks.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fn}\"\r\n"
        f"Content-Type: {ctype}\r\n\r\n".encode())
    chunks.append(open(path, "rb").read())
    chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    body = b"".join(chunks)

    last = ""
    for base in BASES:
        req = urllib.request.Request(base + "/v1/speech_to_text", data=body, method="POST", headers={
            "Authorization": f"Bearer {api_key()}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        })
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read().decode("utf-8"))
            ms = int((time.perf_counter() - t0) * 1000)
            return {"text": (data.get("text") or "").strip(),
                    "dur_s": data.get("duration"), "ms": ms}
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
    raise RuntimeError(f"ASR 失败：{last}")


# ---------------------------------------------------------------- LLM

def chat(system: str, messages: list[dict], max_tokens: int = 1500,
         temperature: float = 0.3, reasoning_effort: str = "minimal") -> dict[str, Any]:
    """流式对话，测「首字延迟」和「总耗时」。

    MiniMax-M4 是推理模型，会先吐 reasoning_content。两个坑都踩过：
    1) max_tokens 同时覆盖思考，给少了会出现「只有思考、没有内容」；
    2) 思考本身占掉首字延迟（实测不加限制 3.6s，minimal 约 2.1s）。
    所以默认把推理压到 minimal，并把预算给足，失败再重试一次。
    """
    payload = {
        "model": LLM_MODEL,
        "messages": [{"role": "system", "content": system}] + messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last = ""
    for base in BASES:
        req = urllib.request.Request(base + "/v1/text/chatcompletion_v2", data=body,
                                     method="POST", headers={
                                         "Authorization": f"Bearer {api_key()}",
                                         "Content-Type": "application/json",
                                         "Accept": "text/event-stream",
                                     })
        t0 = time.perf_counter()
        ttft = None
        seen = 0
        parts: list[str] = []
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                for raw in r:
                    seen += 1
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
                    if j.get("base_resp", {}).get("status_code") not in (None, 0):
                        last = str(j.get("base_resp"))
                        break
                    ch = (j.get("choices") or [{}])[0]
                    # M4 会先吐 reasoning_content（思考过程），只认 content；
                    # 且 max_tokens 同时覆盖思考，给少了会出现"只有思考、没有内容"。
                    delta = (ch.get("delta") or {}).get("content") or ""
                    if delta:
                        if ttft is None:
                            ttft = int((time.perf_counter() - t0) * 1000)
                        parts.append(delta)
            if not parts:
                # 有时返回的是一整个 JSON（不是 SSE），错误信息在里面
                try:
                    j = json.loads(raw)
                    br = j.get("base_resp") or {}
                    if br.get("status_code"):
                        last = f"status={br.get('status_code')} {br.get('status_msg')}"
                except Exception:
                    pass
            if parts:
                return {"text": "".join(parts).strip(),
                        "ttft_ms": ttft or 0,
                        "total_ms": int((time.perf_counter() - t0) * 1000)}
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
    raise RuntimeError(f"LLM 失败：{last} | 读到 {seen} 行，收到 {len(parts)} 段内容")


# ---------------------------------------------------------------- TTS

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


def tts(text: str, voice_id: str, speed: float = 1.0) -> dict[str, Any]:
    """合成一句话，返回 {mp3, first_ms, total_ms}。first_ms 是首包延迟。

    ⚠️ MiniMax 的流式 TTS 会把音频发两遍：先是增量片段，最后再发一份完整文件。
    直接把所有 data.audio 拼起来，得到的文件就是"同一句话念两遍"——这是实测出来的坑。
    这里用「最后一块单独解码的时长 ≈ 前面拼起来的时长」来判定它是重复，丢掉它。
    """
    # 本机语音兜底：MiniMax 配额用尽时用 TTS_BACKEND=sapi 临时出音频
    if os.environ.get("TTS_BACKEND", "").lower() == "sapi":
        from agent import tts_local
        import tempfile as _tf
        out = os.path.join(_tf.gettempdir(), "sapi_tts.mp3")
        ms = tts_local.synth_mp3(
            text, "zh" if re.search(r"[\u4e00-\u9fff]", text) else "en", out)
        with open(out, "rb") as f:
            return {"mp3": f.read(), "first_ms": 0, "total_ms": ms}

    payload = {
        "model": TTS_MODEL,
        "text": text,
        "stream": True,
        "voice_setting": {"voice_id": voice_id, "speed": speed, "vol": 1.0, "pitch": 0},
        "audio_setting": {"sample_rate": 32000, "bitrate": 32000, "format": "mp3", "channel": 1},
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last = ""
    for base in BASES:
        req = urllib.request.Request(base + "/v1/t2a_v2", data=body, method="POST", headers={
            "Authorization": f"Bearer {api_key()}",
            "Content-Type": "application/json",
        })
        t0 = time.perf_counter()
        first_ms = None
        parts: list[bytes] = []
        try:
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
                    a = (j.get("data") or {}).get("audio")
                    br = j.get("base_resp") or {}
                    if br.get("status_code") not in (None, 0):
                        last = f"status={br.get('status_code')} {br.get('status_msg')}"
                    if a:
                        if first_ms is None:
                            first_ms = int((time.perf_counter() - t0) * 1000)
                        parts.append(bytes.fromhex(a))
            if not parts:
                # 有时返回的是一整个 JSON（不是 SSE），错误信息在里面
                try:
                    j = json.loads(raw)
                    br = j.get("base_resp") or {}
                    if br.get("status_code"):
                        last = f"status={br.get('status_code')} {br.get('status_msg')}"
                except Exception:
                    pass
            if parts:
                audio = parts[-1] if len(parts) == 1 else b"".join(parts)
                if len(parts) >= 2:
                    head, tail = b"".join(parts[:-1]), parts[-1]
                    head_ms, tail_ms = mp3_ms(head), mp3_ms(tail)
                    # 最后一块和前面拼起来的时长一样长 → 它是完整文件的重复，丢掉
                    if head_ms and tail_ms and abs(tail_ms - head_ms) <= max(80, 0.12 * head_ms):
                        audio = head
                return {"mp3": audio, "first_ms": first_ms or 0,
                        "total_ms": int((time.perf_counter() - t0) * 1000)}
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
    raise RuntimeError(f"TTS 失败：{last}")


# ---------------------------------------------------------------- 工具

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


def is_ack_only(sentence: str) -> bool:
    """是不是纯确认语（没有数字、没有问号、很短）——用来区分 T1 和 T2。"""
    s = sentence.strip()
    if "?" in s or "？" in s:
        return False
    if re.search(r"\d", s):
        return False
    return len(s.split()) <= 10 if re.search(r"[A-Za-z]", s) else len(s) <= 16





