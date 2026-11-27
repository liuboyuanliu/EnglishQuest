"""Stage 2 TDD tests for AdaptiveContextSelector, Sakura pronoun guard, and Stage-1 translation fixes."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from language_engine.context_selector import AdaptiveContextSelector
from language_engine.local_models import HY_MT3, SAKURA, model_request, source_language
from language_engine.schema import TranslationContext
from language_engine.translator import TranslationService
from locations import temp_root


class AdaptiveContextSelectorTest(unittest.TestCase):
    def setUp(self):
        self.selector = AdaptiveContextSelector()

    def test_01_standalone_sentence_skips_unrelated_history(self):
        ctx = TranslationContext(
            "Snow began to fall softly across the courtyard.",
            context_before=[
                "Yesterday we bought groceries at the market.",
                "The bus arrived ten minutes late.",
            ],
            language="en",
        )
        decision = self.selector.select(ctx)
        self.assertEqual(decision.category, "standalone")
        self.assertFalse(decision.inject_context)
        self.assertEqual(decision.selected_history, [])

    def test_02_ambiguous_word_injects_only_relevant_domain_line(self):
        ctx = TranslationContext(
            "The waiting room was completely silent.",
            context_before=[
                "We ate lunch near the river.",
                "The nurse handed me a hospital discharge form.",
                "My phone battery was almost dead.",
            ],
            language="en",
        )
        decision = self.selector.select(ctx)
        self.assertIn("ambiguous_word", decision.categories)
        self.assertTrue(decision.inject_context)
        self.assertEqual(len(decision.selected_history), 1)
        self.assertIn("nurse", decision.selected_history[0])

    def test_03_pronoun_reference_injects_relevant_antecedent(self):
        ctx = TranslationContext(
            "She never told anyone why it mattered so much.",
            context_before=[
                "The corridor smelled faintly of disinfectant.",
                "Setsumi kept the old road map folded inside her coat.",
            ],
            language="en",
        )
        decision = self.selector.select(ctx)
        self.assertIn("pronoun_reference", decision.categories)
        self.assertTrue(decision.inject_context)
        self.assertTrue(any("Setsumi" in h for h in decision.selected_history))

    def test_04_ja_omitted_subject_avoids_poisoning_from_neutral_narration(self):
        # Spoken dialogue line after neutral third-person narration -> should NOT inject narration that causes Sakura to hallucinate 他/她
        ctx = TranslationContext(
            "まさか、本気で言ってるの？",
            context_before=["友人が退部すると言った。"],
            language="ja",
        )
        decision = self.selector.select(ctx)
        self.assertEqual(decision.selected_history, [])
        self.assertTrue(decision.pronoun_guard)

    def test_05_ja_omitted_subject_injects_when_explicit_person_referent_exists(self):
        ctx = TranslationContext(
            "もう食べたって。",
            context_before=["台所で母が兄の夕食を心配している。"],
            language="ja",
        )
        decision = self.selector.select(ctx)
        self.assertIn("ja_omitted_subject", decision.categories)
        self.assertTrue(decision.inject_context)
        self.assertEqual(decision.selected_history, ["台所で母が兄の夕食を心配している。"])

    def test_06_ja_standalone_hearsay_without_gender_enables_pronoun_guard(self):
        ctx = TranslationContext(
            "あとで取りに来るそうです。",
            context_before=["隣人が傘を預けた。"],
            language="ja",
        )
        decision = self.selector.select(ctx)
        self.assertTrue(decision.pronoun_guard)

    def test_07_continuous_dialogue_fragment_injects_immediate_prior_line(self):
        ctx = TranslationContext(
            "And then, turned to strangers.",
            context_before=[
                "Fall came, winter left.",
                "At some point, became acquaintances.",
            ],
            language="en",
        )
        decision = self.selector.select(ctx)
        self.assertIn("continuous_dialogue", decision.categories)
        self.assertTrue(decision.inject_context)
        self.assertEqual(decision.selected_history, ["At some point, became acquaintances."])

    def test_08_glossary_sensitive_only_injects_matched_terms_without_noise_history(self):
        ctx = TranslationContext(
            "先輩、明日の準備は終わりました。",
            context_before=["外の風が少し強くなってきた。"],
            glossary={"先輩": "学长", "雛見沢": "雏见泽"},
            language="ja",
        )
        decision = self.selector.select(ctx)
        self.assertIn("glossary_sensitive", decision.categories)
        self.assertEqual(decision.selected_glossary, {"先輩": "学长"})
        self.assertEqual(decision.selected_history, [])

    def test_09_multi_speaker_dialogue_injects_bounded_turn_context(self):
        ctx = TranslationContext(
            "I already told you, we are not going back.",
            context_before=[
                "Keiichi: Should we check the shrine again?",
            ],
            speaker="Rena",
            language="en",
        )
        decision = self.selector.select(ctx)
        self.assertIn("multi_speaker", decision.categories)
        self.assertTrue(decision.inject_context)
        self.assertEqual(len(decision.selected_history), 1)

    def test_10_numeric_dialogue_inherits_context_language_instead_of_empty(self):
        ctx = TranslationContext(
            "`237. 237.'",
            context_before=["All at once, the lights came on, and I searched for my own number."],
            language="auto",
        )
        self.assertEqual(source_language(ctx), "en")

    def test_11_model_request_supports_single_fixed_adaptive_modes(self):
        ctx = TranslationContext(
            "Snow began to fall softly across the courtyard.",
            context_before=["Yesterday we bought groceries at the market."],
            glossary={"courtyard": "中庭"},
            language="en",
        )
        req_single = model_request(HY_MT3, ctx, context_mode="single", use_glossary=False)["messages"][-1]["content"]
        req_fixed = model_request(HY_MT3, ctx, context_mode="fixed", use_glossary=False)["messages"][-1]["content"]
        req_adapt = model_request(HY_MT3, ctx, context_mode="adaptive", use_glossary=False)["messages"][-1]["content"]
        req_adapt_g = model_request(HY_MT3, ctx, context_mode="adaptive", use_glossary=True)["messages"][-1]["content"]
        self.assertNotIn("groceries", req_single)
        self.assertIn("groceries", req_fixed)
        self.assertNotIn("groceries", req_adapt)
        self.assertNotIn("中庭", req_adapt)
        self.assertIn("中庭", req_adapt_g)

    def test_12_sakura_prompt_keeps_demonstrative_context_and_pronoun_guard(self):
        ctx = TranslationContext(
            "姫子はここにいる。",
            context_before=["病院に着いた。"],
            glossary={"姫子": "姬子", "淡路島": "淡路岛"},
        )
        req = model_request(SAKURA, ctx, context_mode="adaptive", use_glossary=True)
        user = req["messages"][-1]["content"]
        self.assertIn("病院に着いた。", user)
        self.assertIn("姫子はここにいる。", user)
        self.assertIn("姬子", user)
        self.assertNotIn("淡路島", user)

    def test_13_official_scripts_ignore_legacy_synthetic_qwen3b_when_hy_mt3_available(self):
        import tempfile

        base = temp_root()
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as td:
            root = Path(td)
            svc = TranslationService(project_root=root)
            try:
                svc.official_scripts.add_pairs(
                    "Narcissu",
                    [("* Kathunk-gathunk. *", "喀 thunk-G喀 thunk。")],
                    source_file="qwen3b_narcissu1",
                )
                ctx = TranslationContext("* Kathunk-gathunk. *", game="Narcissu Side 2nd", language="en")
                with (
                    patch.object(svc.local_models, "available", side_effect=lambda mid: mid == HY_MT3),
                    patch.object(
                        svc.local_models,
                        "infer",
                        return_value=("咔哒咔哒。", {"model": HY_MT3, "model_name": "Hy-MT3 1.8B", "latency_ms": 80}),
                    ) as infer,
                ):
                    res = svc.translate(ctx)
                self.assertEqual(infer.call_count, 1)
                self.assertEqual(res.provider, HY_MT3)
                self.assertEqual(res.translated_text, "咔哒咔哒。")
            finally:
                svc.official_scripts.close()
                svc.close()


if __name__ == "__main__":
    unittest.main()
