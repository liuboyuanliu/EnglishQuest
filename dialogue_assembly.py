"""Assemble positioned dialogue using only characters observed on the selected feed."""

import re
from dataclasses import dataclass

# Expand observed glyphs only. A deleted glyph has no recoverable value here.
LIGATURES = str.maketrans(dict(zip("ﬀﬁﬂﬃﬄ", ("ff", "fi", "fl", "ffi", "ffl"), strict=True)))
_FOOTNOTE_CONTROL = re.compile(r"\x19.*")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+")
_ELLIPSIS = re.compile(r"\.{2,}|…")


def decode_ligatures(text):
    return text.translate(LIGATURES)


def strip_control_codes(text):
    """Remove inline PONScripter footnote/formatting control bytes while preserving spaces and newlines."""
    return _CONTROL_CHARS.sub("", _FOOTNOTE_CONTROL.sub("", text))


def boundary_key(text):
    """Normalize punctuation encodings solely for boundary verification; letters are untouched."""
    key = strip_control_codes(text)
    key = _ELLIPSIS.sub(".", key)
    key = key.replace("``", '"').replace("''", '"').replace("\u201c", '"').replace("\u201d", '"')
    key = key.replace("\u2018", "'").replace("\u2019", "'")
    # Normalize inline PONScripter `quoted text.' pairs without touching contractions like can't
    key = re.sub(r"`([^`]+?)'(?=$|[\s.,!?;:\)])", r'"\1"', key)
    if key.startswith("`") and key.endswith("'") and len(key) >= 2:
        key = '"' + key[1:-1] + '"'
    return key.replace("`", '"')


@dataclass(frozen=True)
class Assembly:
    text: str
    first_at: str


class DialogueAssembler:
    def __init__(self, reference, gap_ms=400):
        self.reference = tuple(dict.fromkeys(boundary_key(line) for line in reference if line))
        self.complete_lines = frozenset(self.reference)
        self.gap = gap_ms / 1000
        self.reset()

    def reset(self):
        self.pending = ""
        self.candidates = ()
        self.last_at = None
        self.first_at = ""
        self.identity = None
        self.completed = ""

    def push(self, text, identity, now, captured_at=""):
        cleaned = strip_control_codes(text)
        if not cleaned:
            return None
        if self.identity != identity or self.last_at is not None and now - self.last_at > self.gap:
            self.reset()
        self.identity = identity
        self.last_at = now
        if cleaned == self.completed:
            return None

        text_key = boundary_key(cleaned)
        pending_key = boundary_key(self.pending) if self.pending else ""
        continuation = ""
        matching = ()
        # A new complete line is stronger boundary evidence than a coincidental suffix overlap.
        standalone = text_key in self.complete_lines and not text_key.startswith(pending_key)
        if self.pending and not standalone:
            if len(text_key) > 1 and pending_key.startswith(text_key):
                return None
            # A non-overlapping suffix is valid only if the entire combined prefix exists.
            for overlap in range(min(len(cleaned) - 1, len(self.pending)), -1, -1):
                if overlap and self.pending[-overlap:] != cleaned[:overlap]:
                    continue
                candidate = self.pending + cleaned[overlap:]
                cand_key = boundary_key(candidate)
                matches = tuple(line for line in self.candidates if line.startswith(cand_key))
                if matches:
                    continuation, matching = candidate, matches
                    break
        if matching:
            self.pending, self.candidates = continuation, matching
        else:
            self.pending = cleaned
            self.first_at = captured_at
            self.candidates = tuple(line for line in self.reference if line.startswith(text_key))

        if self.candidates == (boundary_key(self.pending),):
            result = Assembly(self.pending, self.first_at)
            self.completed = self.pending
            self.pending = ""
            self.candidates = ()
            return result
        return None
