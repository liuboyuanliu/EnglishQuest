"""Stage 3 TDD tests for fast Qwen3 sentence analysis:
- AnalysisCache (hit/miss/version isolation)
- IncrementalStructuredAnalysisParser (NEVER exposes partial/unvalidated JSON; emits validated fields progressively)
- Request deduplication (in-flight coalescing & background pre-analysis promotion)
- Stale request cancellation (aborting obsolete jobs when newer dialogue requested)
- On-demand phrase analysis (compact schema & grounding validation)
"""

from __future__ import annotations

import threading
import time
import unittest

from language_engine.analysis_pipeline import (
    AnalysisCache,
    AnalysisCoordinator,
    IncrementalStructuredAnalysisParser,
    validate_phrase_analysis,
)
from language_engine.schema import TranslationContext


class FastAnalysisPipelineTest(unittest.TestCase):
    def test_01_incremental_parser_never_emits_unvalidated_partial_json(self):
        src = "I couldn't help but wonder what she was thinking."
        parser = IncrementalStructuredAnalysisParser(src, language="en")

        # Half-baked JSON string -> MUST emit zero fields!
        chunks = [
            '{"source_text": "I couldn\'t help but wonder what she was thinking.", ',
            '"natural_translation": "我忍不住想知道她',
        ]
        emitted = {}
        for ch in chunks:
            emitted.update(parser.feed(ch))
        self.assertIn("source_text", emitted)
        # Incomplete string must NEVER be emitted
        self.assertNotIn("natural_translation", emitted)

        # Complete natural_translation and sentence_structure -> emitted and validated!
        emitted.update(parser.feed('在想什么。", "sentence_structure": "主谓宾复合句（含宾语从句）", '))
        self.assertEqual(emitted["natural_translation"], "我忍不住想知道她在想什么。")
        self.assertEqual(emitted["sentence_structure"], "主谓宾复合句（含宾语从句）")

        # Complete phrases array containing ONE grounded + ONE fabricated item -> fabricated item filtered out!
        emitted.update(
            parser.feed(
                '"phrases": ["couldn\'t help but wonder：忍不住想知道", "quantum rocket：量子火箭"], '
                '"learning_notes": "注意 couldn\'t help but 后接动词原形。"}'
            )
        )
        self.assertEqual(emitted["phrases"], ["couldn't help but wonder：忍不住想知道"])
        self.assertIn("动词原形", emitted["learning_notes"])

    def test_02_incremental_parser_guards_japanese_kana_echo_in_translation(self):
        src = "雨がやむまで、ここで待とう。"
        parser = IncrementalStructuredAnalysisParser(src, language="ja")
        out = parser.feed(
            '{"natural_translation": "雨がやむまで、ここで待とう。", "sentence_structure": "日语省略主语句"}'
        )
        # Echoing Japanese kana into Chinese translation MUST NOT pass validation
        self.assertNotIn("natural_translation", out)
        self.assertEqual(out.get("sentence_structure"), "日语省略主语句")

    def test_03_analysis_cache_hits_and_isolates_versions(self):
        cache = AnalysisCache(max_entries=16)
        ctx1 = TranslationContext("Wait here.", dialogue_id="d1", dialogue_revision=1, language="en")
        ctx2 = TranslationContext(
            "Wait here.", dialogue_id="d1", dialogue_revision=1, language="en", glossary_version="g2"
        )
        k1 = cache.make_key(ctx1, model_fingerprint="qwen3:q4", prompt_version="v1")
        k2 = cache.make_key(ctx2, model_fingerprint="qwen3:q4", prompt_version="v1")
        self.assertNotEqual(k1, k2)
        payload = {"句子主干": "祈使句", "structured": {"sentence_structure": "祈使句"}}
        cache.put(k1, payload)
        self.assertEqual(cache.get(k1), payload)
        self.assertIsNone(cache.get(k2))

    def test_04_coordinator_deduplicates_identical_inflight_requests(self):
        calls = {"n": 0}
        gate = threading.Event()

        def fake_runner(ctx, translation, cancel_event, on_partial):
            calls["n"] += 1
            on_partial({"sentence_structure": "主谓宾"}, 0.4)
            gate.wait(timeout=2.0)
            return {
                "句子主干": "主谓宾",
                "structured": {"sentence_structure": "主谓宾", "natural_translation": "等一下。"},
            }

        coord = AnalysisCoordinator(runner=fake_runner)
        self.addCleanup(coord.close)
        ctx = TranslationContext("Wait a moment.", dialogue_id="d10", dialogue_revision=1, language="en")
        j1 = coord.submit_foreground(ctx, "等一下。")
        j2 = coord.submit_foreground(ctx, "等一下。")
        self.assertEqual(j1, j2)
        time.sleep(0.05)
        st = coord.poll(j1)
        self.assertTrue(st["pending"])
        self.assertEqual(st["partial_fields"].get("sentence_structure"), "主谓宾")
        gate.set()
        for _ in range(30):
            st = coord.poll(j1)
            if not st.get("pending"):
                break
            time.sleep(0.02)
        self.assertIn("result", st)
        self.assertEqual(calls["n"], 1)

        # Third request hits cache immediately without invoking runner again
        j3 = coord.submit_foreground(ctx, "等一下。")
        st3 = coord.poll(j3)
        self.assertFalse(st3.get("pending", False))
        self.assertTrue(st3.get("cached"))
        self.assertEqual(calls["n"], 1)

    def test_05_coordinator_cancels_stale_job_when_new_dialogue_arrives(self):
        cancelled_flags = []
        started = threading.Event()

        def slow_runner(ctx, translation, cancel_event, on_partial):
            started.set()
            for _ in range(100):
                if cancel_event.is_set():
                    cancelled_flags.append(ctx.dialogue_id)
                    return {}
                time.sleep(0.01)
            return {"句子主干": ctx.effective_source_text()}

        coord = AnalysisCoordinator(runner=slow_runner)
        self.addCleanup(coord.close)
        ctx_old = TranslationContext("Old sentence.", dialogue_id="d-old", dialogue_revision=1, language="en")
        ctx_new = TranslationContext("New sentence.", dialogue_id="d-new", dialogue_revision=1, language="en")
        j_old = coord.submit_foreground(ctx_old, "旧译文")
        started.wait(timeout=1.0)
        j_new = coord.submit_foreground(ctx_new, "新译文")
        self.assertNotEqual(j_old, j_new)
        time.sleep(0.1)
        self.assertIn("d-old", cancelled_flags)
        old_poll = coord.poll(j_old)
        self.assertTrue(old_poll.get("cancelled") or old_poll.get("error"))

    def test_06_background_preanalysis_promotes_and_warms_cache(self):
        calls = {"n": 0}

        def fast_runner(ctx, translation, cancel_event, on_partial):
            calls["n"] += 1
            time.sleep(0.04)
            return {"句子主干": "预分析主干", "structured": {"sentence_structure": "预分析主干"}}

        coord = AnalysisCoordinator(runner=fast_runner)
        self.addCleanup(coord.close)
        ctx = TranslationContext(
            "She stood still by the window.", dialogue_id="d-bg", dialogue_revision=1, language="en"
        )
        coord.submit_preanalysis(ctx, "她静静地站在窗边。")
        time.sleep(0.15)
        # Foreground click should hit cache instantaneously
        j = coord.submit_foreground(ctx, "她静静地站在窗边。")
        st = coord.poll(j)
        self.assertFalse(st.get("pending", False))
        self.assertTrue(st.get("cached"))
        self.assertEqual(st["result"]["句子主干"], "预分析主干")
        self.assertEqual(calls["n"], 1)

    def test_07_phrase_analysis_validator_rejects_ungrounded_and_accepts_valid(self):
        good = validate_phrase_analysis(
            {
                "phrase": "couldn't help but wonder",
                "meaning": "忍不住想知道",
                "grammar_role": "情态固定句型作谓语",
                "contextual_nuance": "表达内心难以抑制的好奇",
                "common_mistake": "but 后不可加 to",
            },
            "I couldn't help but wonder what she was thinking.",
            "couldn't help but wonder",
        )
        self.assertIsNotNone(good)
        self.assertEqual(good["phrase"], "couldn't help but wonder")

        bad = validate_phrase_analysis({"phrase": "missing fields"}, "hello", "hello")
        self.assertIsNone(bad)


if __name__ == "__main__":
    unittest.main()
