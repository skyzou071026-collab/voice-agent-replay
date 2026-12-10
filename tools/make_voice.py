"""用 MiniMax 语音接口（speech-02-turbo）把六轮对话合成为可播放的音频。

为什么是"构建期"生成
--------------------
运行端必须零依赖、不联网、不需要 Key。所以语音在这里一次性生成好、随包发出，
运行时只是播放本地文件。想重新生成时：

    set MINIMAX_API_KEY=...        （或写进 ~/.dsh/.credentials.yaml）
    python tools/make_voice.py --cases all --prompts v1,v2 --force

产物
----
    audio/tts/<case>/user_r<N>.mp3          用户第 N 轮（第 1 轮通常是原始录音，不生成）
    audio/tts/<case>/<ver>_r<N>_<i>.mp3     Agent 第 N 轮第 i 句（v1 / v2）
    audio/tts/manifest.json                 文件清单 + 实测时长

时长怎么来的
-----------
接口返回 mp3 固定 32kbps 单声道，所以 时长(ms) ≈ 字节数 * 8 / 32000 * 1000，
误差在 ±2% 以内，用来对时间轴足够。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agent import pipeline, policy  # noqa: E402

TTS_DIR = os.path.join(ROOT, "audio", "tts")
CRED_PATH = os.path.expanduser("~/.dsh/.credentials.yaml")
ENDPOINTS = ["https://api.minimax.chat/v1/t2a_v2", "https://api.minimaxi.com/v1/t2a_v2"]
MODEL = "speech-02-turbo"
BITRATE = 32000

#: 音色分配：同一通电话里，客服和客户必须是两个声音，否则听起来像自问自答
VOICES = {
    "agent": {"en": "English_Graceful_Lady", "zh": "female-yujie"},
    "customer": {
        "case_01": "English_Trustworth_Man",
        "case_02": "English_CalmWoman",
        "case_03": "English_ConfidentWoman",
        "case_04": "English_CalmWoman",
        "case_05": "English_ConfidentWoman",
        "case_06": "male-qn-qingse",
    },
}


def load_key() -> str:
    key = os.environ.get("MINIMAX_API_KEY", "").strip()
    if key:
        return key
    if os.path.exists(CRED_PATH):
        with open(CRED_PATH, encoding="utf-8") as f:
            for line in f:
                m = re.search(r"MINIMAX_API_KEY\s*:\s*(.+)$", line)
                if m:
                    return m.group(1).strip().strip('"').strip("'")
    raise SystemExit("找不到 MINIMAX_API_KEY（环境变量或 ~/.dsh/.credentials.yaml）")


def tts(text: str, voice_id: str, key: str, retries: int = 3) -> bytes:
    body = json.dumps({
        "model": MODEL,
        "text": text,
        "stream": False,
        "voice_setting": {"voice_id": voice_id, "speed": 1.0, "vol": 1.0, "pitch": 0},
        "audio_setting": {"sample_rate": 32000, "bitrate": BITRATE, "format": "mp3", "channel": 1},
    }).encode("utf-8")
    last = ""
    for attempt in range(retries):
        for url in ENDPOINTS:
            req = urllib.request.Request(url, data=body, method="POST", headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            })
            try:
                with urllib.request.urlopen(req, timeout=40) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                status = payload.get("base_resp", {}).get("status_code", -1)
                if status == 0 and payload.get("data", {}).get("audio"):
                    return bytes.fromhex(payload["data"]["audio"])
                last = f"status={status} msg={payload.get('base_resp', {}).get('status_msg')}"
            except Exception as e:  # 网络/限流
                last = f"{type(e).__name__}: {e}"
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"TTS 失败（{voice_id}）：{last}")


def dur_ms(nbytes: int) -> int:
    """粗略估算（仅在解析失败时兜底）。"""
    return int(nbytes * 8 / BITRATE * 1000)


_BITRATE_V1L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_BITRATE_V2L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def mp3_duration_ms(path: str) -> int:
    """按 MP3 帧头解析真实时长。

    MiniMax 实际给的是 40kbps/32kHz（不是我们请求的 32kbps），
    所以用字节数估算会偏 15% 以上，时间轴就跟着偏。这里老老实实数帧。
    """
    try:
        data = open(path, "rb").read()
    except OSError:
        return 0
    off = 0
    if data[:3] == b"ID3":
        sz = ((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14) | \
             ((data[8] & 0x7F) << 7) | (data[9] & 0x7F)
        off = 10 + sz
    total = 0.0
    while off + 4 <= len(data):
        if data[off] != 0xFF or (data[off + 1] & 0xE0) != 0xE0:
            off += 1
            continue
        b1, b2 = data[off + 1], data[off + 2]
        ver_id = (b1 >> 3) & 0x03
        layer = (b1 >> 1) & 0x03
        br_idx = (b2 >> 4) & 0x0F
        sr_idx = (b2 >> 2) & 0x03
        pad = (b2 >> 1) & 0x01
        if layer != 1 or br_idx in (0, 15) or sr_idx == 3:
            off += 1
            continue
        br = (_BITRATE_V1L3 if ver_id == 3 else _BITRATE_V2L3)[br_idx] * 1000
        sr = _SR[ver_id][sr_idx]
        if ver_id == 3:
            samples, flen = 1152, int(144 * br / sr) + pad
        else:
            samples, flen = 576, int(72 * br / sr) + pad
        total += samples / sr * 1000
        off += flen
    return int(total)


def save(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def main() -> int:
    ap = argparse.ArgumentParser(description="用 MiniMax 生成六轮对话语音")
    ap.add_argument("--cases", nargs="+", default=["all"])
    ap.add_argument("--prompts", default="v1,v2")
    ap.add_argument("--force", action="store_true", help="已存在也重新生成")
    ap.add_argument("--limit", type=int, default=0, help="只生成前 N 条（调试用）")
    ap.add_argument("--recount", action="store_true", help="不调接口，只按文件重算时长")
    args = ap.parse_args()

    manifest_path = os.path.join(TTS_DIR, "manifest.json")
    if args.recount:
        with open(manifest_path, encoding="utf-8") as f:
            man = json.load(f)
        fixed = total = 0
        for entry in (man.get("cases") or {}).values():
            for item in (entry.get("user") or {}).values():
                if not item.get("file") or item.get("source") == "recording":
                    continue
                p = os.path.join(ROOT, *item["file"].split("/"))
                if os.path.exists(p):
                    total += 1
                    d = mp3_duration_ms(p)
                    if d and d != item.get("dur_ms"):
                        fixed += 1
                    item["dur_ms"] = d
            for rounds in (entry.get("agent") or {}).values():
                for clips in rounds.values():
                    for c in clips:
                        p = os.path.join(ROOT, *c["file"].split("/"))
                        if os.path.exists(p):
                            total += 1
                            d = mp3_duration_ms(p)
                            if d and d != c.get("dur_ms"):
                                fixed += 1
                            c["dur_ms"] = d
        man["recounted_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(man, f, ensure_ascii=False, indent=2)
        print(f"重算 {total} 条，修正 {fixed} 条时长 -> {manifest_path}")
        return 0

    key = load_key()
    versions = [v.strip() for v in args.prompts.split(",") if v.strip()]
    case_ids = ([c["id"] for c in pipeline.list_cases() if not c.get("error")]
                if args.cases == ["all"] else args.cases)

    manifest_path = os.path.join(TTS_DIR, "manifest.json")
    manifest: dict[str, Any] = {"model": MODEL, "bitrate": BITRATE, "cases": {}}
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        manifest.setdefault("cases", {})

    made = skipped = 0
    budget = args.limit or 10 ** 9

    for cid in case_ids:
        case = pipeline.load_case(cid)
        lang = case.get("lang", "en")
        voice_agent = VOICES["agent"].get(lang, VOICES["agent"]["en"])
        voice_cust = VOICES["customer"].get(cid, VOICES["agent"]["en"])
        entry = manifest["cases"].setdefault(cid, {"user": {}, "agent": {}})
        print(f"\n== {cid} ({lang}) agent={voice_agent} customer={voice_cust}")

        # ---- 用户侧：第 1 轮有原始录音就不生成 ----
        for idx, rnd in enumerate(case["rounds"]):
            n = rnd["n"]
            if rnd.get("user_dur_source") == "audio":
                entry["user"][str(n)] = {"file": case.get("audio"), "dur_ms": case.get("audio_duration_ms"),
                                         "source": "recording"}
                print(f"   user R{n}: 用原始录音")
                continue
            rel = f"{cid}/user_r{n}.mp3"
            path = os.path.join(TTS_DIR, *rel.split("/"))
            if os.path.exists(path) and not args.force:
                n_b = os.path.getsize(path)
                skipped += 1
            else:
                if made >= budget:
                    break
                data = tts(rnd["user"], voice_cust, key)
                save(path, data)
                n_b = len(data)
                made += 1
                print(f"   user R{n}: 生成 {n_b/1024:.0f}KB")
                time.sleep(0.2)
            entry["user"][str(n)] = {"file": f"audio/tts/{rel}", "dur_ms": mp3_duration_ms(path),
                                     "source": "minimax", "voice": voice_cust}

        # ---- Agent 侧：按 v1 / v2 分别生成 ----
        for ver in versions:
            prompt = policy.load_prompt(ver)
            sess = pipeline.run_session(case, ver, prompt_text=prompt)
            entry["agent"].setdefault(ver, {})
            for rnd in sess["rounds"]:
                n = rnd["n"]
                clips = []
                for i, ch in enumerate(rnd["chunks"]):
                    rel = f"{cid}/{ver}_r{n}_{i}.mp3"
                    path = os.path.join(TTS_DIR, *rel.split("/"))
                    if os.path.exists(path) and not args.force:
                        n_b = os.path.getsize(path)
                        skipped += 1
                    else:
                        if made >= budget:
                            break
                        data = tts(ch["text"], voice_agent, key)
                        save(path, data)
                        n_b = len(data)
                        made += 1
                        time.sleep(0.2)
                    clips.append({"file": f"audio/tts/{rel}", "dur_ms": mp3_duration_ms(path),
                                  "kind": ch["kind"], "voice": voice_agent})
                entry["agent"][ver][str(n)] = clips
                print(f"   agent {ver} R{n}: {len(clips)} 句  {sum(c['dur_ms'] for c in clips)}ms")

        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)

    manifest["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    total = sum(len(c["agent"].get(v, {})) for c in manifest["cases"].values() for v in versions)
    print(f"\n新生成 {made} 条，复用 {skipped} 条；manifest -> {manifest_path}")
    print(f"覆盖案例 {len(manifest['cases'])} 个，版本 {','.join(versions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

