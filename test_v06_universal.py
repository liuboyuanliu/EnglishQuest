"""Comprehensive V0.6 Universal tests: 3-layer English Analysis Engine & Multi-Game Adapter Architecture."""

import tempfile
import unittest
from pathlib import Path

from _test_fixtures import attach_stub_nmt_if_unavailable, ensure_ecdict_db
from adapters import (
    AdapterRegistry,
    GenericOcrAdapter,
    LayoutProfile,
    MockGameAdapter,
    NarcissuAdapter,
    WindowMetrics,
    align_hook_to_ocr_boxes,
)
from core import Library
from language_engine import EnglishAnalyzer, TranslationService, validate_ai_analysis
from locations import temp_root

ROOT = Path(__file__).resolve().parent


class V06LanguageEngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root())
        self.root = Path(self.tmp.name)
        self.lib = Library(ensure_ecdict_db(), self.root / "learning.db", self.root)
        self.translator = TranslationService(library=self.lib)
        attach_stub_nmt_if_unavailable(self.translator)
        self.analyzer = EnglishAnalyzer(self.lib, translation_service=self.translator)

    def tearDown(self):
        self.translator.official_scripts.close()
        self.translator.close()
        self.lib.db.close()
        self.lib.lex.close()
        self.tmp.cleanup()

    def test_complex_sentence_couldnt_help_but_wonder(self):
        sent = "I couldn't help but wonder what she was thinking."
        res = self.analyzer.analyze(sent, "couldn't help but wonder")
        self.assertEqual(res.selection_start, 2)
        self.assertEqual(sent[res.selection_start : res.selection_end], "couldn't help but wonder")
        self.assertTrue(
            any(k in res.translation for k in ("忍不住", "不禁", "情不自禁")),
            f"Unexpected translation: {res.translation}",
        )
        self.assertEqual(res.skeleton.subject, "I")
        self.assertIn("couldn't help but wonder", res.skeleton.predicate)
        self.assertIn("what she was thinking", res.skeleton.object_or_predicative)
        cats = {g.category for g in res.grammar_structures}
        self.assertIn("固定句型", cats)
        self.assertIn("宾语从句", cats)
        self.assertIn("缩写", cats)
        self.assertTrue(any("陈述语序" in n for n in res.key_grammar_notes))
        self.assertIsNotNone(res.phrase)
        self.assertEqual(res.phrase.phrase_type, "固定句型")
        self.assertTrue(res.phrase.verified)
        # Verify cache hit on second call
        res2 = self.analyzer.analyze(sent, "couldn't help but wonder")
        self.assertTrue(res2.cached)

    def test_fixed_collocation_look_forward_to(self):
        sent = "I look forward to seeing you."
        res = self.analyzer.analyze(sent, "look forward to")
        self.assertIsNotNone(res.phrase)
        self.assertEqual(res.phrase.phrase_type, "固定搭配")
        self.assertTrue(res.phrase.verified)
        self.assertIn("期待", res.phrase.overall_meaning)
        self.assertIn("介词", res.phrase.grammar_note)
        self.assertIn("seeing you", res.phrase.example)

    def test_simple_sentence_no_fabricated_grammar_tags(self):
        sent = "Summer arrived."
        res = self.analyzer.analyze(sent)
        cats = {g.category for g in res.grammar_structures}
        self.assertNotIn("宾语从句", cats)
        self.assertNotIn("定语从句", cats)
        self.assertNotIn("虚拟语气", cats)
        self.assertNotIn("倒装", cats)

    def test_clauses_nonfinite_phrasal_idiom_subjunctive_inversion(self):
        cases = [
            ("Did you see what happened?", "疑问句", None),
            ("The swimming class that would start next month was cancelled.", None, "定语从句"),
            ("When summer arrived, we walked along the shore.", None, "状语从句"),
            ("She decided to stay at the hospital.", None, "非谓语动词"),
            ("Never give up trying.", None, "动词短语"),
            ("He visits his hometown once in a blue moon.", None, "习语"),
            ("If I were you, I would stay.", None, "虚拟语气"),
            ("Never have I seen such a quiet sea.", None, "倒装"),
        ]
        for sent, expected_pattern, expected_cat in cases:
            res = self.analyzer.analyze(sent)
            for g in res.grammar_structures:
                self.assertEqual(sent[g.start : g.end], g.span, f"Span mismatch in {sent}")
            if expected_pattern:
                self.assertIn(expected_pattern, res.skeleton.pattern_type)
            if expected_cat:
                self.assertIn(
                    expected_cat, {g.category for g in res.grammar_structures}, f"Missing {expected_cat} in {sent}"
                )

    def test_polysemy_contextual_disambiguation(self):
        r_prep = self.analyzer.analyze("She looks like her older sister.", "like")
        r_verb = self.analyzer.analyze("I would like some warm tea.", "like")
        self.assertIn("prep", r_prep.phrase.overall_meaning)
        self.assertIn("v.", r_verb.phrase.overall_meaning)

        r_adv = self.analyzer.analyze("Come here right now.", "right")
        r_adj = self.analyzer.analyze("You are right about that.", "right")
        self.assertIn("adv", r_adv.phrase.overall_meaning)
        self.assertIn("adj", r_adj.phrase.overall_meaning)

    def test_multiline_span_and_ai_validation_guardrail(self):
        sent = "She sat beside the quiet\nwooden desk."
        res = self.analyzer.analyze(sent, "quiet\nwooden desk")
        self.assertEqual(sent[res.selection_start : res.selection_end], "quiet\nwooden desk")
        self.assertFalse(res.phrase.verified)  # Honest ordinary phrase: no fabricated idiom meaning

        fake_ai = {
            "confidence": "high",
            "grammar_structures": [
                {"span": "wooden desk", "label": "名词短语"},
                {"span": "hallucinated phrase", "label": "虚拟语气"},
            ],
        }
        checked = validate_ai_analysis(fake_ai, sent)
        self.assertEqual(checked["confidence"], "low")
        self.assertEqual(len(checked["grammar_structures"]), 1)
        self.assertEqual(len(checked["validation_issues"]), 1)


class V06AdapterArchitectureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root())
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_narcissu_adapter_contract_and_menu_detection(self):
        ad = NarcissuAdapter()
        self.assertEqual(ad.tier, "A")
        self.assertTrue(ad.match_process(1234, r"F:\Games\narci2.exe"))
        ad.start(1234, r"F:\Games\narci2.exe")
        # Menu line filtered out
        self.assertIsNone(ad.push_hook_line("m1", "**%.Afterwards^, *ns02,"))
        ev = ad.push_hook_line("e1", "Summer. Flowing sweat.")
        self.assertIsNotNone(ev)
        self.assertEqual(ad.poll_capture().text, "Summer. Flowing sweat.")
        # Menu probe hides overlay; black letterbox keeps dialogue
        m = WindowMetrics(pid=1234, client_w=1200, client_h=900, dpi_scale=1.5)
        self.assertEqual(ad.detect_ui_state(m, {"avg_margin_luma": 8.0}), "dialogue")
        self.assertEqual(ad.detect_ui_state(m, {"avg_margin_luma": 65.0}), "menu")
        ad.stop()
        self.assertIsNone(ad.poll_capture())

    def test_mock_adapter_multi_res_dpi_and_state_switch(self):
        mock = MockGameAdapter()
        self.assertTrue(mock.match_process(2000, r"F:\Games\mock_vn.exe"))
        mock.start(2000, r"F:\Games\mock_vn.exe")
        for w, h, dpi in [(800, 600, 1.0), (1920, 1080, 1.25), (2560, 1440, 1.5)]:
            mock.set_metrics(w, h, dpi)
            ev = mock.emit_dialogue("I couldn't help but wonder what she was thinking.")
            self.assertEqual(ev.tier, "A")
            self.assertEqual(len(ev.word_boxes), 9)
            # Ensure boxes are strictly ordered left-to-right on same line
            for a, b in zip(ev.word_boxes, ev.word_boxes[1:]):
                if a["line"] == b["line"]:
                    self.assertLessEqual(a["x"] + a["w"], b["x"])
        mock.set_ui_state("menu")
        self.assertIsNone(mock.poll_capture())
        mock.stop()

    def test_ocr_change_gating_alignment_and_failure_degradation(self):
        calls = {"n": 0}

        def good_ocr(_frame):
            calls["n"] += 1
            return {
                "text": "Summer Flowing sweat",
                "words": [
                    {"text": "Summer", "x": 100, "y": 400, "w": 60, "h": 24, "line": 0},
                    {"text": "Flowing", "x": 170, "y": 400, "w": 65, "h": 24, "line": 0},
                    {"text": "sweat", "x": 245, "y": 400, "w": 50, "h": 24, "line": 0},
                ],
            }

        ad = GenericOcrAdapter("ocr-test", "OCR Test", "test.exe", LayoutProfile(), ocr_runner=good_ocr, tier="B")
        ad.start(3000, r"F:\Games\test.exe")
        ev1 = ad.process_roi_frame(b"frame-1", hook_text="Summer. Flowing sweat.")
        ev2 = ad.process_roi_frame(b"frame-1", hook_text="Summer. Flowing sweat.")
        self.assertEqual(calls["n"], 1)  # Change-gated: identical frame did NOT re-run OCR!
        self.assertEqual(ev1.tier, "B")
        self.assertEqual(len(ev2.word_boxes), 3)

        # Low-confidence alignment fails closed to empty boxes
        boxes, conf = align_hook_to_ocr_boxes(
            "Completely different sentence here.", [{"text": "xyz", "x": 0, "y": 0, "w": 10, "h": 10}]
        )
        self.assertEqual(boxes, [])
        self.assertLess(conf, 0.72)

        # OCR exception degrades cleanly to Tier D independent panel without raising
        def failing_ocr(_frame):
            raise RuntimeError("OCR engine unavailable")

        ad_fail = GenericOcrAdapter("ocr-fail", "OCR Fail", "fail.exe", ocr_runner=failing_ocr, tier="C")
        ad_fail.start(3001, r"F:\Games\fail.exe")
        ev_deg = ad_fail.process_roi_frame(b"frame-2", hook_text="Fallback sentence.")
        self.assertEqual(ev_deg.tier, "D")
        self.assertFalse(ad_fail.overlay_policy()["in_place_allowed"])

    def test_registry_wizard_persistence_and_plugin_loading(self):
        plugin_dir = self.root / "plugins/adapters"
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "sample_plugin.py").write_text(
            "from adapters import MockGameAdapter\n"
            "def create_adapter():\n"
            "    return MockGameAdapter(adapter_id='plugin-rpg', display_name='Plugin RPG', tier='C')\n",
            encoding="utf-8",
        )
        reg = AdapterRegistry(data_dir=self.root / "data", plugin_dir=plugin_dir)
        self.assertIsNotNone(reg.get("narcissu-side-2nd"))
        self.assertIsNotNone(reg.get("plugin-rpg"))

        saved = reg.save_custom_game({"name": "Steins Gate", "exe": r"F:\Games\SG\sg.exe", "tier": "C"})
        self.assertEqual(saved["tier"], "C")

        # Reload registry from disk -> custom game persists
        reg2 = AdapterRegistry(data_dir=self.root / "data", plugin_dir=plugin_dir)
        self.assertIsNotNone(reg2.get("custom-sg"))
        self.assertTrue(reg2.unregister("custom-sg"))
        self.assertIsNone(reg2.get("custom-sg"))


if __name__ == "__main__":
    unittest.main()
