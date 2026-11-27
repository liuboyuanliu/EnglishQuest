"""
Dedicated PONScripter / NScripter Auxiliary Script Indexer & Verifier for EnglishQuest.
Adheres to MeguLit The Seed specification.

Responsibilities:
- Script indexing (0.utf parser)
- Sentence search (find_sentence)
- Chapter identification (identify_chapter)
- Raw script verification (verify_text)
- Surrounding context helper (get_context)

STRICT POLICY:
This module does NOT simulate or fake live game dialogue.
Live reading layers ingest only verified, event-driven text hook streams.
"""

import re
from pathlib import Path

CHAPTER_TITLES = {
    "*agilis_image": "Prologue",
    "*agilis_honpen2": "Chapter 2 - The Seventh Floor",
    "*agilis_honpen3": "Chapter 3 - The Map",
    "*agilis_honpen4": "Chapter 4 - Running Away",
    "*agilis_honpen5": "Chapter 5 - Heading North",
    "*agilis_honpen6": "Chapter 6 - The Road",
    "*agilis_honpen7": "Chapter 7 - The Beach",
    "*agilis_honpen8": "Chapter 8 - Narcissus",
    "*agilis_honpen9": "Chapter 9 - Epilogue",
    "*agilis_epilogue": "Epilogue",
    "*gp32_image": "Prologue [gp32]",
    "*gp32_honpen2": "Chapter 2 [gp32]",
    "*haeleth_image": "Prologue [Japanese]",
    "*haeleth_honpen2": "Chapter 2 [Japanese]",
}


def clean_script_line(s):
    """Normalize raw PONScripter dialogue line into clean readable English."""
    s = s.removeprefix("^")
    raw = s.partition("\\")[0]
    # Remove color and speed codes like ~c7~, !sd, !s100, etc.
    raw = re.sub(r"~c\d+~", "", raw)
    raw = re.sub(r"![a-z0-9]+", "", raw)
    raw = re.sub(r"~[i=0-9\s\-xy%]+~", "", raw)
    raw = raw.replace("``", '"').replace("''", '"').replace("`", "'").strip()
    return raw


class PonsEngineReader:
    """
    Static script indexing and verification utility for PONScripter games.
    Used purely as an auxiliary knowledge base and validator for live text hook events.
    """

    def __init__(self, script_path, exe_path=None):
        self.script_path = Path(script_path)
        self.exe_path = Path(exe_path) if exe_path else None
        source = self.script_path.read_bytes()
        chunks = source.split(b"\n")
        if chunks[-1] == b"":
            chunks.pop()
        self.raw_lines = [
            chunk.decode("utf-8-sig" if i == 0 else "utf-8").removesuffix("\r") for i, chunk in enumerate(chunks)
        ]
        self.byte_offsets = []
        cursor = 0
        for chunk in chunks:
            self.byte_offsets.append(cursor)
            cursor += len(chunk) + 1
        self.exact = {}
        self.dialogue_index = []
        self.labels = {}
        self.chapter_map = {}
        self._index_script()

    def _index_script(self):
        cur_label = "*start"
        label_line = 0
        LABEL_RE = re.compile(r"^\*([A-Za-z0-9_]+)")
        for idx, line in enumerate(self.raw_lines):
            s = line.strip()
            m = LABEL_RE.match(s)
            if m:
                cur_label = m.group(0)
                label_line = idx
                self.labels[cur_label] = idx
                continue
            if s.startswith("^"):
                clean = clean_script_line(s)
                # Exclude pure Japanese lines, color markup, or empty strings
                if clean and re.search(r"[a-zA-Z]", clean) and not clean.startswith("#"):
                    entry = {
                        "id": f"pons-{cur_label[1:]}-{idx - label_line}",
                        "physical_line": idx + 1,
                        "byte_offset": self.byte_offsets[idx],
                        "dialogue_index": len(self.dialogue_index),
                        "label_relative_line": idx - label_line,
                        "label": cur_label,
                        "raw": s,
                        "text": clean,
                        "source": "PONScripter (Script Index)",
                    }
                    self.dialogue_index.append(entry)
                    self.exact.setdefault(" ".join(clean.split()), []).append(entry)

    def exact_location(self, text):
        matches = self.exact.get(" ".join(text.split()), ())
        if len(matches) == 1:
            item = matches[0]
            return {
                key: item[key]
                for key in ("physical_line", "byte_offset", "dialogue_index", "label", "label_relative_line")
            } | {"chapter": self.identify_chapter(item["label"])}
        return {}

    def identify_chapter(self, label_or_line):
        """Map a label or script line number to chapter / section title."""
        if isinstance(label_or_line, str) and label_or_line in CHAPTER_TITLES:
            return CHAPTER_TITLES[label_or_line]

        # If it's a line number or label name, search closest preceding chapter
        if isinstance(label_or_line, str):
            line_num = self.labels.get(label_or_line, 0)
        else:
            line_num = int(label_or_line)

        closest_title = "Prologue"
        closest_dist = float("inf")
        for lbl, title in CHAPTER_TITLES.items():
            if lbl in self.labels:
                lbl_line = self.labels[lbl]
                if 0 <= line_num - lbl_line < closest_dist:
                    closest_dist = line_num - lbl_line
                    closest_title = title
        return closest_title

    def find_sentence(self, query_text):
        """
        Search indexed script for a sentence matching the query.
        Returns the best matching entry or None.
        """
        if not query_text or not isinstance(query_text, str):
            return None
        q_norm = " ".join(re.findall(r"[A-Za-z0-9']+", query_text.casefold()))
        if not q_norm:
            return None

        # 1. Exact match
        for entry in self.dialogue_index:
            t_norm = " ".join(re.findall(r"[A-Za-z0-9']+", entry["text"].casefold()))
            if t_norm == q_norm:
                return {**entry, "chapter": self.identify_chapter(entry["label"])}

        # 2. Substring match
        for entry in self.dialogue_index:
            t_norm = " ".join(re.findall(r"[A-Za-z0-9']+", entry["text"].casefold()))
            if q_norm in t_norm or t_norm in q_norm:
                return {**entry, "chapter": self.identify_chapter(entry["label"])}

        return None

    def verify_text(self, hook_text):
        """
        Validates live hook text against indexed script.
        Strips leading/trailing noise and finds canonical match.
        """
        if not hook_text:
            return {"valid": False, "confidence": 0.0, "error": "Empty text"}

        matches = self.exact.get(" ".join(hook_text.split()), ())
        if len(matches) != 1:
            return {"valid": False, "confidence": 0.0, "matches": len(matches)}
        return {"valid": True, "confidence": 1.0, **self.exact_location(hook_text)}

    def get_context(self, query_or_index, before=2, after=2):
        """
        Retrieve preceding and succeeding dialogue lines for linguistic context.
        """
        idx = -1
        if isinstance(query_or_index, int):
            idx = query_or_index
        else:
            match = self.find_sentence(str(query_or_index))
            if match:
                for i, item in enumerate(self.dialogue_index):
                    if item["id"] == match["id"]:
                        idx = i
                        break

        if idx < 0 or idx >= len(self.dialogue_index):
            return {"before": [], "current": "", "after": []}

        start = max(0, idx - before)
        end = min(len(self.dialogue_index), idx + after + 1)

        return {
            "before": [self.dialogue_index[i]["text"] for i in range(start, idx)],
            "current": self.dialogue_index[idx]["text"],
            "after": [self.dialogue_index[i]["text"] for i in range(idx + 1, end)],
            "chapter": self.identify_chapter(self.dialogue_index[idx]["label"]),
        }
