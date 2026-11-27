"""AdapterRegistry: manages built-in adapters, Add-Game Wizard configs, and external plugins."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from .base import GameAdapter, LayoutProfile
from .danganronpa import Danganronpa1Adapter, Danganronpa2Adapter
from .higurashi import HigurashiEp05Adapter
from .narcissu import NarcissuAdapter
from .ocr_adapter import GenericOcrAdapter
from .raging_loop import RagingLoopAdapter


class AdapterRegistry:
    def __init__(self, data_dir: Path | None = None, plugin_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else None
        self.plugin_dir = Path(plugin_dir) if plugin_dir else None
        self._adapters: dict[str, GameAdapter] = {}
        self._active: GameAdapter | None = None
        self.register(NarcissuAdapter())
        self.register(HigurashiEp05Adapter())
        self.register(RagingLoopAdapter())
        self.register(Danganronpa1Adapter())
        self.register(Danganronpa2Adapter())
        self.load_custom_games()
        self.load_plugins()

    def register(self, adapter: GameAdapter) -> None:
        self._adapters[adapter.adapter_id] = adapter

    def unregister(self, adapter_id: str) -> bool:
        if self._active and self._active.adapter_id == adapter_id:
            self._active.stop()
            self._active = None
        return self._adapters.pop(adapter_id, None) is not None

    def get(self, adapter_id: str) -> GameAdapter | None:
        return self._adapters.get(adapter_id)

    def list_adapters(self) -> list[dict]:
        return [a.to_dict() for a in self._adapters.values()]

    def resolve_for_process(self, pid: int, exe_path: str, window_title: str = "") -> GameAdapter | None:
        for adapter in self._adapters.values():
            if adapter.match_process(pid, exe_path, window_title):
                return adapter
        return None

    def activate(self, adapter_id: str, pid: int, exe_path: str) -> GameAdapter | None:
        adapter = self._adapters.get(adapter_id)
        if not adapter:
            return None
        if self._active and self._active is not adapter:
            self._active.stop()
        adapter.start(pid, exe_path)
        self._active = adapter
        return adapter

    @property
    def active(self) -> GameAdapter | None:
        return self._active

    def save_custom_game(self, config: dict) -> dict:
        """Persist a game configured via the Add Game Wizard without writing code."""
        adapter_id = str(config.get("adapter_id") or "").strip() or (
            "custom-" + Path(str(config.get("exe", "game.exe"))).stem.lower()
        )
        name = str(config.get("name") or Path(str(config.get("exe", "Game"))).stem).strip()
        exe_name = Path(str(config.get("exe", ""))).name
        tier = str(config.get("tier") or "C").upper()
        if tier not in ("A", "B", "C", "D"):
            tier = "C"
        layout_cfg = config.get("layout") or {}
        layout = LayoutProfile(
            box_x=float(layout_cfg.get("box_x", 0.12)),
            box_y=float(layout_cfg.get("box_y", 0.68)),
            box_w=float(layout_cfg.get("box_w", 0.76)),
            box_h=float(layout_cfg.get("box_h", 0.28)),
            font_family=str(layout_cfg.get("font_family", "Segoe UI")),
            font_px_at_600=float(layout_cfg.get("font_px_at_600", 18.0)),
            line_height_at_600=float(layout_cfg.get("line_height_at_600", 24.0)),
        )
        adapter = GenericOcrAdapter(
            adapter_id=adapter_id,
            display_name=name,
            exe_name=exe_name,
            layout=layout,
            tier=tier,
        )
        self.register(adapter)
        record = {
            "adapter_id": adapter_id,
            "name": name,
            "exe": str(config.get("exe", "")),
            "exe_name": exe_name,
            "tier": tier,
            "capture_method": str(config.get("capture_method") or adapter.capture_method),
            "layout": layout.to_dict(),
        }
        if self.data_dir:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            cfg_file = self.data_dir / "custom-games.json"
            existing = []
            if cfg_file.is_file():
                try:
                    existing = json.loads(cfg_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    existing = []
            existing = [item for item in existing if item.get("adapter_id") != adapter_id]
            existing.append(record)
            cfg_file.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        return adapter.to_dict()

    def load_custom_games(self) -> int:
        if not self.data_dir:
            return 0
        cfg_file = self.data_dir / "custom-games.json"
        if not cfg_file.is_file():
            return 0
        count = 0
        try:
            items = json.loads(cfg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        for item in items:
            layout_cfg = item.get("layout") or {}
            adapter = GenericOcrAdapter(
                adapter_id=str(item.get("adapter_id", "custom-game")),
                display_name=str(item.get("name", "Custom Game")),
                exe_name=str(item.get("exe_name", "")),
                layout=LayoutProfile(
                    **{k: v for k, v in layout_cfg.items() if k in LayoutProfile.__dataclass_fields__}
                ),
                tier=str(item.get("tier", "C")),
            )
            self.register(adapter)
            count += 1
        return count

    def load_plugins(self) -> int:
        """Load optional third-party GameAdapter plugins from F:\\英语\\plugins\\adapters\\*.py."""
        if not self.plugin_dir or not self.plugin_dir.is_dir():
            return 0
        loaded = 0
        for path in sorted(self.plugin_dir.glob("*.py")):
            try:
                spec = importlib.util.spec_from_file_location(f"eq_plugin_{path.stem}", path)
                if not spec or not spec.loader:
                    continue
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                factory = getattr(mod, "create_adapter", None)
                if callable(factory):
                    adapter = factory()
                    if isinstance(adapter, GameAdapter):
                        self.register(adapter)
                        loaded += 1
            except (OSError, ImportError, RuntimeError, ValueError, TypeError, AttributeError):
                loaded += 0
        return loaded
