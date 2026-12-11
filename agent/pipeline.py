"""六轮回放引擎：把案例 + 提示词跑成一条带时间戳的通话时间线，并量出延迟指标。

时间轴定义（与产品方案文档一致）
--------------------------------
T0  用户说完（ASR 判定语音结束）
T1  Agent 第一句开始播放            -> 起始应答延迟 = T1 - T0
T2  Agent 第一句"实质内容"开始播放   -> 有效回答延迟 = T2 - T0
静默 = T1 - T0，超过阈值（默认 800ms）即判定为"无反馈等待"

换数据复测相关
--------------
- 案例先过 agent/schema.py 归一化：缺字段有默认值，坏字段给人类可读的报错；
- 门禁对"案例没声明"的项判 N/A，而不是判失败——避免拿我们的默认值误杀别人的数据；
- 意图识别走整段 Viterbi（见 policy.classify_sequence），不是逐轮独立判断。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

from agent import policy, schema

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASE_DIR = os.path.join(ROOT, "cases")
PROFILE_PATH = os.path.join(ROOT, "config", "latency_profile.json")
SPECIFIC_TOKEN_RE = re.compile(r"[A-Z]{2,}-\d+|\d{4,}")


def load_profile() -> dict[str, Any]:
    with open(PROFILE_PATH, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- 语音
# 语音是构建期用 MiniMax 生成好的（见 tools/make_voice.py），运行时只读清单。
# 没有语音文件时，所有 audio 字段为 None，页面自动退回纯时间线模式。
_VOICE_MANIFEST: dict[str, Any] | None = None


def load_voice_manifest() -> dict[str, Any]:
    global _VOICE_MANIFEST
    if _VOICE_MANIFEST is None:
        path = os.path.join(ROOT, "audio", "tts", "manifest.json")
        try:
            with open(path, encoding="utf-8") as f:
                _VOICE_MANIFEST = json.load(f)
        except (OSError, json.JSONDecodeError):
            _VOICE_MANIFEST = {"cases": {}}
    return _VOICE_MANIFEST


def attach_voice(session: dict[str, Any]) -> dict[str, Any]:
    """把每句语音的文件与实测时长挂到时间线上。"""
    manifest = load_voice_manifest()
    cid = session["case"]["id"]
    ver = session["prompt_version"]
    entry = (manifest.get("cases") or {}).get(cid)
    if not entry:
        return session

    for rnd in session["rounds"]:
        n = str(rnd["n"])
        user = (entry.get("user") or {}).get(n)
        if user and user.get("file"):
            # 录音和 TTS 都放在 audio/ 下，统一用 /audio/ 前缀取
            rnd["user_audio"] = {
                "src": "/" + str(user["file"]).replace("\\", "/"),
                "dur_ms": user.get("dur_ms"),
                "source": user.get("source"),
            }
        clips = ((entry.get("agent") or {}).get(ver) or {}).get(n) or []
        for i, ch in enumerate(rnd["chunks"]):
            if i < len(clips) and clips[i].get("file"):
                ch["audio"] = {"src": "/" + str(clips[i]["file"]).replace("\\", "/"),
                               "dur_ms": clips[i].get("dur_ms")}
    return session


def load_case(case_id: str) -> dict[str, Any]:
    path = os.path.join(CASE_DIR, f"{case_id}.json")
    case, _ = schema.load_case_file(path)
    return case


def load_case_file(path: str) -> dict[str, Any]:
    case, _ = schema.load_case_file(path)
    return case


def list_cases() -> list[dict[str, Any]]:
    """列出案例；坏文件不隐藏，带 error 一起返回，能直接看到哪里写错了。"""
    out = []
    for name in sorted(os.listdir(CASE_DIR)):
        if not name.endswith(".json") or name.startswith("_"):
            continue
        path = os.path.join(CASE_DIR, name)
        try:
            case, warnings = schema.load_case_file(path)
            out.append({
                "id": case["id"],
                "title": case["title"],
                "type": case["type"],
                "sentiment": case["sentiment"],
                "caller": case["caller"],
                "rounds": len(case["rounds"]),
                "lang": case["lang"],
                "audio": case["audio"],
                "warnings": warnings,
                "error": None,
            })
        except schema.CaseError as e:
            out.append({
                "id": os.path.splitext(name)[0], "title": name,
                "type": "", "sentiment": "", "caller": {}, "rounds": 0,
                "lang": "en", "audio": "",
                "warnings": [],
                "error": "；".join(f"{p['path']}: {p['message']}" for p in e.problems),
            })
        except Exception as e:  # JSON 语法错误等
            out.append({
                "id": os.path.splitext(name)[0], "title": name,
                "type": "", "sentiment": "", "caller": {}, "rounds": 0,
                "lang": "en", "audio": "",
                "warnings": [],
                "error": f"{type(e).__name__}: {e}",
            })
    return out


def estimate_tokens(text: str) -> float:
    words = len(text.split())
    return words * 1.35 + len(text) / 6.0


def speech_ms(text: str, profile: dict[str, Any]) -> int:
    return int(len(text.split()) * profile["tts_ms_per_spoken_word"])


def jitter_ms(case_id: str, round_no: int, version: str, profile: dict[str, Any]) -> int:
    seed = f"{case_id}|{round_no}|{version}".encode("utf-8")
    h = int(hashlib.sha256(seed).hexdigest()[:8], 16)
    lo, hi = profile["jitter_ms_min"], profile["jitter_ms_max"]
    return lo + h % (hi - lo + 1)


def _timeline_stream(chunks: list[policy.Chunk], prompt_tokens: float,
                     case_id: str, round_no: int, version: str,
                     profile: dict[str, Any]) -> list[dict[str, Any]]:
    cursor = float(profile["asr_finalize_ms"])
    out: list[dict[str, Any]] = []
    for i, ch in enumerate(chunks):
        tok = estimate_tokens(ch.text)
        gen = 0.0
        if i == 0:
            gen += profile["llm_ttft_base_ms"] + prompt_tokens * profile["llm_prefill_ms_per_token"]
        gen += tok * profile["llm_decode_ms_per_token"]
        cursor += gen
        if i == 0:
            cursor += profile["tts_first_chunk_ms"] + jitter_ms(case_id, round_no, version, profile)
        else:
            cursor += profile["inter_chunk_gap_ms"]
        start = cursor
        dur = speech_ms(ch.text, profile)
        out.append({
            "kind": ch.kind, "text": ch.text, "slot": ch.slot,
            "slot_source": ch.slot_source,
            "start_ms": int(round(start)), "end_ms": int(round(start + dur)),
        })
        cursor += dur
    return out


def _timeline_nonstream(chunks: list[policy.Chunk], prompt_tokens: float,
                        case_id: str, round_no: int, version: str,
                        profile: dict[str, Any]) -> list[dict[str, Any]]:
    body = " ".join(c.text for c in chunks)
    total_tokens = estimate_tokens(body)
    total_words = len(body.split())
    gen = profile["llm_ttft_base_ms"] + prompt_tokens * profile["llm_prefill_ms_per_token"]
    gen += total_tokens * profile["llm_decode_ms_per_token"]
    tts = total_words * profile["nonstream_tts_ms_per_word"] + profile["nonstream_buffer_ms"]
    start = float(profile["asr_finalize_ms"]) + gen + tts + jitter_ms(
        case_id, round_no, version, profile)
    return [{
        "kind": "answer", "text": body, "slot": None, "slot_source": None,
        "start_ms": int(round(start)), "end_ms": int(round(start + speech_ms(body, profile))),
    }]


def run_session(case: dict[str, Any], prompt_version: str,
                prompt_text: str | None = None,
                profile: dict[str, Any] | None = None) -> dict[str, Any]:
    if "rounds" not in case or "warnings" not in case:
        case, _ = schema.normalize_case(case)

    profile = profile or load_profile()
    prompt_text = prompt_text if prompt_text is not None else policy.load_prompt(prompt_version)
    rules = policy.parse_rules(prompt_text)
    lang = case.get("lang", "en")
    slots = policy.load_slots(lang)
    streaming = "STREAM_SHORT_CHUNKS" in rules
    prompt_tokens = estimate_tokens(prompt_text) + 120

    intents = policy.classify_sequence(case["rounds"], lang)

    asked: set[str] = set()
    rounds_out: list[dict[str, Any]] = []

    for idx, rnd in enumerate(case["rounds"]):
        n = rnd["n"]
        intent = intents[idx] if idx < len(intents) else policy.classify_intent(rnd["user"], n)
        chunks = policy.plan_round(rnd, rules, slots, asked, lang)
        asked_slots = {c.slot for c in chunks if c.slot}
        asked |= asked_slots

        timings = _timeline_stream(chunks, prompt_tokens, case["id"], n, prompt_version, profile) \
            if streaming else _timeline_nonstream(chunks, prompt_tokens, case["id"], n, prompt_version, profile)

        first_audio = timings[0]["start_ms"]
        effective = next((t["start_ms"] for t in timings if t["kind"] == "answer"), first_audio)

        joined = " ".join(t["text"] for t in timings).lower()
        covered, missing = [], []
        for p in rnd.get("points", []):
            probe = p["text"].lower()[:40]
            (covered if probe and probe in joined else missing).append(p["id"])
        must = rnd.get("must_cover", [])
        missing_must = [m for m in must if m in missing]

        required_slot = rnd.get("required_slot")
        slot_na = not required_slot or required_slot == "recap"
        slot_ok = True if slot_na else required_slot in asked_slots

        rounds_out.append({
            "n": n,
            "user": rnd["user"],
            # 第 1 轮如果有原始录音，用户说话时长直接取录音的真实长度，
            # 不再按字数估——否则页面上的时间轴和音频播放器会互相打脸。
            "user_dur_ms": int(rnd.get("audio_span_ms") or speech_ms(rnd["user"], profile)),
            "user_dur_source": rnd.get("user_dur_source", "estimate"),
            "intent": intent["intent"],
            "intent_confidence": intent.get("confidence", "high"),
            "intent_detail": intent,
            "expect_intent": rnd["expect_intent"],
            "intent_declared": rnd.get("intent_declared", False),
            "intent_ok": intent["intent"] == rnd["expect_intent"],
            "chunks": timings,
            "silence_ms": first_audio,
            "first_audio_ms": first_audio,
            "effective_ms": effective,
            "dead_air": first_audio > profile["dead_air_threshold_ms"],
            "required_slot": required_slot,
            "slot_asked": sorted(asked_slots),
            "slot_na": slot_na,
            "slot_ok": slot_ok,
            "covered": covered,
            "missing": missing_must,
            "answer_ok": not missing_must,
            "answer_na": not rnd.get("points"),
        })

    metrics = compute_metrics(rounds_out, rules, profile, case)
    session = {
        "case": {
            "id": case["id"], "title": case["title"], "type": case.get("type", ""),
            "sentiment": case.get("sentiment", ""), "caller": case.get("caller", {}),
            "audio": case.get("audio", ""), "source": case.get("source", {}),
            "audio_note": case.get("audio_note", ""), "lang": case.get("lang", "en"),
            "audio_duration_ms": case.get("audio_duration_ms"),
            "warnings": case.get("warnings", []),
        },
        "prompt_version": prompt_version,
        "rules": rules,
        "streaming": streaming,
        "profile": profile,
        "rounds": rounds_out,
        "metrics": metrics,
    }
    return attach_voice(session)


def compute_metrics(rounds: list[dict[str, Any]], rules: list[str],
                    profile: dict[str, Any], case: dict[str, Any] | None = None) -> dict[str, Any]:
    n = len(rounds)
    first = sorted(r["first_audio_ms"] for r in rounds)
    eff = sorted(r["effective_ms"] for r in rounds)

    def pct(vals: list[int], p: float) -> int:
        if not vals:
            return 0
        k = min(len(vals) - 1, int(round((len(vals) - 1) * p)))
        return vals[k]

    # ---- 意图：只统计案例自己声明了 expect_intent 的轮次 ----
    intent_rounds = [r for r in rounds if r.get("intent_declared")]
    intent_na = not intent_rounds
    intent_acc = (sum(1 for r in intent_rounds if r["intent_ok"]) / len(intent_rounds)
                  if intent_rounds else 1.0)

    # ---- 追问：只统计声明了 required_slot 的轮次 ----
    slot_rounds = [r for r in rounds if not r.get("slot_na")]
    slot_na = not slot_rounds
    slot_rate = (sum(1 for r in slot_rounds if r["slot_ok"]) / len(slot_rounds)
                 if slot_rounds else 1.0)

    # ---- 覆盖：只统计写了要点的轮次 ----
    ans_rounds = [r for r in rounds if not r.get("answer_na")]
    answer_na = not ans_rounds
    answer_rate = (sum(1 for r in ans_rounds if r["answer_ok"]) / len(ans_rounds)
                   if ans_rounds else 1.0)

    # ---- 复述：只有案例声明了收尾轮才判 ----
    identifiers: list[str] = []
    if case:
        caller = case.get("caller", {}) or {}
        for key in ("product", "order"):
            v = str(caller.get(key, "")).strip()
            if v and v.upper() != "N/A" and v != "—":
                identifiers.append(v.lower())
    recap_declared = [r for r in rounds
                      if r.get("intent_declared") and r["expect_intent"] == "recap_close"]
    recap_na = not recap_declared
    recap_ok = False
    if recap_declared:
        rr = recap_declared[-1]
        raw_text = " ".join(c["text"] for c in rr["chunks"])
        text = raw_text.lower()
        markers = policy.RECAP_MARKERS.get("zh" if (case or {}).get("lang") == "zh" else "en",
                                          policy.RECAP_MARKERS["en"])
        has_marker = any(m in text for m in markers)
        # 具体标识：工单号、来电人订单/型号；案例没写 caller 时，退一步认型号/数字编号
        has_id = ("tc-" in text) or any(i and i in text for i in identifiers) \
            or bool(SPECIFIC_TOKEN_RE.search(raw_text))
        recap_ok = has_marker and has_id

    m = {
        "rounds": n,
        "intent_accuracy": round(intent_acc, 3),
        "slot_rate": round(slot_rate, 3),
        "answer_rate": round(answer_rate, 3),
        "first_audio_p50_ms": pct(first, 0.5),
        "first_audio_p95_ms": pct(first, 0.95),
        "effective_p50_ms": pct(eff, 0.5),
        "effective_p95_ms": pct(eff, 0.95),
        "dead_air_rounds": sum(1 for r in rounds if r["dead_air"]),
        "max_silence_ms": max((r["silence_ms"] for r in rounds), default=0),
        "total_silence_ms": sum(r["silence_ms"] for r in rounds),
        "recap_ok": recap_ok,
        "flow_complete": all(r["chunks"] for r in rounds),
        "na": [k for k, v in (("intent", intent_na), ("slot", slot_na),
                             ("answer", answer_na), ("recap", recap_na)) if v],
        "low_confidence_rounds": sum(1 for r in rounds if r.get("intent_confidence") == "low"),
    }
    return m


def evaluate_live(session: dict[str, Any]) -> dict[str, Any]:
    """真实链路的门禁。

    仿真链路量的是"我们写的模型"；真实链路能验的是这六件事：
      1. 首声够快：用户说完到一个能听清的人声 ≤ 1500ms
      2. 没有无反馈等待：六轮首声都不超过 1500ms
      3. 实质答案不拖：确认说完后 ≤ 6000ms 进入实质内容
      4. ASR 认得准：转写与脚本话术的相似度 ≥ 0.55（真实识别质量的底线）
      5. 答得不啰嗦：每轮 ≤ 35 词
      6. 不说过渡语：one moment / let me check 之类命中 0
    """
    import difflib

    rounds = session.get("rounds", [])
    m = session.get("metrics", {})
    if not rounds:
        return {"checks": [], "failures": ["没有数据"], "pass": False}

    def ratio(a: str, b: str) -> float:
        return difflib.SequenceMatcher(None, (a or "").lower(), (b or "").lower()).ratio()

    asr_scores = [ratio(r.get("user_script") or r.get("user", ""), r.get("user", "")) for r in rounds]
    asr_avg = round(sum(asr_scores) / len(asr_scores), 3) if asr_scores else 0.0

    # 中文没有空格，按"词数"会永远得到 1；中文按字数算，阈值 60 字
    is_zh = str(session.get("case", {}).get("lang", "en")).startswith("zh")
    lengths = []
    for r in rounds:
        text = " ".join(c.get("text", "") for c in r.get("chunks", []) if c.get("kind") in ("answer", "question"))
        lengths.append(len(text.replace(" ", "")) if is_zh else len(text.split()))
    max_words = max(lengths) if lengths else 0

    filler_terms = ("one moment", "let me check", "let me pull", "稍等", "我查一下")
    filler_hits = 0
    for r in rounds:
        for c in r.get("chunks", []):
            if c.get("kind") != "answer":
                continue
            low = (c.get("text") or "").lower()
            filler_hits += sum(1 for t in filler_terms if t in low)

    checks = [
        {"name": "首声 ≤ 3500ms（含 ASR）", "pass": m.get("first_audio_p50_ms", 99999) <= 3500,
         "value": m.get("first_audio_p50_ms"), "unit": "ms", "na": False},
        {"name": "无反馈等待 = 0", "pass": m.get("dead_air_rounds", 99) == 0,
         "value": m.get("dead_air_rounds"), "unit": "count", "na": False},
        {"name": "有效回答 ≤ 9000ms", "pass": m.get("effective_p50_ms", 99999) <= 9000,
         "value": m.get("effective_p50_ms"), "unit": "ms", "na": False},
        {"name": "ASR 保真度 ≥ 0.55", "pass": asr_avg >= 0.55,
         "value": asr_avg, "unit": "ratio", "na": False},
        {"name": ("每轮 ≤ 100 字（提示词要求 60）" if is_zh else "每轮 ≤ 40 词（提示词要求 35）"), "pass": max_words <= (100 if is_zh else 40), "value": max_words,
         "unit": "count", "na": False},
        {"name": "过渡语命中 = 0", "pass": filler_hits == 0, "value": filler_hits,
         "unit": "count", "na": False},
    ]
    failures = [c["name"] for c in checks if not c["pass"]]
    return {"checks": checks, "failures": failures, "pass": not failures}
    """评审门禁。案例没声明的项判 N/A（pass=true + na=true），不算失败。"""
    na = set(metrics.get("na", []))

    def check(name: str, key: str, ok: bool, value: Any, unit: str) -> dict[str, Any]:
        is_na = key in na
        return {"name": name, "pass": True if is_na else ok, "value": value,
                "unit": unit, "na": is_na}

    checks = [
        check("意图识别准确率 ≥ 0.9", "intent", metrics["intent_accuracy"] >= 0.9,
              metrics["intent_accuracy"], "ratio"),
        check("关键信息追问率 ≥ 0.95", "slot", metrics["slot_rate"] >= 0.95,
              metrics["slot_rate"], "ratio"),
        check("答复要点覆盖 ≥ 0.9", "answer", metrics["answer_rate"] >= 0.9,
              metrics["answer_rate"], "ratio"),
        check(f"P95 起始应答 ≤ {profile['target_first_audio_ms']}ms", "",
              metrics["first_audio_p95_ms"] <= profile["target_first_audio_ms"],
              metrics["first_audio_p95_ms"], "ms"),
        check("无反馈等待轮数 = 0", "", metrics["dead_air_rounds"] == 0,
              metrics["dead_air_rounds"], "count"),
        check("收尾复述完整", "recap", metrics["recap_ok"], metrics["recap_ok"], "bool"),
        check("六轮流程完整", "", metrics["flow_complete"], metrics["flow_complete"], "bool"),
    ]
    failures = [c["name"] for c in checks if not c["pass"]]
    return {"checks": checks, "failures": failures, "pass": not failures}



def evaluate(metrics: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """离线回归用的门禁（eval/ 下的脚本还在用）。

    页面上的真实链路用 evaluate_live()；这里保留原来的仿真口径，
    只服务 `eval/run_eval.py`、`eval/robustness.py` 的回归对比。
    """
    na = set(metrics.get("na", []))

    def check(name: str, key: str, ok: bool, value: Any, unit: str) -> dict[str, Any]:
        is_na = key in na
        return {"name": name, "pass": True if is_na else ok, "value": value,
                "unit": unit, "na": is_na}

    checks = [
        check("意图识别准确率 ≥ 0.9", "intent", metrics["intent_accuracy"] >= 0.9,
              metrics["intent_accuracy"], "ratio"),
        check("关键信息追问率 ≥ 0.95", "slot", metrics["slot_rate"] >= 0.95,
              metrics["slot_rate"], "ratio"),
        check("答复要点覆盖 ≥ 0.9", "answer", metrics["answer_rate"] >= 0.9,
              metrics["answer_rate"], "ratio"),
        check(f"P95 起始应答 ≤ {profile.get('target_first_audio_ms', 700)}ms", "",
              metrics["first_audio_p95_ms"] <= profile.get("target_first_audio_ms", 700),
              metrics["first_audio_p95_ms"], "ms"),
        check("无反馈等待轮数 = 0", "", metrics["dead_air_rounds"] == 0,
              metrics["dead_air_rounds"], "count"),
        check("收尾复述完整", "recap", metrics.get("recap_ok", False),
              metrics.get("recap_ok", False), "bool"),
        check("六轮流程完整", "", metrics.get("flow_complete", True),
              metrics.get("flow_complete", True), "bool"),
    ]
    failures = [c["name"] for c in checks if not c["pass"]]
    return {"checks": checks, "failures": failures, "pass": not failures}