import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from dialogue import ContextStore
from hook_feed import HookFeed
from locations import temp_root
from tutor import init_collection, save_sentence, word_notes


class TutorRegression(unittest.TestCase):
    def test_context_applies_to_clicked_occurrence(self):
        line = "From the river bank I walked to the central bank."
        terms = {"river bank": "河岸", "central bank": "中央银行"}
        self.assertEqual(word_notes("bank", line, "bank", line.index("bank"), terms), ["语境 · river bank  河岸"])
        self.assertEqual(
            word_notes("bank", line, "bank", line.rindex("bank"), terms), ["语境 · central bank  中央银行"]
        )

    def test_sense_and_word_formation(self):
        self.assertEqual(word_notes("patient", "Please be patient.", "patient", 10, {}), ["语境 · 耐心的"])
        self.assertIn("-less", word_notes("careless", "Careless!", "Careless", 0, {})[0])
        self.assertEqual(word_notes("corner", "the corner", "corner", 4, {}), [])

    def test_textfeed_accepts_only_attributed_deltas(self):
        feed = HookFeed.__new__(HookFeed)
        feed.exe, feed.latest, feed.version = "narci2.exe", None, "build"
        row = {"source": "ocr", "id": "a", "text": "hello", "source_display_name": "Luna · narci2.exe · #1"}
        feed.accept({"event": "text_v2_append", "data": row})
        self.assertIsNone(feed.latest)
        row["source"] = "texthook"
        feed.accept({"event": "text_v2_snapshot", "lines": [row]})
        self.assertIsNone(feed.latest)
        feed.accept({"event": "text_v2_append", "data": {**row, "source_display_name": "Luna · other.exe"}})
        self.assertIsNone(feed.latest)
        feed.accept({"event": "text_v2_append", "data": row})
        self.assertEqual(feed.latest["text"], "hello")
        feed.accept({"event": "text_v2_update", "data": {**row, "text": "hello there"}})
        self.assertEqual(feed.latest["text"], "hello there")
        feed.accept({"event": "text_v2_expire", "data": row})
        self.assertIsNone(feed.latest)

    def test_collection_retains_analysis_and_confirmed_translation_on_reopen(self):
        with tempfile.TemporaryDirectory(dir=temp_root()) as directory:
            root = Path(directory)
            db = sqlite3.connect(root / "qa.db")
            try:
                init_collection(db)
                context = ContextStore(db)
                ctx = context.prepare("Hospital", "Wait here.")
                context.save(ctx, "在这里等。")
                ctx = context.prepare("Hospital", "Wait here.")
                lib = SimpleNamespace(db=db, screenshots=root / "screens", recordings=root / "audio")
                save_sentence(lib, {"analysis": "wait 为祈使句谓语", "translation": "等待", "label": "Ward"}, ctx)
                save_sentence(lib, {}, ctx)
            finally:
                db.close()
            db = sqlite3.connect(root / "qa.db")
            try:
                self.assertEqual(
                    db.execute("SELECT translation,analysis,scene FROM tutor_sentence").fetchall(),
                    [("在这里等。", "wait 为祈使句谓语", "Ward")],
                )
            finally:
                db.close()
