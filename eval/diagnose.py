"""失败归因：把跑出来的指标翻译成"哪一轮、出了什么问题、要用哪条规则去治"。

使用者视角
--------
自动化调优不能靠"再试一次"，必须先有可核对的失败清单。本模块只做归因，
不生成提示词；生成在 optimizer.py，两个文件可以分别审阅。
"""

from __future__ import annotations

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
