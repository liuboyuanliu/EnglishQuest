"""Comprehensive V0.7 Universal Game Launcher tests (Steam/Folder scan, Artwork, Sessions, 100-game perf)."""

import tempfile
import time
import unittest
from pathlib import Path

from adapters import AdapterRegistry
from launcher import (
    ArtworkCacheManager,
    GameSessionManager,
    LauncherDB,
    MetadataService,
    parse_acf_manifest,
    parse_vdf_library_paths,
    scan_folder_games,
    scan_steam_libraries,
)
from locations import temp_root


class V07LauncherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root())
        self.root = Path(self.tmp.name)
        self.db = LauncherDB(self.root / "data/launcher.db")
        self.cache = ArtworkCacheManager(self.root / "data/game-library/artwork")
        self.meta = MetadataService(self.db, self.cache)
        self.reg = AdapterRegistry(data_dir=self.root / "data")
        self.runner = GameSessionManager(self.db, self.reg)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_steam_vdf_acf_parsing_and_local_artwork_scan(self):
        steam = self.root / "Steam"
        (steam / "steamapps/common/SampleVN").mkdir(parents=True)
        (steam / "steamapps/common/SampleVN/sample_vn.exe").write_bytes(b"MZ" + b"\x00" * 128)
        (steam / "appcache/librarycache").mkdir(parents=True)
        (steam / "appcache/librarycache/999001_library_600x900.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 300)

        vdf = '"libraryfolders"\n{\n  "0"\n  {\n    "path" "' + str(steam).replace("\\", "\\\\") + '"\n  }\n}\n'
        (steam / "steamapps/libraryfolders.vdf").write_text(vdf, encoding="utf-8")
        acf = '"AppState"\n{\n  "appid" "999001"\n  "name" "Sample Ocean VN"\n  "installdir" "SampleVN"\n}\n'
        (steam / "steamapps/appmanifest_999001.acf").write_text(acf, encoding="utf-8")

        self.assertEqual(len(parse_vdf_library_paths(vdf)), 1)
        self.assertEqual(parse_acf_manifest(acf)["name"], "Sample Ocean VN")

        found = scan_steam_libraries([steam])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["name"], "Sample Ocean VN")
        self.assertEqual(found[0]["app_id"], "999001")
        self.assertIn("cover", found[0]["local_artwork"])

    def test_folder_scan_skips_helpers_and_deduplicates_imports(self):
        gdir = self.root / "MyGames/Clannad"
        gdir.mkdir(parents=True)
        (gdir / "unins000.exe").write_bytes(b"MZ" + b"\x00" * 64)
        (gdir / "clannad.exe").write_bytes(b"MZ" + b"\x00" * 128)

        found = scan_folder_games(self.root / "MyGames")
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["exe_path"].endswith("clannad.exe"))

        g1 = self.db.upsert_game(found[0])
        g2 = self.db.upsert_game(found[0])
        self.assertEqual(g1["id"], g2["id"])
        self.assertEqual(self.db.count_games(), 1)

    def test_artwork_manual_priority_offline_resilience_and_cleanup(self):
        exe = self.root / "game/narci2.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        g = self.db.upsert_game(
            {"name": "Narcissu Side 2nd", "exe_path": str(exe), "app_id": "264380", "platform": "steam"}
        )
        gid = g["id"]

        # Manual import has highest priority
        src_img = self.root / "my_cover.jpg"
        src_img.write_bytes(b"\xff\xd8\xff\xe0" + b"1" * 400)
        imp = self.meta.import_local_artwork(gid, "cover", str(src_img))
        self.assertTrue(imp["applied"])

        # Auto-fetch MUST NOT overwrite manual cover
        auto_ok = self.db.set_artwork(gid, "cover", str(src_img), provider="steam_store", is_manual=False)
        self.assertFalse(auto_ok)

        # Low-confidence auto candidate rejected
        low_res = self.meta.apply_artwork_candidate(
            gid, "background", "https://example.invalid/bg.jpg", "steamgriddb", is_manual=False, confidence=0.60
        )
        self.assertFalse(low_res["applied"])
        self.assertEqual(low_res["reason"], "low_confidence")

        # Missing API key returns helpful warning without crashing
        search = self.meta.search_candidates("Narcissu Side 2nd", "264380")
        self.assertTrue(len(search["candidates"]) >= 3)
        self.assertTrue(any("API Key" in w for w in search["warnings"]))

        # Deleting cached file on disk does NOT crash DB hydration
        Path(imp["local_path"]).unlink()
        hydrated = self.db.get_game(gid)
        self.assertFalse(hydrated["artwork"]["cover"]["cached"])

        # Cleanup removes orphaned cache directories
        orphan = self.cache.root / "orphan-game-id"
        orphan.mkdir(parents=True)
        (orphan / "cover.jpg").write_bytes(b"123")
        self.assertEqual(self.cache.cleanup_unused(self.db.valid_game_ids()), 1)
        self.assertFalse(orphan.exists())

    def test_launch_attach_existing_invalid_path_sessions_and_safe_remove(self):
        # Invalid path returns clean error
        bad = self.db.upsert_game({"name": "Missing Game", "exe_path": str(self.root / "nope.exe")})
        res_bad = self.runner.launch_game(bad["id"])
        self.assertFalse(res_bad["ok"])

        # Real file + attach to existing running PID without spawning a second copy
        exe = self.root / "demo/demo_vn.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        g = self.db.upsert_game({"name": "Demo VN", "exe_path": str(exe), "adapter_tier": "D"})
        res_ok = self.runner.launch_game(g["id"], enable_learning=True, process_scanner=lambda: [(42424, str(exe))])
        self.assertTrue(res_ok["ok"])
        self.assertTrue(res_ok["attached_existing"])
        self.assertEqual(res_ok["pid"], 42424)
        self.assertIn("未配置", res_ok["notice"])  # No adapter -> still launches & notifies cleanly!

        self.runner.finish_session(g["id"], duration_sec=185)
        updated = self.db.get_game(g["id"])
        self.assertEqual(updated["total_playtime_sec"], 185)
        self.assertEqual(updated["launch_count"], 1)

        # Remove from library NEVER deletes the actual EXE on disk!
        self.assertTrue(self.db.remove_game(g["id"]))
        self.assertTrue(exe.is_file())

    def test_virtual_library_performance_20_50_100_games(self):
        for n in (20, 50, 100):
            db_n = LauncherDB(self.root / f"bench_{n}.db")
            try:
                seed_ms = db_n.seed_benchmark_games(n)
                t0 = time.perf_counter()
                listed = db_n.list_games("all", limit=200)
                query_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(len(listed), n)
                self.assertLess(query_ms, 500.0, f"{n}-game query too slow: {query_ms:.1f}ms (seed={seed_ms:.1f}ms)")
            finally:
                db_n.close()


if __name__ == "__main__":
    unittest.main()
