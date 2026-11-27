"""Change-gated generic OCR adapter & Hook-to-OCR sequence alignment with fail-closed fallback."""

from __future__ import annotations

import difflib
import hashlib
import re
from pathlib import Path

from .base import CaptureEvent, GameAdapter, LayoutProfile

WORD_RE = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")


def align_hook_to_ocr_boxes(
    hook_text: str, ocr_words: list[dict], min_confidence: float = 0.72
) -> tuple[list[dict], float]:
    """Align authoritative Hook tokens to OCR word bounding boxes; fail closed on low confidence."""
    hook_tokens = [(m.group(0), m.start(), m.end()) for m in WORD_RE.finditer(hook_text or "")]
    if not hook_tokens or not ocr_words:
        return [], 0.0

    hook_norm = [t[0].lower().replace("\u2019", "'") for t in hook_tokens]
    ocr_norm = [str(w.get("text", "")).lower().replace("\u2019", "'") for w in ocr_words]

    matcher = difflib.SequenceMatcher(None, hook_norm, ocr_norm, autojunk=False)
    aligned: list[dict] = []
    matched_count = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                tok, start, end = hook_tokens[i1 + k]
                box = ocr_words[j1 + k]
                aligned.append(
                    {
                        "word": tok,
                        "start": start,
                        "end": end,
                        "x": int(box.get("x", 0)),
                        "y": int(box.get("y", 0)),
                        "w": max(4, int(box.get("w", 0))),
                        "h": max(10, int(box.get("h", 0))),
                        "line": int(box.get("line", 0)),
                    }
                )
                matched_count += 1
        elif tag == "replace" and (i2 - i1) == (j2 - j1):
            for k in range(i2 - i1):
                tok, start, end = hook_tokens[i1 + k]
                box = ocr_words[j1 + k]
                sim = difflib.SequenceMatcher(None, hook_norm[i1 + k], ocr_norm[j1 + k]).ratio()
                if sim >= 0.75:
                    aligned.append(
                        {
                            "word": tok,
                            "start": start,
                            "end": end,
                            "x": int(box.get("x", 0)),
                            "y": int(box.get("y", 0)),
                            "w": max(4, int(box.get("w", 0))),
                            "h": max(10, int(box.get("h", 0))),
                            "line": int(box.get("line", 0)),
                        }
                    )
                    matched_count += 1

    confidence = round(matched_count / len(hook_tokens), 4)
    if confidence < min_confidence:
        return [], confidence
    return aligned, confidence


class GenericOcrAdapter(GameAdapter):
    """Universal Tier-C / Tier-B fallback adapter using change-gated ROI OCR."""

    adapter_id = "generic-ocr"
    display_name = "通用 OCR 适配"
    tier = "C"
    capture_method = "Windows Local OCR (Change-Gated ROI)"
    verified_on_real_game = False

    def __init__(
        self,
        adapter_id: str = "generic-ocr",
        display_name: str = "通用 OCR 适配",
        exe_name: str = "",
        layout: LayoutProfile | None = None,
        ocr_runner=None,
        tier: str = "C",
    ):
        self.adapter_id = adapter_id
        self.display_name = display_name
        self.exe_name = exe_name.casefold()
        self.tier = tier
        self._layout = layout or LayoutProfile()
        self._ocr_runner = ocr_runner
        self._pid = 0
        self._exe = ""
        self._active = False
        self._last_frame_hash = ""
        self._latest: CaptureEvent | None = None
        self._ocr_error_count = 0
        self._degraded = False
        self._seq = 0

    def match_process(self, pid: int, exe_path: str, window_title: str = "") -> bool:
        if not self.exe_name:
            return False
        return Path(exe_path).name.casefold() == self.exe_name

    def start(self, pid: int, exe_path: str) -> None:
        self._pid = pid
        self._exe = exe_path
        self._active = True
        self._degraded = False
        self._ocr_error_count = 0
        self._last_frame_hash = ""

    def stop(self) -> None:
        self._active = False
        self._pid = 0
        self._latest = None

    def process_roi_frame(self, frame_bytes: bytes, hook_text: str = "") -> CaptureEvent | None:
        """Only invoke OCR when ROI pixels actually change; degrade gracefully on OCR failure."""
        if not self._active:
            return None
        digest = hashlib.blake2b(frame_bytes, digest_size=12).hexdigest()
        if digest == self._last_frame_hash:
            return self._latest  # Unchanged ROI -> zero redundant OCR work!
        self._last_frame_hash = digest

        if self._ocr_runner is None:
            self._degraded = True
            return self._fallback_event(hook_text)

        try:
            ocr_result = self._ocr_runner(frame_bytes)
            ocr_text = str(ocr_result.get("text", "")).strip()
            ocr_words = list(ocr_result.get("words", []))
            self._ocr_error_count = 0
            self._degraded = False
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            self._ocr_error_count += 1
            self._degraded = True
            return self._fallback_event(hook_text)

        authoritative = hook_text.strip() or ocr_text
        if not authoritative:
            return None

        boxes, conf = align_hook_to_ocr_boxes(authoritative, ocr_words, min_confidence=0.72)
        self._seq += 1
        effective_tier = self.tier if boxes else "D"
        self._latest = CaptureEvent(
            id=f"ocr-{self.adapter_id}-{self._seq}",
            text=authoritative,
            page_text=authoritative,
            source="Hook + OCR" if hook_text else "Local OCR",
            capture_method=self.capture_method,
            tier=effective_tier,
            confidence=conf,
            state="dialogue",
            word_boxes=boxes,
        )
        return self._latest

    def _fallback_event(self, hook_text: str) -> CaptureEvent | None:
        if not hook_text.strip():
            return None
        self._seq += 1
        self._latest = CaptureEvent(
            id=f"fallback-{self.adapter_id}-{self._seq}",
            text=hook_text.strip(),
            page_text=hook_text.strip(),
            source="Independent Reading Fallback",
            capture_method="Fallback Panel (Tier D)",
            tier="D",
            confidence=0.0,
            state="dialogue",
            word_boxes=[],
        )
        return self._latest

    def poll_capture(self) -> CaptureEvent | None:
        return self._latest if self._active else None

    def get_layout_profile(self) -> LayoutProfile:
        return self._layout

    def overlay_policy(self) -> dict:
        pol = super().overlay_policy()
        pol["in_place_allowed"] = (not self._degraded) and self.tier in ("A", "B", "C")
        pol["degraded_to_panel"] = self._degraded
        return pol

    def recover(self) -> bool:
        self._degraded = False
        self._ocr_error_count = 0
        self._last_frame_hash = ""
        return self._active
