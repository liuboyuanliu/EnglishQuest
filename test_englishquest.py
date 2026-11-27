import csv
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from core import TOKEN, Library, build_dictionary
from server import latest


class EnglishQuestTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        source = self.root / "fixture.csv"
        with source.open("w", newline="", encoding="utf8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["word", "phonetic", "pos", "translation", "exchange"])
            writer.writerows(
                [
                    ["go", "gəʊ", "v", "去", "p:went/i:going"],
                    ["went", "", "v", "去的过去式", "0:go"],
                    ["go ahead", "", "", "继续", ""],
                ]
            )
        build_dictionary(source, self.root / "lex.db")
        self.library = Library(self.root / "lex.db", self.root / "learning.db")
        self.addCleanup(self.library.db.close)
        self.addCleanup(self.library.lex.close)

    def test_tokens(self):
        self.assertEqual(
            TOKEN.findall("“Don't re-enter,” she’s said."),
            ["Don't", "re-enter", "she’s", "said"],
        )

    def test_inflection_and_phrase(self):
        for word in ("Went", "going"):
            self.assertEqual(self.library.lookup(word)[:4], ("go", "gəʊ", "v", "去"))
        self.assertEqual(self.library.lookup("GO ahead")[3], "继续")
        self.assertIsNone(self.library.lookup("xyzzy"))
        self.assertIn("go ahead", self.library.phrases("go"))

    def test_persistence(self):
        self.library.lookup("went")
        for _ in range(2):
            self.library.save("go", "We went home.", "Game", "pic.png", "voice.wav")
        self.library.db.close()
        reopened = Library(self.root / "lex.db", self.root / "learning.db")
        with closing(reopened.lex), closing(reopened.db):
            self.assertEqual(
                reopened.favorites(),
                [("go", "We went home.", "Game", 1, "new", "pic.png", "voice.wav")],
            )

    def test_profile(self):
        import json

        from gsm_profile import prepare

        profile = prepare(self.root)
        config = profile / "electron/config.json"
        self.assertEqual(json.loads(config.read_text())["OCR"]["language"], "en")
        config.write_text('{"custom":true}')
        prepare(self.root)
        self.assertEqual(json.loads(config.read_text()), {"custom": True})

    def test_media_copy(self):
        path = self.root / "frame.png"
        path.write_bytes(b"test image content")
        self.library.save("go", "Go.", "Game", str(path), "")
        path.unlink()
        archived = Path(self.library.favorites()[0][5])
        self.assertEqual(archived.read_bytes(), b"test image content")

    def test_paths(self):
        import os
        from unittest.mock import patch

        from locations import environment, resolve_root, workspace

        custom_home = self.root / "portable_home"
        with patch.dict(os.environ, {"ENGLISHQUEST_HOME": str(custom_home)}, clear=False):
            self.assertEqual(resolve_root(), custom_home.resolve())
            with patch.dict(os.environ, {"ENGLISHQUEST_TEST_ROOT": str(custom_home / "tests" / "sample")}):
                self.assertEqual(workspace(), (custom_home / "tests" / "sample").resolve())
            with patch.dict(os.environ, {"ENGLISHQUEST_TEST_ROOT": "C:/wrong"}), self.assertRaises(ValueError):
                workspace()
        env = environment(self.root)
        for name in ("TEMP", "PIP_CACHE_DIR", "npm_config_cache", "ELECTRON_CACHE", "HF_HOME", "GSM_SHARED_DATA_DIR"):
            self.assertTrue(Path(env[name]).is_relative_to(self.root))

    def test_invalid_capture_frequency(self):
        from capture import WindowsCapture

        capture = WindowsCapture(self.root)
        for interval in (0, 0.24, 10.1, float("nan")):
            with self.assertRaises(ValueError):
                capture.start(interval)

    def test_gsm_bridge(self):
        path = self.root / "gsm.db"
        self.assertIn("status", latest(path))
        with closing(sqlite3.connect(path)) as db:
            db.execute(
                "CREATE TABLE game_lines(id TEXT,line_text TEXT,game_name TEXT,screenshot_path TEXT,audio_path TEXT,timestamp REAL)"
            )
            self.assertIn("status", latest(path))
            db.executemany(
                "INSERT INTO game_lines VALUES(?,?,?,?,?,?)",
                [
                    ("old", "Old", "", "", "", 1),
                    ("new", "Go ahead", "Game", "a.png", "a.wav", 2),
                ],
            )
            db.commit()
        self.assertEqual(
            latest(path),
            {
                "id": "new",
                "text": "Go ahead",
                "game": "Game",
                "screenshot": "a.png",
                "audio": "a.wav",
            },
        )


if __name__ == "__main__":
    unittest.main()
