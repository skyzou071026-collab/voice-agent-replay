"""模型切换：/models 界面用的读写层。

三个模块（ai_asr / ai_llm / ai_tts）每次调用都实时读环境变量，所以这里只做两件事：
把界面存下来的选择写进环境变量，再把当前生效的配置读回去给界面看。

配置文件：config/models.local.json（已进 .gitignore，密钥不进仓库）。
优先级：界面存的值 > 环境变量 > 模块默认 > ~/.dsh/.credentials.yaml 只读回落。

密钥只写不读：接口永远不回传密钥内容，只说"已配置 / 未配置"和来源。
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from agent import ai_asr, ai_llm, ai_tts
from agent.ai_common import CRED_PATHS, LOCAL_CONFIG_PATH, apply_local_config, env

CONFIG_PATH = LOCAL_CONFIG_PATH
CONFIG_REL = "config/models.local.json"

KINDS = {
    "asr": {"label": "语音识别 ASR", "hint": "把用户说的话转成文字", "mod": ai_asr},
    "llm": {"label": "对话模型 LLM", "hint": "生成客服的回答", "mod": ai_llm},
    "tts": {"label": "语音合成 TTS", "hint": "把回答念出来", "mod": ai_tts},
}

FIELD_ENV = {"provider": "PROVIDER", "model": "MODEL", "base_url": "BASE_URL",
             "api_key": "API_KEY", "voice": "VOICE"}


# ------------------------------------------------------------------ 读

def _cred_has(name: str) -> bool:
    """凭据文件里有没有这个变量（只看有没有，不取值）。"""
    for path in CRED_PATHS:
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for line in lines:
            m = re.search(rf"(?:^|\s){re.escape(name)}\s*:\s*(.+)$", line)
            if m and m.group(1).strip().strip('"').strip("'"):
                return True
    return False


def _providers(kind: str) -> list[dict]:
    mod = KINDS[kind]["mod"]
    bases = getattr(mod, "_BASES", {})
    models = getattr(mod, "_MODELS", {})
    keys = getattr(mod, "_KEYS", {})
    out = []
    for p in mod.PROVIDERS:
        bs = list(bases.get(p, []))
        ks = list(keys.get(p, ()))
        out.append({
            "provider": p,
            "model": models.get(p, ""),
            "base_url": bs[0] if bs else "",
            "key_names": ks,
            "needs_key": bool(ks),
            "needs_base": not bs,   # azure / sapi 没有默认地址
        })
    return out


def _current(kind: str) -> dict:
    mod = KINDS[kind]["mod"]
    k = kind.upper()
    try:
        prov = mod.provider()
    except Exception as e:  # 环境变量里写了不认识的供应商
        return {"error": f"{type(e).__name__}: {e}"}
    names = list(getattr(mod, "_KEYS", {}).get(prov, ()))
    if not names:
        source = "not_needed"
    elif any(env(n) for n in names):
        source = "env"
    elif any(_cred_has(n) for n in names):
        source = "file"
    else:
        source = "none"
    cur = {
        "provider": prov,
        "model": mod.model(),
        "base_url": env(f"{k}_BASE_URL"),
        "key_source": source,
        "key_names": names,
        "overridden": {f: bool(env(f"{k}_{s}")) for f, s in FIELD_ENV.items()
                       if not (f == "voice" and kind != "tts")},
    }
    if kind == "tts":
        cur["voice"] = env("TTS_VOICE")
    return cur


def snapshot() -> dict:
    """界面一次拿全：三类的可选供应商 + 当前生效配置。"""
    kinds = {}
    for kind, meta in KINDS.items():
        kinds[kind] = {
            "label": meta["label"],
            "hint": meta["hint"],
            "providers": _providers(kind),
            "current": _current(kind),
        }
    return {
        "kinds": kinds,
        "config_file": CONFIG_REL,
        "config_exists": os.path.exists(CONFIG_PATH),
    }


# ------------------------------------------------------------------ 写

def _load_file() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _write_file(cfg: dict) -> None:
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def save(payload: dict) -> dict:
    """按界面提交的内容更新配置；没提交的字段保持不变。"""
    if not isinstance(payload, dict):
        raise ValueError("请求体要是 JSON 对象")
    cfg = _load_file()
    for kind, vals in payload.items():
        k = str(kind).lower()
        if k not in KINDS:
            raise ValueError(f"不认识的类别：{kind}")
        if not isinstance(vals, dict):
            raise ValueError(f"{k} 的内容要是对象")
        entry = dict(cfg.get(k) or {})
        for field, raw in vals.items():
            if field not in FIELD_ENV:
                raise ValueError(f"{k} 不认识的字段：{field}")
            if field == "voice" and k != "tts":
                raise ValueError("只有 TTS 有音色")
            if field == "provider":
                name = (raw or "").strip().lower()
                if name not in KINDS[k]["mod"].PROVIDERS:
                    raise ValueError(f"{k} 供应商不认识：{raw!r}")
                entry[field] = name
                continue
            if raw is None:
                entry.pop(field, None)
                continue
            if not isinstance(raw, str):
                raise ValueError(f"{k}.{field} 要是字符串")
            v = raw.strip()
            if v:
                entry[field] = v
            else:
                entry.pop(field, None)   # 空串 = 用回默认
        cfg[k] = entry
    _write_file(cfg)
    apply_local_config()
    return snapshot()


def reset() -> dict:
    """恢复默认：删掉本地配置文件，并清掉这三类用到的环境变量。"""
    try:
        os.remove(CONFIG_PATH)
    except FileNotFoundError:
        pass
    for kind in KINDS:
        k = kind.upper()
        for field, suffix in FIELD_ENV.items():
            if field == "voice" and kind != "tts":
                continue
            os.environ.pop(f"{k}_{suffix}", None)
    return snapshot()
