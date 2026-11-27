"""Dialogue lifecycle state machine for incremental reveal, multi-stage click lines, and revision tracking."""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from dialogue_assembly import boundary_key, decode_ligatures, strip_control_codes

STATES = ("Idle", "Detected", "Revealing", "Updated", "Stable", "Advancing", "Hidden")
_LEADING_NOISE = re.compile(r"^[^\x00-\x7F\u2018\u2019\u201c\u201d\u2026]+")
_JAPANESE_KANA = re.compile(r"[ぁ-ゖァ-ヺｦ-ﾟ]")
_HAN = re.compile(r"[一-鿿]")
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
_LIGATURE_TOLERANT = re.compile(r"f[fil]+")
_SPACE_RE = re.compile(r"\s+")
_EDGE_QUOTES = "\"'`\u2018\u2019\u201c\u201d"


def normalize_visual_text(text: str) -> str:
    """Clean hook text while preserving Japanese and existing English ruby handling."""
    s = decode_ligatures(strip_control_codes(text or ""))
    if _JAPANESE_KANA.search(s) or (_HAN.search(s) and not _LATIN_WORD.search(s)):
        return s
    s = _LEADING_NOISE.sub("", s)
    return s


def ligature_tolerant_key(text: str) -> str:
    """Comparison key tolerant to PONScripter dropped fi/fl/ff ligatures and single-sided ^@^ quotes."""
    k = boundary_key(normalize_visual_text(text)).casefold()
    k = _SPACE_RE.sub(" ", k).strip()
    k = k.strip(_EDGE_QUOTES).strip()
    k = _LIGATURE_TOLERANT.sub("f", k)
    return k


@dataclass
class DialogueSnapshot:
    dialogue_id: str
    revision: int
    state: str
    raw_text: str
    visible_text: str
    complete_text: str
    page_text: str
    ocr_text: str = ""
    displayed_chars: int = 0
    layout_version: int = 1
    geometry_version: int = 1
    timestamp: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    source: str = ""
    hook_event: str = ""
    is_complete: bool = False

    def to_dict(self) -> dict:
        return {
            "dialogue_id": self.dialogue_id,
            "revision": self.revision,
            "lifecycle_state": self.state,
            "raw_text": self.raw_text,
            "visible_text": self.visible_text,
            "text": self.complete_text or self.visible_text,
            "page_text": self.page_text or self.visible_text,
            "ocr_text": self.ocr_text,
            "displayed_chars": self.displayed_chars,
            "layout_version": self.layout_version,
            "geometry_version": self.geometry_version,
            "timestamp": self.timestamp,
            "updated_at": self.updated_at,
            "source": self.source,
            "hook_event": self.hook_event,
            "is_complete": self.is_complete,
        }


class DialogueLifecycleManager:
    """Tracks dialogue instances across typewriter reveal, 1st-click full reveal, and 2nd-click advance."""

    def __init__(self, reference=None, page_map=None, diag_root: Path | None = None, settle_ms: int = 280):
        self.reference = list(reference or [])
        self.page_map = dict(page_map or {})
        self.settle_sec = max(0.05, settle_ms / 1000.0)
        self.state = "Idle"
        self.current: DialogueSnapshot | None = None
        self.history: list[dict] = []
        self._transitions: list[dict] = []
        self._exact_ref: dict[str, str] = {}
        self._fuzzy_ref: dict[str, str] = {}
        self._fuzzy_page_map: dict[str, str] = {}
        for line in self.reference:
            if not line:
                continue
            ek = boundary_key(line).strip()
            if ek and ek not in self._exact_ref:
                self._exact_ref[ek] = line
            fk = ligature_tolerant_key(line)
            if fk and fk not in self._fuzzy_ref:
                self._fuzzy_ref[fk] = line
        for k, v in self.page_map.items():
            fk = ligature_tolerant_key(k)
            if fk and fk not in self._fuzzy_page_map:
                self._fuzzy_page_map[fk] = v

        self.log_path: Path | None = None
        if diag_root is not None:
            d = Path(diag_root) / "diagnostics" / "dialogue-overlay"
            d.mkdir(parents=True, exist_ok=True)
            self.log_path = d / "lifecycle.jsonl"

    def _log_transition(self, prev_state: str, new_state: str, reason: str, extra: dict | None = None) -> None:
        entry = {
            "time": datetime.now(UTC).isoformat(),
            "prev_state": prev_state,
            "state": new_state,
            "reason": reason,
            "dialogue_id": self.current.dialogue_id if self.current else "",
            "revision": self.current.revision if self.current else 0,
            "visible_text": self.current.visible_text if self.current else "",
            "complete_text": self.current.complete_text if self.current else "",
            "displayed_chars": self.current.displayed_chars if self.current else 0,
        }
        if extra:
            entry.update(extra)
        self._transitions.append(entry)
        if len(self._transitions) > 256:
            self._transitions = self._transitions[-256:]
        if self.log_path is not None:
            try:
                if self.log_path.exists() and self.log_path.stat().st_size > 8 * 1024 * 1024:
                    self.log_path.replace(self.log_path.with_suffix(".previous.jsonl"))
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def _set_state(self, new_state: str, reason: str, extra: dict | None = None) -> None:
        prev = self.state
        self.state = new_state
        if self.current is not None:
            self.current.state = new_state
        self._log_transition(prev, new_state, reason, extra)

    def resolve_canonical(self, text: str) -> tuple[str, bool]:
        """Match raw/normalized text against verified reference (exact or ligature-tolerant)."""
        cleaned = normalize_visual_text(text)
        if not cleaned:
            return "", False
        ek = boundary_key(cleaned).strip()
        if ek in self._exact_ref:
            return self._exact_ref[ek], True
        fk = ligature_tolerant_key(cleaned)
        if fk in self._fuzzy_ref:
            return self._fuzzy_ref[fk], True
        return cleaned, False

    def _is_same_instance_expansion(self, old_vis: str, new_vis: str, new_page: str) -> bool:
        if not old_vis or not new_vis:
            return False
        o_norm = _SPACE_RE.sub(" ", boundary_key(old_vis).strip()).casefold()
        n_norm = _SPACE_RE.sub(" ", boundary_key(new_vis).strip()).casefold()
        p_norm = _SPACE_RE.sub(" ", boundary_key(new_page).strip()).casefold()
        if not o_norm or not n_norm:
            return False
        # Exact progressive prefix reveal: "I couldn't" -> "I couldn't help but" -> full sentence
        if n_norm.startswith(o_norm) and len(n_norm) >= len(o_norm):
            return True
        # Multi-click same-page (^@^) accumulation: page_text starts with old visible text
        if p_norm and p_norm.startswith(o_norm) and len(p_norm) > len(o_norm):
            return True
        # Ligature-tolerant prefix match
        o_fuzz = ligature_tolerant_key(old_vis)
        n_fuzz = ligature_tolerant_key(new_vis)
        if o_fuzz and n_fuzz.startswith(o_fuzz) and len(n_fuzz) >= len(o_fuzz):
            return True
        return False

    def push_hook_text(
        self,
        raw_text: str,
        *,
        visible_text: str | None = None,
        page_text: str | None = None,
        is_complete: bool | None = None,
        source: str = "",
        hook_event: str = "luna_callback",
        now: float | None = None,
    ) -> DialogueSnapshot | None:
        ts = now if now is not None else time.time()
        cleaned = normalize_visual_text(visible_text if visible_text is not None else raw_text)
        if not cleaned.strip():
            return self.current

        canonical, matched_ref = self.resolve_canonical(cleaned)
        complete_flag = bool(is_complete) if is_complete is not None else matched_ref
        resolved_page = (
            page_text
            or self.page_map.get(canonical)
            or self.page_map.get(cleaned)
            or self.page_map.get(cleaned.strip())
            or self._fuzzy_page_map.get(ligature_tolerant_key(canonical))
            or self._fuzzy_page_map.get(ligature_tolerant_key(cleaned))
            or ""
        )
        if not resolved_page:
            resolved_page = canonical if complete_flag else cleaned

        # Same dialogue instance? (incremental reveal OR 1st-click full text / ^@^ same-page continuation)
        if self.current is not None and self.state not in ("Idle", "Hidden"):
            old_vis = self.current.page_text or self.current.visible_text
            if (
                cleaned == self.current.visible_text
                and resolved_page == self.current.page_text
                and complete_flag == self.current.is_complete
            ):
                # Identical text; if settling time passed, mark Stable
                if self.state in ("Detected", "Revealing", "Updated") and (
                    complete_flag or ts - self.current.updated_at >= self.settle_sec
                ):
                    self._set_state("Stable", "text_settled")
                return self.current

            if self._is_same_instance_expansion(old_vis, cleaned, resolved_page):
                self.current.revision += 1
                self.current.raw_text = raw_text
                self.current.visible_text = cleaned
                self.current.complete_text = canonical if complete_flag else self.current.complete_text
                self.current.page_text = resolved_page
                self.current.displayed_chars = len(resolved_page)
                self.current.layout_version += 1
                self.current.updated_at = ts
                self.current.is_complete = complete_flag
                self.current.source = source or self.current.source
                self.current.hook_event = hook_event or self.current.hook_event
                next_state = "Updated" if complete_flag else "Revealing"
                self._set_state(next_state, "same_instance_expansion", {"matched_ref": matched_ref})
                if complete_flag:
                    self._set_state("Stable", "expansion_complete")
                return self.current

            # Different dialogue -> advance out of old instance
            self._set_state("Advancing", "new_dialogue_arrived")
            self.history.append(self.current.to_dict())
            if len(self.history) > 64:
                self.history = self.history[-64:]

        # Create new dialogue instance
        did = f"dlg-{uuid.uuid4().hex[:12]}"
        self.current = DialogueSnapshot(
            dialogue_id=did,
            revision=1,
            state="Detected",
            raw_text=raw_text,
            visible_text=cleaned,
            complete_text=canonical if complete_flag else "",
            page_text=resolved_page,
            displayed_chars=len(resolved_page),
            layout_version=1,
            geometry_version=1,
            timestamp=ts,
            updated_at=ts,
            source=source,
            hook_event=hook_event,
            is_complete=complete_flag,
        )
        self._set_state("Detected", "new_instance", {"matched_ref": matched_ref})
        if complete_flag:
            self._set_state("Stable", "complete_on_arrival")
        else:
            self._set_state("Revealing", "partial_reveal")
        return self.current

    def push_ocr_supplement(self, ocr_text: str, now: float | None = None) -> DialogueSnapshot | None:
        """Supplement current dialogue with OCR visible text when hook only returned partial text."""
        cleaned = normalize_visual_text(ocr_text)
        if not cleaned.strip():
            return self.current
        ts = now if now is not None else time.time()
        if self.current is None:
            return self.push_hook_text(cleaned, visible_text=cleaned, source="OCR", hook_event="ocr_supplement", now=ts)
        self.current.ocr_text = cleaned
        if len(cleaned) > len(self.current.visible_text) and self._is_same_instance_expansion(
            self.current.visible_text, cleaned, cleaned
        ):
            self.current.revision += 1
            self.current.visible_text = cleaned
            self.current.page_text = cleaned
            self.current.displayed_chars = len(cleaned)
            self.current.layout_version += 1
            self.current.updated_at = ts
            self._set_state("Updated", "ocr_expanded_visible_text")
        return self.current

    def mark_hidden(self, reason: str = "menu_or_non_dialogue") -> None:
        if self.state != "Hidden":
            self._set_state("Hidden", reason)

    def mark_idle(self, reason: str = "reset") -> None:
        if self.state != "Idle":
            self.current = None
            self._set_state("Idle", reason)

    def check_stable(self, now: float | None = None) -> DialogueSnapshot | None:
        ts = now if now is not None else time.time()
        if self.current is not None and self.state in ("Detected", "Revealing", "Updated"):
            if ts - self.current.updated_at >= self.settle_sec:
                self._set_state("Stable", "debounce_settled")
        return self.current

    def transitions(self) -> list[dict]:
        return list(self._transitions)
