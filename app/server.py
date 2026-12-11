"""六轮回放台 · 后端（纯标准库，无第三方依赖，双击即跑）。

启动
----
    python app/server.py --port 8848
    浏览器打开 http://127.0.0.1:8848

接口
----
    GET /api/cases                 案例列表
    GET /api/case?id=case_01       单个案例（含六轮用户话术）
    GET /api/run?id=case_01&prompt=v1|v2   跑一次，返回时间线 + 指标 + 门禁
    GET /api/compare?id=case_01    同时跑 v1/v2，返回对比 + 归因 + 规则
    GET /api/prompts               两版提示词原文 + diff
    GET /audio/<file>              原始录音（支持 Range，可拖动进度条）
    GET /models                   模型切换界面（ASR / LLM / TTS）
    GET /api/models               当前生效的模型配置 + 可选供应商
    POST /api/models              保存模型配置（写本地文件，不进仓库）
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from agent import ai_switch, live, live_run, pipeline, schema  # noqa: E402
from eval import diagnose as diagmod   # noqa: E402
from eval import optimizer as optmod   # noqa: E402

STATIC_DIR = os.path.join(ROOT, "app", "static")
AUDIO_DIR = os.path.join(ROOT, "audio")
PROMPT_DIR = os.path.join(ROOT, "agent", "prompts")
CASE_DIR = os.path.join(ROOT, "cases")


def read_prompt(version: str) -> str:
    path = os.path.join(PROMPT_DIR, f"system_{version}.md")
    with open(path, encoding="utf-8") as f:
        return f.read()


def _session_payload(session: dict) -> dict:
    ev = pipeline.evaluate_live(session)
    return {"session": session, "eval": ev}


class Handler(BaseHTTPRequestHandler):
    server_version = "ReplayConsole/1.0"

    # ---------- 基础工具 ----------
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _err(self, code: int, msg: str) -> None:
        self._json({"error": msg}, code)

    # ---------- 路由 ----------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                return self._serve_static("index.html")
            if path.startswith("/static/"):
                return self._serve_static(path[len("/static/"):])
            if path in ("/models", "/models.html"):
                return self._serve_static("models.html")
            if path == "/api/models":
                return self._json(ai_switch.snapshot())
            if path == "/api/cases":
                items = pipeline.list_cases()
                lv = {x["case_id"]: x["versions"] for x in live.list_live()}
                for it in items:
                    it["live"] = lv.get(it["id"], [])
                return self._json(items)
            if path == "/api/case":
                cid = qs.get("id", [""])[0]
                return self._json(pipeline.load_case(cid))
            if path == "/api/run":
                cid = qs.get("id", ["case_01"])[0]
                ver = qs.get("prompt", ["v2"])[0]
                case = pipeline.load_case(cid)
                sess = live.load_live_session(case, ver)
                if sess is None:
                    return self._json({"error": f"{cid} 还没有 {ver} 的真实链路数据",
                                       "hint": "先跑 python tools/build_live.py"}, 404)
                return self._json(_session_payload(sess))
            if path == "/api/live_once":
                cid = qs.get("id", ["case_01"])[0]
                ver = qs.get("prompt", ["v2"])[0]
                case = pipeline.load_case(cid)
                sess = live_run.run_once(case, ver)
                return self._json(_session_payload(sess))
            if path == "/api/compare":
                return self._compare(qs)
            if path == "/api/prompts":
                return self._prompts(qs)
            if path == "/api/debug":
                print("[LAYOUT] " + parsed.query, flush=True)
                return self._json({"ok": True})
            if path.startswith("/audio/"):
                return self._serve_audio(path[len("/audio/"):])
            return self._err(404, "not found")
        except FileNotFoundError as e:
            return self._err(404, f"missing: {e.filename}")
        except Exception as e:  # 便于直接看到真实报错
            import traceback
            traceback.print_exc()
            return self._err(500, f"{type(e).__name__}: {e}")

    def do_POST(self) -> None:  # noqa: N802
        """导入一份新案例（换数据用）：POST /api/case，body 为案例 JSON。"""
        parsed = urlparse(self.path)
        if parsed.path == "/api/models":
            return self._post_models()
        if parsed.path != "/api/case":
            return self._err(404, "not found")
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 2 * 1024 * 1024:
                return self._err(400, "请求体为空或超过 2MB")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            return self._json({"ok": False, "problems": [
                {"path": "(body)", "message": f"不是合法的 JSON：{e}"}]}, 400)

        raw = payload.get("case") if isinstance(payload, dict) and "case" in payload else payload
        try:
            case, warnings = schema.normalize_case(raw, fallback_id="imported")
        except schema.CaseError as e:
            return self._json({"ok": False, "problems": e.problems}, 400)

        cid = case["id"]
        path = os.path.join(CASE_DIR, f"{cid}.json")
        if os.path.exists(path):
            import time
            cid = f"{cid}_{int(time.time())}"
            path = os.path.join(CASE_DIR, f"{cid}.json")
        raw["id"] = cid
        with open(path, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False, indent=2)

        return self._json({"ok": True, "id": cid, "warnings": warnings,
                           "rounds": len(case["rounds"]), "lang": case["lang"]})

    def _post_models(self) -> None:
        """保存模型切换：{"asr": {...}, "llm": {...}, "tts": {...}}；{"reset": true} 恢复默认。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 64 * 1024:
                return self._err(400, "请求体为空或超过 64KB")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            return self._err(400, f"不是合法的 JSON：{e}")
        if not isinstance(payload, dict):
            return self._err(400, "请求体要是 JSON 对象")
        try:
            snap = ai_switch.reset() if payload.get("reset") else ai_switch.save(payload)
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:
            import traceback
            traceback.print_exc()
            return self._err(500, f"{type(e).__name__}: {e}")
        return self._json(snap)

    def _compare(self, qs: dict) -> None:
        cid = qs.get("id", ["case_01"])[0]
        case = pipeline.load_case(cid)
        s1 = live.load_live_session(case, "v1")
        s2 = live.load_live_session(case, "v2")
        if s1 is None or s2 is None:
            return self._json({"error": f"{cid} 还没有完整的真实链路数据",
                               "hint": "先跑 python tools/build_live.py"}, 404)
        ev1 = pipeline.evaluate_live(s1)
        ev2 = pipeline.evaluate_live(s2)
        return self._json({
            "case": s1["case"], "mode": "live",
            "v1": {"session": s1, "eval": ev1},
            "v2": {"session": s2, "eval": ev2},
            "diagnosis": {"items": [], "rules_needed": [], "by_code": {}, "total": 0},
            "rules": [], "diff": [],
        })
        diag = diagmod.diagnose(s1)
        ev1 = pipeline.evaluate(s1["metrics"], s1["profile"])
        ev2 = pipeline.evaluate(s2["metrics"], s2["profile"])
        self._json({
            "case": s1["case"],
            "v1": {"session": s1, "eval": ev1},
            "v2": {"session": s2, "eval": ev2},
            "diagnosis": diag,
            "rules": diag["rules_needed"],
            "diff": optmod.diff_lines(v1_prompt, v2_prompt),
        })

    def _prompts(self, qs: dict) -> None:
        v1 = read_prompt("v1")
        v2 = read_prompt("v2")
        self._json({"v1": v1, "v2": v2, "diff": optmod.diff_lines(v1, v2)})

    # ---------- 静态与音频 ----------
    def _serve_static(self, rel: str) -> None:
        rel = rel.replace("..", "")
        path = os.path.join(STATIC_DIR, rel)
        if not os.path.isfile(path):
            return self._err(404, "static not found")
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype)

    def _serve_audio(self, name: str) -> None:
        """支持子目录（audio/tts/case_01/xxx.mp3），并拒绝 .. 穿越。"""
        name = name.replace("\\", "/").lstrip("/")
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if not parts or ".." in parts:
            return self._err(400, "bad path")
        path = os.path.join(AUDIO_DIR, *parts)
        if not os.path.isfile(path):
            return self._err(404, "audio not found")
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            start = int(m.group(1) or 0)
            end = int(m.group(2)) if m.group(2) else size - 1
            end = min(end, size - 1)
            with open(path, "rb") as f:
                f.seek(start)
                data = f.read(end - start + 1)
            self._send(206, data, ctype, {
                "Content-Range": f"bytes {start}-{end}/{size}",
                "Accept-Ranges": "bytes",
            })
            return
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype, {"Accept-Ranges": "bytes"})

    def log_message(self, fmt: str, *args) -> None:  # 安静一点
        if os.environ.get("REPLAY_VERBOSE"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main() -> int:
    ap = argparse.ArgumentParser(description="六轮回放台")
    ap.add_argument("--port", type=int, default=8848)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"六轮回放台已启动：http://{args.host}:{args.port}  (Ctrl+C 退出)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())




