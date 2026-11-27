"""V0.7.1 Mouse Input Safety, Click-Through Overlay, Diagnostics, and Launch Lifecycle Tests."""

import re
import tempfile
import unittest
import zipfile
from pathlib import Path

from adapters import AdapterRegistry
from diagnostics import InputStateManager, MouseDiagnosticsLogger, observe_win32_mouse_state
from launcher import GameSessionManager, LauncherDB
from locations import temp_root

SRC = Path(__file__).resolve().parent


class V071MouseInputSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root())
        self.root = Path(self.tmp.name)
        self.diag = MouseDiagnosticsLogger(self.root / "diagnostics/mouse-input")
        self.input_mgr = InputStateManager(self.diag)
        self.db = LauncherDB(self.root / "data/launcher.db")
        self.reg = AdapterRegistry(data_dir=self.root / "data")
        self.runner = GameSessionManager(self.db, self.reg, diag_logger=self.diag, input_mgr=self.input_mgr)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_zero_intrusive_mouse_apis_and_click_through_overlay_flags(self):
        rl_code = (SRC / "ReadingLayer.cs").read_text(encoding="utf-8")
        eq_code = (SRC / "EnglishQuest.cs").read_text(encoding="utf-8")
        # Strip comments so doc comments mentioning forbidden APIs don't trigger false positives
        rl_nc = re.sub(r"//.*", "", rl_code)
        eq_nc = re.sub(r"//.*", "", eq_code)
        for forbidden in (
            "SetCapture",
            "ClipCursor",
            "SetCursorPos",
            "ShowCursor",
            "SetWindowsHookEx",
            "WH_MOUSE_LL",
            "Capture = true",
        ):
            self.assertNotIn(forbidden, rl_nc, f"Forbidden mouse API found in ReadingLayer.cs: {forbidden}")
            self.assertNotIn(forbidden, eq_nc, f"Forbidden mouse API found in EnglishQuest.cs: {forbidden}")
        # Verify click-through WS_EX_TRANSPARENT + WS_EX_NOACTIVATE + non-intrusive GetCursorPos + Ctrl+Shift+F12
        self.assertIn("0x00000020", rl_nc)  # WS_EX_TRANSPARENT
        self.assertIn("0x08000000", rl_nc)  # WS_EX_NOACTIVATE
        self.assertIn("GetCursorPos", rl_nc)
        self.assertIn("GetAsyncKeyState", rl_nc)
        self.assertIn("0x4006, 0x7B", rl_nc)  # Ctrl+Shift+F12 emergency recovery

    def test_input_state_manager_surgical_cleanup_and_emergency_recovery(self):
        self.input_mgr.mark_overlay(True, game_pid=12345)
        self.assertTrue(self.input_mgr.overlay_active)
        res = self.input_mgr.cleanup("emergency_hotkey", game_pid=12345)
        self.assertTrue(res["overlay_closed"])
        self.assertFalse(res["show_cursor_touched"])
        self.assertFalse(self.input_mgr.overlay_active)
        self.assertTrue(self.input_mgr.emergency_triggered)

    def test_mouse_diagnostics_all_four_logs_and_export_bundle(self):
        snap = observe_win32_mouse_state(0)
        self.assertIn("cursor_screen", snap)
        self.assertIn("clip_rect", snap)
        self.diag.log_mouse_audit(game_pid=100, overlay_state="click_through", adapter_state="narcissu-side-2nd")
        self.diag.log_focus("alt_tab", game_pid=100, detail="switched to launcher")
        self.diag.log_overlay_hit("wonder", [960, 840], [210, 365], click_through=True, mode="hover")
        self.diag.log_session("launched", "narcissu", pid=100, adapter_id="narcissu-side-2nd")

        for fname in MouseDiagnosticsLogger.FILES:
            self.assertTrue((self.diag.dir / fname).is_file(), f"Missing diagnostic log: {fname}")

        bundle = self.diag.export_bundle()
        self.assertTrue(bundle.is_file())
        with zipfile.ZipFile(bundle, "r") as zf:
            names = set(zf.namelist())
            for fname in MouseDiagnosticsLogger.FILES:
                self.assertIn(fname, names)
            self.assertIn("summary.json", names)

    def test_narcissu_window_mode_protection_and_10_launch_exit_cycles(self):
        exe = self.root / "narcissu2/narci2.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        g = self.db.upsert_game(
            {"name": "Narcissu Side 2nd", "exe_path": str(exe), "app_id": "264380", "platform": "steam"}
        )
        gid = g["id"]

        for cycle in range(10):
            res = self.runner.launch_game(
                gid, enable_learning=True, process_scanner=lambda c=cycle: [(50000 + c, str(exe))]
            )
            self.assertTrue(res["ok"])
            self.assertIn("--window", res["launch_args"])  # Automatic SDL 1.2 fullscreen-grab protection!
            self.runner.finish_session(gid, duration_sec=15)

        final_g = self.db.get_game(gid)
        self.assertEqual(final_g["launch_count"], 10)
        self.assertEqual(final_g["total_playtime_sec"], 150)
        self.assertGreaterEqual(len(self.input_mgr.cleanup_history), 20)  # 10 pre_launch + 10 game_exit


if __name__ == "__main__":
    unittest.main()
