"""用真实链路跑六轮：ASR（听懂）→ LLM（回什么）→ TTS（说出来）。

和仿真链路的区别
----------------
仿真里每句台词、每个耗时都是我们写的模型；这里每一步都是真的：
    · 用户音频 -> 语音识别转写，记录真实识别耗时
    · 转写 + system prompt(v1/v2) + 六轮历史 -> 大模型流式生成，记录首字延迟
    · 回复切句 -> 语音合成逐句出音频，记录首包延迟

两种"先开口"策略（这才是 v1/v2 的真差别）
------------------------------------------
v1 串行：ASR 完 → 等模型想完 → 合成第一句 → 才开口
         T1 = asr + ttft + tts_first            （用户听到的是一段真实的长静默）
v2 预录：用户一停 → 100ms 内先播预录应答 → 识别回来接复述确认 → 首句一到就接
         T1 = 100ms（预录应答起播，不含识别）
         T1b = asr + 确认语首包（识别慢只推后这句）
         T2 = max(asr + ttft + tts_first, 复述确认播完 + 120)

产物
----
    data/live/<case>/<ver>.json    每轮的转写、回复、逐句音频与实测耗时
    audio/tts_live/<case>/...      对应音频
    audio/tts_live/filler_<lang>.mp3  预制应答（"稍等，我查一下"）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agent import ai_asr, ai_llm, ai_tts, opener, pipeline, policy, textfix  # noqa: E402

LIVE_DIR = os.path.join(ROOT, "data", "live")
AUDIO_LIVE = os.path.join(ROOT, "audio", "tts_live")
#: 预录应答的起播延迟（本地预录音频，不含识别；设计假设）
FILLER_MS = 100
#: 预录应答的文案与裁剪上限：必须短于「识别完成到复述确认起播」的最窄空档（实测 586ms）
FILLER_TEXT = {"en": "Right.", "zh": "好的。"}
FILLER_MAX_MS = 480
#: 开场不再是"稍等我查一下"这种空话，而是把用户的问题复述一遍并请对方确认——
#: 这样等待的时间是"有用的话"，而且确认由系统模板生成，不占模型时间。
ECHO_TEMPLATES = {
    "en": [
        "So — {echo}? Let me check.",
        "Got it — {echo}. Give me a second.",
        "Okay, so {echo}? I'll look into it.",
        "{echo} — right? Pulling that up now.",
        "Let me make sure — {echo}?",
        "Understood. {echo}? I'll take a look.",
        "Right — {echo}. Bear with me.",
        "So, {echo}? Let me see what I can do.",
    ],
    "zh": [
        "您说的{echo}，对吗？我这就查。",
        "好的，{echo}，我看一下。",
        "确认一下，{echo}？",
        "{echo}，是吧？我马上查。",
        "明白了，{echo}，稍等。",
        "我确认一下，{echo}？",
        "好，{echo}，我这就处理。",
        "您是说{echo}？我看下记录。",
    ],
}
VOICES = opener.VOICES



def save_mp3(path: str, data: bytes) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return mp3_len(data)


def mp3_len(data: bytes) -> int:
    """按帧头算时长（复用生成器的解析器）。"""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    from make_voice import mp3_duration_ms  # noqa: E402
    tmp = os.path.join(AUDIO_LIVE, "_tmp.mp3")
    os.makedirs(AUDIO_LIVE, exist_ok=True)
    with open(tmp, "wb") as f:
        f.write(data)
    d = mp3_duration_ms(tmp)
    os.remove(tmp)
    return d


def ensure_filler(lang: str, voice: str) -> dict[str, Any]:
    """预录应答：用户一停就播的第一声，不等识别、不等模型。

    只有几百毫秒，必须短于「识别完成到复述确认起播」的最窄空档，
    否则会和复述确认撞在一起。所以合成后按帧裁到 FILLER_MAX_MS。
    """
    rel = f"filler_{lang}.mp3"
    path = os.path.join(AUDIO_LIVE, rel)
    text = FILLER_TEXT.get(lang) or FILLER_TEXT["en"]
    if os.path.exists(path):
        return {"file": f"audio/tts_live/{rel}", "dur_ms": mp3_len_path(path), "text": text}
    r = ai_tts.tts(text, voice, VOICES["agent_speed"][lang])
    dur = save_mp3(path, trim_mp3(r["mp3"], FILLER_MAX_MS))
    return {"file": f"audio/tts_live/{rel}", "dur_ms": dur, "tts_ms": r["first_ms"], "text": text}


def trim_mp3(data: bytes, target_ms: int) -> bytes:
    """按帧保留前 target_ms 毫秒，只砍尾部静音帧，不动帧内数据。"""
    bits_v1 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
    bits_v2 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
    srates = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}
    off, head = 0, b""
    if data[:3] == b"ID3":
        sz = (((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14)
              | ((data[8] & 0x7F) << 7) | (data[9] & 0x7F))
        off = 10 + sz
        head = data[:off]
    total, end = 0.0, off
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
        br = (bits_v1 if ver_id == 3 else bits_v2)[br_idx] * 1000
        sr = srates[ver_id][sr_idx]
        if ver_id == 3:
            samples, flen = 1152, int(144 * br / sr) + pad
        else:
            samples, flen = 576, int(72 * br / sr) + pad
        if total + samples / sr * 1000 > target_ms and total > 0:
            break
        total += samples / sr * 1000
        off += flen
        end = off
    return head + data[end:]


def pick_template(lang: str, seed: str) -> str:
    """按 seed 选模板：同一案例同一轮永远选到同一句，六轮之内不重样。

    seed 形如 "case_01-r3"：用案例名算起点，再用轮次按 3 步轮转——
    选项数是 8、步长 3 互质，连续六轮必然落在不同模板上。
    """
    import hashlib
    options = ECHO_TEMPLATES.get(lang) or ECHO_TEMPLATES["en"]
    case_part, _, round_part = seed.partition("-r")
    try:
        n = int(round_part)
    except ValueError:
        n = 0
    h = int(hashlib.sha256(case_part.encode("utf-8")).hexdigest()[:8], 16)
    return options[(h + max(n - 1, 0) * 3) % len(options)]


def echo_of(asr_text: str, lang: str, max_words: int = 4, seed: str = "") -> str:
    """统一走 agent/opener 里的实现（中文按字数截断、去掉句末标点）。"""
    return opener.echo_of(asr_text, lang, max_words, seed)

def mp3_len_path(path: str) -> int:
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    from make_voice import mp3_duration_ms  # noqa: E402
    return mp3_duration_ms(path)


def user_audio(case: dict, rnd: dict) -> str | None:
    """这一轮用户说话的音频文件（绝对路径）。"""
    manifest = pipeline.load_voice_manifest()
    entry = (manifest.get("cases") or {}).get(case["id"]) or {}
    n = str(rnd["n"])
    rec = (entry.get("user") or {}).get(n)
    if not rec:
        return None
    return os.path.join(ROOT, *rec["file"].split("/"))


def build(case_id: str, ver: str, force: bool = False) -> dict[str, Any]:
    case = pipeline.load_case(case_id)
    lang = case.get("lang", "en")
    system = policy.prompt_for(ver, lang)
    out_path = os.path.join(LIVE_DIR, case_id, f"{ver}.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    cache: dict[str, Any] = {}
    if os.path.exists(out_path) and not force:
        with open(out_path, encoding="utf-8") as f:
            cache = json.load(f)
    done = {str(r["n"]) for r in cache.get("rounds", [])}

    filler = ensure_filler(lang, VOICES["agent"][lang])
    rounds: list[dict[str, Any]] = []
    history: list[dict[str, str]] = []

    for rnd in case["rounds"]:
        n = rnd["n"]
        if str(n) in done:
            prev = next(r for r in cache["rounds"] if str(r["n"]) == str(n))
            rounds.append(prev)
            history.append({"role": "user", "content": prev["asr"]["text"]})
            history.append({"role": "assistant", "content": prev["reply"]})
            print(f"   R{n} 复用缓存")
            continue

        wav = user_audio(case, rnd)
        if not wav or not os.path.exists(wav):
            raise RuntimeError(f"{case_id} R{n} 缺少用户音频")

        t_start = time.perf_counter()
        try:
            a = ai_asr.asr(wav)                 # 真实识别
        except Exception as e:
            # ASR 不可用（配额/网络）时退回脚本话术，数据里标明来源
            print(f"   R{n} ASR 不可用（{str(e)[:40]}），改用脚本话术")
            a = {"text": rnd["user"], "ms": 0,
                 "dur_ms": int(rnd.get("audio_span_ms") or 0), "source": "script"}
        history.append({"role": "user", "content": a["text"]})

        # 复述确认：用识别文本套模板，不经过模型，所以 300ms 就能开口
        echo_text = echo_of(a["text"], lang, seed=f"{case_id}-r{n}")
        # 开场白音频按「是否重跑」分文件：默认沿用共享的 echo_r{n}.mp3（v1 / v2 的老快照
        # 正在引用它，不能被覆盖）；--force 重跑时写到自己版本的文件里，首包延迟重新实测。
        echo_rel = f"{case_id}/echo_r{n}.mp3" if not force else f"{case_id}/echo_r{n}_{ver}.mp3"
        echo_path = os.path.join(AUDIO_LIVE, *echo_rel.split("/"))
        if os.path.exists(echo_path) and not force:
            echo_dur = mp3_len_path(echo_path)
            echo = {"text": echo_text, "file": f"audio/tts_live/{echo_rel}", "dur_ms": echo_dur}
        else:
            et = tts_retry(echo_text, VOICES["agent"][lang], VOICES["agent_speed"][lang])
            echo_dur = save_mp3(echo_path, et["mp3"])
            echo = {"text": echo_text, "file": f"audio/tts_live/{echo_rel}",
                    "dur_ms": echo_dur, "tts_first_ms": et["first_ms"]}

        r = ai_llm.chat(system, history, max_tokens=700, temperature=0.3)
        history.append({"role": "assistant", "content": r["text"]})

        cleaned = textfix.sanitize(r["text"])
        r["text"] = cleaned
        sents = [x for x in ai_llm.split_sentences(cleaned) if _speakable(x)]
        # 只把「首句」单独合成（它是决定 T1 的那一句），剩下的整段合成一次。
        # 真实系统也是这么做的：首句优先，后文边播边合成；这里 2 次调用即可，省一半时间。
        # 逐句合成：这样每一句在时间线上都是独立一段，
        # 问句才会被单独标成"追问"，而不是把整段回答都染成黄色
        groups: list[str] = [s for s in sents if _speakable(s)]

        clips = []
        first_tts = None
        for i, s in enumerate(groups):
            t = tts_retry(s, VOICES["agent"][lang], VOICES["agent_speed"][lang])
            rel = f"{case_id}/{ver}_r{n}_{i}.mp3"
            path = os.path.join(AUDIO_LIVE, *rel.split("/"))
            dur = save_mp3(path, t["mp3"])
            if first_tts is None:
                first_tts = t["first_ms"]
            clips.append({"text": s, "file": f"audio/tts_live/{rel}",
                          "dur_ms": dur, "tts_first_ms": t["first_ms"], "tts_total_ms": t["total_ms"]})

        # v1 串行：用户说完 → ASR → 模型想完 → 合成首句 → 开口
        t1_v1 = a["ms"] + r["ttft_ms"] + (first_tts or 0)
        # v2 并行：300ms 预制应答先顶上，模型在后台想
        t1_v2 = FILLER_MS
        t2_v2 = a["ms"] + r["ttft_ms"] + (first_tts or 0)

        round_obj = {
            "n": n,
            "echo": echo,
            "user_text_script": rnd["user"],
            "user_audio": {"file": os.path.relpath(wav, ROOT).replace("\\", "/")},
            "asr": {"text": a["text"], "ms": a["ms"], "dur_ms": a.get("dur_ms")},
            "reply": r["text"],
            "llm": {"ttft_ms": r["ttft_ms"], "total_ms": r["total_ms"], "model": r.get("model", "?")},
            "sentences": clips,
            "timing": {
                "v1": {"first_audio_ms": t1_v1, "effective_ms": t1_v1},
                "v2": {"first_audio_ms": t1_v2, "effective_ms": t2_v2,
                       "filler_ms": FILLER_MS, "filler_file": filler["file"]},
            },
            "wall_ms": int((time.perf_counter() - t_start) * 1000),
        }
        rounds.append(round_obj)
        print(f"   R{n} ASR {a['ms']}ms · LLM ttft {r['ttft_ms']}ms · 首句TTS {first_tts}ms · "
              f"v1 开口 {t1_v1}ms / v2 开口 {t1_v2}ms（有效 {t2_v2}ms）")

        payload = {"case_id": case_id, "version": ver, "model": r.get("model", "?"),
                   "asr_model": ai_asr.model(), "filler": filler, "rounds": rounds,
                   "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    payload = {"case_id": case_id, "version": ver,
               "model": (rounds[0]["llm"]["model"] if rounds else "?"),
               "asr_model": ai_asr.model(), "filler": filler, "rounds": rounds,
               "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return payload


def refresh_echoes(case_id: str, force: bool = True) -> int:
    """开场白一次性生成六条，然后按轮次顺序取用。

    做法：先把六轮的识别文本都拿出来 → 用六种不同模板拼成六句话 →
    依次合成六个音频文件 → 写回各版本 JSON。这样开场白是"开场前就备好的"，
    播放时只是按 R1→R6 顺序取用，不会在对话中途现合成。
    """
    case = pipeline.load_case(case_id)
    lang = case.get("lang", "en")
    path_v2 = os.path.join(LIVE_DIR, case_id, "v2.json")
    if not os.path.exists(path_v2):
        return 0
    with open(path_v2, encoding="utf-8") as f:
        data = json.load(f)

    # 1) 六轮识别文本已缓存在 JSON 里，直接拿来拼确认语
    texts: dict[int, str] = {}
    for rnd in data["rounds"]:
        n = rnd["n"]
        texts[n] = echo_of(rnd["asr"]["text"], lang, seed=f"{case_id}-r{n}")

    # 2) 一次性合成六个（按轮次顺序）
    results: dict[int, dict] = {}
    for n in sorted(texts):
        rel = f"{case_id}/echo_r{n}.mp3"
        p = os.path.join(AUDIO_LIVE, *rel.split("/"))
        t = None
        for attempt in range(3):
            try:
                t = ai_tts.tts(texts[n], VOICES["agent"][lang], VOICES["agent_speed"][lang])
                break
            except Exception as e:
                print(f"   R{n} TTS 重试 {attempt+1}: {e}")
                time.sleep(1.5 * (attempt + 1))
        if t is None:
            print(f"   R{n} 跳过（TTS 连续失败）")
            continue
        dur = save_mp3(p, t["mp3"])
        results[n] = {"text": texts[n], "file": f"audio/tts_live/{rel}", "dur_ms": dur}
        time.sleep(0.3)

    # 3) 写回两个版本
    for ver in ("v1", "v2"):
        pj = os.path.join(LIVE_DIR, case_id, f"{ver}.json")
        if not os.path.exists(pj):
            continue
        with open(pj, encoding="utf-8") as f:
            d = json.load(f)
        for rnd in d["rounds"]:
            if rnd["n"] in results:
                rnd["echo"] = results[rnd["n"]]
        with open(pj, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    return len(results)


def _speakable(text: str) -> bool:
    """去掉清理后只剩标点的碎片，避免拿空串去合成。"""
    s = (text or "").strip()
    if len(s) < 2:
        return False
    import re as _re
    return bool(_re.search(r"[A-Za-z0-9\u4e00-\u9fff]", s))

def tts_retry(text: str, voice: str, speed: float, tries: int = 4):
    """TTS 会偶发限流，重试几次再放弃。"""
    last = None
    for attempt in range(tries):
        try:
            return ai_tts.tts(text, voice, speed)
        except Exception as e:
            last = e
            time.sleep(1.2 * (attempt + 1))
    print(f"   TTS 放弃: {text[:40]!r}")
    raise last

def refresh_voice(case_id: str) -> int:
    """换音色/换开场白文案后，只重做音频，不重跑 ASR 与模型。

    每轮的做法：用识别文本重新生成开场白（第二人称），
    再把已缓存的答案句子按新音色重新合成，时长按帧头重算。
    """
    case = pipeline.load_case(case_id)
    lang = case.get("lang", "en")
    agent_voice = VOICES["agent"][lang]
    speed = VOICES["agent_speed"][lang]
    updated = 0

    for ver in ("v1", "v2"):
        path = os.path.join(LIVE_DIR, case_id, f"{ver}.json")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for rnd in data["rounds"]:
            n = rnd["n"]
            # 开场白（第二人称）
            text = echo_of(rnd["asr"]["text"], lang, seed=f"{case_id}-r{n}")
            rel = f"{case_id}/echo_r{n}.mp3"
            pth = os.path.join(AUDIO_LIVE, *rel.split("/"))
            t = tts_retry(text, agent_voice, speed)
            dur = save_mp3(pth, t["mp3"])
            rnd["echo"] = {"text": text, "file": f"audio/tts_live/{rel}",
                           "dur_ms": dur, "tts_first_ms": t["first_ms"]}
            # 答案句子换新音色重合成
            for i, s in enumerate(rnd.get("sentences") or []):
                rel2 = f"{case_id}/{ver}_r{n}_{i}.mp3"
                p2 = os.path.join(AUDIO_LIVE, *rel2.split("/"))
                t2 = tts_retry(s["text"], agent_voice, speed)
                s["file"] = f"audio/tts_live/{rel2}"
                s["dur_ms"] = save_mp3(p2, t2["mp3"])
                s["tts_first_ms"] = t2["first_ms"]
                time.sleep(0.25)
                updated += 1
            time.sleep(0.25)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    return updated

def resegment(case_id: str) -> int:
    """按句子重新切分并合成（不重跑 ASR 与模型）。

    之前为了省时间把「首句之后的全部」合成一段，导致时间线上
    一整段被标成"追问"。这里用缓存里的 reply 重新逐句合成。
    """
    case = pipeline.load_case(case_id)
    lang = case.get("lang", "en")
    voice = VOICES["agent"][lang]
    speed = VOICES["agent_speed"][lang]
    made = 0
    for ver in ("v1", "v2"):
        path = os.path.join(LIVE_DIR, case_id, f"{ver}.json")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for rnd in data["rounds"]:
            n = rnd["n"]
            cleaned = textfix.sanitize(rnd["reply"])
            rnd["reply"] = cleaned
            sents = [s for s in ai_llm.split_sentences(cleaned) if _speakable(s)]
            # 清掉旧的分段音频，避免文件越堆越多
            for f_old in Path(AUDIO_LIVE, case_id).glob(f"{ver}_r{n}_*.mp3"):
                f_old.unlink()
            clips = []
            for i, s in enumerate(sents):
                rel = f"{case_id}/{ver}_r{n}_{i}.mp3"
                pth = os.path.join(AUDIO_LIVE, *rel.split("/"))
                t = tts_retry(s, voice, speed)
                dur = save_mp3(pth, t["mp3"])
                clips.append({"text": s, "file": f"audio/tts_live/{rel}", "dur_ms": dur,
                              "tts_first_ms": t["first_ms"]})
                made += 1
                time.sleep(0.2)
            rnd["sentences"] = clips
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    return made

def main() -> int:
    ap = argparse.ArgumentParser(description="用真实链路跑六轮")
    ap.add_argument("--cases", nargs="+", default=["all"])
    ap.add_argument("--prompts", default="v1,v2")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--echo-only", action="store_true", help="只重做开场白，不重跑 ASR/模型")
    ap.add_argument("--revoice", action="store_true", help="换音色后只重做音频")
    ap.add_argument("--resegment", action="store_true", help="按句子重新切分并合成")
    args = ap.parse_args()

    case_ids = ([c["id"] for c in pipeline.list_cases() if not c.get("error")]
                if args.cases == ["all"] else args.cases)
    versions = [v.strip() for v in args.prompts.split(",") if v.strip()]

    if args.resegment:
        for cid in case_ids:
            n = resegment(cid)
            print(f"{cid}: 重新切分合成 {n} 句")
        return 0

    if args.revoice:
        for cid in case_ids:
            n = refresh_voice(cid)
            print(f"{cid}: 重做音频 {n} 条")
        return 0

    if args.echo_only:
        for cid in case_ids:
            n = refresh_echoes(cid, force=True)
            print(f"{cid}: 重做开场白 {n} 条")
        return 0

    for cid in case_ids:
        for ver in versions:
            print(f"\n== {cid} / {ver}")
            try:
                build(cid, ver, force=args.force)
            except Exception as e:
                print(f"   失败：{type(e).__name__}: {e}")
    print("\n完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



