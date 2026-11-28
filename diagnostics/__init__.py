"""EnglishQuest read-only mouse input diagnostics & InputStateManager."""

from .mouse_audit import InputStateManager, MouseDiagnosticsLogger, observe_win32_mouse_state

__all__ = ["InputStateManager", "MouseDiagnosticsLogger", "observe_win32_mouse_state"]
