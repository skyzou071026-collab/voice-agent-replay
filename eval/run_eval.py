"""一条命令跑完：基线 → 归因 → 自动改写提示词 → 复测 → 出报告。

分三段执行，顺序不影响结果：

    第一段  所有案例先跑 v1 基线，各自产出失败清单
    第二段  把各案例"需要的规则"取并集，一次性改写提示词（结果写进 results/，不动仓库里的 v2）
    第三段  用这版提示词，在所有案例上复测，出门禁结论与对比报告

用法
----
    python eval/run_eval.py                    # 跑全部案例
    python eval/run_eval.py --case case_01     # 只跑一个
    python eval/run_eval.py --case-file my.json  # 换一组数据复测
    python eval/run_eval.py --all --write-prompt # 顺带把生成的提示词写回 agent/prompts/system_v2.md
    python eval/run_eval.py --stage baseline     # 只做第一步：基线 + 失败归因
    python eval/run_eval.py --stage optimize     # 只做第二步：按失败清单自动改写提示词
    python eval/run_eval.py --stage retest       # 只做第三步：用改写后的提示词复测并出报告

输出
----
    results/<case>_v1.json           基线时间线与指标
    results/<case>_v2.json           复测后的时间线与指标
    results/<case>_diagnosis.json    该案例的失败归因
    results/<case>_report.md         逐案例对比报告
    results/system_v2_generated.md   本次自动改写出来的提示词（含注入的规则）
    results/summary.md               全部案例汇总
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agent import pipeline           # noqa: E402
from eval import diagnose as diagmod  # noqa: E402
from eval import optimizer as optmod  # noqa: E402
from eval import report as repmod     # noqa: E402

PROMPT_DIR = os.path.join(ROOT, "agent", "prompts")
RESULT_DIR = os.path.join(ROOT, "results")


def collect_cases(args) -> list[dict]:
    if args.case_file:
        return [pipeline.load_case_file(args.case_file)]
    if args.case:
        return [pipeline.load_case(cid) for cid in args.case]
    return [pipeline.load_case(info["id"]) for info in pipeline.list_cases() if not info.get("error")]


def main() -> int:
    ap = argparse.ArgumentParser(description="六轮回放评测：基线 → 自动改写 → 复测")
    ap.add_argument("--case", action="append", default=[], help="案例 id，可重复")
    ap.add_argument("--all", action="store_true", help="跑 cases/ 下全部案例（默认行为）")
    ap.add_argument("--case-file", default=None, help="自定义案例 JSON（换数据复测）")
    ap.add_argument("--out", default=RESULT_DIR)
    ap.add_argument("--write-prompt", action="store_true",
                    help="把自动改写的提示词写回 agent/prompts/system_v2.md（默认只写到 results/）")
    ap.add_argument("--no-write-prompt", action="store_true", help="兼容旧参数，等同默认行为")
    ap.add_argument("--stage", choices=["all", "baseline", "optimize", "retest"], default="all",
                    help="分步执行：baseline（基线+归因）/ optimize（自动改写）/ retest（复测+报告）")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    v1_prompt = open(os.path.join(PROMPT_DIR, "system_v1.md"), encoding="utf-8").read()
    cases = collect_cases(args)
    if not cases:
        print("没有可跑的案例")
        return 2

    # ---------- 第一段：v1 基线 + 归因 ----------
    baseline: list[tuple[dict, dict, dict]] = []
    for case in cases:
        s1 = pipeline.run_session(case, "v1", prompt_text=v1_prompt)
        d = diagmod.diagnose(s1)
        baseline.append((case, s1, d))
        if args.stage == "baseline":
            for name, payload in ((f"{case['id']}_v1.json", s1),
                                  (f"{case['id']}_diagnosis.json", d)):
                with open(os.path.join(args.out, name), "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=2)

    if args.stage == "baseline":
        if not args.quiet:
            for case, s1, d in baseline:
                print(f"[{case['id']}] 基线失败 {d['total']} 项，需要规则："
                      f"{', '.join(d['rules_needed']) or '无'}")
            print(f"结果目录：{args.out}")
        return 0

    # ---------- 第二段：合并规则，一次性改写 ----------
    priority = ["ACK_FIRST", "STREAM_SHORT_CHUNKS", "ONE_SLOT_PER_TURN",
                "COVER_ALL_POINTS", "RECAP_AT_CLOSE"]
    needed: set[str] = set()
    for _, _, d in baseline:
        needed.update(d["rules_needed"])
    union_rules = [r for r in priority if r in needed]

    write_to = "system_v2.md" if (args.write_prompt and not args.no_write_prompt) else None
    optimized = optmod.optimize(v1_prompt, {"rules_needed": union_rules}, write_to=write_to)
    v2_prompt = optimized["prompt"]

    generated_path = os.path.join(args.out, "system_v2_generated.md")
    with open(generated_path, "w", encoding="utf-8") as f:
        f.write(f"# 本次自动改写的提示词（{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}）\n\n")
        f.write(f"注入规则：{', '.join(union_rules) if union_rules else '无'}\n\n")
        f.write(f"人工核对补入：{', '.join(optimized.get('manual_rules') or []) or '无'}\n\n")
        if write_to:
            f.write(f"已写回：agent/prompts/{write_to}\n\n")
        else:
            f.write("未写回仓库（默认只产出到 results/；需要更新仓库请加 --write-prompt）\n\n")
        f.write("---\n\n")
        f.write(v2_prompt)
        f.write("\n\n---\n\n## 与 v1 的差异\n\n```diff\n")
        for line in optmod.diff_lines(v1_prompt, v2_prompt):
            prefix = {"add": "+", "del": "-", "hunk": "@", "ctx": " "}[line["op"]]
            f.write(f"{prefix}{line['text']}\n")
        f.write("```\n")

    if args.stage == "optimize":
        if not args.quiet:
            print(f"规则并集：{', '.join(union_rules) if union_rules else '无'}")
            print(f"生成的提示词：{generated_path}")
        return 0

    # ---------- 第三段：复测 ----------
    summary: list[str] = ["# 评测汇总", "",
                          f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", "",
                          f"自动注入规则：{', '.join(union_rules) if union_rules else '无'}", "",
                          "| 案例 | v1 结论 | v2 结论 | 静默(ms) v1→v2 | 有效P50 v1→v2 | v2 未过项 |",
                          "| --- | --- | --- | --- | --- | --- |"]
    all_pass = True

    for case, s1, diag in baseline:
        cid = case["id"]
        # 复测：同一个案例、同一份输入、同一版提示词
        s2 = pipeline.run_session(case, "v2", prompt_text=v2_prompt)
        ev1 = pipeline.evaluate(s1["metrics"], s1["profile"])
        ev2 = pipeline.evaluate(s2["metrics"], s2["profile"])
        all_pass = all_pass and ev2["pass"]

        for name, payload in ((f"{cid}_v1.json", s1), (f"{cid}_v2.json", s2),
                              (f"{cid}_diagnosis.json", diag)):
            with open(os.path.join(args.out, name), "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)

        md = repmod.build_report(case, s1, s2, diag, ev1, ev2, union_rules)
        with open(os.path.join(args.out, f"{cid}_report.md"), "w", encoding="utf-8") as f:
            f.write(md)

        m1, m2 = s1["metrics"], s2["metrics"]
        summary.append(
            f"| {cid} {case['title']} | {'通过' if ev1['pass'] else '未通过'} "
            f"| {'通过' if ev2['pass'] else '未通过'} "
            f"| {m1['total_silence_ms']} → {m2['total_silence_ms']} "
            f"| {m1['effective_p50_ms']} → {m2['effective_p50_ms']} "
            f"| {'；'.join(ev2['failures']) or '—'} |"
        )
        if not args.quiet:
            print(f"[{cid}] v1={'PASS' if ev1['pass'] else 'FAIL'} "
                  f"v2={'PASS' if ev2['pass'] else 'FAIL'} "
                  f"silence {m1['total_silence_ms']}→{m2['total_silence_ms']}ms "
                  f"eff50 {m1['effective_p50_ms']}→{m2['effective_p50_ms']}ms")

    with open(os.path.join(args.out, "summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(summary) + "\n")

    if not args.quiet:
        print(f"\n规则并集：{', '.join(union_rules) if union_rules else '无'}")
        print(f"生成的提示词：{generated_path}")
        print(f"结果目录：{args.out}")
        print(f"v2 全部通过：{'是' if all_pass else '否'}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
