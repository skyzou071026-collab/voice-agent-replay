#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重新合成指定轮次的「复述确认」音轨，让音频和 opener 的新文案对齐。

只重做 echo 这一条音频：ASR、模型结果、答案句子都不动。
时长 `dur_ms` 按新文件重算（时间轴会跟着挪），`tts_first_ms` 保留原始实测值
——它是当时那次合成调用的首包延迟，重渲染不改变这个测量。

用法：
    python tools/fix_echo_audio.py --targets case_01:5 case_06:4
    python tools/fix_echo_audio.py --targets case_01:5 --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import build_live as bl  # noqa: E402
from agent import opener  # noqa: E402


def parse_targets(items: list[str]) -> list[tuple[str, int]]:
    out = []
    for it in items:
        cid, _, n = it.partition(":")
        if not cid or not n.isdigit():
            raise SystemExit(f"[错误] 目标格式应为 case_01:5，收到 {it!r}")
        out.append((cid, int(n)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--targets", nargs="+", required=True, help="形如 case_01:5 case_06:4")
    ap.add_argument("--dry-run", action="store_true", help="只打印将要合成的内容")
    args = ap.parse_args()

    targets = parse_targets(args.targets)
    done = 0

    for cid, n in targets:
        case_path = os.path.join(ROOT, "cases", f"{cid}.json")
        with open(case_path, encoding="utf-8") as fh:
            lang = json.load(fh).get("lang", "en")
        voice = opener.VOICES["agent"][lang]
        speed = opener.VOICES["agent_speed"][lang]

        rel = f"{cid}/echo_r{n}.mp3"
        audio_path = os.path.join(bl.AUDIO_LIVE, *rel.split("/"))

        # 以 v2 的识别文本为准（v1/v2 同一轮 ASR 结果一致）
        with open(os.path.join(bl.LIVE_DIR, cid, "v2.json"), encoding="utf-8") as fh:
            v2 = json.load(fh)
        rnd = next((r for r in v2["rounds"] if r["n"] == n), None)
        if rnd is None:
            print(f"[跳过] {cid} 没有第 {n} 轮")
            continue

        asr = rnd["asr"]["text"]
        text = opener.echo_of(asr, lang, seed=f"{cid}-r{n}")
        old_dur = (rnd.get("echo") or {}).get("dur_ms")
        print(f"{cid} R{n} [{lang} / {voice}]")
        print(f"  文本: {text}")
        print(f"  音轨: {rel}  (旧时长 {old_dur}ms)")
        if args.dry_run:
            continue

        r = bl.tts_retry(text, voice, speed)
        new_dur = bl.save_mp3(audio_path, r["mp3"])
        delta = (new_dur - old_dur) if old_dur else 0
        print(f"  已写入，新时长 {new_dur}ms（{delta:+d}ms），首包 {r['first_ms']}ms")

        # 两个版本共用同一条音轨，时长同步写回
        for ver in ("v1", "v2"):
            p = os.path.join(bl.LIVE_DIR, cid, f"{ver}.json")
            with open(p, encoding="utf-8") as fh:
                data = json.load(fh)
            for rr in data["rounds"]:
                if rr["n"] != n:
                    continue
                echo = rr.setdefault("echo", {})
                echo["text"] = text
                echo["dur_ms"] = new_dur
                echo["file"] = f"audio/tts_live/{rel}"
                echo.setdefault("tts_first_ms", r["first_ms"])
            with open(p, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
        done += 1

    print(f"\n完成 {done} 条音轨")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
