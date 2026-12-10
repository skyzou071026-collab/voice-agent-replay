"""本机语音合成兜底（Windows SAPI）。

MiniMax 配额用尽时，用它临时把音频补齐：声音是 Windows 自带的
Huihui（中文）/ Zira（英文），机械但能听，且不依赖任何网络。

只作为 `TTS_BACKEND=sapi` 或 MiniMax 报 2056 时的自动兜底，
正式交付仍应使用 MiniMax 音色。
"""

from __future__ import annotations

import os
import struct
import subprocess
import tempfile

VOICE = {"zh": "Microsoft Huihui Desktop", "en": "Microsoft Zira Desktop"}


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def synth(text: str, lang: str, out_path: str, rate: int = 0) -> int:
    """合成到 out_path（.wav），返回时长 ms。"""
    voice = VOICE.get("zh" if str(lang).lower().startswith("zh") else "en")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.SelectVoice({_ps_quote(voice)});"
        f"$s.Rate = {int(rate)};"
        f"$s.SetOutputToWaveFile({_ps_quote(out_path)});"
        f"$s.Speak({_ps_quote(text)});"
        "$s.Dispose();"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                   check=True, capture_output=True)
    return wav_ms(out_path)


def wav_ms(path: str) -> int:
    """从 WAV 头算时长。"""
    with open(path, "rb") as f:
        head = f.read(64)
    if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return 0
    pos, byte_rate, data_size = 12, 0, 0
    with open(path, "rb") as f:
        blob = f.read()
    while pos + 8 <= len(blob):
        cid = blob[pos:pos + 4]
        size = struct.unpack("<I", blob[pos + 4:pos + 8])[0]
        if cid == b"fmt ":
            byte_rate = struct.unpack("<I", blob[pos + 16:pos + 20])[0]
        elif cid == b"data":
            data_size = size
            break
        pos += 8 + size + (size & 1)
    if not byte_rate:
        return 0
    return int(data_size * 1000 / byte_rate)


def synth_mp3(text: str, lang: str, out_path: str, rate: int = 0) -> int:
    """合成 mp3（SAPI 出 wav，再用 ffmpeg 压成 mp3），返回时长 ms。"""
    import shutil
    wav = out_path + ".tmp.wav"
    ms = synth(text, lang, wav, rate)
    ff = shutil.which("ffmpeg")
    if ff:
        subprocess.run([ff, "-y", "-loglevel", "error", "-i", wav,
                        "-codec:a", "libmp3lame", "-b:a", "48k", "-ar", "32000", out_path],
                       check=True, capture_output=True)
        os.remove(wav)
        return _mp3_ms(out_path)
    os.replace(wav, out_path)
    return ms


def _mp3_ms(path: str) -> int:
    """用 ffprobe 读时长，比自己扫帧头可靠。"""
    import shutil
    probe = shutil.which("ffprobe")
    if probe:
        r = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", path],
                           capture_output=True, text=True)
        try:
            return int(float(r.stdout.strip()) * 1000)
        except ValueError:
            pass
    return 0