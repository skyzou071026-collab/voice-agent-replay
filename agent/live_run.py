"""一遍实时生成：ASR 一结束，开场白合成与模型思考同时开始。

和"离线打包"那条路的区别
------------------------
离线用 tools/build_live.py，把六轮跑完、音频落盘，页面端只读文件；
这里是**现场跑一遍**：每轮真的调 ASR、真的让模型生成、真的合成语音，
每个耗时都是当场测出来的。

并行点（这也是"减少等待"的关键）
--------------------------------
        ASR 完成
           │
           ├──► 开场白 TTS  ┐ 并行
           └──► 模型生成    ┘
                    │
        T1 = ASR + 开场白首包（用户听到第一个声音）
        T2 = max(T1 + 开场白时长, ASR + 模型首字 + 答案首包)
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from agent import llm, minimax, opener, pipeline, policy, textfix

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUDIO_LIVE = os.path.join(ROOT, "audio", "tts_live")
OPENING_MS = 300


def _user_audio(case: dict, rnd: dict) -> str:
    manifest = pipeline.load_voice_manifest()
    entry = (manifest.get("cases") or {}).get(case["id"]) or {}
    rec = (entry.get("user") or {}).get(str(rnd["n"]))
    if not rec:
        raise RuntimeError(f"{case['id']} R{rnd['n']} 缺少用户音频")
    return os.path.join(ROOT, *rec["file"].split("/"))


def _save(name: str, data: bytes) -> str:
    path = os.path.join(AUDIO_LIVE, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return "audio/tts_live/" + name.replace("\\", "/")


def run_once(case: dict | str, ver: str = "v2",
             progress: Callable[[int, str], None] | None = None) -> dict[str, Any]:
    if isinstance(case, str):
        case = pipeline.load_case(case)
    case_id = case["id"]
    lang = case.get("lang", "en")
    system = policy.prompt_for(ver, lang)
    voice = opener.VOICES["agent"][lang]
    speed = opener.VOICES["agent_speed"][lang]

    history: list[dict[str, str]] = []
    rounds: list[dict[str, Any]] = []
    stamp = time.strftime("%H%M%S")

    for idx, rnd in enumerate(case["rounds"], start=1):
        n = rnd["n"]
        if progress:
            progress(idx, f"R{n} 语音识别")
        wav = _user_audio(case, rnd)

        t0 = time.perf_counter()
        asr = minimax.asr(wav)
        asr_ms = asr["ms"]
        history.append({"role": "user", "content": asr["text"]})

        echo_text = opener.echo_of(asr["text"], lang, seed=f"{case_id}-r{n}")

        # ---- 并行：开场白合成 与 模型生成 同时开始 ----
        if progress:
            progress(idx, f"R{n} 开场白 + 模型并行生成")
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_echo = ex.submit(minimax.tts, echo_text, voice, speed)
            f_llm = ex.submit(llm.chat, system, history, 700, 0.3)
            echo_res = f_echo.result()
            reply = f_llm.result()
        history.append({"role": "assistant", "content": reply["text"]})

        echo_file = _save(f"{case_id}/live_{stamp}_echo_r{n}.mp3", echo_res["mp3"])
        echo_dur = minimax.mp3_ms(echo_res["mp3"])

        # ---- 答案：首句单独合成，其余整段 ----
        if progress:
            progress(idx, f"R{n} 合成回答")
        cleaned = textfix.sanitize(reply["text"])
        reply["text"] = cleaned
        sents = minimax.split_sentences(cleaned)
        groups = [x for x in sents if x.strip()]
        clips = []
        first_answer_ms = None
        for i, g in enumerate(groups):
            t = minimax.tts(g, voice, speed)
            f = _save(f"{case_id}/live_{stamp}_{ver}_r{n}_{i}.mp3", t["mp3"])
            if first_answer_ms is None:
                first_answer_ms = t["first_ms"]
            clips.append({"text": g, "file": f, "dur_ms": minimax.mp3_ms(t["mp3"]),
                          "tts_first_ms": t["first_ms"]})

        # ---- 排布时间轴（严格串行，不叠音）----
        t1 = asr_ms + echo_res["first_ms"]
        t2 = max(t1 + echo_dur + 120, asr_ms + reply["ttft_ms"] + (first_answer_ms or 0))
        chunks = [{
            "kind": "ack", "text": echo_text, "slot": None,
            "start_ms": t1, "end_ms": t1 + echo_dur,
            "audio": {"src": "/" + echo_file, "dur_ms": echo_dur},
        }]
        cursor = t2
        for c in clips:
            kind = "question" if str(c["text"]).strip().endswith(("?", "？")) else "answer"
            chunks.append({
                "kind": kind, "text": c["text"], "slot": None,
                "start_ms": cursor, "end_ms": cursor + c["dur_ms"],
                "audio": {"src": "/" + c["file"], "dur_ms": c["dur_ms"]},
            })
            cursor += c["dur_ms"] + 120

        rounds.append({
            "n": n,
            "user": asr["text"],
            "user_script": rnd["user"],
            "user_dur_ms": int((asr.get("dur_s") or 0) * 1000),
            "user_dur_source": "audio",
            "user_audio": {"src": "/" + os.path.relpath(wav, ROOT).replace("\\", "/"),
                           "dur_ms": int((asr.get("dur_s") or 0) * 1000), "source": "recording"},
            "intent": "—", "intent_confidence": "live", "intent_detail": {},
            "expect_intent": "—", "intent_declared": False, "intent_ok": True,
            "chunks": chunks,
            "silence_ms": t1, "first_audio_ms": t1, "effective_ms": t2,
            "dead_air": t1 > 3500,
            "required_slot": None, "slot_asked": [], "slot_na": True, "slot_ok": True,
            "covered": [], "missing": [], "answer_ok": True, "answer_na": True,
            "asr_ms": asr_ms, "llm_ttft_ms": reply["ttft_ms"], "llm_total_ms": reply["total_ms"],
            "real": True,
        })

    first = sorted(r["first_audio_ms"] for r in rounds)
    eff = sorted(r["effective_ms"] for r in rounds)

    def pct(vals, p):
        k = min(len(vals) - 1, int(round((len(vals) - 1) * p)))
        return vals[k] if vals else 0

    metrics = {
        "rounds": len(rounds),
        "intent_accuracy": 1.0, "slot_rate": 1.0, "answer_rate": 1.0,
        "first_audio_p50_ms": pct(first, .5), "first_audio_p95_ms": pct(first, .95),
        "effective_p50_ms": pct(eff, .5), "effective_p95_ms": pct(eff, .95),
        # 组件耗时与首声同一套分位口径；ASR 只统计真正测到的轮次
        "llm_ttft_p50_ms": pct(sorted(r["llm_ttft_ms"] for r in rounds), .5),
        "asr_p50_ms": pct(sorted(r["asr_ms"] for r in rounds if r.get("asr_measured", True)), .5),
        "dead_air_rounds": sum(1 for r in rounds if r["dead_air"]),
        "max_silence_ms": max(first) if first else 0,
        "total_silence_ms": sum(first),
        "recap_ok": False, "flow_complete": True,
        "na": ["intent", "slot", "answer", "recap"],
        "low_confidence_rounds": 0,
        "source": "live",
    }
    session = {
        "case": {
            "id": case["id"], "title": case["title"], "type": case.get("type", ""),
            "sentiment": case.get("sentiment", ""), "caller": case.get("caller", {}),
            "audio": case.get("audio", ""), "source": case.get("source", {}),
            "audio_note": case.get("audio_note", ""), "lang": lang,
            "audio_duration_ms": case.get("audio_duration_ms"), "warnings": [],
        },
        "prompt_version": ver, "rules": policy.parse_rules(system),
        "streaming": True, "profile": {},
        "rounds": rounds, "metrics": metrics,
        "live": {"model": llm.provider(), "asr_model": minimax.ASR_MODEL,
                 "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "realtime": True},
        "source": "live",
    }
    return session
