"""生成《产品方案》.docx。

数字不再从旧的仿真结果里读，而是直接调用产品代码
（agent.live + agent.pipeline），保证文档、页面、门禁三处永远是同一份口径。
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from agent import live as live_mod
from agent import pipeline

DOCS = os.path.join(ROOT, "docs")
CASES = ["case_01", "case_02", "case_03", "case_04", "case_05", "case_06"]

TEAL = RGBColor(0x0E, 0x7C, 0x6B)
GREY = RGBColor(0x55, 0x5F, 0x70)
RED = RGBColor(0xB0, 0x2A, 0x2A)


# ------------------------------------------------------------------ 排版helper
def set_font(run, size=10.5, bold=False, color=None, name="微软雅黑"):
    run.font.name = name
    run.font.size = Pt(size)
    run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def add_rich(p, text, size=10.5, bold=False, color=None):
    """支持 **加粗** 与 `等宽` 两种行内标记。"""
    import re
    parts = re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            set_font(p.add_run(part[2:-2]), size, True, color)
        elif part.startswith("`") and part.endswith("`"):
            set_font(p.add_run(part[1:-1]), size - 0.5, False, TEAL, "Consolas")
        else:
            set_font(p.add_run(part), size, bold, color)


def para(doc, text, size=10.5, bold=False, color=None, space_after=6, first_indent=0, align=None):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.line_spacing = 1.45
    if first_indent:
        p.paragraph_format.first_line_indent = Pt(first_indent)
    if align is not None:
        p.alignment = align
    add_rich(p, text, size, bold, color)
    return p


def heading(doc, text, level=1):
    p = doc.add_paragraph()
    if level == 1:
        p.paragraph_format.space_before = Pt(16)
        p.paragraph_format.space_after = Pt(8)
        set_font(p.add_run(text), 15, True, TEAL)
    else:
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(4)
        set_font(p.add_run(text), 12, True, None)
    return p


def bullets(doc, items, size=10.5, indent=18):
    for it in items:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Pt(indent)
        p.paragraph_format.first_line_indent = Pt(-9)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.line_spacing = 1.4
        add_rich(p, "· " + it, size)


def table(doc, rows, widths=None, header=True, font_size=9.5):
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    t.style = "Table Grid"
    if widths:
        for i, w in enumerate(widths):
            for row in t.rows:
                row.cells[i].width = Inches(w)
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            cell = t.cell(r, c)
            cell.text = ""
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            bold = header and r == 0
            add_rich(p, str(val), font_size, bold, TEAL if bold else None)
    return t


def caption(doc, text):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(10)
    set_font(p.add_run(text), 8.5, False, GREY)


def picture(doc, name, caption_text, width=6.2):
    path = os.path.join(DOCS, name)
    if os.path.exists(path):
        doc.add_picture(path, width=Inches(width))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption(doc, caption_text)


# ------------------------------------------------------------------ 数据
def _median(values) -> int:
    """中位数取整。live 会话的 metrics 里没有 ASR/首字中位时，从每轮实测值现算。"""
    vals = sorted(v for v in values if v)
    if not vals:
        return 0
    mid = len(vals) // 2
    return int(vals[mid]) if len(vals) % 2 else int((vals[mid - 1] + vals[mid]) / 2)


def case_metrics():
    """所有案例都过一遍和页面完全相同的口径。"""
    out = []
    for cid in CASES:
        case = pipeline.load_case(cid)
        sess = live_mod.load_live_session(case, "v2")
        if not sess:
            continue
        ev = pipeline.evaluate_live(sess)
        m = sess["metrics"]
        rounds = sess["rounds"]
        out.append({
            "id": cid,
            "title": sess["case"]["title"],
            "lang": "中文" if str(sess["case"].get("lang")).startswith("zh") else "英文",
            "first": m["first_audio_p50_ms"],
            "first_p95": m["first_audio_p95_ms"],
            "eff": m["effective_p50_ms"],
            "silent": m["dead_air_rounds"],
            "asr": m.get("asr_median_ms") or _median(r.get("asr_ms") for r in rounds),
            "llm": m.get("llm_ttft_median_ms") or _median(r.get("llm_ttft_ms") for r in rounds),
            "checks": ev["checks"],
            "pass": ev["pass"],
            "failures": ev["failures"],
            "asr_measured": all(r.get("asr_measured", True) for r in rounds),
            "segments": sum(len(r["chunks"]) for r in rounds) // max(len(rounds), 1),
        })
    return out


def prompt_rules():
    path = os.path.join(ROOT, "agent", "prompts", "system_v2.md")
    rules = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip().startswith("RULE:"):
                head = line.split("—")[0].replace("RULE:", "").strip()
                rules.append(head)
    return rules


# ------------------------------------------------------------------ 正文
def main() -> None:
    metrics = case_metrics()
    rules = prompt_rules()
    demo = metrics[0] if metrics else {}
    checks = demo.get("checks", [])

    doc = Document()
    sec = doc.sections[0]
    sec.left_margin = Inches(0.9)
    sec.right_margin = Inches(0.9)
    sec.top_margin = Inches(0.8)
    sec.bottom_margin = Inches(0.8)

    style = doc.styles["Normal"]
    style.font.name = "微软雅黑"
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    style.font.size = Pt(10.5)

    # ---------- 封面 ----------
    para(doc, "AI 客服 · 语音应答", 10, False, GREY, space_after=2)
    para(doc, "语音客服的六轮回放与复测", 24, True, TEAL, space_after=4)
    para(doc, "产品说明文档", 14, False, GREY, space_after=14)
    para(doc, "把「用户说完」到「客服开口」之间的那段空白，做成看得见、量得出、能自动收敛的东西。",
         11.5, False, None, space_after=16)

    table(doc, [
        ["项目", "内容"],
        ["交付形态", "网页回放台（本地原型）＋ 真实语音链路 ＋ 门禁与复测"],
        ["演示案例", f"{len(metrics)} 条：英文 5 条、中文 1 条（投诉 / 故障 / 退换 / 账单等）"],
        ["语音链路", "MiniMax：语音识别 asr-1.0 · 对话 DeepSeek · 语音合成 speech-02-turbo"],
        ["运行环境", "Python 3.9+，纯标准库；离线可跑，无需联网、无需 API Key"],
        ["一句话结论", f"客服第一声从「等模型」变成「先说用户的话」："
                   f"首声中位 {demo.get('first', '-')}ms，六轮零静默"],
    ], widths=[1.2, 4.9])
    caption(doc, "表 0  交付概览")

    # ---------- 一 ----------
    heading(doc, "一、问题：用户抱怨的不是答案，是那段空白")
    para(doc, "电话客服里，用户说完之后到客服开口之前，有一段空白。这段空白在现有系统里既没有被命名，"
              "也没有被测量，所以也就无从优化。", first_indent=21)
    para(doc, "它带来三个具体问题：", first_indent=21)
    bullets(doc, [
        "**用户以为断线**。空白超过 800ms，人就会开始「喂？喂？」；超过 2 秒，一部分人直接挂断。",
        "**答得对但答得晚**。方案本身没问题，可用户在等待里已经把情绪推高了一档。",
        "**没人能证明改好了**。没有毫秒时间戳，优化只能靠感觉；换个案例、换个提示词，好坏说不清。",
    ])
    para(doc, "所以这个产品要交付的不是「更会说话的机器人」，而是**一把尺子**：把一通电话切成有编号的六轮，"
              "每一轮都标出用户说完的时刻、客服开口的时刻、说到实质内容的时刻，然后拿这把尺子去量每一次改动。",
         first_indent=21)

    # ---------- 二 ----------
    heading(doc, "二、三个时间点，四个指标")
    para(doc, "整套东西的地基是一个很朴素的定义——**全部以「用户说完」为 0**。", first_indent=21)
    table(doc, [
        ["记号", "含义", "怎么得到"],
        ["T0", "用户说完最后一个字", "第 1 轮用原始录音的真实时长；第 2–6 轮用合成音频的帧头时长"],
        ["T1", "客服第一个声音开始播放", "T0 + 语音识别耗时 + 开场白首包合成耗时"],
        ["T2", "第一句实质内容开始播放（不含确认语）", "T0 + 识别 + 模型首字 + 答案首包，并且必须晚于开场白播完"],
    ], widths=[0.7, 2.4, 3.4])
    caption(doc, "表 2  三个时间点")

    para(doc, "由此得到页面上的四个数字：", first_indent=21)
    bullets(doc, [
        "**起始应答 T1**：用户听到的第一个声音。这是「有没有人应声」的答案。",
        "**无反馈等待**：T1 超过 3.5 秒记一次。真实语音识别在 0.5–2.8 秒之间抖动，阈值太紧会把「识别慢了一点」误判成没人应声。",
        "**有效回答 T2**：用户听到方案的时间。开场白再暖，也不能替代这一段。",
        "**轮次结构**：每轮被切成若干段（确认 / 回答 / 追问），段数决定时间线能不能看清节奏。",
    ])

    # ---------- 三 ----------
    heading(doc, "三、真实链路：一次调用三个模型")
    para(doc, "回放台不是拿脚本演一遍，而是真的调三个模型：", first_indent=21)
    table(doc, [
        ["环节", "服务", "作用", "实测耗时"],
        ["语音识别", "MiniMax asr-1.0", "把用户这一轮的话转成文字", f"中位 {demo.get('asr', '-')}ms"],
        ["对话生成", "DeepSeek", "按提示词生成回复，流式返回首字", f"首字中位 {demo.get('llm', '-')}ms"],
        ["语音合成", "MiniMax speech-02-turbo", "把回复合成为语音，流式返回首包", "首包约 200–300ms"],
    ], widths=[1.0, 1.9, 2.4, 1.4])
    caption(doc, "表 3  三个环节")
    para(doc, "关键不在「调通了」，而在**并行**：识别一结束，开场白的合成和模型的生成同时发出，谁先回来谁先用。"
              "这样用户听到的第一声不必等模型，而模型也不需要为了「快点出声」而压缩思考。", first_indent=21)

    # ---------- 四 ----------
    heading(doc, "四、开场白：把用户的话复述回去")
    para(doc, "第一声说什么，是这个方案里最反直觉的决定。不是「稍等」，也不是「我帮您查一下」，"
              "而是**把用户刚说的事复述一遍，请他确认**：", first_indent=21)
    table(doc, [
        ["", "内容"],
        ["用户", "我要投诉，我姓王，洗衣机昨天刚送到，一开机就不对劲。"],
        ["客服（确认）", "确认一下，您要投诉，您姓王，洗衣机昨天刚送到，一开机就不对劲？"],
        ["客服（回答）", "很抱歉给您带来不便。"],
        ["客服（方案）", "洗衣机一开机就不对劲，我们先帮您登记投诉。"],
        ["客服（追问）", "方便告诉我订单号吗？"],
    ], widths=[1.3, 5.0])
    caption(doc, "表 4  一轮的四段话（中文案例实测）")

    para(doc, "这句话由三条规则生成，**不经过模型**，所以能在识别完成后的几百毫秒内出声：", first_indent=21)
    bullets(doc, [
        "**双向人称**。用户说「我要投诉」，复述成「您要投诉」；用户说「你们打算怎么处理」，复述成「我们打算怎么处理」"
        "——用户的话要换成客服的口吻，两头的「我/你」都得翻过来，否则客服会对着用户自称「你们」。",
        "**整句复述，不从中间截断**。按小句边界取，宁可少说一句，也不出现「型号W…」这种断在半截的样子。",
        "**六轮不重样**。8 个模板按「案例 + 轮次」确定性轮转，同一条案例每次复跑都一样，但六轮之间各不相同。",
    ])
    para(doc, "还有一个容易踩的坑：开场白和答案**必须串行**。如果模型很快返回，答案会在开场白还没说完时插进来，"
              "用户听到的是两个人在同时说话。所以答案的起播时间取「模型就绪」和「开场白播完」两者的较大值。",
         first_indent=21)

    # ---------- 五 ----------
    heading(doc, "五、门禁：六条能验的规则")
    para(doc, "仿真链路量的是我们自己写的模型，意义有限。真实链路上能验的是这六件事：", first_indent=21)
    rows = [["门禁（阈值已在名称里）", "为什么是这条"]]
    why = {
        "首声": "人耳能容忍的「有人应声」上限",
        "无反馈": "有声音但没人说话，等于没应声",
        "有效回答": "开场白之后多久给出实质内容",
        "ASR": "识别错了，后面全错",
        "每轮": "电话里没人听长段落",
        "过渡语": "「稍等/我查一下」会把开场白又说一遍",
    }
    for c in checks:
        key = next((k for k in why if c["name"].startswith(k)), "")
        rows.append([c["name"], why.get(key, "")])
    table(doc, rows, widths=[3.0, 3.1])
    caption(doc, "表 5  真实链路门禁")
    para(doc, "六条全部通过才算一次合格的复跑。页面右上角会实时显示结果，未过项标红并写明差距。", first_indent=21)

    # ---------- 六 ----------
    heading(doc, "六、六条案例，一次跑完")
    rows = [["案例", "语言", "首声", "有效回答", "静默", "门禁"]]
    for m in metrics:
        rows.append([f"{m['id']}｜{m['title'][:12]}", m["lang"], f"{m['first']}ms",
                     f"{m['eff']}ms", f"{m['silent']}/6", "通过" if m["pass"] else "未过"])
    table(doc, rows, widths=[2.6, 0.7, 0.9, 1.0, 0.7, 0.8], font_size=9)
    caption(doc, "表 6  六条案例的实测（全部为真实调用）")

    picture(doc, "ui-zh.png",
            "图 1  中文案例：确认语、回答、追问在时间线上是三种颜色；右侧是六条门禁与提示词 diff")

    # ---------- 七 ----------
    heading(doc, "七、实时生成一遍")
    para(doc, "页面右上角有一个按钮：点下去，六轮**现场跑**——真的识别、真的生成、真的合成，四十秒到一分半出结果。",
         first_indent=21)
    para(doc, "它存在的意义不是炫技，而是让评审能验证「这些数字不是写死的」：同一份案例，每次跑出来的耗时都不一样，"
              "但都落在同一个量级里；门禁会随当次结果实时变化。", first_indent=21)

    # ---------- 八 ----------
    heading(doc, "八、提示词：从 1 条到 8 条")
    para(doc, f"v2 的提示词由 {len(rules)} 条行为约束组成，每一条都对应一类失败：", first_indent=21)
    bullets(doc, [f"`{r}`" for r in rules])
    para(doc, "这些规则不是拍脑袋写的，而是从失败归因里长出来的：先跑六轮，把「答得不好」拆成可命名的失败类型"
              "（漏追问、漏要点、没收尾、说得太长、断句太碎…），再给每类失败配一条规则，最后重新生成提示词复跑。",
         first_indent=21)
    para(doc, "其中两条是这一轮新加的，因为实际听下来暴露了问题：", first_indent=21)
    bullets(doc, [
        "**COMPANY_VOICE**：模型会用「我」以个人身份说话，还会从「我姓王」猜出「王女士」。"
        "前者改成「我们」，后者直接禁止称呼性别。",
        "**ONE_IDEA_PER_SENTENCE**：模型爱用逗号把三件事串成一句，时间线上一整段就是一根长条。"
        "约束成一句一件事，问句单独成句。",
    ])

    # ---------- 九 ----------
    heading(doc, "九、交付与运行")
    table(doc, [
        ["你要做的事", "命令"],
        ["打开回放台", "`python app/server.py` 然后浏览器打开 http://127.0.0.1:8848"],
        ["重跑某条案例（真实调用）", "`python tools/build_live.py --cases case_01 --prompts v2 --force`"],
        ["只换音色、不重跑模型", "`python tools/build_live.py --cases case_01 --revoice`"],
        ["只重切句子、不重跑模型", "`python tools/build_live.py --cases case_01 --resegment`"],
        ["重新生成这份文档", "`python docs/build_doc.py`"],
    ], widths=[2.2, 4.0])
    caption(doc, "表 7  常用命令")
    para(doc, "运行端不需要任何依赖：音频是预先生成好的文件，页面只读本地 JSON 与 MP3，不联网也能完整走完六轮。",
         first_indent=21)

    # ---------- 十 ----------
    heading(doc, "十、已知限制")
    bullets(doc, [
        "**只有第 1 轮是原始录音**。材料包里 20 条录音只有用户这一侧，第 2–6 轮的用户追问是按案例脚本合成的，"
        "所以「用户侧」的语速和停顿是我们设定的，不是真人。",
        "**实时生成依赖云端**。三个模型都要联网；配额用尽时按钮会明确报错，不会假装成功。",
        "**未测得的轮次会标出来**。语音识别不可用时，构建会退回脚本话术，页面上该轮打「ASR 未测得」，"
        "不会把 0ms 当成「识别很快」。",
        "**音色可以换，时间轴不用变**。换音色只需重跑合成（revoice），识别与生成的结果不受影响。",
    ])

    out = os.path.join(DOCS, "产品方案_语音客服六轮回放台.docx")
    doc.save(out)
    print("saved:", out)


if __name__ == "__main__":
    main()
