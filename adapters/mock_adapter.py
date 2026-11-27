"""MockGameAdapter: Second independent adapter path for multi-game architecture verification."""

from __future__ import annotations

import re
from pathlib import Path

from .base import CaptureEvent, GameAdapter, LayoutProfile, WindowMetrics

WORD_RE = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")


class MockGameAdapter(GameAdapter):
    """Deterministic multi-resolution, multi-DPI, multi-state mock game adapter."""

    adapter_id = "mock-vn-game"
    display_name = "Mock Visual Novel (Architecture Test)"
    tier = "A"
    capture_method = "Mock Stream"
    verified_on_real_game = False

    def __init__(
        self,
        adapter_id: str = "mock-vn-game",
        display_name: str = "Mock Visual Novel",
        tier: str = "A",
        capture_method: str = "Mock Stream",
        layout: LayoutProfile | None = None,
        metrics: WindowMetrics | None = None,
    ):
        self.adapter_id = adapter_id
        self.display_name = display_name
        self.tier = tier
        self.capture_method = capture_method
        self._layout = layout or LayoutProfile(
            box_x=0.10,
            box_y=0.70,
            box_w=0.80,
            box_h=0.25,
            font_family="Segoe UI",
            font_px_at_600=20.0,
            line_height_at_600=28.0,
            base_width=1280,
            base_height=720,
        )
        self._metrics = metrics or WindowMetrics(
            hwnd=0x1234,
            pid=99999,
            client_x=100,
            client_y=80,
            client_w=1280,
            client_h=720,
            dpi_scale=1.25,
            title=display_name,
        )
        self._active = False
        self._state = "dialogue"
        self._latest: CaptureEvent | None = None
        self._history: list[str] = []
        self._seq = 0

    def match_process(self, pid: int, exe_path: str, window_title: str = "") -> bool:
        return Path(exe_path).stem.casefold().startswith("mock") or "mock" in window_title.casefold()

    def start(self, pid: int, exe_path: str) -> None:
        self._metrics.pid = pid
        self._active = True

    def stop(self) -> None:
        self._active = False
        self._latest = None

    def set_metrics(
        self, width: int, height: int, dpi_scale: float = 1.0, client_x: int = 0, client_y: int = 0
    ) -> None:
        self._metrics.client_w = width
        self._metrics.client_h = height
        self._metrics.dpi_scale = dpi_scale
        self._metrics.client_x = client_x
        self._metrics.client_y = client_y

    def set_ui_state(self, state: str) -> None:
        self._state = state
        if state == "menu" and self._latest:
            self._latest.state = "menu"

    def emit_dialogue(self, text: str, confidence: float = 1.0) -> CaptureEvent:
        self._seq += 1
        self._state = "dialogue"
        ctx = self._history[-3:]
        self._history.append(text)
        boxes = self.map_word_boxes(text, self._metrics) if confidence >= 0.72 and self.tier != "D" else []
        self._latest = CaptureEvent(
            id=f"mock-{self._seq}",
            text=text,
            page_text=text,
            source=f"Mock / {self.capture_method}",
            capture_method=self.capture_method,
            tier=self.tier if boxes else "D",
            confidence=confidence,
            state="dialogue",
            context_before=ctx,
            word_boxes=boxes,
        )
        return self._latest

    def poll_capture(self) -> CaptureEvent | None:
        if not self._active or self._state == "menu":
            return None
        return self._latest

    def identify_window(self, pid: int) -> WindowMetrics | None:
        return self._metrics if self._active else None

    def detect_ui_state(self, metrics: WindowMetrics, frame_probe: dict | None = None) -> str:
        if frame_probe and frame_probe.get("is_menu"):
            return "menu"
        return self._state

    def get_layout_profile(self) -> LayoutProfile:
        return self._layout

    def map_word_boxes(self, text: str, metrics: WindowMetrics) -> list[dict]:
        """Deterministic DPI- and resolution-scaled word boxes for architecture tests."""
        scale_y = metrics.client_h / max(1, self._layout.base_height)
        char_w = max(5.0, self._layout.font_px_at_600 * 0.54 * scale_y)
        line_h = max(14, round(self._layout.line_height_at_600 * scale_y))
        start_x = round(metrics.client_x + metrics.client_w * self._layout.box_x)
        start_y = round(metrics.client_y + metrics.client_h * self._layout.box_y)
        wrap_w = max(160, round(metrics.client_w * self._layout.box_w))

        boxes: list[dict] = []
        cur_x = start_x
        cur_y = start_y
        line_no = 0
        for m in WORD_RE.finditer(text):
            w_px = max(8, round(len(m.group(0)) * char_w))
            if cur_x + w_px > start_x + wrap_w and cur_x > start_x:
                cur_x = start_x
                cur_y += line_h
                line_no += 1
            boxes.append(
                {
                    "word": m.group(0),
                    "start": m.start(),
                    "end": m.end(),
                    "x": cur_x,
                    "y": cur_y,
                    "w": w_px,
                    "h": line_h,
                    "line": line_no,
                }
            )
            cur_x += w_px + round(char_w * 0.6)
        return boxes

    def is_game_alive(self) -> bool:
        return self._active
