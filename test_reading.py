import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from _test_fixtures import ensure_ecdict_db
from core import Library
from games import Games
from lessons import translate
from locations import ROOT, temp_root
from pons_text import PonsText
from reading_lookup import lookup
from reading_migrate import import_legacy


class ReadingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root())
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        self.lib = Library(
            ensure_ecdict_db(),
            self.root / "data/learning.db",
            self.root,
        )
        self.addCleanup(self.lib.lex.close)
        self.addCleanup(self.lib.db.close)

    def test_full_collection_and_rollback(self):
        src = ROOT / "tests/Narcissu/data/learning.db"
        if not src.is_file():
            # Self-contained legacy DB fixture for fresh clones
            src = self.root / "legacy_learning.db"
            legacy_lib = Library(ensure_ecdict_db(), src, self.root)
            legacy_lib.save("wonder", "I wondered about the sky.", "Narcissu")
            legacy_lib.save("quiet", "The room was quiet.", "Narcissu")
            legacy_lib.lex.close()
            legacy_lib.db.close()
        self.lib.save("existing", "An existing record.")
        import_legacy(self.lib, src, self.root / "backups")
        with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as old:
            rows = set(old.execute("SELECT * FROM example"))
        self.assertTrue(rows <= set(self.lib.db.execute("SELECT * FROM example")))
        import_legacy(self.lib, src, self.root / "backups")
        self.assertEqual(self.lib.db.execute("SELECT count(*) FROM example").fetchone()[0], len(rows) + 1)
        with closing(sqlite3.connect(next((self.root / "backups").glob("*.db")))) as backup:
            self.assertEqual(backup.execute("SELECT count(*) FROM example").fetchone()[0], 1)

    def test_phrase_cefr_and_forms(self):
        result = lookup(self.lib, {"word": "On", "sentence": "On the left is a door.", "offset": 0})
        self.assertIn("在左边", result["display"])
        self.assertIn("CEFR", result["display"])
        self.assertEqual(self.lib.lookup("went")[0], "go")
        self.assertTrue(
            lookup(self.lib, {"word": "important", "sentence": "This is important.", "offset": 8})["display"]
        )

    def test_stream_live_offsets(self):
        (self.root / "0.utf").write_text("*start\n^First line.\\\n^Pause^@^finish.\\", encoding="utf8")
        log = self.root / "stdout.txt"
        log.touch()
        r = PonsText(self.root / "narci2.exe", log)
        with log.open("ab") as f:
            f.write(b"executeLabel start:1/3:0:1 [First]\n")
        self.assertEqual(r.current("test")["text"], "First line.")
        with log.open("ab") as f:
            f.write(b"executeLabel start:2/3:0:1 [Pause]\n")
        self.assertIsNone(r.current("test"))

    def test_real_steam_discovery(self):
        games = Games(self.root, self.root)
        self.addCleanup(games.close)
        steam_root = Path("E:/steam")
        if not (steam_root / "steamapps/appmanifest_264380.acf").is_file():
            # Create a self-contained synthetic Steam library when local Steam install is absent
            steam_root = self.root / "mock_steam"
            apps = steam_root / "steamapps"
            game_dir = apps / "common" / "narcissu2"
            game_dir.mkdir(parents=True, exist_ok=True)
            (game_dir / "narci2.exe").write_bytes(b"MZ")
            (apps / "appmanifest_264380.acf").write_text(
                '"AppState"\n{\n\t"appid"\t\t"264380"\n\t"name"\t\t"Narcissu 1st & 2nd"\n\t"installdir"\t\t"narcissu2"\n}\n',
                encoding="utf-8",
            )
        self.assertGreater(games.scan(steam_root), 0)
        self.assertTrue(any(r["steam"] == "264380" and Path(r["exe"]).is_file() for r in games.items(self.lib)))

    def test_local_translation(self):
        from locations import resolve_root

        if not (resolve_root() / "cache/reading-translation/Scripts/python.exe").is_file():
            self.skipTest("Optional local NMT model not installed; run Install-Translation.ps1 or set ENGLISHQUEST_HOME")
        result = translate("If you look to the left, there is a door.", "offline", "")
        self.assertIn("门", result)
        self.assertIn("条件从句", result)
