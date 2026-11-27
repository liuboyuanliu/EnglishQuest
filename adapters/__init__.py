"""EnglishQuest universal GameAdapter package."""

from .base import TIER_LABELS, CaptureEvent, GameAdapter, LayoutProfile, WindowMetrics
from .danganronpa import Danganronpa1Adapter, Danganronpa2Adapter
from .higurashi import HigurashiEp05Adapter
from .mock_adapter import MockGameAdapter
from .narcissu import NarcissuAdapter
from .ocr_adapter import GenericOcrAdapter, align_hook_to_ocr_boxes
from .raging_loop import RagingLoopAdapter
from .registry import AdapterRegistry

__all__ = [
    "TIER_LABELS",
    "AdapterRegistry",
    "CaptureEvent",
    "Danganronpa1Adapter",
    "Danganronpa2Adapter",
    "GameAdapter",
    "GenericOcrAdapter",
    "HigurashiEp05Adapter",
    "LayoutProfile",
    "MockGameAdapter",
    "NarcissuAdapter",
    "RagingLoopAdapter",
    "WindowMetrics",
    "align_hook_to_ocr_boxes",
]
