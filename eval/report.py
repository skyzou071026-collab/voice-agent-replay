"""把两次运行结果渲染成可直接贴进方案文档的 Markdown 对比报告。"""

from __future__ import annotations

from datetime import datetime
from typing import Any


def _ms(v: int) -> str:
    return f"{v}ms"


def _pct(v: float) -> str:
    return f"{v * 100:.0f}%"


def _round_table(session: dict[str, Any]) -> list[str]:
    rows = [
        "| 轮次 | 用户说完→首声 | 静默判定 | 有效回答 | 意图识别 | 追问槽位 | 要点覆盖 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in session["rounds"]:
        dead = "❌ 无反馈" if r["dead_air"] else "✅"
        slot = "、".join(r["slot_asked"]) if r["slot_asked"] else "—"
        slot_ok = "✅" if r["slot_ok"] else "❌"
        ans = "✅" if r["answer_ok"] else "❌ 漏 " + "、".join(r["missing"])
        intent = f"{r['intent']} {'✅' if r['intent_ok'] else '❌'}"
        rows.append(
            f"| R{r['n']} | {_ms(r['first_audio_ms'])} | {dead} | {_ms(r['effective_ms'])} | "
            f"{intent} | {slot_ok} {slot} | {ans} |"
        )
    return rows


def _metric_table(m1: dict[str, Any], m2: dict[str, Any]) -> list[str]:
    pairs = [
        ("起始应答 P50 / P95", f"{_ms(m1['first_audio_p50_ms'])} / {_ms(m1['first_audio_p95_ms'])}",
         f"{_ms(m2['first_audio_p50_ms'])} / {_ms(m2['first_audio_p95_ms'])}"),
        ("有效回答 P50 / P95", f"{_ms(m1['effective_p50_ms'])} / {_ms(m1['effective_p95_ms'])}",
         f"{_ms(m2['effective_p50_ms'])} / {_ms(m2['effective_p95_ms'])}"),
        ("无反馈等待轮数", f"{m1['dead_air_rounds']} / {m1['rounds']}", f"{m2['dead_air_rounds']} / {m2['rounds']}"),
        ("累计静默", _ms(m1["total_silence_ms"]), _ms(m2["total_silence_ms"])),
        ("最长静默", _ms(m1["max_silence_ms"]), _ms(m2["max_silence_ms"])),
        ("意图识别准确率", _pct(m1["intent_accuracy"]), _pct(m2["intent_accuracy"])),
        ("关键信息追问率", _pct(m1["slot_rate"]), _pct(m2["slot_rate"])),
        ("答复要点覆盖率", _pct(m1["answer_rate"]), _pct(m2["answer_rate"])),
        ("收尾复述完整", "是" if m1["recap_ok"] else "否", "是" if m2["recap_ok"] else "否"),
    ]
    rows = ["| 指标 | v1 基线 | v2 调优后 |", "| --- | --- | --- |"]
    for name, a, b in pairs:
        rows.append(f"| {name} | {a} | {b} |")
    return rows


def build_report(case: dict[str, Any], v1: dict[str, Any], v2: dict[str, Any],
                 diag: dict[str, Any], ev1: dict[str, Any], ev2: dict[str, Any],
                 rules: list[str]) -> str:
    m1, m2 = v1["metrics"], v2["metrics"]
    L: list[str] = []
    L.append(f"# 六轮回放对比报告 · {case['title']}")
    L.append("")
    L.append(f"- 案例：`{case['id']}`（{case.get('type','')} / {case.get('sentiment','')}）")
    L.append(f"- 来电人：{case.get('caller',{}).get('name','-')}｜订单：{case.get('caller',{}).get('order','-')}"
             f"｜产品：{case.get('caller',{}).get('product','-')}")
    L.append(f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L.append(f"- 门禁结论：v1 **{'通过' if ev1['pass'] else '未通过'}** → v2 **{'通过' if ev2['pass'] else '未通过'}**")
    L.append("")
    L.append("## 一、指标对比")
    L.append("")
    L.extend(_metric_table(m1, m2))
    L.append("")
    L.append("## 二、v1 基线逐轮明细")
    L.append("")
    L.extend(_round_table(v1))
    L.append("")
    L.append("## 三、v2 调优后逐轮明细")
    L.append("")
    L.extend(_round_table(v2))
    L.append("")
    L.append("## 四、失败归因（v1）")
    L.append("")
    if not diag["items"]:
        L.append("无失败项。")
    else:
        L.append("| 失败码 | 轮次 | 说明 | 对应规则 |")
        L.append("| --- | --- | --- | --- |")
        for it in diag["items"]:
            L.append(f"| {it['code']} | R{it['round']} | {it['detail']} | {it['rule'] or '—'} |")
    L.append("")
    L.append(f"自动注入规则：{', '.join(rules) if rules else '无'}")
    L.append("")
    L.append("## 五、复测结论")
    L.append("")
    L.append(f"- v1：{('通过' if ev1['pass'] else '未通过')}，未通过项：{('、'.join(ev1['failures']) or '无')}")
    L.append(f"- v2：{('通过' if ev2['pass'] else '未通过')}，未通过项：{('、'.join(ev2['failures']) or '无')}")
    L.append(f"- 静默卸载：累计 {m1['total_silence_ms']}ms → {m2['total_silence_ms']}ms"
             f"（减少 {m1['total_silence_ms'] - m2['total_silence_ms']}ms）")
    L.append(f"- 有效回答代价：P50 {m1['effective_p50_ms']}ms → {m2['effective_p50_ms']}ms"
             f"（{'+' if m2['effective_p50_ms'] >= m1['effective_p50_ms'] else ''}"
             f"{m2['effective_p50_ms'] - m1['effective_p50_ms']}ms）")
    L.append("")
    return "\n".join(L)
