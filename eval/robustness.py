"""换数据复测的"体检"：把案例按常见的改法扰动一遍，看它会不会崩。

为什么要有这个文件
------------------
"换数据复测"不是"我再跑一遍自己那五条案例"。实际换数据时会做的动作是：
改话术、删字段、换个业务、把槽位名写成我们没见过的、只给必要字段。
这些动作用例化之后，就是下面这八组扰动。

每组扰动只改一件事，然后回答三个问题：
    1. 还能跑起来吗（不抛异常、不 500）？
    2. 意图识别还认得出来吗（以原案例的声明为标准答案）？
    3. 门禁会不会因为我们自己的默认值而误判失败（N/A 是否正确生效）？

用法
----
    python eval/robustness.py                  # 全部案例
    python eval/robustness.py --case case_01   # 单个案例
输出 results/robustness.md 与 results/robustness.json
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from typing import Any, Callable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agent import pipeline, policy, schema  # noqa: E402

RESULT_DIR = os.path.join(ROOT, "results")

#: 中文改写（只覆盖 case_01，用来验证双语词表不是摆设）
ZH_LINES = [
    "我非常不满意这次的订单。我叫 John Davis，昨天送到的冰箱是坏的。",
    "订单号是 123456。型号 FR-4401，侧面有个很大的凹陷，而且完全不制冷。",
    "送装师傅走了之后我就发现了。这两天我都没有冰箱用，食物都坏了。",
    "我要求换货，而且希望尽快送到。",
    "你们最快多久能送到？退货运费谁承担？",
    "好的，这样可以，没有其他问题了。",
]


def _load_raw(case_id: str) -> dict[str, Any]:
    with open(os.path.join(ROOT, "cases", f"{case_id}.json"), encoding="utf-8") as f:
        return json.load(f)


def _base_intents(raw: dict[str, Any]) -> dict[int, str]:
    return {r.get("n", i + 1): r.get("expect_intent", "") for i, r in enumerate(raw["rounds"])}


# ---------------------------------------------------------------- 扰动器

def p_truncate(raw: dict[str, Any]) -> dict[str, Any]:
    """把长话术压缩成一句。"""
    out = copy.deepcopy(raw)
    for r in out["rounds"]:
        words = r["user"].split()
        keep = max(4, int(len(words) * 0.6))
        r["user"] = " ".join(words[:keep])
    return out


def p_filler(raw: dict[str, Any]) -> dict[str, Any]:
    """真实口语会有废话、语气词。"""
    out = copy.deepcopy(raw)
    for r in out["rounds"]:
        r["user"] = "Um, so, " + r["user"] + " You know, that's it."
    return out


def p_unknown_slot(raw: dict[str, Any]) -> dict[str, Any]:
    """槽位名写成我们词库里没有的（改造第一个带槽位的轮次）。"""
    out = copy.deepcopy(raw)
    for r in out["rounds"]:
        slot = r.get("required_slot")
        if slot and slot != "recap":
            r["required_slot"] = "repair_window"
            break
    return out


def p_unknown_intent(raw: dict[str, Any]) -> dict[str, Any]:
    """意图标签写成六类之外的自定义值。"""
    out = copy.deepcopy(raw)
    out["rounds"][2]["expect_intent"] = "escalation"
    return out


def p_drop_must_cover(raw: dict[str, Any]) -> dict[str, Any]:
    """只给要点、不给 must_cover。"""
    out = copy.deepcopy(raw)
    for r in out["rounds"]:
        r.pop("must_cover", None)
    return out


def p_minimal_fields(raw: dict[str, Any]) -> dict[str, Any]:
    """只留必要字段：没有 caller / audio / source / type。"""
    out = {"id": raw.get("id"), "title": raw.get("title"), "rounds": []}
    for r in raw["rounds"]:
        out["rounds"].append({
            "n": r["n"], "user": r["user"],
            "expect_intent": r.get("expect_intent"),
            "required_slot": r.get("required_slot"),
            "points": r.get("points", []),
        })
    return out


def p_no_recap(raw: dict[str, Any]) -> dict[str, Any]:
    """这条案例的最后一轮压根不是复述轮，而是又一次提要求。"""
    out = copy.deepcopy(raw)
    last = out["rounds"][-1]
    last["expect_intent"] = "resolution"
    last["required_slot"] = None
    last["user"] = "So just send the replacement. That is all I want."
    last["points"] = [{"id": "final", "kind": "answer",
                       "text": "The replacement is booked and you will get the tracking link tonight."}]
    last.pop("must_cover", None)
    return out


def p_shuffle_points(raw: dict[str, Any]) -> dict[str, Any]:
    """要点顺序打乱。"""
    out = copy.deepcopy(raw)
    for r in out["rounds"]:
        if isinstance(r.get("points"), list):
            r["points"] = list(reversed(r["points"]))
    return out


def p_chinese(raw: dict[str, Any]) -> dict[str, Any] | None:
    """整条案例换成中文。"""
    if raw.get("id") != "case_01":
        return None
    out = copy.deepcopy(raw)
    out["id"] = "case_01_zh"
    out["title"] = "破损冰箱理赔（中文版）"
    out["lang"] = "zh"
    for i, r in enumerate(out["rounds"]):
        r["user"] = ZH_LINES[i]
    return out


PERTURBATIONS: list[tuple[str, str, Callable[[dict[str, Any]], dict[str, Any] | None]]] = [
    ("truncate", "话术砍掉 40%", p_truncate),
    ("filler", "加口语废话", p_filler),
    ("unknown_slot", "换个没见过的槽位名", p_unknown_slot),
    ("unknown_intent", "意图写成六类之外", p_unknown_intent),
    ("drop_must_cover", "只给要点不给 must_cover", p_drop_must_cover),
    ("minimal_fields", "只留必要字段", p_minimal_fields),
    ("no_recap", "收尾轮不叫 recap_close", p_no_recap),
    ("shuffle_points", "要点顺序反转", p_shuffle_points),
    ("chinese", "整条换成中文", p_chinese),
]


def run_one(case_id: str, v2_prompt: str) -> dict[str, Any]:
    raw = _load_raw(case_id)
    truth = _base_intents(raw)
    rows: list[dict[str, Any]] = []

    for pid, label, fn in PERTURBATIONS:
        mutated = fn(raw)
        if mutated is None:
            continue
        row: dict[str, Any] = {"id": pid, "label": label}
        try:
            case, warnings = schema.normalize_case(mutated, fallback_id=case_id)
            sess = pipeline.run_session(case, "v2", prompt_text=v2_prompt)
            ev = pipeline.evaluate(sess["metrics"], sess["profile"])

            ok = 0
            for r in sess["rounds"]:
                want = truth.get(r["n"], "")
                if want and r["intent"] == want:
                    ok += 1
            checked = sum(1 for r in sess["rounds"] if truth.get(r["n"]))
            auto_slots = sum(1 for r in sess["rounds"]
                             for c in r["chunks"] if c.get("slot_source") == "auto")
            row.update({
                "ran": True,
                "intent_acc": round(ok / checked, 3) if checked else None,
                "pass": ev["pass"],
                "failures": ev["failures"],
                "na": sess["metrics"]["na"],
                "auto_slots": auto_slots,
                "warnings": warnings,
                "error": None,
            })
        except Exception as e:
            row.update({"ran": False, "intent_acc": None, "pass": False,
                        "failures": [], "na": [], "auto_slots": 0,
                        "warnings": [], "error": f"{type(e).__name__}: {e}"})
        rows.append(row)

    # 基线（不改动）也跑一遍做对照
    base_case, _ = schema.normalize_case(raw, fallback_id=case_id)
    base_sess = pipeline.run_session(base_case, "v2", prompt_text=v2_prompt)
    base_ev = pipeline.evaluate(base_sess["metrics"], base_sess["profile"])
    base_ok = sum(1 for r in base_sess["rounds"] if truth.get(r["n"]) == r["intent"])
    base_checked = sum(1 for r in base_sess["rounds"] if truth.get(r["n"]))

    return {
        "case_id": case_id,
        "title": base_case["title"],
        "baseline": {
            "intent_acc": round(base_ok / base_checked, 3) if base_checked else None,
            "pass": base_ev["pass"],
        },
        "rows": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="换数据复测体检")
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--out", default=RESULT_DIR)
    args = ap.parse_args()

    v2_prompt = policy.load_prompt("v2")
    case_ids = args.case or [c["id"] for c in pipeline.list_cases() if not c.get("error")]

    results = [run_one(cid, v2_prompt) for cid in case_ids]
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "robustness.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    # ---- Markdown 报告 ----
    L = ["# 换数据复测 · 扰动体检", ""]
    L.append("每组扰动只改一件事，然后看：能不能跑、意图还认不认得、门禁会不会误杀。")
    L.append("")
    total_rows = total_ran = 0
    for res in results:
        L.append(f"## {res['case_id']}　{res['title']}")
        L.append("")
        L.append(f"基线：意图 {int(res['baseline']['intent_acc']*100)}%，门禁{'通过' if res['baseline']['pass'] else '未通过'}")
        L.append("")
        L.append("| 扰动 | 能否运行 | 意图准确率 | 门禁 | N/A 项 | 说明 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        for row in res["rows"]:
            total_rows += 1
            ran = "✅" if row["ran"] else "❌"
            total_ran += 1 if row["ran"] else 0
            acc = "—" if row["intent_acc"] is None else f"{int(row['intent_acc']*100)}%"
            gate = ("✅ 通过" if row["pass"] else "⚠️ 未通过") if row["ran"] else "—"
            na = "、".join(row["na"]) or "—"
            note = row["error"] or ""
            if not note and row["failures"]:
                note = "未过：" + "、".join(row["failures"])
            if not note and row["auto_slots"]:
                note = f"自动生成槽位问题 ×{row['auto_slots']}"
            if row["auto_slots"] and "自动生成" not in note:
                note = (note + "；" if note else "") + f"自动兜底槽位 ×{row['auto_slots']}"
            if not note and row["warnings"]:
                note = "；".join(row["warnings"])[:40]
            L.append(f"| {row['label']} | {ran} | {acc} | {gate} | {na} | {note} |")
        L.append("")

    L.append("## 结论")
    L.append("")
    L.append(f"- 扰动后仍能运行：**{total_ran}/{total_rows}**")
    L.append("- 「未通过」不等于出错：例如把话术砍短后语义丢失，门禁扣分是应该的；"
             "表格里标 ⚠️ 的项会自动进入失败归因，而不是让程序崩掉。")
    L.append("- 结构类扰动（缺字段、缺 must_cover、换槽位名、收尾轮改名）应当表现为 N/A 或自动兜底，"
             "而不是把案例判死。")
    with open(os.path.join(args.out, "robustness.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

    print(f"扰动组合：{total_rows}，仍能运行：{total_ran}")
    print("报告：results/robustness.md")
    return 0 if total_ran == total_rows else 1


if __name__ == "__main__":
    raise SystemExit(main())

