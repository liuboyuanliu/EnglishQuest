"""Raging Loop (レイジングループ) Adapter (Unity Mono x86).

Honest Tier B capability: LunaHook32 Unity/Mono text hook with automatic dialogue stream filtering +
safe-area floating translation bar and InGameAnalysisPanel (never claims uncalibrated pixel hitboxes).
"""

from __future__ import annotations

from pathlib import Path

from .base import CaptureEvent, GameAdapter, LayoutProfile


class RagingLoopAdapter(GameAdapter):
    adapter_id = "raging-loop"
    display_name = "Raging Loop"
    tier = "B"
    capture_method = "LunaHook Unity/Mono Hook（自动对话流筛选）"
    verified_on_real_game = False
    engine_name = "Unity Mono (x86 32-bit, UnityEngine.UI / TextMesh)"
    hook_support = "unity_mono_hook"
    hook_support_label = "Unity Mono 文本 Hook（LunaHook32 UnityEngine.UI / TextMesh 自动筛选对话流）"
    ocr_fallback = "change_gated_roi_fallback"
    ocr_fallback_label = "变更门控 ROI OCR 备用（若未安装日文 OCR 包则优先走 Mono Hook）"
    coordinate_capability = "safe_area_translation_and_panel"
    coordinate_capability_label = "安全区浮动译文条 + 游戏内句子分析面板（不遮挡底部对白框）"
    default_language = "ja"
    notes = (
        "针对 Unity Mono 对白流自动过滤 UI/路径噪声，自动路由日文至 Sakura 7B 与 Qwen3 日语语法精讲，不修改游戏文件。"
    )

    def __init__(self, layout: LayoutProfile | None = None):
        self._layout = layout or LayoutProfile(
            box_x=0.08,
            box_y=0.73,
            box_w=0.84,
            box_h=0.23,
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

    def match_process(self, pid: int, exe_path: str, window_title: str = "") -> bool:
        name = Path(exe_path).name.casefold() if exe_path else ""
        title = (window_title or "").casefold()
        return name == "ragingloop.exe" or "raging loop" in title or "レイジングループ" in title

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
        pol["in_place_allowed"] = False
        return pol
