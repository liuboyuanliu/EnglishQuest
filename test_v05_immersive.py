"""Unit and performance tests for EnglishQuest V0.5 Immersive features."""

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from anki_bridge import add_note, test_connection
from locations import temp_root
from phrase_grammar import analyze_syntax, match_phrase_pattern
from reading_lookup import lookup as reading_lookup


class _MockLibrary:
    def __init__(self, db_path):
        self.db = sqlite3.connect(db_path)
        self.db.execute(
            "CREATE TABLE vocabulary(word TEXT PRIMARY KEY, review TEXT DEFAULT 'new', queries INTEGER DEFAULT 0)"
        )
        self.db.execute("CREATE TABLE example(word TEXT, sentence TEXT, game TEXT)")
        self.lex = sqlite3.connect(":memory:")
        self.lex.execute("CREATE TABLE entry(word TEXT PRIMARY KEY, phonetic TEXT, pos TEXT, zh TEXT, en TEXT)")
        self.lex.execute("CREATE TABLE tags(word TEXT PRIMARY KEY, tag TEXT)")
        self.lex.execute("CREATE TABLE cefr(word TEXT, pos TEXT, level TEXT)")
        self.lex.execute(
            "INSERT INTO entry VALUES('wonder', 'wʌndə', 'v./n.', 'v. 想知道；纳闷；惊讶', 'to think about')"
        )
        self.lex.execute("INSERT INTO entry VALUES('sound', 'saʊnd', 'n./v.', 'n. 声音；声响', 'audible vibration')")
        self.lex.execute("INSERT INTO tags VALUES('wonder', 'cet4')")
        self.lex.execute("INSERT INTO cefr VALUES('wonder', 'v.', 'B1')")

    def lookup(self, word):
        return self.lex.execute(
            "SELECT word, phonetic, pos, zh, en FROM entry WHERE word=?", (word.lower(),)
        ).fetchone()

    def phrases(self, word):
        return ["couldn't help but wonder"] if word == "wonder" else []

    def close(self):
        self.db.close()
        self.lex.close()


class V05ImmersiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root())
        self.root = Path(self.tmp.name)
        self.lib = _MockLibrary(self.root / "test.db")

    def tearDown(self):
        self.lib.close()
        self.tmp.cleanup()

    def test_couldnt_help_but_wonder_phrase_pattern(self):
        sentence = "I couldn't help but wonder what she was thinking."
        pat = match_phrase_pattern(self.lib, "couldn't help but wonder")
        self.assertIsNotNone(pat)
        self.assertEqual(pat["pattern"], "couldn't help but + 动词原形")
        self.assertIn("忍不住", pat["overall_meaning"])
        self.assertTrue(any("wonder" in item for item in pat["breakdown"]))
        self.assertIn("动词原形", pat["usage"])

        syn = analyze_syntax(self.lib, "couldn't help but wonder", sentence)
        self.assertTrue(any(seg["role"] == "collocation" for seg in syn["segments"]))
        self.assertEqual(syn["pattern"]["pattern"], "couldn't help but + 动词原形")

    def test_sentence_syntax_color_segments(self):
        syn = analyze_syntax(self.lib, "", "She arrived before the rain started.")
        roles = [s["role"] for s in syn["segments"]]
        self.assertIn("subject", roles)
        self.assertIn("predicate", roles)
        self.assertIn("clause", roles)
        self.assertIn("一般过去时", syn["tense_voice"])

    def test_anki_offline_fallback_non_blocking_tsv(self):
        res_test = test_connection(url="http://127.0.0.1:19999", timeout=0.2)
        self.assertFalse(res_test["connected"])
        res_add = add_note(
            self.root,
            {
                "word": "wonder",
                "phonetic": "/wʌndə/",
                "meaning": "想知道",
                "sentence": "I couldn't help but wonder.",
                "game": "Narcissu",
            },
            url="http://127.0.0.1:19999",
        )
        self.assertTrue(res_add["ok"])
        self.assertEqual(res_add["mode"], "tsv_fallback")
        tsv = Path(res_add["path"])
        self.assertTrue(tsv.is_file())
        content = tsv.read_text(encoding="utf-8")
        self.assertIn("wonder", content)
        self.assertIn("想知道", content)

    def test_lookup_structured_fields_and_p95_under_150ms(self):
        latencies = []
        for _ in range(50):
            t0 = time.perf_counter()
            res = reading_lookup(
                self.lib,
                {"word": "wonder", "sentence": "I couldn't help but wonder what she was thinking.", "offset": 20},
            )
            latencies.append((time.perf_counter() - t0) * 1000.0)
        latencies.sort()
        p95 = latencies[int(len(latencies) * 0.95)]
        self.assertLess(p95, 150.0)
        self.assertEqual(res["word"], "wonder")
        self.assertEqual(res["queries"], 50)
        self.assertIn("想知道", res["meaning"])
        self.assertEqual(res["pos"], "v./n.")

    def test_ponscripter_click_wait_segments_assemble(self):
        from dialogue_assembly import DialogueAssembler

        raw_line = (
            "June, soon after entering middle school.^@^"
            " The day after we ordered swimsuits for the swimming class that would start next month."
        )
        parts = [p for p in raw_line.split("^@^") if p]
        ref = [*parts, *(p.strip() for p in parts if p.strip())]
        asm = DialogueAssembler(ref)

        r1 = asm.push("June, soon after entering middle school.", "id1", 1.0, "t1")
        self.assertIsNotNone(r1)
        self.assertEqual(r1.text, "June, soon after entering middle school.")

        r2a = asm.push(" The day after we order", "id1", 5.0, "t2")
        self.assertIsNone(r2a)
        r2b = asm.push("ed swimsuits for the swimming class that would start next month.", "id1", 5.05, "t3")
        self.assertIsNotNone(r2b)
        self.assertEqual(
            r2b.text,
            " The day after we ordered swimsuits for the swimming class that would start next month.",
        )

    def test_phrase_contraction_breakdown_and_no_fabrication(self):
        res_verified = reading_lookup(
            self.lib,
            {
                "word": "couldn't help but wonder",
                "sentence": "I couldn't help but wonder what she was thinking.",
                "offset": 2,
            },
        )
        self.assertTrue(res_verified["is_phrase"])
        self.assertTrue(res_verified["phrase_verified"])
        self.assertEqual(len(res_verified["breakdown"]), 4)
        self.assertIn("could not", res_verified["breakdown"][0]["meaning"])
        self.assertEqual(res_verified["breakdown"][0]["role"], "缩写")

        res_unverified = reading_lookup(
            self.lib,
            {
                "word": "middle school",
                "sentence": "June, soon after entering middle school.",
                "offset": 26,
            },
        )
        self.assertTrue(res_unverified["is_phrase"])
        self.assertEqual(len(res_unverified["breakdown"]), 2)
        self.assertEqual(res_unverified["breakdown"][0]["word"], "middle")
        self.assertEqual(res_unverified["breakdown"][1]["word"], "school")

    def test_slow_typewriter_assembly_and_stale_page_clear(self):
        from dialogue_assembly import DialogueAssembler

        full = (
            "It was just, people around me were going to the training center, "
            "and had recommended that I at least get a driver's license."
        )
        asm = DialogueAssembler([full], gap_ms=3500)
        self.assertIsNone(asm.push("It was just, people around me were going to the t", "en", 1.0, "t1"))
        self.assertIsNone(asm.push("raining ce", "en", 1.6, "t2"))
        r = asm.push("nter, and had recommended that I at least get a driver's license.", "en", 3.6, "t3")
        self.assertIsNotNone(r)
        self.assertEqual(r.text, full)
