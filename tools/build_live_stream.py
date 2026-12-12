"""流式真实链路：一边说话一边识别，用户说完就只剩最后一块。

和 build_live.py 的区别
-----------------------
build_live.py 是批式：把整段录音上传，等它整段转完再开始（25 秒的录音要 1.6–5 秒）。
这个工具模拟流式：按 2 秒切块，用户说到第 i 块结尾时就把这一块发出去，
所以用户说完时几乎全部转写都已经拿到，只剩最后一块在路上。

供应商目前只提供批式接口，所以做法是「同一接口 + 分块流水线」：
每一块都是一次真实的识别请求，耗时是实测；不是模拟出来的数字。

产物
----
data/live/<case>/v2.json 里每轮多出：
    asr.ms            用户说完到「完整转写到手」的耗时（流式尾部延迟）
    asr.mode          "stream"
    asr.batch_ms      同一段录音批式识别要多久（对照用，从旧快照带过来）
    asr.chunks        切了几块
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import threading
import time
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from agent import ai_asr, ai_llm, ai_tts, opener, pipeline, policy, textfix  # noqa: E402
from make_voice import mp3_duration_ms                                      # noqa: E402

AUDIO_LIVE = os.path.join(ROOT, "audio", "tts_live")
LIVE_DIR = os.path.join(ROOT, "data", "live")
TMP = os.path.join(AUDIO_LIVE, "_chunks")
FILLER_MS = 100
FILLER_TEXT = {"en": "Right.", "zh": "好的。"}
ECHO_MAX_MS = 3500
#: 第一轮是「投诉描述」，话长、识别也碎。这一轮用预置的通用应答复述——
#: 不依赖识别出的细节，也不承诺任何政策，纯粹把时间买下来给模型思考。
GENERIC_MAX_MS = 2600
GENERIC_REPLY = {
    "en": [
        "I'm sorry about this — let me look into it for you.",
        "I'm sorry — let me check that for you.",
        "Sorry — checking now.",
    ],
    "zh": [
        "非常抱歉，我先帮您记下来。",
        "很抱歉，我看一下。",
        "抱歉，我查一下。",
    ],
}
#: 先试短模板（复述完整、只是去掉尾巴），再收紧预算——不要把复述切在数字中间
ECHO_PLAN = {"en": [(True, 14), (True, 9), (False, 14)], "zh": [(True, 20), (True, 12), (False, 20)]}


# ---------------------------------------------------------------- 分块
_BR_V1L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_BR_V2L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def _mp3_frames(data: bytes):
    off, head = 0, b""
    if data[:3] == b"ID3":
        sz = (((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14)
              | ((data[8] & 0x7F) << 7) | (data[9] & 0x7F))
        off = 10 + sz
        head = data[:off]
    out = []
    while off + 4 <= len(data):
        if data[off] != 0xFF or (data[off + 1] & 0xE0) != 0xE0:
            off += 1
            continue
        b1, b2 = data[off + 1], data[off + 2]
        ver_id = (b1 >> 3) & 0x03
        layer = (b1 >> 1) & 0x03
        br_idx, sr_idx = (b2 >> 4) & 0x0F, (b2 >> 2) & 0x03
        pad = (b2 >> 1) & 0x01
        if layer != 1 or br_idx in (0, 15) or sr_idx == 3:
            off += 1
            continue
        br = (_BR_V1L3 if ver_id == 3 else _BR_V2L3)[br_idx] * 1000
        sr = _SR[ver_id][sr_idx]
        samples = 1152 if ver_id == 3 else 576
        flen = int((144 if ver_id == 3 else 72) * br / sr) + pad
        if off + flen > len(data):
            break
        out.append((off, flen, samples / sr * 1000, head))
        off += flen
    return out


def split_audio(path: str, chunk_ms: int, out_dir: str):
    import wave
    name = os.path.splitext(os.path.basename(path))[0]
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.startswith(name + "_"):
            os.remove(os.path.join(out_dir, f))

    if path.lower().endswith(".wav"):
        with wave.open(path, "rb") as w:
            sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
        frames = len(raw) // (ch * sw)
        per = int(sr * chunk_ms / 1000.0)
        out = []
        for i in range(0, frames, per):
            cut = raw[i * ch * sw:(i + per) * ch * sw]
            if len(cut) < ch * sw * 8:
                break
            p = os.path.join(out_dir, "%s_%03d.wav" % (name, i // per))
            with wave.open(p, "wb") as w2:
                w2.setnchannels(ch)
                w2.setsampwidth(sw)
                w2.setframerate(sr)
                w2.writeframes(cut)
            out.append({"i": i // per, "path": p,
                        "start_ms": int(i / sr * 1000),
                        "dur_ms": int(len(cut) / (ch * sw) / sr * 1000)})
        return out, int(frames / sr * 1000)

    data = open(path, "rb").read()
    frames = _mp3_frames(data)
    if not frames:
        raise RuntimeError("无法解析音频：%s" % path)
    out, cur, cur_start, cur_ms, idx = [], [], 0.0, 0.0, 0
    for (off, flen, dur, head) in frames:
        if not cur:
            cur, cur_start = [head], cur_ms
        cur.append(data[off:off + flen])
        cur_ms += dur
        if cur_ms - cur_start >= chunk_ms:
            p = os.path.join(out_dir, "%s_%03d.mp3" % (name, idx))
            open(p, "wb").write(b"".join(cur))
            out.append({"i": idx, "path": p, "start_ms": int(cur_start),
                        "dur_ms": int(cur_ms - cur_start)})
            idx += 1
            cur = []
    if cur and cur_ms - cur_start > 120:
        p = os.path.join(out_dir, "%s_%03d.mp3" % (name, idx))
        open(p, "wb").write(b"".join(cur))
        out.append({"i": idx, "path": p, "start_ms": int(cur_start),
                    "dur_ms": int(cur_ms - cur_start)})
    return out, int(sum(f[2] for f in frames))


# ---------------------------------------------------------------- 清洗与拼接
def join_chunks(texts: list[str]) -> str:
    """把分块转写拼成一段：修掉切块造成的句号/空格碎片。"""
    text = " ".join(t.strip() for t in texts if t and t.strip())
    text = re.sub(r"\s+", " ", text)
    # 小写续句前的句号是切块造成的，去掉
    text = re.sub(r"(?<=[a-z0-9])\.\s+(?=[a-z])", " ", text)
    # 拆开的字母（F. R4401 / H. D.）合回去
    for _ in range(3):
        text = re.sub(r"\b([A-Z])\.\s*([A-Z0-9])", r"\1\2", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def ratio(a: str, b: str) -> float:
    return round(difflib.SequenceMatcher(None, (a or "").lower(), (b or "").lower()).ratio(), 3)


# ---------------------------------------------------------------- 一轮
def stream_asr(wav: str, chunk_ms: int, lead_ms: int) -> dict[str, Any]:
    chunks, total_ms = split_audio(wav, chunk_ms, TMP)
    done: dict[int, dict] = {}
    lock = threading.Lock()

    def work(c):
        started = time.perf_counter()
        try:
            text = ai_asr.asr(c["path"])["text"]
        except Exception as e:                       # noqa: BLE001
            text = ""
            print("     块 %d 失败 %s" % (c["i"], str(e)[:50]))
        with lock:
            done[c["i"]] = {"text": text, "start": started,
                            "ms": int((time.perf_counter() - started) * 1000)}

    t0 = time.perf_counter()
    threads = []
    for c in chunks:
        fire_at = (c["start_ms"] + c["dur_ms"] - lead_ms) / 1000.0
        wait = fire_at - (time.perf_counter() - t0)
        if wait > 0:
            time.sleep(wait)
        th = threading.Thread(target=work, args=(c,))
        th.start()
        threads.append(th)
    for th in threads:
        th.join()

    stop = total_ms / 1000.0
    last_done = max(v["start"] + v["ms"] / 1000.0 for v in done.values())
    ready_after = max(0, int((last_done - t0 - stop) * 1000))
    text = join_chunks([done[i]["text"] for i in sorted(done)])
    return {"text": text, "ready_after_ms": ready_after, "dur_ms": total_ms,
            "chunks": len(chunks), "chunk_ms": chunk_ms,
            "chunk_ms_list": [done[i]["ms"] for i in sorted(done)]}


def tts_retry(text: str, voice: str, speed: float, tries: int = 4):
    last = None
    for i in range(tries):
        try:
            return ai_tts.tts(text, voice, speed)
        except Exception as e:                       # noqa: BLE001
            last = e
            time.sleep(1.2 * (i + 1))
    raise last


def save_mp3(path: str, data: bytes) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return mp3_duration_ms(path)


def make_echo(asr_text: str, lang: str, seed: str, voice: str, speed: float, ver: str,
              n: int, case_id: str):
    """复述确认：超时长上限就换短模板 / 收紧预算，返回文本、音频与实测首包。"""
    best = None
    for short, budget in ECHO_PLAN[lang]:
        text = opener.echo_of(asr_text, lang, seed=seed, budget=budget, short=short)
        r = tts_retry(text, voice, speed)
        # 每个案例的开场白文案不同，音频必须按案例分开存，否则会互相覆盖
        rel = f"audio/tts_live/{case_id}/echo_r{n}_{ver}.mp3"
        dur = save_mp3(os.path.join(AUDIO_LIVE, case_id, f"echo_r{n}_{ver}.mp3"), r["mp3"])
        best = {"text": text, "file": rel, "dur_ms": dur, "tts_first_ms": r["first_ms"]}
        if dur <= ECHO_MAX_MS:
            break
    return best


def make_generic(lang: str, voice: str, speed: float, case_id: str, n: int):
    """首轮通用应答：预置文案 + 预合成，和识别结果无关，所以不受切块影响。

    一档太长就换下一档——这句是拿来买时间的，太长反而把实质回答推后。
    """
    best = None
    for text in (GENERIC_REPLY.get(lang) or GENERIC_REPLY["en"]):
        r = tts_retry(text, voice, speed)
        rel = f"audio/tts_live/{case_id}/generic_r{n}_v2.mp3"
        dur = save_mp3(os.path.join(AUDIO_LIVE, case_id, f"generic_r{n}_v2.mp3"), r["mp3"])
        best = {"text": text, "file": rel, "dur_ms": dur,
                "tts_first_ms": r["first_ms"], "kind": "generic"}
        if dur <= GENERIC_MAX_MS:
            break
    return best


def build(case_id: str, chunk_ms: int, lead_ms: int) -> dict[str, Any]:
    case = pipeline.load_case(case_id)
    lang = case.get("lang", "en")
    system = policy.prompt_for("v2", lang)
    out_path = os.path.join(LIVE_DIR, case_id, "v2.json")
    old = {}
    if os.path.exists(out_path):
        old = json.load(open(out_path, encoding="utf-8"))
    old_batch = {r["n"]: r["asr"]["ms"] for r in old.get("rounds", [])}

    voice = opener.VOICES["agent"][lang]
    speed = opener.VOICES["agent_speed"][lang]
    history: list[dict[str, str]] = []
    rounds: list[dict[str, Any]] = []
    filler = {"file": f"audio/tts_live/filler_{lang}.mp3",
              "dur_ms": mp3_duration_ms(os.path.join(AUDIO_LIVE, f"filler_{lang}.mp3")),
              "text": FILLER_TEXT[lang]}

    for rnd in case["rounds"]:
        n = rnd["n"]
        man = pipeline.load_voice_manifest()
        rec = (man.get("cases") or {}).get(case_id, {}).get("user", {}).get(str(n))
        wav = os.path.join(ROOT, *rec["file"].split("/"))
        t_start = time.perf_counter()
        a = stream_asr(wav, chunk_ms, lead_ms)
        history.append({"role": "user", "content": a["text"]})

        seed = f"{case_id}-r{n}"
        echo = (make_generic(lang, voice, speed, case_id, n) if n == 1
                else make_echo(a["text"], lang, seed, voice, speed, "v2", n, case_id))
        # 流式：模型每吐一段就检查「首句是否已经完整」，完整了立刻送 TTS，
        # 不再等整段生成完——省下「等后文」的那段时间。
        first_ready: dict[str, Any] = {}
        first_clip: dict[str, Any] = {}

        def fire_first(text_so_far: str, at_ms: int) -> None:
            if first_ready:
                return
            parts = ai_llm.split_sentences(textfix.sanitize(text_so_far))
            if not parts:
                return
            head = parts[0]
            if len(parts) == 1 and not re.search(r"[.!?。！？]$", text_so_far.strip()):
                return                      # 还在第一句中间
            first_ready["ms"] = at_ms
            t = tts_retry(head, voice, speed)
            rel = f"{case_id}/v2_r{n}_0.mp3"
            dur = save_mp3(os.path.join(AUDIO_LIVE, *rel.split("/")), t["mp3"])
            first_clip.update({"text": head, "file": f"audio/tts_live/{rel}", "dur_ms": dur,
                               "tts_first_ms": t["first_ms"], "tts_total_ms": t["total_ms"]})

        r = ai_llm.chat(system, history, max_tokens=700, temperature=0.3, on_delta=fire_first)
        history.append({"role": "assistant", "content": r["text"]})
        cleaned = textfix.sanitize(r["text"])
        sents = [s for s in ai_llm.split_sentences(cleaned) if _speakable(s)]

        clips, first_tts = [], None
        if first_clip and sents and first_clip["text"] == sents[0]:
            clips.append(first_clip)
            first_tts = first_clip["tts_first_ms"]
            sents = sents[1:]
        for i, s in enumerate(sents):
            t = tts_retry(s, voice, speed)
            rel = f"{case_id}/v2_r{n}_{i + len(clips)}.mp3"
            dur = save_mp3(os.path.join(AUDIO_LIVE, *rel.split("/")), t["mp3"])
            if first_tts is None:
                first_tts = t["first_ms"]
            clips.append({"text": s, "file": f"audio/tts_live/{rel}", "dur_ms": dur,
                          "tts_first_ms": t["first_ms"], "tts_total_ms": t["total_ms"]})
        if first_ready and clips:
            clips[0]["ready_ms"] = first_ready["ms"]

        rounds.append({
            "n": n,
            "echo": echo,
            "user_text_script": rnd["user"],
            "user_audio": {"file": os.path.relpath(wav, ROOT).replace("\\", "/")},
            "asr": {"text": a["text"], "ms": a["ready_after_ms"],
                    "dur_ms": a["dur_ms"], "source": "stream", "mode": "stream",
                    "batch_ms": old_batch.get(n), "chunks": a["chunks"],
                    "chunk_ms": a["chunk_ms"], "chunk_ms_list": a["chunk_ms_list"]},
            "reply": cleaned,
            "llm": {"ttft_ms": r["ttft_ms"], "total_ms": r["total_ms"],
                    "answer_ready_ms": (first_ready.get("ms") or r["ttft_ms"]),
                    "streaming": bool(first_ready),
                    "model": r.get("model", "?")},
            "sentences": clips,
            "timing": {"v1": {"first_audio_ms": 0, "effective_ms": 0},
                       "v2": {"first_audio_ms": FILLER_MS,
                              "effective_ms": (a["ready_after_ms"]
                                               + (first_ready.get("ms") or r["ttft_ms"])
                                               + (first_tts or 0)),
                              "filler_ms": FILLER_MS, "filler_file": filler["file"]}},
            "wall_ms": int((time.perf_counter() - t_start) * 1000),
        })
        print("   R%d 识别尾部 %4dms（批式 %s，%d 块）· 开场白 %4dms · 首句就绪 %4dms · 有效 %5dms"
              % (n, a["ready_after_ms"], old_batch.get(n), a["chunks"],
                 echo["dur_ms"], (first_ready.get("ms") or r["ttft_ms"]),
                 (a["ready_after_ms"] + (first_ready.get("ms") or r["ttft_ms"])
                  + (first_tts or 0))))

    payload = {"case_id": case_id, "version": "v2", "model": rounds[0]["llm"]["model"],
               "asr_model": ai_asr.model(), "filler": filler, "rounds": rounds,
               "asr_mode": "stream", "chunk_ms": chunk_ms, "lead_ms": lead_ms,
               "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    json.dump(payload, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return payload


def regen_answers(case_id: str) -> int:
    """只重跑「模型 + 合成」：保留已经实测好的识别尾部与开场白。

    用途：改流式合成策略时，不必再花几分钟重放音频做识别。
    """
    case = pipeline.load_case(case_id)
    lang = case.get("lang", "en")
    system = policy.prompt_for("v2", lang)
    voice = opener.VOICES["agent"][lang]
    speed = opener.VOICES["agent_speed"][lang]
    p = os.path.join(LIVE_DIR, case_id, "v2.json")
    data = json.load(open(p, encoding="utf-8"))
    history: list[dict[str, str]] = []
    for rnd in data["rounds"]:
        n = rnd["n"]
        history.append({"role": "user", "content": rnd["asr"]["text"]})
        first_ready: dict[str, Any] = {}
        first_clip: dict[str, Any] = {}

        def fire_first(text_so_far: str, at_ms: int) -> None:
            if first_ready:
                return
            parts = ai_llm.split_sentences(textfix.sanitize(text_so_far))
            if not parts:
                return
            head = parts[0]
            if len(parts) == 1 and not re.search(r"[.!?。！？]$", text_so_far.strip()):
                return
            first_ready["ms"] = at_ms
            t = tts_retry(head, voice, speed)
            rel = f"{case_id}/v2_r{n}_0.mp3"
            dur = save_mp3(os.path.join(AUDIO_LIVE, *rel.split("/")), t["mp3"])
            first_clip.update({"text": head, "file": f"audio/tts_live/{rel}", "dur_ms": dur,
                               "tts_first_ms": t["first_ms"], "tts_total_ms": t["total_ms"]})

        r = ai_llm.chat(system, history, max_tokens=700, temperature=0.3, on_delta=fire_first)
        history.append({"role": "assistant", "content": r["text"]})
        cleaned = textfix.sanitize(r["text"])
        sents = [s for s in ai_llm.split_sentences(cleaned) if _speakable(s)]

        clips, first_tts = [], None
        if first_clip and sents and first_clip["text"] == sents[0]:
            clips.append(first_clip)
            first_tts = first_clip["tts_first_ms"]
            sents = sents[1:]
        for s in sents:
            t = tts_retry(s, voice, speed)
            rel = f"{case_id}/v2_r{n}_{len(clips)}.mp3"
            dur = save_mp3(os.path.join(AUDIO_LIVE, *rel.split("/")), t["mp3"])
            if first_tts is None:
                first_tts = t["first_ms"]
            clips.append({"text": s, "file": f"audio/tts_live/{rel}", "dur_ms": dur,
                          "tts_first_ms": t["first_ms"], "tts_total_ms": t["total_ms"]})

        ready = first_ready.get("ms") or r["ttft_ms"]
        rnd["reply"] = cleaned
        rnd["sentences"] = clips
        rnd["llm"] = {"ttft_ms": r["ttft_ms"], "total_ms": r["total_ms"],
                      "answer_ready_ms": ready, "streaming": bool(first_ready),
                      "model": r.get("model", "?")}
        rnd["timing"]["v2"]["effective_ms"] = (rnd["asr"]["ms"] + ready + (first_tts or 0))
        print("   R%d 首句就绪 %4dms（整段 %4dms，省 %3dms）· 有效 %5dms"
              % (n, ready, r["total_ms"], max(0, r["total_ms"] - ready),
                 rnd["timing"]["v2"]["effective_ms"]))
    json.dump(data, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return len(data["rounds"])


def _speakable(text: str) -> bool:
    s = (text or "").strip()
    return len(s) >= 2 and bool(re.search(r"[A-Za-z0-9\u4e00-\u9fff]", s))


def refresh_echoes(case_id: str) -> int:
    """只重做开场白（改了时长上限或模板后不用重跑识别与模型）。"""
    path = os.path.join(LIVE_DIR, case_id, "v2.json")
    if not os.path.exists(path):
        return 0
    data = json.load(open(path, encoding="utf-8"))
    lang = "zh" if case_id == "case_06" else "en"
    voice = opener.VOICES["agent"][lang]
    speed = opener.VOICES["agent_speed"][lang]
    n_done = 0
    for rnd in data["rounds"]:
        n = rnd["n"]
        old = (rnd.get("echo") or {}).get("dur_ms")
        echo = (make_generic(lang, voice, speed, case_id, n) if n == 1
                else make_echo(rnd["asr"]["text"], lang, f"{case_id}-r{n}", voice, speed,
                               "v2", n, case_id))
        rnd["echo"] = echo
        n_done += 1
        print("   R%d 开场白 %sms → %sms  %r" % (n, old, echo["dur_ms"], echo["text"]))
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return n_done


def main() -> int:
    ap = argparse.ArgumentParser(description="流式真实链路（分块识别 + 复述确认封顶）")
    ap.add_argument("--cases", nargs="+", default=["all"])
    ap.add_argument("--chunk-ms", type=int, default=2000)
    ap.add_argument("--lead-ms", type=int, default=250)
    ap.add_argument("--check-only", action="store_true", help="只打印识别相似度，不写数据")
    ap.add_argument("--echo-only", action="store_true", help="只重做开场白")
    ap.add_argument("--answers-only", action="store_true",
                    help="只重跑模型与合成（复用识别与开场白）")
    args = ap.parse_args()

    ids = ([c["id"] for c in pipeline.list_cases() if not c.get("error")]
           if args.cases == ["all"] else args.cases)
    for cid in ids:
        case = pipeline.load_case(cid)
        print("\n== %s" % cid)
        if args.echo_only:
            refresh_echoes(cid)
            continue
        if args.answers_only:
            regen_answers(cid)
            continue
        if args.check_only:
            for rnd in case["rounds"]:
                man = pipeline.load_voice_manifest()
                rec = (man.get("cases") or {}).get(cid, {}).get("user", {}).get(str(rnd["n"]))
                wav = os.path.join(ROOT, *rec["file"].split("/"))
                a = stream_asr(wav, args.chunk_ms, args.lead_ms)
                old = json.load(open(os.path.join(LIVE_DIR, cid, "v2.json"), encoding="utf-8"))
                prev = next(r for r in old["rounds"] if r["n"] == rnd["n"])
                print("   R%d 尾部 %4dms  保真度 流式 %.3f / 批式 %.3f  流式vs批式 %.3f" % (
                    rnd["n"], a["ready_after_ms"], ratio(a["text"], rnd["user"]),
                    ratio(prev["asr"]["text"], rnd["user"]), ratio(a["text"], prev["asr"]["text"])))
                print("      %s" % a["text"][:150])
            continue
        build(cid, args.chunk_ms, args.lead_ms)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
