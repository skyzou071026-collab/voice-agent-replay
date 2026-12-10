import json
import mimetypes
import os
import re
import sys
import urllib.request
import uuid

CRED = os.path.expanduser("~/.dsh/.credentials.yaml")


def key(name="MINIMAX_API_KEY"):
    for line in open(CRED, encoding="utf-8"):
        m = re.search(rf"{name}\s*:\s*(.+)$", line)
        if m:
            return m.group(1).strip().strip('"').strip("'")
    raise SystemExit("no key")


K = key()


def multipart(fields, files):
    boundary = "----dsh" + uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    for name, path in files.items():
        fn = os.path.basename(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        out.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{fn}\"\r\n"
            f"Content-Type: {ctype}\r\n\r\n".encode())
        out.append(open(path, "rb").read())
        out.append(b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


def post(url, body, ctype):
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Authorization": f"Bearer {K}", "Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return -1, f"{type(e).__name__}: {e}"


# ---- 1) 语音识别 ----
wav = r"C:\Users\skyzo\Documents\deepseek-harness\default-workspace\q4-solution\audio\call_recording_01.wav"
for fields in ({"model": "asr-1.0"}, {"model": "asr-1.0", "language_boost": "en"}):
    body, ctype = multipart(fields, {"file": wav})
    st, txt = post("https://api.minimax.chat/v1/speech_to_text", body, ctype)
    print(f"[ASR {fields}] -> {st}")
    print(txt[:800])
    print("-" * 60)

# ---- 2) 对话 ----
payload = json.dumps({
    "model": "MiniMax-Text-01",
    "messages": [
        {"role": "system", "content": "You are a phone support agent. Reply in one short English sentence."},
        {"role": "user", "content": "My fridge arrived damaged. What can you do?"},
    ],
    "max_tokens": 80,
    "temperature": 0.2,
}).encode()
for url in ("https://api.minimax.chat/v1/text/chatcompletion_v2",
            "https://api.minimaxi.com/v1/text/chatcompletion_v2"):
    st, txt = post(url, payload, "application/json")
    print(f"[CHAT {url}] -> {st}")
    print(txt[:600])
    print("-" * 60)
