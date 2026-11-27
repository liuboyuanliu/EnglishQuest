"""Resumable local Qwen2.5-3B literary batch translator for Narcissu 1st & Side 2nd (F-drive offline)."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
import urllib.request
from pathlib import Path

from language_engine.game_script_provider import OfficialScriptStore, normalize_match_key
from language_engine.translator import _normalize_zh_punctuation, validate_translation_fidelity
from locations import resolve_root

_HOME = resolve_root()
DEFAULT_SCRIPT = Path(os.environ.get("NARCISSU_SCRIPT", "0.utf"))
OLLAMA_EXE = Path(os.environ.get("OLLAMA_EXE", str(_HOME / "cache/ollama-qa/cpu/ollama.exe")))
OLLAMA_MODELS = Path(os.environ.get("OLLAMA_MODELS", str(_HOME / "models/ollama")))

NARCISSU_GLOSSARY = {
    "7th floor": "7楼（临终关怀病房）",
    "seventh floor": "7楼（临终关怀病房）",
    "hospice": "临终关怀病房",
    "Setsumi": "濑津美",
    "Himeko": "姬子",
    "Yuka": "优花",
    "Chihiro": "千寻",
    "kotatsu": "被炉",
    "Integra": "银色英特格拉轿车",
    "Awaji": "淡路岛",
    "narcissus": "水仙花",
}


def clean_pon_line(raw: str) -> str:
    s = raw.strip()
    if not s.startswith("^"):
        return ""
    s = s[1:]
    s = re.sub(r"~[^~]*~", "", s)
    s = re.sub(r"![a-zA-Z0-9_-]+", "", s)
    s = s.replace("^@^", " ").replace("^\\^", " ").replace("^", "")
    s = s.rstrip("\\@/")
    s = s.replace("``", '"').replace("''", '"').replace("`", '"')
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def extract_narcissu_lines(script_path: Path, section: str = "narcissu1") -> list[str]:
    raw_lines = script_path.read_text(encoding="utf-8", errors="replace").splitlines()
    if section == "narcissu1":
        subset = raw_lines[67780:80820]
    elif section == "narcissu2":
        subset = raw_lines[:67780]
    else:
        subset = raw_lines[:80820]
    out: list[str] = []
    for ln in subset:
        c = clean_pon_line(ln)
        if c and re.search(r"[A-Za-z]{2,}", c) and not c.startswith("**"):
            out.append(c)
    return out


def start_local_ollama(port: int = 11435) -> subprocess.Popen | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/tags", timeout=1):
            return None  # already running
    except Exception:
        pass
    if not OLLAMA_EXE.is_file():
        raise FileNotFoundError(f"未找到本地 Ollama：{OLLAMA_EXE}")
    env = os.environ.copy()
    env["OLLAMA_MODELS"] = str(OLLAMA_MODELS)
    env["OLLAMA_HOST"] = f"127.0.0.1:{port}"
    env["HOME"] = str(_HOME / "cache/home")
    env["USERPROFILE"] = str(_HOME / "cache/home")
    env["TEMP"] = str(_HOME / "temp")
    env["TMP"] = str(_HOME / "temp")
    proc = subprocess.Popen(
        [str(OLLAMA_EXE), "serve"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for _ in range(40):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/tags", timeout=1):
                return proc
        except Exception:
            time.sleep(0.4)
    proc.terminate()
    raise RuntimeError("本地 Ollama 服务启动超时")


def translate_line_qwen(sentence: str, context_before: list[str], port: int = 11435, model: str = "qwen2.5:3b") -> str:
    ctx_block = ("\n".join(f"- {c}" for c in context_before[-3:])) if context_before else "（无）"
    prompt = (
        "你是精通日本视觉小说文学翻译的专家，正在翻译片冈智经典作品《水仙》（Narcissu）。\n"
        "风格要求：克制、细腻、淡然、符合现代汉语文学阅读习惯，绝不机翻腔，绝不夹杂英文单词，忠实保留否定与语气。\n"
        f"固定译名：{json.dumps(NARCISSU_GLOSSARY, ensure_ascii=False)}\n"
        f"上文语境（仅供理解人称与情绪，不要翻译上文）：\n{ctx_block}\n"
        f"请只输出下面这一句的简体中文译文（不要解释、不要引号包裹多余说明）：\n{sentence}"
    )
    body = json.dumps(
        {
            "model": model,
            "stream": False,
            "options": {"temperature": 0.15, "num_predict": 180},
            "messages": [{"role": "user", "content": prompt}],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    zh = _normalize_zh_punctuation(data.get("message", {}).get("content", "").strip().splitlines()[0])
    ok, _issues = validate_translation_fidelity(sentence, zh)
    if not ok:
        return ""
    return zh


def main():
    ap = argparse.ArgumentParser(description="Resumable literary re-translation of Narcissu using local Qwen2.5-3B")
    ap.add_argument("--script", type=Path, default=DEFAULT_SCRIPT)
    ap.add_argument("--section", choices=("narcissu1", "narcissu2", "all"), default="narcissu1")
    ap.add_argument("--limit", type=int, default=0, help="Max new lines to translate (0 = all)")
    ap.add_argument("--model", default="qwen2.5:3b")
    ap.add_argument("--port", type=int, default=11435)
    args = ap.parse_args()

    store = OfficialScriptStore()
    lines = extract_narcissu_lines(args.script, args.section)
    print(f"Loaded {len(lines)} lines from {args.section}; already in DB: {store.count('Narcissu Side 2nd')}")

    proc = start_local_ollama(args.port)
    done = 0
    history: list[str] = []
    try:
        for idx, line in enumerate(lines):
            key = normalize_match_key(line)
            if not key:
                continue
            if store.lookup("Narcissu Side 2nd", line) is not None:
                history.append(line)
                continue
            t0 = time.perf_counter()
            zh = translate_line_qwen(line, history, port=args.port, model=args.model)
            ms = int((time.perf_counter() - t0) * 1000)
            if zh:
                store.add_pairs("Narcissu Side 2nd", [(line, zh)], source_file=f"qwen3b_{args.section}")
                done += 1
                print(f"[{done}] ({ms}ms) {line[:52]} => {zh[:52]}", flush=True)
            history.append(line)
            if args.limit and done >= args.limit:
                break
    finally:
        store.close()
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
    print(f"Finished: newly translated {done} lines.")


if __name__ == "__main__":
    main()
