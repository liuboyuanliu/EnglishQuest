"""Read-only Windows mouse & focus diagnostics + InputStateManager (never modifies cursor state)."""

from __future__ import annotations

import ctypes
import json
import zipfile
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class _CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hCursor", wintypes.HANDLE),
        ("ptScreenPos", wintypes.POINT),
    ]


def _window_title(hwnd: int) -> str:
    if not hwnd:
        return ""
    u = ctypes.windll.user32
    buf = ctypes.create_unicode_buffer(256)
    n = u.GetWindowTextW(hwnd, buf, 256)
    return buf.value[:n] if n > 0 else ""


def observe_win32_mouse_state(game_hwnd: int = 0) -> dict:
    """Pure read-only Win32 snapshot; NEVER alters ClipCursor, Capture, ShowCursor, or focus."""
    u = ctypes.windll.user32
    pt = wintypes.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    ci = _CURSORINFO(cbSize=ctypes.sizeof(_CURSORINFO))
    cursor_showing = bool(u.GetCursorInfo(ctypes.byref(ci)) and (ci.flags & 0x00000001))
    clip = wintypes.RECT()
    u.GetClipCursor(ctypes.byref(clip))
    vw, vh = int(u.GetSystemMetrics(78)), int(u.GetSystemMetrics(79))
    clipped = (clip.right - clip.left) < vw or (clip.bottom - clip.top) < vh

    fg = int(u.GetForegroundWindow() or 0)
    fg_pid = wintypes.DWORD(0)
    fg_tid = u.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid)) if fg else 0
    gti = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
    if fg_tid:
        u.GetGUIThreadInfo(fg_tid, ctypes.byref(gti))

    client_pos = None
    dpi = 96
    if game_hwnd:
        cpt = wintypes.POINT(pt.x, pt.y)
        if u.ScreenToClient(game_hwnd, ctypes.byref(cpt)):
            client_pos = [int(cpt.x), int(cpt.y)]
        try:
            dpi = int(u.GetDpiForWindow(game_hwnd) or 96)
        except (AttributeError, OSError):
            dpi = 96

    return {
        "time": datetime.now(UTC).isoformat(),
        "fg_hwnd": fg,
        "fg_pid": int(fg_pid.value),
        "fg_title": _window_title(fg),
        "focus_hwnd": int(gti.hwndFocus or 0),
        "capture_hwnd": int(gti.hwndCapture or 0),
        "menu_hwnd": int(gti.hwndMenuOwner or 0),
        "movesize_hwnd": int(gti.hwndMoveSize or 0),
        "gti_flags": int(gti.flags or 0),
        "cursor_showing": cursor_showing,
        "cursor_screen": [int(pt.x), int(pt.y)],
        "cursor_client": client_pos,
        "clip_rect": [int(clip.left), int(clip.top), int(clip.right), int(clip.bottom)],
        "virtual_screen": [vw, vh],
        "cursor_clipped": clipped,
        "game_hwnd": int(game_hwnd or 0),
        "game_dpi": dpi,
    }


class MouseDiagnosticsLogger:
    """Writes strictly observational JSONL logs under F:\\英语\\diagnostics\\mouse-input."""

    FILES = (
        "mouse-input-audit.jsonl",
        "window-focus-audit.jsonl",
        "overlay-hit-test.jsonl",
        "launcher-session.jsonl",
    )

    def __init__(self, diag_dir: Path):
        self.dir = Path(diag_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _append(self, filename: str, record: dict) -> dict:
        row = {"time": datetime.now(UTC).isoformat(), **record}
        path = self.dir / filename
        try:
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return row

    def log_mouse_audit(
        self,
        game_pid: int = 0,
        game_hwnd: int = 0,
        overlay_state: str = "hidden",
        adapter_state: str = "idle",
        handler: str = "observer",
    ) -> dict:
        snap = observe_win32_mouse_state(game_hwnd)
        snap.update(
            {
                "game_pid": game_pid,
                "overlay_state": overlay_state,
                "adapter_state": adapter_state,
                "mouse_handler": handler,
                "mouse_messages_ok": not snap["cursor_clipped"] and snap["capture_hwnd"] == 0,
            }
        )
        return self._append("mouse-input-audit.jsonl", snap)

    def log_focus(self, event: str, game_pid: int = 0, game_hwnd: int = 0, detail: str = "") -> dict:
        snap = observe_win32_mouse_state(game_hwnd)
        return self._append(
            "window-focus-audit.jsonl",
            {
                "event": event,
                "game_pid": game_pid,
                "game_hwnd": game_hwnd,
                "fg_hwnd": snap["fg_hwnd"],
                "fg_pid": snap["fg_pid"],
                "detail": detail,
            },
        )

    def log_overlay_hit(
        self, hit_word: str, screen_pos: list[int], client_pos: list[int] | None, click_through: bool, mode: str
    ) -> dict:
        return self._append(
            "overlay-hit-test.jsonl",
            {
                "hit_word": hit_word,
                "screen_pos": screen_pos,
                "client_pos": client_pos,
                "click_through": click_through,
                "mode": mode,
            },
        )

    def log_session(self, stage: str, game_id: str, pid: int = 0, adapter_id: str = "", detail: str = "") -> dict:
        return self._append(
            "launcher-session.jsonl",
            {"stage": stage, "game_id": game_id, "pid": pid, "adapter_id": adapter_id, "detail": detail},
        )

    def export_bundle(self, out_zip: Path | None = None) -> Path:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        target = Path(out_zip) if out_zip else (self.dir / f"mouse-diagnostics-{stamp}.zip")
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname in self.FILES:
                p = self.dir / fname
                if p.is_file():
                    zf.write(p, fname)
            summary = {
                "exported_at": datetime.now(UTC).isoformat(),
                "diag_dir": str(self.dir),
                "snapshot": observe_win32_mouse_state(0),
            }
            zf.writestr("summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
        return target


class InputStateManager:
    """Tracks ONLY state owned by EnglishQuest and performs surgical cleanup on exit or Ctrl+Shift+F12."""

    def __init__(self, logger: MouseDiagnosticsLogger | None = None):
        self.logger = logger
        self.overlay_active = False
        self.owned_capture = False
        self.owned_clip = False
        self.owned_hook = False
        self.emergency_triggered = False
        self.cleanup_history: list[dict] = []

    def mark_overlay(self, active: bool, game_pid: int = 0) -> None:
        self.overlay_active = active
        if self.logger:
            self.logger.log_mouse_audit(game_pid=game_pid, overlay_state="active" if active else "hidden")

    def cleanup(self, reason: str, game_pid: int = 0) -> dict:
        """Surgical recovery: only releases resources owned by EnglishQuest; never touches other apps or ShowCursor."""
        released = {
            "reason": reason,
            "overlay_closed": self.overlay_active,
            "capture_released": False,
            "clip_released": False,
            "hook_uninstalled": False,
            "show_cursor_touched": False,  # Strictly NEVER alters system ShowCursor counter!
        }
        if self.owned_capture:
            try:
                ctypes.windll.user32.ReleaseCapture()
            except OSError:
                pass
            self.owned_capture = False
            released["capture_released"] = True
        if self.owned_clip:
            try:
                ctypes.windll.user32.ClipCursor(None)
            except OSError:
                pass
            self.owned_clip = False
            released["clip_released"] = True
        if self.owned_hook:
            self.owned_hook = False
            released["hook_uninstalled"] = True
        self.overlay_active = False
        if reason == "emergency_hotkey":
            self.emergency_triggered = True
        self.cleanup_history.append(released)
        if self.logger:
            self.logger.log_focus(
                f"cleanup:{reason}", game_pid=game_pid, detail=json.dumps(released, ensure_ascii=False)
            )
        return released
