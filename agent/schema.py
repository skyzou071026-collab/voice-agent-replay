"""案例装载与校验：让"换一组数据"这件事不会把原型打崩。

设计原则
--------
1. **能猜的就猜，猜不了就说清楚**：缺 `audio`、缺 `caller`、缺 `kind` 都能跑；
   缺 `rounds` 或 `user` 这种硬字段，抛 CaseError 并指出是第几轮的第几个字段。
2. **声明与推测分开**：`expect_intent` / `must_cover` 若由案例自己写了，记为 declared，
   门禁按声明的判；若是我们补的默认值，记为 inferred，门禁对这类项判 N/A 而不是判失败。
   否则一份结构不同但同样正确的案例，会被我们的默认值误杀。
3. 归一化后的案例是"唯一真相"，后面的 pipeline 只认这个结构。
"""

from __future__ import annotations

import os
import re
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: 六轮流程的默认意图（案例没写 expect_intent 时用它兜底）
ROUND_PRIOR = {
    1: "identity_and_need",
    2: "fact_check",
    3: "issue_clarify",
    4: "resolution",
    5: "timing_commitment",
    6: "recap_close",
}

CANONICAL_INTENTS = [
    "identity_and_need",
    "fact_check",
    "issue_clarify",
    "resolution",
    "timing_commitment",
    "recap_close",
]

INTENT_ALIASES = {
    "greeting": "identity_and_need",
    "identity": "identity_and_need",
    "need": "identity_and_need",
    "fact": "fact_check",
    "verify": "fact_check",
    "clarify": "issue_clarify",
    "diagnose": "issue_clarify",
    "solution": "resolution",
    "resolution": "resolution",
    "timing": "timing_commitment",
    "commitment": "timing_commitment",
    "recap": "recap_close",
    "close": "recap_close",
}

POINT_KINDS = ("ack", "answer", "question")


class CaseError(Exception):
    """案例不合法。message 是给人看的，不要堆 traceback。"""

    def __init__(self, problems: list[dict[str, str]]):
        self.problems = problems
        super().__init__("; ".join(f"{p['path']}: {p['message']}" for p in problems))


def _slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^0-9a-zA-Z_\u4e00-\u9fff-]+", "_", str(text or "")).strip("_")
    return s or fallback


def normalize_case(raw: dict[str, Any], fallback_id: str = "case") -> tuple[dict[str, Any], list[str]]:
    """归一化 + 校验。返回 (case, warnings)。硬错误抛 CaseError。"""
    problems: list[dict[str, str]] = []
    warnings: list[str] = []

    if not isinstance(raw, dict):
        raise CaseError([{"path": "(root)", "message": "案例必须是一个 JSON 对象"}])

    rounds_raw = raw.get("rounds")
    if not isinstance(rounds_raw, list) or not rounds_raw:
        raise CaseError([{"path": "rounds", "message": "缺少 rounds 数组，或它是空的"}])

    case_id = _slug(raw.get("id"), fallback_id)
    caller = raw.get("caller") if isinstance(raw.get("caller"), dict) else {}
    if not caller:
        warnings.append("没有 caller 字段，来电人信息将显示为「—」（不影响评测）")

    if len(rounds_raw) != 6:
        warnings.append(
            f"rounds 有 {len(rounds_raw)} 轮（流程按 6 轮设计）；流程指标按实际轮数计算")
    if len(rounds_raw) > 12:
        raise CaseError([{"path": "rounds", "message": f"轮数 {len(rounds_raw)} 过多，最多 12 轮"}])

    rounds: list[dict[str, Any]] = []
    for i, rnd in enumerate(rounds_raw, start=1):
        path = f"rounds[{i - 1}]"
        if not isinstance(rnd, dict):
            problems.append({"path": path, "message": "每一轮必须是对象"})
            continue

        user = rnd.get("user")
        if not isinstance(user, str) or not user.strip():
            problems.append({"path": f"{path}.user", "message": "缺少用户话术（字符串）"})
            continue

        n = rnd.get("n")
        if not isinstance(n, int) or n <= 0:
            n = i

        # 意图：声明优先，没声明就按轮次先验补，并标记为 inferred
        raw_intent = rnd.get("expect_intent")
        intent_declared = isinstance(raw_intent, str) and bool(raw_intent.strip())
        if intent_declared:
            intent = INTENT_ALIASES.get(raw_intent.strip().lower(), raw_intent.strip().lower())
            if intent not in CANONICAL_INTENTS:
                warnings.append(
                    f"第 {n} 轮的 expect_intent「{raw_intent}」不在六类意图内，"
                    f"已按轮次先验记为 {ROUND_PRIOR.get(i, 'unknown')}")
                intent = ROUND_PRIOR.get(i, "unknown")
                intent_declared = False
        else:
            intent = ROUND_PRIOR.get(i, "unknown")

        # 要点
        points_raw = rnd.get("points") or []
        points: list[dict[str, str]] = []
        if not isinstance(points_raw, list):
            problems.append({"path": f"{path}.points", "message": "points 必须是数组"})
            points_raw = []
        for j, pt in enumerate(points_raw):
            if isinstance(pt, str):
                pt = {"text": pt}
            if not isinstance(pt, dict) or not isinstance(pt.get("text"), str):
                problems.append({"path": f"{path}.points[{j}]",
                                 "message": "每个要点至少要有一个 text 字符串"})
                continue
            kind = pt.get("kind") if pt.get("kind") in POINT_KINDS else "answer"
            points.append({
                "id": _slug(pt.get("id"), f"p{j}"),
                "kind": kind,
                "text": pt["text"].strip(),
            })

        must_raw = rnd.get("must_cover")
        must_declared = isinstance(must_raw, list) and len(must_raw) > 0
        if must_declared:
            ids = {p["id"] for p in points}
            must = [str(m) for m in must_raw]
            unknown = [m for m in must if m not in ids]
            if unknown:
                warnings.append(
                    f"第 {n} 轮的 must_cover 引用了不存在的要点 {unknown}，已忽略这些项")
                must = [m for m in must if m in ids]
            must_declared = bool(must)
        else:
            must = [p["id"] for p in points]

        slot = rnd.get("required_slot")
        slot = str(slot).strip() if isinstance(slot, str) and slot.strip() else None

        rounds.append({
            "n": n,
            "user": user.strip(),
            "expect_intent": intent,
            "intent_declared": intent_declared,
            "required_slot": slot,
            "points": points,
            "must_cover": must,
            "must_cover_declared": must_declared,
        })

    if problems:
        raise CaseError(problems)
    if not rounds:
        raise CaseError([{"path": "rounds", "message": "没有任何一轮有可用的 user 话术"}])

    case = {
        "id": case_id,
        "title": str(raw.get("title") or case_id),
        "type": str(raw.get("type") or "未标注"),
        "sentiment": str(raw.get("sentiment") or "未标注"),
        "lang": "zh" if str(raw.get("lang", "en")).lower().startswith("zh") else "en",
        "caller": {
            "name": str(caller.get("name") or "—"),
            "order": str(caller.get("order") or "—"),
            "product": str(caller.get("product") or "—"),
        },
        "source": raw.get("source") if isinstance(raw.get("source"), dict) else {},
        "audio": str(raw.get("audio") or ""),
        "audio_note": str(raw.get("audio_note") or ""),
        "rounds": rounds,
        "warnings": warnings,
    }
    return case, warnings


def wav_duration_ms(path: str) -> int | None:
    """算 WAV 实际时长。

    材料包里的 WAV 头声明长度是坏的（溢出的 0x7FFFFFFF），不能信，
    所以按"文件大小 - 头长度"除以每秒字节数来算。
    """
    if not path or not os.path.exists(path):
        return None
    size = os.path.getsize(path)
    if size <= 44:
        return None
    try:
        with open(path, "rb") as f:
            head = f.read(44)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return None
        channels = int.from_bytes(head[22:24], "little")
        rate = int.from_bytes(head[24:28], "little")
        bits = int.from_bytes(head[34:36], "little")
        if not channels or not rate or not bits:
            return None
        bytes_per_sec = rate * channels * (bits // 8)
        return int((size - 44) / bytes_per_sec * 1000)
    except OSError:
        return None


def load_case_file(path: str) -> tuple[dict[str, Any], list[str]]:
    import json
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    stem = os.path.splitext(os.path.basename(path))[0]
    case, warnings = normalize_case(raw, fallback_id=stem)
    _attach_audio(case, warnings)
    return case, warnings


def _attach_audio(case: dict[str, Any], warnings: list[str]) -> None:
    """把原始录音的真实时长挂到案例上；顺带把「第 1 轮用真实时长」标记出来。"""
    rel = case.get("audio") or ""
    if not rel:
        case["audio_duration_ms"] = None
        return
    abs_path = os.path.join(ROOT, *rel.split("/"))
    dur = wav_duration_ms(abs_path)
    case["audio_duration_ms"] = dur
    if dur is None:
        warnings.append(f"录音 {rel} 读不出时长（文件缺失或格式不认识），第 1 轮按字数估时")
    elif case["rounds"]:
        case["rounds"][0]["audio_span_ms"] = dur
        case["rounds"][0]["user_dur_source"] = "audio"
