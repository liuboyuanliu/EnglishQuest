"""Narcissu Side 2nd Tier-A Adapter (LunaHook PONScripter2 + calibrated face0.ttf geometry)."""

from __future__ import annotations

from pathlib import Path

from .base import CaptureEvent, GameAdapter, LayoutProfile, WindowMetrics


class NarcissuAdapter(GameAdapter):
    adapter_id = "narcissu-side-2nd"
    display_name = "Narcissu 1st & 2nd"
    tier = "A"
    capture_method = "LunaHook (PONScripter2) + 0.utf 剧本边界"
    verified_on_real_game = True
    engine_name = "PONScripter2 (x86 32-bit, SDL 1.2)"
    hook_support = "verified_native"
    hook_support_label = "精准原生 Hook（LunaHook32 PONScripter2，实机 45 分钟验证通过）"
    ocr_fallback = "disabled_by_default"
    ocr_fallback_label = "默认关闭 OCR（纯 Hook 零污染）"
    coordinate_capability = "pixel_exact_word_hitboxes"
    coordinate_capability_label = "像素级原位词框对齐（face0.ttf + DP 像素校准）"
    default_language = "en"
    notes = "实机验证通过：支持窗口模式保护、原位单词悬停、短语拖选、游戏内两阶段句子分析与退出显存释放。"

    def __init__(self, layout: LayoutProfile | None = None):
        self._layout = layout or LayoutProfile(
            box_x=0.16375,
            box_y=0.600,
            box_w=0.675,
            box_h=0.360,
            font_family="Bitstream Charter (arc1.nsa/fonts/face0.ttf)",
            font_px_at_600=17.65,
            line_height_at_600=24.0,
            base_width=800,
            base_height=600,
            menu_detection_enabled=True,
        )
        self._pid = 0
        self._exe = ""
        self._active = False
        self._latest: CaptureEvent | None = None
        self._history: list[str] = []

    def match_process(self, pid: int, exe_path: str, window_title: str = "") -> bool:
        name = Path(exe_path).name.casefold() if exe_path else ""
        return name == "narci2.exe" or "narcissu" in window_title.casefold()

    def start(self, pid: int, exe_path: str) -> None:
        self._pid = pid
        self._exe = exe_path
        self._active = True

    def stop(self) -> None:
        self._active = False
        self._pid = 0
        self._latest = None

    def push_hook_line(self, event_id: str, text: str, page_text: str = "", source: str = "LunaHook / PONScripter2"):
        if text.startswith("**%.") or "*ns" in text:
            return None
        ctx = self._history[-3:]
        if not self._history or self._history[-1] != text:
            self._history.append(text)
            if len(self._history) > 20:
                self._history.pop(0)
        self._latest = CaptureEvent(
            id=event_id,
            text=text,
            page_text=page_text or text,
            source=source,
            capture_method=self.capture_method,
            tier=self.tier,
            confidence=1.0,
            state="dialogue",
            context_before=ctx,
        )
        return self._latest

    def clear_stale(self) -> None:
        self._latest = None

    def poll_capture(self) -> CaptureEvent | None:
        return self._latest if self._active else None

    def detect_ui_state(self, metrics: WindowMetrics, frame_probe: dict | None = None) -> str:
        if frame_probe is None:
            return "dialogue"
        # Pure-black letterbox margins below y=0.602 on dialogue screens; non-black on title/language/voice/config menus
        if frame_probe.get("is_menu") or frame_probe.get("avg_margin_luma", 0.0) >= 42.0:
            return "menu"
        return "dialogue"

    def get_layout_profile(self) -> LayoutProfile:
        return self._layout

    def is_game_alive(self) -> bool:
        return self._active and self._pid > 0

    def recover(self) -> bool:
        self._latest = None
        return self._active
