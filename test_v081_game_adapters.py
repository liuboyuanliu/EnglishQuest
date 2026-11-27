"""Stage 6 TDD tests for independent real-game adapters (Narcissu, Higurashi Ep.5, Raging Loop, Danganronpa 1/2),
honest capability tier reporting (NEVER calling OCR fallback a native Hook), and Unity/Mono auto-stream selection.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from adapters.base import TIER_LABELS
from adapters.danganronpa import Danganronpa1Adapter, Danganronpa2Adapter
from adapters.higurashi import HigurashiEp05Adapter, extract_higurashi_script_lines
from adapters.narcissu import NarcissuAdapter
from adapters.raging_loop import RagingLoopAdapter
from adapters.registry import AdapterRegistry
from locations import temp_root
from texthook import AutoSelectCallbackStream


class RealGameAdaptersTest(unittest.TestCase):
    def test_01_registry_registers_all_five_independent_adapters_with_honest_tiers(self):
        reg = AdapterRegistry()
        narc = reg.resolve_for_process(1, r"E:\Steam\steamapps\common\narcissu2\narci2.exe", "Narcissu 1st & 2nd")
        hig = reg.resolve_for_process(
            2,
            r"E:\Steam\steamapps\common\Higurashi When They Cry Hou - Ch. 5 Meakashi\HigurashiEp05.exe",
            "Higurashi",
        )
        rl = reg.resolve_for_process(3, r"E:\Steam\steamapps\common\レイジングループ\ragingloop.exe", "Raging Loop")
        dr1 = reg.resolve_for_process(
            4, r"E:\Steam\steamapps\common\Danganronpa Trigger Happy Havoc\DR1_us.exe", "Danganronpa"
        )
        dr2 = reg.resolve_for_process(
            5, r"E:\Steam\steamapps\common\Danganronpa 2 Goodbye Despair\DR2_us.exe", "Danganronpa 2"
        )

        self.assertIsInstance(narc, NarcissuAdapter)
        self.assertIsInstance(hig, HigurashiEp05Adapter)
        self.assertIsInstance(rl, RagingLoopAdapter)
        self.assertIsInstance(dr1, Danganronpa1Adapter)
        self.assertIsInstance(dr2, Danganronpa2Adapter)

        # Honest capability tiers:
        self.assertEqual(narc.tier, "A")
        self.assertTrue(narc.verified_on_real_game)
        self.assertEqual(hig.tier, "B")
        self.assertEqual(rl.tier, "B")
        # Danganronpa 1/2 have NO built-in LunaHook engine hook -> MUST be Tier C (honest OCR/WAD fallback, NOT Tier A!)
        self.assertEqual(dr1.tier, "C")
        self.assertEqual(dr2.tier, "C")

    def test_02_ocr_fallback_never_claims_native_hook(self):
        for adapter in (Danganronpa1Adapter(), Danganronpa2Adapter()):
            info = adapter.to_dict()
            self.assertNotEqual(info["tier"], "A")
            self.assertNotEqual(info["hook_support"], "verified_native")
            self.assertIn("OCR", info["capture_method"])
            self.assertNotIn("精准原生 Hook", info["hook_support_label"])
            self.assertFalse(info["overlay_policy"]["in_place_allowed"])

    def test_03_adapter_metadata_includes_engine_hook_ocr_and_coordinate_fields(self):
        for cls in (NarcissuAdapter, HigurashiEp05Adapter, RagingLoopAdapter, Danganronpa1Adapter, Danganronpa2Adapter):
            d = cls().to_dict()
            for field in (
                "adapter_id",
                "display_name",
                "tier",
                "tier_label",
                "engine_name",
                "hook_support",
                "hook_support_label",
                "ocr_fallback",
                "ocr_fallback_label",
                "coordinate_capability",
                "coordinate_capability_label",
                "default_language",
            ):
                self.assertIn(field, d, f"{cls.__name__} missing {field}")
                self.assertTrue(str(d[field]).strip(), f"{cls.__name__}.{field} empty")
            self.assertIn(d["tier"], TIER_LABELS)

    def test_04_higurashi_script_extractor_reads_bilingual_outputline_readonly(self):
        sample = """
        if (GetGlobalFlag(GADVMode)) { OutputLineAll("", NULL, Line_ContinueAfterTyping); }
        OutputLine(NULL, "　…キーホルダーに括り付けられたカギは大小７つ。",
                   NULL, "...There were seven keys of varying sizes attached to the keyring.", Line_Normal);
        OutputLine(NULL, "「おはよう、圭一くん！」", NULL, "\\"Good morning, Keiichi-kun!\\"", Line_WaitForInput);
        """
        ja_lines, en_lines = extract_higurashi_script_lines(sample)
        self.assertIn("…キーホルダーに括り付けられたカギは大小７つ。", ja_lines)
        self.assertIn("「おはよう、圭一くん！」", ja_lines)
        self.assertTrue(any("seven keys" in e for e in en_lines))

    def test_05_higurashi_installed_scripts_index_readonly_if_present(self):
        hig_dir = Path(r"E:\Steam\steamapps\common\Higurashi When They Cry Hou - Ch. 5 Meakashi")
        if not hig_dir.is_dir():
            self.skipTest("Higurashi Ep.5 not installed on this machine")
        adapter = HigurashiEp05Adapter()
        refs = adapter.load_reference_lines(hig_dir)
        self.assertGreater(len(refs), 500)

    def test_06_unity_mono_auto_stream_filters_ui_noise_and_emits_japanese_dialogue(self):
        events = []
        stream = AutoSelectCallbackStream(
            pid=0x1234,
            version="higurashi-ep05",
            reference=["「おはよう、圭一くん！」", "…キーホルダーに括り付けられたカギは大小７つ。"],
            record=events.append,
        )
        # System/UI noise from Unity should be ignored
        noise = "[#1|0:1234:1000:10:0:UnityEngine.UI:0] Assets/Scripts/Core/Buriko\r\n".encode("utf-16-le")
        self.assertIsNone(stream.push(noise))

        # Real Japanese dialogue matching reference -> selected & emitted!
        dlg = "[#2|0:1234:2000:20:0:UnityMonoText:0] 「おはよう、圭一くん！」\r\n".encode("utf-16-le")
        res = stream.push(dlg)
        self.assertIsNotNone(res)
        self.assertEqual(res["text"], "「おはよう、圭一くん！」")
        self.assertIn("UnityMonoText", res["source"])

    def test_07_ponscripter_ffi_ligature_recovery_fixes_trafc_to_traffic(self):
        from dialogue_lifecycle import DialogueLifecycleManager

        ref = ["In my left hand was the traffic regulations manual I had just received."]
        mgr = DialogueLifecycleManager(reference=ref)
        canonical, matched = mgr.resolve_canonical(
            "In my left hand was the trafc regulations manual I had just received."
        )
        self.assertTrue(matched)
        self.assertIn("traffic", canonical)

    def test_08_http_server_v081_endpoints_adapter_enrichment_and_telemetry(self):
        import json
        import tempfile
        import threading
        import urllib.request
        from http.server import HTTPServer

        from _test_fixtures import ensure_ecdict_db
        from core import Library
        from dialogue import ContextStore
        from lessons import Lessons
        from models_api import Models
        from server import handler as server_handler
        from study import Study
        from tutor import init_collection

        base = temp_root()
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as td:
            root = Path(td)
            (root / "data").mkdir(parents=True, exist_ok=True)
            lib = Library(ensure_ecdict_db(), root / "data/learning.db", root)
            init_collection(lib.db)
            settings = {
                "root": root,
                "gsm": root / "data/gsm.db",
                "file": root / "data/gsm-path.txt",
                "prefs_file": root / "data/immersive-prefs.json",
                "capture": None,
                "games": None,
                "standalone": True,
                "lessons": Lessons(),
                "context": ContextStore(lib.db),
                "study": Study(lib),
                "models": Models(lib.db),
            }
            srv = HTTPServer(("127.0.0.1", 0), server_handler(lib, settings))
            port = srv.server_port
            th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            th.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            origin = f"http://127.0.0.1:{port}"
            try:
                with opener.open(f"{origin}/v07/ping", timeout=3) as r:
                    ping = json.loads(r.read().decode("utf-8"))
                self.assertTrue(ping["ok"])
                self.assertIn("0.8.1", ping["version"])

                # Save Higurashi & DR1 into isolated launcher DB and verify enriched adapter_info
                for name, exe in [
                    (
                        "Higurashi When They Cry Hou - Ch.5 Meakashi",
                        r"E:\Steam\steamapps\common\Higurashi When They Cry Hou - Ch. 5 Meakashi\HigurashiEp05.exe",
                    ),
                    (
                        "Danganronpa: Trigger Happy Havoc",
                        r"E:\Steam\steamapps\common\Danganronpa Trigger Happy Havoc\DR1_us.exe",
                    ),
                ]:
                    req = urllib.request.Request(
                        f"{origin}/v07/game/save",
                        data=json.dumps({"name": name, "exe_path": exe, "platform": "steam"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Origin": origin},
                    )
                    with opener.open(req, timeout=3) as r:
                        self.assertEqual(r.status, 200)

                with opener.open(f"{origin}/v07/games", timeout=3) as r:
                    games = json.loads(r.read().decode("utf-8"))["games"]
                by_name = {g["name"]: g for g in games}
                self.assertEqual(by_name["Higurashi When They Cry Hou - Ch.5 Meakashi"]["adapter_tier"], "B")
                self.assertIn(
                    "Unity",
                    by_name["Higurashi When They Cry Hou - Ch.5 Meakashi"]["adapter_info"]["engine_name"],
                )
                self.assertEqual(by_name["Danganronpa: Trigger Happy Havoc"]["adapter_tier"], "C")
                self.assertIn("OCR", by_name["Danganronpa: Trigger Happy Havoc"]["adapter_info"]["capture_method"])

                with opener.open(f"{origin}/v08/analysis/stats", timeout=3) as r:
                    astats = json.loads(r.read().decode("utf-8"))
                self.assertIn("cache", astats)
                self.assertIn("dedup_hits", astats)

                with opener.open(f"{origin}/v08/vram/telemetry", timeout=3) as r:
                    vtel = json.loads(r.read().decode("utf-8"))
                self.assertIn("snapshot", vtel)
                self.assertIn("scheduler", vtel)
            finally:
                srv.shutdown()
                srv.server_close()
                if "translator" in settings:
                    settings["translator"].official_scripts.close()
                    settings["translator"].close()
                if "launcher_db" in settings and hasattr(settings["launcher_db"], "conn"):
                    settings["launcher_db"].conn.close()
                lib.lex.close()
                lib.db.close()


if __name__ == "__main__":
    unittest.main()
