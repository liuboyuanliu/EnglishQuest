"""Offline CTranslate2 en->zh translator supporting both single-shot and persistent --server modes."""

import json
import os
import sys
from pathlib import Path

import ctranslate2
import sentencepiece

from locations import resolve_root

_DEFAULT_MODEL_ROOT = Path(
    os.environ.get("EQ_TRANSLATION_MODEL_DIR", str(resolve_root() / "models/reading-translation"))
)


def _load_engine():
    folder = next(_DEFAULT_MODEL_ROOT.rglob("sentencepiece.model")).parent
    sp = sentencepiece.SentencePieceProcessor(model_proto=(folder / "sentencepiece.model").read_bytes())
    os.chdir(folder)
    engine = ctranslate2.Translator("model", device="cpu", intra_threads=4)
    return sp, engine


def _translate_one(sp, engine, text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return ""
    tokens = sp.encode(clean, out_type=str)
    if not tokens:
        return ""
    result = engine.translate_batch([tokens], beam_size=4, max_decoding_length=400)[0]
    return sp.decode(result.hypotheses[0]).replace("▁", " ").strip()


def main():
    sp, engine = _load_engine()
    if "--server" in sys.argv:
        # Persistent JSON-lines worker mode: always write raw UTF-8 bytes (never Windows GBK text stdout)
        sys.stdout.buffer.write((json.dumps({"ready": True}) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
        for raw_line in sys.stdin.buffer:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                if req.get("cmd") == "quit":
                    break
                text = str(req.get("text") or "")
                translated = _translate_one(sp, engine, text)
                resp = {"ok": True, "text": translated}
            except Exception as exc:
                resp = {"ok": False, "error": str(exc)}
            sys.stdout.buffer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
        return

    # Backwards-compatible single-shot stdin/stdout mode
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    out = _translate_one(sp, engine, raw)
    sys.stdout.buffer.write(out.encode("utf-8"))


if __name__ == "__main__":
    main()
