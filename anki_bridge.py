"""Non-blocking AnkiConnect bridge with automatic local TSV fallback."""

import json
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8765"


def _invoke(action, params=None, url=DEFAULT_URL, timeout=1.5):
    payload = json.dumps({"action": action, "version": 6, "params": params or {}}).encode("utf-8")
    req = urllib.request.Request(url, payload, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("error"):
        raise RuntimeError(str(data["error"]))
    return data.get("result")


def test_connection(url=DEFAULT_URL, timeout=1.5):
    try:
        ver = _invoke("version", url=url, timeout=timeout)
        return {"connected": True, "version": ver, "message": f"AnkiConnect 已连接（v{ver}）"}
    except (OSError, urllib.error.URLError, RuntimeError, ValueError) as exc:
        return {"connected": False, "version": None, "message": f"Anki 未在线（将自动导出 TSV 备选）：{exc}"}


def _append_tsv(root, front, back, tags):
    export = Path(root) / "data" / "anki-export.tsv"
    export.parent.mkdir(parents=True, exist_ok=True)
    def clean(s):
        return str(s or "").replace("\t", " ").replace("\r", " ").replace("\n", "<br>")
    line = f"{clean(front)}\t{clean(back)}\t{clean(' '.join(tags))}\n"
    with export.open("a", encoding="utf-8") as f:
        f.write(line)
    return export


def add_note(root, data, url=DEFAULT_URL, deck="EnglishQuest", model="Basic"):
    word = str(data.get("word") or "").strip()
    sentence = str(data.get("sentence") or data.get("text") or "").strip()
    meaning = str(data.get("meaning") or data.get("display") or "").strip()
    phonetic = str(data.get("phonetic") or "").strip()
    game = str(data.get("game") or "Narcissu").strip()
    front = f"{word} {phonetic}".strip() if word else sentence
    if word and sentence:
        front = f"{front}\n{sentence}"
    back = f"{meaning}\n[{game} · {datetime.now(UTC).strftime('%Y-%m-%d')}]".strip()
    tags = ["EnglishQuest", game.replace(" ", "_")]
    try:
        _invoke("createDeck", {"deck": deck}, url=url, timeout=1.5)
        note_id = _invoke(
            "addNote",
            {
                "note": {
                    "deckName": deck,
                    "modelName": model,
                    "fields": {"Front": front.replace("\n", "<br>"), "Back": back.replace("\n", "<br>")},
                    "options": {"allowDuplicate": False},
                    "tags": tags,
                }
            },
            url=url,
            timeout=1.5,
        )
        return {"ok": True, "mode": "ankiconnect", "note_id": note_id, "message": f"已添加到 Anki（Deck: {deck}）"}
    except (OSError, urllib.error.URLError, RuntimeError, ValueError):
        export = _append_tsv(root, front, back, tags)
        return {
            "ok": True,
            "mode": "tsv_fallback",
            "path": str(export),
            "message": f"Anki 未在线，已写入可导入文件：{export.name}",
        }
