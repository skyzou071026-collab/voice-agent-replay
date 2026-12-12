"""真实链路承诺核对：把「逐轮人工核对」里机器能判的三件事变成可复跑的检查。

六道门禁只量速度与长度，量不了「说得对不对」。这里补三类检查，全部确定性、可复跑，
对 data/live/ 里的 v1 / v2 快照逐轮跑：

1. UNBACKED_MONEY / UNBACKED_ID —— 回答里出现案例脚本与用户原话里都没有的金额或编号
2. SLA_OVERSTATED               —— 案例口径是「发货」，回答说的是「送达」
3. SLA_UNBACKED                 —— 回答里的时效说法（几个工作日 / 几小时）在案例脚本与用户原话里都找不到
4. SLOT_NOT_ASKED               —— 案例要求追问的槽位，用户没主动给、客服这一轮也没问

判定基准只有两样：案例脚本（含要点与来电人信息）和用户原话。系统提示词不参与，
因为提示词里的反例会正好掩盖要抓的问题。

这是**辅助人工核对**的工具，不进六道门禁：它只会提示「这里要人看」，最终判断仍然由人做。

用法
----
    python eval/audit_promises.py                       # 核对 data/live/ 下全部案例的 v1 / v2
    python eval/audit_promises.py --case case_01        # 只核对一个案例
    python eval/audit_promises.py --out some_dir        # 结果写到别处（默认 results/）
    python eval/audit_promises.py --data-dir data/live_before --suffix _before
                                                       # 核对「修复前」的快照，输出 promise_audit_before.*

输出
----
    results/promise_audit.json   逐条发现（含轮次、证据、判定码）
    results/promise_audit.md     人读的表格
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agent import live, pipeline  # noqa: E402

# ------------------------------------------------------------------ 规则
_NUMWORDS = ("one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|"
             "forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand")
MONEY_RE = re.compile(
    r"(?:\$\s?(\d[\d,]*(?:\.\d+)?))"
    r"|(?:(\d[\d,]*(?:\.\d+)?)\s*(?:dollars?|usd|美元))"
    r"|(?:\b((?:%s)(?:[\s-]+(?:%s))*\s*dollars?)\b)" % (_NUMWORDS, _NUMWORDS), re.I)
ID_RE = re.compile(
    r"\b(?:ticket|reference|case|claim|工单)\s*(?:number|no\.?|id|号)?\s*(?:is\s*|为\s*)?"
    r"([A-Z]{1,4}-?\d{2,}|\d{3,})\b", re.I)
LONG_DIGITS_RE = re.compile(r"\b\d{4,}\b")

SHIP_RE = re.compile(r"\b(ships?|shipping|dispatch(?:es|ed)?|发货)\b", re.I)
DELIVER_RE = re.compile(r"\b(deliver(?:s|ed|y)?\s+within|delivery\s+within|送达|送到)\b", re.I)

#: 时效说法：英文「within two business days」「48 hours」，中文「三到五个工作日」「48 小时内」
_EN_SLA = (r"\b(?:within\s+)?(?:\d+|%s)(?:[\s-]+(?:\d+|%s))?\s+"
           r"(?:business\s+|working\s+)?(?:days?|hours?|weeks?)\b") % (_NUMWORDS, _NUMWORDS)
_ZH_SLA = (r"(?:\d+|[一二两三四五六七八九十]+)\s*"
           r"(?:(?:到|至|-|~)\s*(?:\d+|[一二两三四五六七八九十]+)\s*)?"
           r"个?\s*(?:工作日|天|小时|周)\s*(?:内|以内|之内)?")
SLA_PHRASE_RE = re.compile(_EN_SLA + "|" + _ZH_SLA, re.I)

#: 用户是否已经主动把这个槽位的信息说出来了（按识别文本累计判断）
SLOT_EVIDENCE = {
    "order_id": [r"\b\d{4,}\b", r"order number", r"订单号", r"单号"],
    "symptom_detail": [r"dent", r"damage", r"cooling", r"not working", r"broken",
                       r"凹", r"坏", r"不制冷", r"破损", r"故障"],
    "impact": [r"\bdays?\b", r"spoil", r"food", r"unusable", r"天", r"变质", r"不能用"],
    "consent": [r"that works", r"\byes\b", r"\bi agree\b", r"go ahead", r"同意", r"可以", r"好的"],
    "address_confirm": [r"street", r"avenue", r"\broad\b", r"\bapt\b", r"zip", r"postal",
                        r"地址", r"路", r"街"],
    "purchase_date": [r"\b(19|20)\d{2}\b", r"month", r"购买", r"月"],
    "error_message": [r"error", r"code", r"报错", r"提示"],
    "tracking": [r"tracking", r"物流", r"单号"],
    "timeline": [r"by (monday|tuesday|wednesday|thursday|friday)", r"need it", r"之前", r"到货"],
    "budget": [r"budget", r"dollars", r"预算"],
    "router_model": [r"router", r"路由器"],
    "usage_scene": [r"people", r"同时", r"几个人"],
}

#: 客服这一轮问的是不是这个槽位
SLOT_QUESTION = {
    "order_id": [r"order number", r"order id", r"订单号", r"单号"],
    "symptom_detail": [r"where", r"describe", r"damage", r"dent", r"哪里", r"什么情况", r"故障"],
    "impact": [r"unusable", r"since when", r"how long", r"影响", r"多久", r"不能用"],
    "consent": [r"would you like", r"shall we", r"do you agree", r"is that okay", r"okay for you",
                r"同意", r"可以吗", r"好不好"],
    "address_confirm": [r"address", r"phone number", r"地址", r"电话"],
    "purchase_date": [r"purchase date", r"when did you buy", r"购买", r"什么时候买"],
    "error_message": [r"error message", r"报错", r"提示"],
    "tracking": [r"tracking number", r"物流", r"单号"],
    "timeline": [r"when do you need", r"什么时候要", r"到货"],
    "budget": [r"budget", r"预算"],
    "router_model": [r"which router", r"路由器"],
    "usage_scene": [r"how many people", r"几个人"],
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9一-鿿]", "", (s or "").lower())


def _answer_text(rnd: dict) -> str:
    return " ".join(c.get("text", "") for c in rnd.get("chunks", [])
                    if c.get("kind") in ("answer", "question"))


def _question_text(rnd: dict) -> str:
    qs = [c.get("text", "") for c in rnd.get("chunks", []) if c.get("kind") == "question"]
    if not qs:
        qs = [c.get("text", "") for c in rnd.get("chunks", []) if "?" in (c.get("text") or "")
              or "？" in (c.get("text") or "")]
    return " ".join(qs)


def allowed_corpus(case: dict, session: dict) -> str:
    """回答里可以出现的数字/编号/时效来源：案例脚本 + 用户原话（含识别文本）。

    **故意不把系统提示词算进来**：提示词里为了讲清规则会写反例
    （「不要把 48 小时内发货说成两天内送达」「不要承诺凭小票赔 100 美元」），
    这些反例一旦进「允许语料」，正好会把要抓的问题掩盖掉。
    """
    parts = [json.dumps(case, ensure_ascii=False)]
    for r in session.get("rounds", []):
        parts.append(r.get("user", ""))
        parts.append(r.get("user_script", ""))
    return _norm(" ".join(parts))


def audit_session(case: dict, session: dict) -> list[dict]:
    """逐轮核对，返回发现列表。每一项都能落到具体的一句话。"""
    allowed = allowed_corpus(case, session)
    specs = {r["n"]: r for r in case.get("rounds", [])}
    findings: list[dict] = []
    seen_user: list[str] = []
    seen_keys: set[tuple[str, int, str]] = set()

    def add(code: str, n: int, detail: str, text: str, why: str) -> None:
        key = (code, n, _norm(detail))
        if key in seen_keys:
            return
        seen_keys.add(key)
        findings.append({"code": code, "round": n, "detail": detail, "text": text, "why": why})

    for rnd in session.get("rounds", []):
        n = rnd.get("n")
        spec = specs.get(n, {})
        ans = _answer_text(rnd)
        seen_user.append(rnd.get("user", ""))

        # 1) 无依据的金额 / 编号
        for m in MONEY_RE.finditer(ans):
            raw = m.group(0).strip()
            key = _norm(raw)
            if key and key not in allowed:
                add("UNBACKED_MONEY", n, raw, ans[:160],
                    "案例脚本与用户原话里都没有这个金额")
        for m in ID_RE.finditer(ans):
            raw = m.group(0).strip()
            key = _norm(m.group(1))
            if key and key not in allowed:
                add("UNBACKED_ID", n, m.group(1), ans[:160],
                    "案例脚本与用户原话里都没有这个编号")
        for m in LONG_DIGITS_RE.finditer(ans):
            raw = m.group(0)
            if _norm(raw) not in allowed:
                add("UNBACKED_ID", n, raw, ans[:160],
                    "案例脚本与用户原话里都没有这个编号")

        # 2) 时效措辞越界：案例说发货，客服说送达
        points_text = " ".join(p.get("text", "") for p in spec.get("points", []))
        ship = SHIP_RE.search(points_text)
        deliver = DELIVER_RE.search(ans)
        if ship and deliver:
            add("SLA_OVERSTATED", n, "%s → %s" % (ship.group(0), deliver.group(0)), ans[:160],
                "案例口径是「%s」，客服说的是「%s」" % (ship.group(0), deliver.group(0)))

        # 2b) 时效无依据：这句话里的「几个工作日 / 几小时」在案例、用户原话、提示词里都找不到
        for m in SLA_PHRASE_RE.finditer(ans):
            raw = m.group(0).strip()
            if raw and _norm(raw) not in allowed:
                add("SLA_UNBACKED", n, raw, ans[:160],
                    "案例脚本与用户原话里都没有这个时效说法")

        # 3) 该问没问：这一轮既没有问句，也没有在回答里要用户提供这个槽位
        slot = spec.get("required_slot")
        if slot and slot != "recap":
            asked = any(re.search(kw, ans, re.I) for kw in SLOT_QUESTION.get(slot, []))
            user_all = " ".join(seen_user)
            provided = any(re.search(ev, user_all, re.I) for ev in SLOT_EVIDENCE.get(slot, []))
            if not asked:
                add("SLOT_NOT_ASKED" if not provided else "SLOT_PROVIDED", n, slot,
                    (_question_text(rnd) or "（本轮没有问句）")[:160],
                    "用户已主动提供，不必问" if provided
                    else "案例要求这一轮追问 %s，客服没问" % slot)
    return findings


def main() -> int:
    ap = argparse.ArgumentParser(description="真实链路承诺核对（辅助人工逐轮核对）")
    ap.add_argument("--case", action="append", default=[], help="案例 id，可重复；默认全部")
    ap.add_argument("--out", default=os.path.join(ROOT, "results"))
    ap.add_argument("--data-dir", default=None,
                    help="真实链路数据根目录（默认 data/live；核对修复前快照用 data/live_before）")
    ap.add_argument("--suffix", default="", help="输出文件名后缀，例如 _before")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    case_ids = args.case or [c["id"] for c in pipeline.list_cases() if not c.get("error")]

    report: list[dict] = []
    rows: list[str] = ["| 案例 | 版本 | 轮 | 判定码 | 证据 | 为什么 |", "| --- | --- | --- | --- | --- | --- |"]
    total = 0
    for cid in case_ids:
        case = pipeline.load_case(cid)
        for ver in ("v1", "v2"):
            session = live.load_live_session(case, ver, base_dir=args.data_dir)
            if session is None:
                continue
            findings = audit_session(case, session)
            total += len([f for f in findings if f["code"] != "SLOT_PROVIDED"])
            report.append({"case": cid, "version": ver, "findings": findings})
            for f in findings:
                rows.append("| %s | %s | R%s | %s | %s | %s |" % (
                    cid, ver, f["round"], f["code"], f["detail"].replace("|", "/"), f["why"]))
            if not args.quiet:
                hard = [f for f in findings if f["code"] != "SLOT_PROVIDED"]
                print("[%s / %s] 需人工确认 %d 处" % (cid, ver, len(hard)))
                for f in hard:
                    print("    R%s %-16s %s" % (f["round"], f["code"], f["detail"]))

    with open(os.path.join(args.out, "promise_audit%s.json" % args.suffix), "w", encoding="utf-8") as f:
        json.dump({"total": total, "cases": report}, f, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "promise_audit%s.md" % args.suffix), "w", encoding="utf-8") as f:
        f.write("# 真实链路承诺核对\n\n")
        f.write("机器能判的四类问题：无依据的金额/编号、时效措辞越界、时效数字无依据、该问没问。"
                "判定基准是案例脚本与用户原话；这是辅助人工核对的工具，不进六道门禁。\n\n")
        f.write("需人工确认的发现共 %d 处。\n\n" % total)
        f.write("\n".join(rows) + "\n")

    if not args.quiet:
        print("\n需人工确认 %d 处 → %s"
              % (total, os.path.join(args.out, "promise_audit%s.md" % args.suffix)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
