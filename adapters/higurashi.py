"""Higurashi When They Cry Hou - Ch.5 Meakashi Adapter (Unity 5.5.3p1 Mono x86).

Read-only script boundary extraction from `StreamingAssets/Update/*.txt` (NEVER modifies game files).
Honest Tier B capability: Unity/Mono native text hook + safe-area translation bar & InGameAnalysisPanel,
without making false claims of pixel-exact word hitboxes until glyph-level calibration is verified.
"""

from __future__ import annotations

import re
from pathlib import Path

from .base import CaptureEvent, GameAdapter, LayoutProfile

# Parses Buriko/07th-Mod OutputLine(NULL, "JA", NULL, "EN", ...) safely read-only
_OUTPUT_LINE_RE = re.compile(
    r'OutputLine\(\s*[^,]+,\s*"((?:\\.|[^"\\])*)"\s*,\s*[^,]+,\s*"((?:\\.|[^"\\])*)"',
    re.DOTALL,
)


def _unescape_buriko(raw: str) -> str:
    s = raw.replace('\\"', '"').replace("\\n", " ").replace("\\r", "").replace("\\t", " ")
    s = re.sub(r"</?(?:color|size|b|i)(?:=[^>]*)?>", "", s)
    return s.strip().lstrip("\u3000")


def extract_higurashi_script_lines(script_text: str) -> tuple[list[str], list[str]]:
    """Extract (japanese_lines, english_lines) from Higurashi Buriko script text (read-only)."""
    ja_lines: list[str] = []
    en_lines: list[str] = []
    for m in _OUTPUT_LINE_RE.finditer(script_text or ""):
        ja = _unescape_buriko(m.group(1))
        en = _unescape_buriko(m.group(2))
        if ja and len(ja) >= 2:
            ja_lines.append(ja)
        if en and len(en) >= 2:
            en_lines.append(en)
    return ja_lines, en_lines


class HigurashiEp05Adapter(GameAdapter):
    adapter_id = "higurashi-ep05-meakashi"
    display_name = "Higurashi When They Cry Hou - Ch.5 Meakashi"
    tier = "B"
    capture_method = "LunaHook Unity/Mono Hook + Update 剧本边界校准"
    verified_on_real_game = False
    engine_name = "Unity 5.5.3p1 Mono (x86 32-bit) / Buriko TextWindow"
    hook_support = "unity_mono_hook"
    hook_support_label = "Unity Mono 原生文本 Hook（LunaHook32 Mono/UnityEngine.UI，配合只读剧本边界校准）"
    ocr_fallback = "change_gated_roi_fallback"
    ocr_fallback_label = "支持变更门控 ROI OCR 备用（当前系统未装 ja-JP Windows OCR，日文以 Mono Hook 为主）"
    coordinate_capability = "safe_area_translation_and_panel"
    coordinate_capability_label = "安全区浮动译文条 + 游戏内分析面板（不遮挡底部对白框，非像素原位词框）"
    default_language = "ja"
    notes = "严格只读索引 StreamingAssets/Update/*.txt 用于对话流筛选与边界校准，绝不修改游戏本体或补丁文件。"

    def __init__(self, layout: LayoutProfile | None = None):
        # Higurashi 16:9 ADV textbox occupies bottom ~25% of client area
        self._layout = layout or LayoutProfile(
            box_x=0.08,
            box_y=0.72,
            box_w=0.84,
            box_h=0.24,
            font_family="Yu Gothic UI",
            font_px_at_600=18.0,
            line_height_at_600=26.0,
            base_width=1280,
            base_height=720,
            menu_detection_enabled=False,
        )
        self._pid = 0
        self._exe = ""
        self._active = False
        self._latest: CaptureEvent | None = None
        self._reference_cache: list[str] = []

    def match_process(self, pid: int, exe_path: str, window_title: str = "") -> bool:
        name = Path(exe_path).name.casefold() if exe_path else ""
        title = (window_title or "").casefold()
        return name == "higurashiep05.exe" or (
            "higurashi" in title and ("meakashi" in title or "ep.5" in title or "ch.5" in title or "ch. 5" in title)
        )

    def load_reference_lines(self, install_dir: Path, max_files: int = 120) -> list[str]:
        """Strictly read-only scan of Higurashi StreamingAssets/Update/*.txt for hook stream validation."""
        if self._reference_cache:
            return self._reference_cache
        refs: list[str] = []
        seen: set[str] = set()
        candidates = [
            install_dir / "HigurashiEp05_Data" / "StreamingAssets" / "Update",
            install_dir / "HigurashiEp05_Data" / "StreamingAssets" / "Scripts",
        ]
        for folder in candidates:
            if not folder.is_dir():
                continue
            for script in sorted(folder.glob("*.txt"))[:max_files]:
                try:
                    raw = script.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                ja_lines, en_lines = extract_higurashi_script_lines(raw)
                for line in (*ja_lines, *en_lines):
                    if line not in seen:
                        seen.add(line)
                        refs.append(line)
            if refs:
                break
        self._reference_cache = refs
        return refs

    def start(self, pid: int, exe_path: str) -> None:
        self._pid = pid
        self._exe = exe_path
        self._active = True

    def stop(self) -> None:
        self._active = False
        self._pid = 0
        self._latest = None

    def poll_capture(self) -> CaptureEvent | None:
        return self._latest if self._active else None

    def get_layout_profile(self) -> LayoutProfile:
        return self._layout

    def overlay_policy(self) -> dict:
        pol = super().overlay_policy()
        pol["in_place_allowed"] = False  # Honest Tier B: safe-area bar + analysis panel, no uncalibrated pixel overlay
        return pol
