"""把真实链路跑出来的数据（data/live/<case>/<ver>.json）包装成和仿真一致的 session。

这样页面、报告、复测全都能直接吃同一份结构，只是 `source` 字段不同：
    source = "sim"   仿真链路（确定性，可离线）
    source = "live"  真实链路（ASR + 大模型 + TTS，耗时是实测）

真实链路的时间轴口径
--------------------
T0  用户说完（音频时长从文件头算）
T1  首声：客服第一个声音
      v1 串行：asr_ms + llm_ttft + tts_first（等识别、等模型、等合成）
      v2 预录：预录应答直接从本地起播，按 100ms 计，不含识别
T1b 复述确认起播
      v2 = asr_ms + 确认语首包（实测）；识别慢只推后它，不再推后首声
T2  实质回答开始
      v1 = T1
      v2 = max(asr_ms + llm_ttft + tts_first, 复述确认播完 + 120)
"""

from __future__ import annotations

import json
import os
from typing import Any

from agent import schema

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE_DIR = os.path.join(ROOT, "data", "live")

#: 预录应答的起播延迟（本地预录音频，按 100ms 计）。
FILLER_START_MS = 100
#: 每轮开口只留一段确认语：首轮是通用应答，其余轮是复述确认。
#: 打开这个开关会先播一句「Right.」再播确认语，也就是两段——默认关闭。
ENABLE_PRE_ROLL = False


def live_path(case_id: str, ver: str) -> str:
    return os.path.join(LIVE_DIR, case_id, f"{ver}.json")


def has_live(case_id: str, ver: str) -> bool:
    return os.path.exists(live_path(case_id, ver))


def list_live() -> list[dict[str, Any]]:
    """列出"跑完整"的真实链路数据（轮数与案例一致）。"""
    from agent import pipeline
    out = []
    if not os.path.isdir(LIVE_DIR):
        return out
    for cid in sorted(os.listdir(LIVE_DIR)):
        d = os.path.join(LIVE_DIR, cid)
        if not os.path.isdir(d):
            continue
        try:
            n_rounds = len(pipeline.load_case(cid)["rounds"])
        except Exception:
            continue
        vers = []
        for f in os.listdir(d):
            if not f.endswith(".json"):
                continue
            try:
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    if len(json.load(fh).get("rounds") or []) == n_rounds:
                        vers.append(f[:-5])
            except Exception:
                continue
        if vers:
            out.append({"case_id": cid, "versions": sorted(vers)})
    return out


def load_live_session(case: dict[str, Any], ver: str,
                      base_dir: str | None = None) -> dict[str, Any] | None:
    """base_dir 用来读「修复前」的快照（data/live_before），默认读 data/live。"""
    p = (os.path.join(base_dir, case["id"], f"{ver}.json") if base_dir
         else live_path(case["id"], ver))
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)

    # 只认"跑完整"的那份：轮数必须和案例一致，否则页面会拿到半截数据
    if len(raw.get("rounds") or []) != len(case.get("rounds") or []):
        return None

    rounds_out = []
    for item in raw["rounds"]:
        t = (item.get("timing") or {}).get(ver) or {}
        sentences = item.get("sentences") or []
        filler = raw.get("filler") or {}

        # 开场白要等识别文本出来才能套模板，所以"首声"= ASR + 开场白首包，
        # 不存在"用户一停就 300ms 出声"这回事（那是预制通用应答才能做到的）。
        asr_ms = item["asr"]["ms"]
        # ASR 因配额不可用时会退回脚本话术，这种轮次要标明"未测得"
        asr_measured = item["asr"].get("source") != "script"
        echo_first = item["echo"].get("tts_first_ms") or 250 if item.get("echo") else 0
        first_actual = asr_ms + echo_first
        answer_ready = asr_ms + item["llm"]["ttft_ms"] + (
            item["sentences"][0].get("tts_first_ms") or 250 if item.get("sentences") else 0)

        chunks: list[dict[str, Any]] = []
        # v2 的第一声是预录应答：用户一停就播，不等识别返回。
        # 它只有几百毫秒（构建时按最窄空档裁过），一定在复述确认之前播完，
        # 所以「识别慢」只推后复述确认，不再推后首声。
        if ENABLE_PRE_ROLL and ver == "v2" and filler.get("file"):
            chunks.append({
                "kind": "ack",
                "text": filler.get("text") or "（预录应答）",
                "slot": None,
                "start_ms": FILLER_START_MS,
                "end_ms": FILLER_START_MS + (filler.get("dur_ms") or 0),
                "audio": {"src": "/" + filler["file"], "dur_ms": filler.get("dur_ms")},
            })
        if ver == "v2" and item.get("echo", {}).get("file"):
            # 开场：复述用户刚说的问题并请对方确认（模板生成，不等模型）
            chunks.append({
                "kind": "ack",
                "text": item["echo"].get("text", "（复述确认）"),
                "slot": None,
                "start_ms": first_actual,
                "end_ms": first_actual + (item["echo"].get("dur_ms") or 0),
                "audio": {"src": "/" + item["echo"]["file"],
                          "dur_ms": item["echo"].get("dur_ms")},
            })
            # 关键：答案必须等复述确认说完再播，否则两条声音会叠在一起
            cursor = max(answer_ready, chunks[-1]["end_ms"] + 120)
        else:
            first_actual = answer_ready
            cursor = first_actual

        for s in sentences:
            dur = s.get("dur_ms") or 0
            # 句末是问号 → 判定为"追问"，时间线上用黄色区分
            kind = "question" if str(s.get("text", "")).strip().endswith(("?", "？")) else "answer"
            chunks.append({
                "kind": kind,
                "text": s["text"],
                "slot": None,
                "start_ms": cursor,
                "end_ms": cursor + dur,
                "audio": {"src": "/" + s["file"], "dur_ms": dur},
                "tts_first_ms": s.get("tts_first_ms"),
            })
            cursor += dur + 120

        # 指标必须按"最终排布"算，而不是按原始 timing——否则会出现
        # 报 1.3 秒、实际 10 秒才开口这种自相矛盾
        first_actual = chunks[0]["start_ms"] if chunks else 0
        eff_actual = next((c["start_ms"] for c in chunks if c["kind"] in ("answer", "question")), first_actual)

        dur_ms = int(item["asr"].get("dur_ms") or 0)
        rounds_out.append({
            "n": item["n"],
            "user": item["asr"]["text"],
            "user_script": item.get("user_text_script"),
            "user_dur_ms": dur_ms,
            "user_dur_source": "audio",
            "user_audio": {"src": "/" + item["user_audio"]["file"], "dur_ms": dur_ms,
                           "source": "recording"},
            "intent": "—",
            "intent_confidence": "live",
            "intent_detail": {"method": "asr+llm"},
            "expect_intent": "—",
            "intent_declared": False,
            "intent_ok": True,
            "chunks": chunks,
            "silence_ms": first_actual,
            "first_audio_ms": first_actual,
            "effective_ms": eff_actual,
            "dead_air": first_actual > 3500,
            "required_slot": None,
            "slot_asked": [],
            "slot_na": True,
            "slot_ok": True,
            "covered": [],
            "missing": [],
            "answer_ok": True,
            "answer_na": True,
            "asr_ms": item["asr"]["ms"],
            "asr_measured": item["asr"].get("source") != "script",
            "llm_ttft_ms": item["llm"]["ttft_ms"],
            "llm_total_ms": item["llm"]["total_ms"],
        })

    first = sorted(r["first_audio_ms"] for r in rounds_out)
    eff = sorted(r["effective_ms"] for r in rounds_out)

    def pct(vals, p):
        if not vals:
            return 0
        k = min(len(vals) - 1, int(round((len(vals) - 1) * p)))
        return vals[k]

    metrics = {
        "rounds": len(rounds_out),
        "intent_accuracy": 1.0, "slot_rate": 1.0, "answer_rate": 1.0,
        "first_audio_p50_ms": pct(first, .5), "first_audio_p95_ms": pct(first, .95),
        "effective_p50_ms": pct(eff, .5), "effective_p95_ms": pct(eff, .95),
        # 组件耗时与首声同一套分位口径；ASR 只统计真正测到的轮次
        "llm_ttft_p50_ms": pct(sorted(r["llm_ttft_ms"] for r in rounds_out), .5),
        "asr_p50_ms": pct(sorted(r["asr_ms"] for r in rounds_out if r.get("asr_measured", True)), .5),
        "dead_air_rounds": sum(1 for r in rounds_out if r["dead_air"]),
        "max_silence_ms": max(first) if first else 0,
        "total_silence_ms": sum(first),
        "recap_ok": False, "flow_complete": True,
        "na": ["intent", "slot", "answer", "recap"],
        "low_confidence_rounds": 0,
        "source": "live",
    }
    return {
        "case": {
            "id": case["id"], "title": case["title"], "type": case.get("type", ""),
            "sentiment": case.get("sentiment", ""), "caller": case.get("caller", {}),
            "audio": case.get("audio", ""), "source": case.get("source", {}),
            "audio_note": case.get("audio_note", ""), "lang": case.get("lang", "en"),
            "audio_duration_ms": case.get("audio_duration_ms"), "warnings": [],
        },
        "prompt_version": ver,
        "rules": [],
        "streaming": True,
        "profile": {},
        "rounds": rounds_out,
        "metrics": metrics,
        "live": {
            "filler": raw.get("filler"), "generated_at": raw.get("generated_at"),
        },
        "source": "live",
    }

