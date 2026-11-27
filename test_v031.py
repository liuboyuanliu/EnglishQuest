import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from core import Library
from grammar import finite_clauses, verify_lesson
from hook_feed import HookFeed
from locations import temp_root
from pons_reader import PonsEngineReader
from reading_lookup import lookup
from tutor import HEADINGS, init_collection, save_sentence


class Version031(unittest.TestCase):
    def test_clauses_and_tenses(self):
        cases = [
            ("I work.", "一般现在时"),
            ("I worked.", "一般过去时"),
            ("I will work.", "一般将来时"),
            ("I am working.", "现在进行时"),
            ("I was working.", "过去进行时"),
            ("I have finished.", "现在完成时"),
            ("I had finished.", "过去完成时"),
            ("I have been working.", "现在完成进行时"),
            ("I had been working.", "过去完成进行时"),
        ]
        for sentence, expected in cases:
            with self.subTest(sentence=sentence):
                self.assertEqual(finite_clauses(sentence)[0]["tense"], expected)
        sentence = "I had finished my work before he arrived."
        answer = verify_lesson({"句子主干": "Alice flew away", "中文翻译": "离题"}, sentence, HEADINGS)
        self.assertIn("「he arrived」：一般过去时", answer["时态和语态"])
        self.assertEqual(answer["句子主干"], "待确认")
        self.assertTrue(answer["中文翻译"].startswith("待确认"))

    def test_live_punctuation_and_static_location(self):
        with TemporaryDirectory(dir=temp_root()) as temp:
            path = Path(temp) / "0.utf"
            path.write_bytes(b"\xef\xbb\xbf*start\r\n^``...Hello!''\\\r\n^Wait.\\\r\n^Wait.\\\r\n")
            script = PonsEngineReader(path)
            self.assertEqual(script.exact_location('" ...Hello!"'), {})
            pos = script.exact_location('"…Hello!"'.replace("…", "..."))
            self.assertEqual((pos["physical_line"], pos["byte_offset"], pos["dialogue_index"]), (2, 11, 0))
            self.assertEqual(script.exact_location("Wait."), {})
        feed = HookFeed.__new__(HookFeed)
        feed.exe, feed.version, feed.latest = "narci2.exe", "hash", None
        text = "'. Wait!\x00"
        feed.accept(
            {
                "event": "text_v2_append",
                "data": {
                    "id": "real-id",
                    "source": "texthook",
                    "source_display_name": "Luna · narci2.exe",
                    "raw_text": text,
                    "text": text,
                },
            }
        )
        self.assertEqual(feed.latest["raw_text"], text)
        self.assertEqual(feed.latest["text"], "'. Wait!")

    def test_offline_forms_and_phrases(self):
        from _test_fixtures import ensure_ecdict_db

        dictionary = ensure_ecdict_db()
        with TemporaryDirectory(dir=temp_root()) as temp:
            lib = Library(dictionary, Path(temp) / "learning.db")
            self.addCleanup(lib.db.close)
            self.addCleanup(lib.lex.close)
            for text, surface, lemma in [
                ("I went home", "went", "go"),
                ("I experienced it", "experienced", "experience"),
                ("I was late", "was", "be"),
                ("We were late", "were", "be"),
                ("The children played", "children", "child"),
                ("A better plan", "better", "good"),
                ("She worked better", "better", "well"),
                ("He was running", "running", "run"),
                ("She studies", "studies", "study"),
                ("They bought it", "bought", "buy"),
                ("He will give up", "give up", "give up"),
                ("I look forward to summer", "look forward to", "look forward to"),
                ("Wait on the left", "on the left", "on the left"),
                ("She was used to waiting", "was used to", "be used to"),
                ("We take care of him", "take care of", "take care of"),
            ]:
                with self.subTest(text=text):
                    row = lookup(lib, {"sentence": text, "word": surface, "offset": text.index(surface)})
                    self.assertEqual(row["word"], lemma)
                    self.assertTrue(row["dictionary_hit"])
            lib.lex.close()
            lib.db.close()

    def test_collection_old_schema_and_recovery(self):
        with TemporaryDirectory(dir=temp_root()) as temp:
            p = Path(temp) / "db"
            with sqlite3.connect(p) as db:
                db.execute(
                    "CREATE TABLE tutor_sentence(game,signature,sentence,translation,analysis,version,scene,words,screenshot,audio,PRIMARY KEY(game,signature))"
                )
                db.execute("INSERT INTO tutor_sentence VALUES('legacy','1','Existing.','','','','','','','')")
                init_collection(db)
                init_collection(db)
                lib = SimpleNamespace(db=db, screenshots=None, recordings=None)
                ctx = {"game": "QA", "signature": "context", "sentence": "Wait here.", "confirmed": ""}
                event = {"event_id": "hook", "version": "exe", "physical_line": 12, "translation": "等一下"}
                save_sentence(lib, event, ctx)
                save_sentence(lib, event, {**ctx, "signature": "new context"})
                save_sentence(lib, {**event, "event_id": "new", "physical_line": 25}, ctx)
            db.close()
            with sqlite3.connect(p) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM tutor_sentence").fetchone()[0], 3)
                db.execute("UPDATE tutor_sentence SET translation=? WHERE event_id=?", ("请在这等", "hook"))
                db.execute("DELETE FROM tutor_sentence WHERE event_id='new'")
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            db.close()
            with sqlite3.connect(p) as db:
                self.assertEqual(
                    db.execute("SELECT translation FROM tutor_sentence WHERE event_id='hook'").fetchone()[0], "请在这等"
                )
                self.assertEqual(db.execute("SELECT count(*) FROM tutor_sentence").fetchone()[0], 2)
            db.close()
