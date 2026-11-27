"""Read the line the running PONScripter build reports in its own optional trace."""

import re
from pathlib import Path

TRACE = re.compile(rb"executeLabel ([A-Za-z0-9_]+):(\d+)/\d+:\d+:\d+ \[([^\]\r\n]+)\]")
LABEL = re.compile(r"^\*([A-Za-z0-9_]+)\s*$")


class PonsText:
    def __init__(self, exe, log):
        self.script = (Path(exe).parent / "0.utf").read_text(encoding="utf-8-sig").splitlines()
        self.labels = {m[1]: i for i, s in enumerate(self.script) if (m := LABEL.match(s.strip()))}
        self.path = Path(log)
        self.offset = self.path.stat().st_size
        self.pending = b""
        self.line = None

    def current(self, game):
        with self.path.open("rb") as f:
            size = f.seek(0, 2)
            if size < self.offset:
                self.offset = 0
                self.pending = b""
                self.line = None
            f.seek(max(self.offset, size - 131072))
            data = self.pending + f.read()
            self.offset = f.tell()
        data, sep, rest = data.rpartition(b"\n")
        self.pending = rest[-4096:]
        if sep:
            for label, number, token in reversed(TRACE.findall(data)):
                start = self.labels.get(label.decode())
                if start is None or start + int(number) >= len(self.script):
                    continue
                raw = self.script[start + int(number)].strip()
                if not raw.startswith("^"):
                    continue
                # A script line may contain several gated reveals. Use the live image until the next plain line.
                if "^" in raw[1:] or "@" in raw:
                    self.line = None
                    break
                text = raw[1:].partition("\\")[0].replace("``", '"').replace("''", '"').replace("`", "'").strip()
                if not text or not re.search("[a-zA-Z]", text):
                    continue
                self.line = {
                    "id": f"pons-{start}-{int(number)}",
                    "text": text,
                    "game": game,
                    "source": "PONScripter",
                    "screenshot": "",
                    "audio": "",
                }
                break
        return self.line
