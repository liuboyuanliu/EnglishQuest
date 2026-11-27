"""Danganronpa 1 & 2 Adapters (Spike Chunsoft Custom SDL2/OpenGL Engine x86 + AGAR WAD).

Honest Tier C capability:
  - LunaHook32 has NO built-in named Spike Chunsoft Danganronpa engine hook.
  - Uses change-gated ROI OCR fallback (or optional user-supplied hook code) paired with
    already-indexed official WAD bilingual scripts (`official_translations.db`: DR1 36,950 + DR2 47,286 lines).
  - Strictly NEVER claims OCR fallback as a precise native Hook!
"""

from __future__ import annotations

from pathlib import Path

from .base import CaptureEvent, GameAdapter, LayoutProfile


class _BaseDanganronpaAdapter(GameAdapter):
    tier = "C"
    capture_method = "变更门控 ROI OCR 回退 + 官方 WAD 双语剧本匹配（非原生 Hook）"
    verified_on_real_game = False
    engine_name = "Spike Chunsoft Custom Engine (x86 32-bit, SDL2 / OpenGL / AGAR WAD)"
    hook_support = "generic_probe_only"
    hook_support_label = "无专有引擎 Hook（仅支持通用文本探测或变更门控 OCR 回退）"
    ocr_fallback = "required_when_unhooked"
    ocr_fallback_label = "变更门控 ROI OCR 回退（搭配已索引官方 WAD 繁转简精准对白库）"
    coordinate_capability = "independent_panel_fallback"
    coordinate_capability_label = "安全区浮动译文条 + 独立阅读/句子分析面板（动态裁判镜头下自动退守安全区）"
    default_language = "en"

    def __init__(self, layout: LayoutProfile | None = None):
        self._layout = layout or LayoutProfile(
            box_x=0.10,
            box_y=0.72,
            box_w=0.80,
            box_h=0.24,
            font_family="Segoe UI",
            font_px_at_600=18.0,
            line_height_at_600=24.0,
            base_width=1280,
            base_height=720,
            menu_detection_enabled=False,
        )
        self._pid = 0
        self._exe = ""
        self._active = False
        self._latest: CaptureEvent | None = None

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
        # Honest Tier C: do NOT claim pixel-exact in-place overlays on dynamic 2.5D/class-trial scenes
        pol["in_place_allowed"] = False
        return pol


class Danganronpa1Adapter(_BaseDanganronpaAdapter):
    adapter_id = "danganronpa-1"
    display_name = "Danganronpa: Trigger Happy Havoc"
    notes = "已只读索引官方 WAD 双语库 36,950 条（繁转简）；因无专有原生 Hook，诚实标定为 C 级（OCR 回退 + 独立分析面板），不修改游戏本体。"

    def match_process(self, pid: int, exe_path: str, window_title: str = "") -> bool:
        name = Path(exe_path).name.casefold() if exe_path else ""
        title = (window_title or "").casefold()
        return name == "dr1_us.exe" or "trigger happy havoc" in title


class Danganronpa2Adapter(_BaseDanganronpaAdapter):
    adapter_id = "danganronpa-2"
    display_name = "Danganronpa 2: Goodbye Despair"
    notes = "已只读索引官方 WAD 双语库 47,286 条（繁转简）；因无专有原生 Hook，诚实标定为 C 级（OCR 回退 + 独立分析面板），不修改游戏本体。"

    def match_process(self, pid: int, exe_path: str, window_title: str = "") -> bool:
        name = Path(exe_path).name.casefold() if exe_path else ""
        title = (window_title or "").casefold()
        return name == "dr2_us.exe" or "goodbye despair" in title
