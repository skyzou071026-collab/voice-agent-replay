#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按当前 opener 规则重算已落盘 live 会话里的「复述确认」文本。

背景：`to_second_person` 修了「用户话里指代客服的第二人称」之后，
历史 live JSON 里的 echo.text 还是旧的（客服会自称「你们」）。
这个脚本用同一套规则、同一个 seed 重算文本并写回，音轨文件与耗时字段不动。

用法：python tools/resync_echo_text.py [--dry-run]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agent import opener  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只打印不写回")
    args = ap.parse_args()

    changed = 0
    for path in sorted(glob.glob(os.path.join(ROOT, "data", "live", "*", "*.json"))):
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        cid = data.get("case_id") or os.path.basename(os.path.dirname(path))
        case_path = os.path.join(ROOT, "cases", f"{cid}.json")
        if not os.path.exists(case_path):
            print(f"[跳过] 找不到案例 {cid}")
            continue
        with open(case_path, encoding="utf-8") as fh:
            lang = json.load(fh).get("lang", "en")

        touched = False
        for rnd in data.get("rounds") or []:
            echo = rnd.get("echo") or {}
            asr = (rnd.get("asr") or {}).get("text") or ""
            if not asr or "text" not in echo:
                continue
            new = opener.echo_of(asr, lang, seed=f"{cid}-r{rnd['n']}")
            if new != echo["text"]:
                print(f"{os.path.relpath(path, ROOT)} R{rnd['n']}")
                print(f"  旧: {echo['text']}")
                print(f"  新: {new}")
                echo["text"] = new
                touched = True
                changed += 1

        if touched and not args.dry_run:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
                fh.write("\n")

    print(f"\n共 {changed} 条确认语{'（dry-run，未写回）' if args.dry_run else '已更新'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
