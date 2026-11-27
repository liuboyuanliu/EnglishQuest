"""Game launch, running-process attach, session playtime tracking, and GameAdapter coordination."""

from __future__ import annotations

import ctypes
import shlex
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path


def _yield_launcher_foreground() -> int:
    """Minimize the foreground EnglishQuest launcher window and allow the launched game to take focus."""
    try:
        u = ctypes.windll.user32
        u.AllowSetForegroundWindow(0xFFFFFFFF)  # ASFW_ANY
        fg = int(u.GetForegroundWindow() or 0)
        if fg:
            buf = ctypes.create_unicode_buffer(256)
            n = u.GetWindowTextW(fg, buf, 256)
            title = buf.value[:n] if n > 0 else ""
            if "EnglishQuest" in title:
                u.ShowWindow(fg, 6)  # SW_MINIMIZE
                return fg
    except (AttributeError, OSError):
        pass
    return 0


def _find_pid_main_hwnd(pid: int) -> int:
    """Find the primary visible top-level window for a given process ID."""
    if not pid:
        return 0
    try:
        u = ctypes.windll.user32
        found: list[int] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd, _lparam):
            if not u.IsWindowVisible(hwnd):
                return True
            wpid = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if int(wpid.value) == pid:
                found.append(int(hwnd))
                return False
            return True

        u.EnumWindows(WNDENUMPROC(cb), 0)
        return found[0] if found else 0
    except (AttributeError, OSError):
        return 0


def _activate_game_window(proc: subprocess.Popen, timeout_sec: float = 3.0) -> int:
    """Wait briefly for the launched game's window and bring it to the foreground."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return 0
        hwnd = _find_pid_main_hwnd(proc.pid)
        if hwnd:
            try:
                u = ctypes.windll.user32
                u.ShowWindow(hwnd, 9)  # SW_RESTORE
                u.SetForegroundWindow(hwnd)
            except (AttributeError, OSError):
                pass
            return hwnd
        time.sleep(0.15)
    return 0


def _restore_launcher_window(launcher_hwnd: int) -> None:
    if not launcher_hwnd:
        return
    try:
        u = ctypes.windll.user32
        if u.IsWindow(launcher_hwnd):
            u.ShowWindow(launcher_hwnd, 9)  # SW_RESTORE
    except (AttributeError, OSError):
        pass


class GameSessionManager:
    """Launches games safely and tracks play sessions without blocking launch on adapter errors."""

    def __init__(
        self,
        db,
        registry,
        games_service=None,
        diag_logger=None,
        input_mgr=None,
        on_idle_cleanup=None,
        on_game_pid_change=None,
    ):
        self.db = db
        self.registry = registry
        self.games_service = games_service
        self.diag_logger = diag_logger
        self.input_mgr = input_mgr
        self.on_idle_cleanup = on_idle_cleanup
        self.on_game_pid_change = on_game_pid_change
        self._active_sessions: dict[str, dict] = {}
        self._lock = threading.Lock()

    def running_game_ids(self) -> list[str]:
        with self._lock:
            return list(self._active_sessions.keys())

    def launch_game(self, game_id: str, enable_learning: bool = True, process_scanner=None) -> dict:
        game = self.db.get_game(game_id)
        if not game:
            return {"ok": False, "error": "游戏不存在于库中。"}
        profile = game.get("launch_profile") or {}
        exe_str = str(profile.get("exe_path") or game.get("exe_path") or "").strip()
        if not exe_str or not Path(exe_str).is_file():
            return {"ok": False, "error": f"游戏主程序路径无效或不存在：{exe_str or '(空)'}"}

        exe = Path(exe_str)
        work_dir = Path(str(profile.get("working_dir") or exe.parent))
        if not work_dir.is_dir():
            work_dir = exe.parent
        raw_args = str(profile.get("args") or "").strip()
        # Prevent SDL 1.2 exclusive fullscreen cursor grab on Narcissu unless user explicitly passed --fullscreen
        if exe.name.casefold() == "narci2.exe" and "--fullscreen" not in raw_args and "--window" not in raw_args:
            raw_args = (raw_args + " --window").strip()
        extra_args = shlex.split(raw_args, posix=False)

        if self.input_mgr:
            self.input_mgr.cleanup("pre_launch")
        if self.diag_logger:
            self.diag_logger.log_session("launch_requested", game_id, detail=f"exe={exe} args={extra_args}")

        launcher_hwnd = _yield_launcher_foreground()
        existing_pid = self._find_running_pid(exe, process_scanner)
        proc = None
        attached_existing = False
        if existing_pid:
            pid = existing_pid
            attached_existing = True
        else:
            try:
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                si = subprocess.STARTUPINFO() if hasattr(subprocess, "STARTUPINFO") else None
                if si is not None and hasattr(subprocess, "STARTF_USESHOWWINDOW"):
                    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    si.wShowWindow = 1  # SW_SHOWNORMAL
                proc = subprocess.Popen(
                    [str(exe), *extra_args],
                    cwd=str(work_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    startupinfo=si,
                    creationflags=flags,
                )
                pid = proc.pid
            except OSError as exc:
                _restore_launcher_window(launcher_hwnd)
                if self.diag_logger:
                    self.diag_logger.log_session("launch_failed", game_id, detail=str(exc))
                return {"ok": False, "error": f"无法启动游戏：{exc}"}

        if self.games_service is not None and hasattr(self.games_service, "direct_control"):
            if not enable_learning:
                self.games_service.direct_control(True)
            else:
                self.games_service.paused = False
                self.games_service.next_scan = 0.0

        adapter_id = str(game.get("adapter_id") or "")
        adapter_notice = ""
        if enable_learning:
            adapter = (
                self.registry.get(adapter_id)
                if adapter_id
                else self.registry.resolve_for_process(pid, str(exe), game["name"])
            )
            if adapter:
                adapter_id = adapter.adapter_id
                try:
                    self.registry.activate(adapter_id, pid, str(exe))
                except (OSError, RuntimeError, ValueError):
                    adapter_notice = "适配器连接异常，但游戏已正常启动。"
            else:
                adapter_notice = "当前游戏未配置英语学习适配器（可前往 游戏管理 添加），游戏已正常启动。"

        session_id = self.db.start_session(game_id, adapter_id=adapter_id)
        started_mono = time.monotonic()
        with self._lock:
            self._active_sessions[game_id] = {
                "session_id": session_id,
                "pid": pid,
                "started_mono": started_mono,
                "adapter_id": adapter_id,
                "proc": proc,
                "launcher_hwnd": launcher_hwnd,
            }

        if self.on_game_pid_change is not None:
            try:
                self.on_game_pid_change(int(pid))
            except (OSError, ValueError, TypeError):
                pass
        if self.diag_logger:
            self.diag_logger.log_session(
                "launched", game_id, pid=pid, adapter_id=adapter_id, detail=f"attached={attached_existing}"
            )
            self.diag_logger.log_mouse_audit(
                game_pid=pid, overlay_state="deferred_until_dialogue", adapter_state=adapter_id or "none"
            )

        if proc is not None:
            threading.Thread(
                target=self._watch_process, args=(game_id, proc, session_id, started_mono), daemon=True
            ).start()

        return {
            "ok": True,
            "game_id": game_id,
            "pid": pid,
            "attached_existing": attached_existing,
            "session_id": session_id,
            "adapter_id": adapter_id,
            "launch_args": extra_args,
            "notice": adapter_notice
            or ("已连接正在运行的进程" if attached_existing else "游戏已启动（窗口模式保护已启用）并连接学习系统"),
        }

    def _find_running_pid(self, exe: Path, process_scanner=None) -> int | None:
        if process_scanner is None:
            try:
                from texthook.windows import processes as win_processes

                def process_scanner():
                    return win_processes({exe.name.casefold()})
            except ImportError:
                return None
        try:
            for pid, path in process_scanner():
                if Path(path).name.casefold() == exe.name.casefold():
                    return int(pid)
        except OSError:
            return None
        return None

    def _watch_process(self, game_id: str, proc: subprocess.Popen, session_id: int, started_mono: float) -> None:
        try:
            game_hwnd = _activate_game_window(proc, timeout_sec=3.0)
            samples = 0
            while True:
                try:
                    proc.wait(timeout=1.0)
                    break
                except subprocess.TimeoutExpired:
                    if not game_hwnd:
                        game_hwnd = _find_pid_main_hwnd(proc.pid)
                    if self.diag_logger and samples < 20:
                        self.diag_logger.log_mouse_audit(
                            game_pid=proc.pid,
                            game_hwnd=game_hwnd,
                            overlay_state=f"running_t{samples + 1}s",
                            adapter_state=str(self._active_sessions.get(game_id, {}).get("adapter_id") or "none"),
                        )
                        samples += 1
        finally:
            self.finish_session(game_id, session_id, round(time.monotonic() - started_mono))

    def finish_session(self, game_id: str, session_id: int | None = None, duration_sec: int | None = None) -> None:
        with self._lock:
            info = self._active_sessions.pop(game_id, None)
        if not info and session_id is None:
            return
        sid = session_id if session_id is not None else info["session_id"]
        dur = duration_sec if duration_sec is not None else round(time.monotonic() - info["started_mono"])
        self.db.end_session(sid, dur)
        if self.registry.active and info and self.registry.active.adapter_id == info.get("adapter_id"):
            self.registry.active.stop()
        if self.input_mgr:
            self.input_mgr.cleanup("game_exit", game_pid=info["pid"] if info else 0)
        if info and info.get("launcher_hwnd"):
            _restore_launcher_window(int(info["launcher_hwnd"]))
        if self.diag_logger:
            self.diag_logger.log_session(
                "exited", game_id, pid=info["pid"] if info else 0, detail=f"duration_sec={dur}"
            )
        if not self.running_game_ids():
            if self.on_game_pid_change is not None:
                try:
                    self.on_game_pid_change(0)
                except (OSError, ValueError, TypeError):
                    pass
            if self.on_idle_cleanup is not None:
                try:
                    self.on_idle_cleanup()
                except OSError as exc:
                    if self.diag_logger:
                        self.diag_logger.log_session("model_cleanup_error", game_id, detail=str(exc))
