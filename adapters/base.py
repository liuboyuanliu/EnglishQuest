"""Unified GameAdapter interface separating game-specific capture/layout from core learning."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

TIER_LABELS = {
    "A": "A级 · 原生文本捕获 + 精确原位交互",
    "B": "B级 · 原生文本捕获 + OCR 坐标对齐",
    "C": "C级 · 通用本地 OCR 识别与定位",
    "D": "D级 · 独立阅读面板（无需屏幕坐标）",
}


@dataclass
class LayoutProfile:
    box_x: float = 0.12
    box_y: float = 0.68
    box_w: float = 0.76
    box_h: float = 0.28
    font_family: str = "Georgia"
    font_px_at_600: float = 18.0
    line_height_at_600: float = 24.0
    base_width: int = 800
    base_height: int = 600
    menu_detection_enabled: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WindowMetrics:
    hwnd: int = 0
    pid: int = 0
    client_x: int = 0
    client_y: int = 0
    client_w: int = 800
    client_h: int = 600
    dpi_scale: float = 1.0
    is_foreground: bool = True
    is_minimized: bool = False
    title: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CaptureEvent:
    id: str
    text: str
    page_text: str = ""
    source: str = ""
    capture_method: str = "hook"
    tier: str = "D"
    confidence: float = 1.0
    state: str = "dialogue"  # dialogue | menu | waiting
    captured_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    context_before: list[str] = field(default_factory=list)
    word_boxes: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        data = asdict(self)
        if not data["page_text"]:
            data["page_text"] = data["text"]
        return data


class GameAdapter(ABC):
    """Abstract base contract for all EnglishQuest game adapters."""

    adapter_id: str = "base"
    display_name: str = "Generic Game"
    tier: str = "D"
    capture_method: str = "manual"
    verified_on_real_game: bool = False
    engine_name: str = "Unknown Engine"
    hook_support: str = "none"  # verified_native | unity_mono_hook | generic_probe_only | none
    hook_support_label: str = "未检测到原生 Hook，仅独立阅读/手动输入"
    ocr_fallback: str = (
        "optional"  # disabled_by_default | change_gated_roi_fallback | required_when_unhooked | optional
    )
    ocr_fallback_label: str = "可选变更门控 ROI OCR 回退"
    coordinate_capability: str = "independent_panel_fallback"  # pixel_exact_word_hitboxes | safe_area_translation_and_panel | independent_panel_fallback
    coordinate_capability_label: str = "独立阅读与分析面板（不依赖屏幕字框）"
    default_language: str = "auto"  # en | ja | auto
    notes: str = ""

    @property
    def tier_label(self) -> str:
        return TIER_LABELS.get(self.tier, TIER_LABELS["D"])

    @abstractmethod
    def match_process(self, pid: int, exe_path: str, window_title: str = "") -> bool:
        """Return True if this adapter owns the given process."""

    @abstractmethod
    def start(self, pid: int, exe_path: str) -> None:
        """Attach or initialize capture resources for the running game."""

    @abstractmethod
    def stop(self) -> None:
        """Release all hooks, threads, and temporary resources cleanly."""

    @abstractmethod
    def poll_capture(self) -> CaptureEvent | None:
        """Return the latest verified dialogue capture event, or None if waiting."""

    def identify_window(self, pid: int) -> WindowMetrics | None:
        return WindowMetrics(pid=pid)

    def detect_ui_state(self, metrics: WindowMetrics, frame_probe: dict | None = None) -> str:
        """Return 'dialogue' or 'menu' based on game-specific signals."""
        if frame_probe and frame_probe.get("is_menu"):
            return "menu"
        return "dialogue"

    def get_layout_profile(self) -> LayoutProfile:
        return LayoutProfile()

    def map_word_boxes(self, text: str, metrics: WindowMetrics) -> list[dict]:
        """Return screen-space word hitboxes when confidence is sufficient; empty list forces Tier D fallback."""
        return []

    def overlay_policy(self) -> dict:
        return {
            "in_place_allowed": self.tier in ("A", "B", "C"),
            "fallback_to_panel": True,
            "min_confidence": 0.72,
            "hide_on_menu": True,
        }

    def is_game_alive(self) -> bool:
        return True

    def recover(self) -> bool:
        """Attempt clean recovery after transient hook/OCR failure."""
        return True

    def to_dict(self) -> dict:
        return {
            "adapter_id": self.adapter_id,
            "display_name": self.display_name,
            "tier": self.tier,
            "tier_label": self.tier_label,
            "capture_method": self.capture_method,
            "verified_on_real_game": self.verified_on_real_game,
            "engine_name": self.engine_name,
            "hook_support": self.hook_support,
            "hook_support_label": self.hook_support_label,
            "ocr_fallback": self.ocr_fallback,
            "ocr_fallback_label": self.ocr_fallback_label,
            "coordinate_capability": self.coordinate_capability,
            "coordinate_capability_label": self.coordinate_capability_label,
            "default_language": self.default_language,
            "notes": self.notes,
            "layout": self.get_layout_profile().to_dict(),
            "overlay_policy": self.overlay_policy(),
        }
