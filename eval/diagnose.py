"""失败归因：把跑出来的指标翻译成"哪一轮、出了什么问题、要用哪条规则去治"。

使用者视角
--------
自动化调优不能靠"再试一次"，必须先有可核对的失败清单。本模块只做归因，
不生成提示词；生成在 optimizer.py，两个文件可以分别审阅。
"""

from __future__ import annotations

import difflib
from typing import Any

#: 失败码 -> （说明模板, 对应行为规则）
FAILURE_RULES = {
    "SLOT_MISSED": ("第 {round} 轮没有追问关键信息「{slot}」，用户说完就直接下结论。", "ONE_SLOT_PER_TURN"),
    "DEAD_AIR": ("第 {round} 轮用户说完后静默 {silence}ms，超过 800ms 无反馈阈值。", "ACK_FIRST"),
    "LATENCY_HIGH": ("第 {round} 轮起始应答 {silence}ms，超过 700ms 目标。", "STREAM_SHORT_CHUNKS"),
    "ANSWER_INCOMPLETE": ("第 {round} 轮漏讲要点：{missing}（政策/时效/费用没交代清楚）。", "COVER_ALL_POINTS"),
    "RECAP_MISSING": ("收尾没有复述完整（缺少复述标记或工单/型号标识）。", "RECAP_AT_CLOSE"),
    "INTENT_MISSED": ("第 {round} 轮意图识别成 {got}，期望 {want}。", None),
}


def diagnose(session: dict[str, Any]) -> dict[str, Any]:
    """输入一次 session，输出结构化失败清单。"""
    items: list[dict[str, Any]] = []
    profile = session["profile"]

    for r in session["rounds"]:
        if not r["intent_ok"]:
            items.append({
                "code": "INTENT_MISSED",
                "round": r["n"],
                "detail": FAILURE_RULES["INTENT_MISSED"][0].format(
                    round=r["n"], got=r["intent"], want=r["expect_intent"]),
                "rule": None,
            })
        if not r["slot_ok"]:
            items.append({
                "code": "SLOT_MISSED",
                "round": r["n"],
                "detail": FAILURE_RULES["SLOT_MISSED"][0].format(
                    round=r["n"], slot=r["required_slot"]),
                "rule": "ONE_SLOT_PER_TURN",
                "slot": r["required_slot"],
            })
        if r["dead_air"]:
            items.append({
                "code": "DEAD_AIR",
                "round": r["n"],
                "detail": FAILURE_RULES["DEAD_AIR"][0].format(
                    round=r["n"], silence=r["silence_ms"]),
                "rule": "ACK_FIRST",
            })
        if r["first_audio_ms"] > profile["target_first_audio_ms"]:
            items.append({
                "code": "LATENCY_HIGH",
                "round": r["n"],
                "detail": FAILURE_RULES["LATENCY_HIGH"][0].format(
                    round=r["n"], silence=r["first_audio_ms"]),
                "rule": "STREAM_SHORT_CHUNKS",
            })
        if not r["answer_ok"]:
            items.append({
                "code": "ANSWER_INCOMPLETE",
                "round": r["n"],
                "detail": FAILURE_RULES["ANSWER_INCOMPLETE"][0].format(
                    round=r["n"], missing=", ".join(r["missing"]) or "-"),
                "rule": "COVER_ALL_POINTS",
            })

    if not session["metrics"]["recap_ok"]:
        items.append({
            "code": "RECAP_MISSING",
            "round": session["rounds"][-1]["n"] if session.get("rounds") else 0,
            "detail": FAILURE_RULES["RECAP_MISSING"][0],
            "rule": "RECAP_AT_CLOSE",
        })

    # 需要的规则按出现顺序去重：先去静默、再去追问、再补覆盖、最后收尾
    priority = ["ACK_FIRST", "STREAM_SHORT_CHUNKS", "ONE_SLOT_PER_TURN",
                "COVER_ALL_POINTS", "RECAP_AT_CLOSE"]
    needed = {i["rule"] for i in items if i["rule"]}
    rules = [r for r in priority if r in needed]

    by_code: dict[str, int] = {}
    for i in items:
        by_code[i["code"]] = by_code.get(i["code"], 0) + 1

    return {
        "total": len(items),
        "by_code": by_code,
        "items": items,
        "rules_needed": rules,
    }


def diagnose_live(session: dict[str, Any], ev: dict[str, Any]) -> dict[str, Any]:
    """真实链路的失败归因：把没过的门禁翻译成"哪一轮、出了什么问题、哪条规则能治"。

    和 diagnose() 的区别：真实链路没有声明意图、槽位与要点（那是仿真口径），
    这里只按六道门禁归因。其中只有"回答太长"和"说过渡语"是提示词能治的；
    首声、无反馈等待、有效回答、识别保真度由识别耗时、合成耗时与开场白模板决定，
    改提示词无效，rule 记 None，免得把不是提示词的锅算到提示词头上。
    """
    rounds = session.get("rounds") or []
    is_zh = str(session.get("case", {}).get("lang", "en")).startswith("zh")
    limit = 100 if is_zh else 40
    unit = "字" if is_zh else "词"
    filler_terms = ("one moment", "let me check", "let me pull", "稍等", "我查一下")

    def answer_text(r: dict[str, Any]) -> str:
        return " ".join(c.get("text", "") for c in r.get("chunks", [])
                        if c.get("kind") in ("answer", "question"))

    def length(r: dict[str, Any]) -> int:
        t = answer_text(r)
        return len(t.replace(" ", "")) if is_zh else len(t.split())

    def fillers(r: dict[str, Any]) -> list[str]:
        hits: list[str] = []
        for c in r.get("chunks", []):
            if c.get("kind") != "answer":
                continue
            low = (c.get("text") or "").lower()
            hits += [t for t in filler_terms if t in low]
        return hits

    def ratio(r: dict[str, Any]) -> float:
        a = (r.get("user_script") or r.get("user", "")).lower()
        b = (r.get("user", "")).lower()
        return difflib.SequenceMatcher(None, a, b).ratio()

    failed = {c.get("code") for c in ev.get("checks", []) if not c.get("pass")}
    items: list[dict[str, Any]] = []

    if "length" in failed:
        for r in rounds:
            n = length(r)
            if n > limit:
                items.append({
                    "code": "TOO_LONG", "round": r["n"],
                    "detail": "第 %d 轮回答 %d %s，超过每轮 %d %s上限。" % (r["n"], n, unit, limit, unit),
                    "rule": "SPOKEN_BREVITY",
                })
    if "filler" in failed:
        for r in rounds:
            hits = fillers(r)
            if hits:
                items.append({
                    "code": "FILLER", "round": r["n"],
                    "detail": "第 %d 轮出现过渡语：%s。" % (r["n"], "、".join(sorted(set(hits)))),
                    "rule": "SPOKEN_BREVITY",
                })
    if "effective" in failed:
        for r in rounds:
            ms = r.get("effective_ms", 0)
            if ms > 9000:
                items.append({
                    "code": "EFFECTIVE_SLOW", "round": r["n"],
                    "detail": "第 %d 轮有效回答 %dms，超过 9000ms。" % (r["n"], ms),
                    "rule": "STREAM_SHORT_CHUNKS",
                })
    if "first_audio" in failed:
        for r in rounds:
            ms = r.get("first_audio_ms", 0)
            if ms > 3500:
                items.append({
                    "code": "FIRST_AUDIO_SLOW", "round": r["n"],
                    "detail": "第 %d 轮首声 %dms，超过 3500ms（含 ASR）；"
                              "这一项由识别耗时与开场白模板决定，改提示词无效。" % (r["n"], ms),
                    "rule": None,
                })
    if "dead_air" in failed:
        for r in rounds:
            if r.get("dead_air"):
                items.append({
                    "code": "DEAD_AIR", "round": r["n"],
                    "detail": "第 %d 轮用户说完后 %sms 才有声音，属于无反馈等待；改提示词无效。"
                              % (r["n"], r.get("silence_ms")),
                    "rule": None,
                })
    if "asr_fidelity" in failed:
        avg = next((c.get("value") for c in ev.get("checks", [])
                    if c.get("code") == "asr_fidelity"), None)
        worst = min(rounds, key=ratio) if rounds else None
        tail = "；最差是第 %d 轮（%.2f）" % (worst["n"], ratio(worst)) if worst else ""
        items.append({
            "code": "ASR_LOW", "round": worst["n"] if worst else 0,
            "detail": "六轮平均识别保真度 %s，低于 0.55%s；这是识别供应商的问题，改提示词无效。"
                      % (avg, tail),
            "rule": None,
        })

    priority = ["SPOKEN_BREVITY", "STREAM_SHORT_CHUNKS"]
    needed = {i["rule"] for i in items if i["rule"]}
    rules = [r for r in priority if r in needed]

    by_code: dict[str, int] = {}
    for i in items:
        by_code[i["code"]] = by_code.get(i["code"], 0) + 1

    return {"total": len(items), "by_code": by_code, "items": items, "rules_needed": rules}
