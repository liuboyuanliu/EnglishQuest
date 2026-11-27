import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy_local_models import install_weight
from dialogue import ContextStore
from dialogue_lifecycle import DialogueLifecycleManager
from language_engine.analyzer import EnglishAnalyzer
from language_engine.collocations import extract_sentence_collocations
from language_engine.local_models import (
    HY_MT2,
    HY_MT3,
    PROMPT_VERSION,
    QWEN_GGUF,
    SAKURA,
    LocalModelError,
    LocalModels,
    inspect_gguf_header,
    model_path,
    model_request,
    validate_structured_analysis,
    verify_weight,
)
from language_engine.schema import TranslationContext
from language_engine.translator import TranslationService


class LocalModelsTest(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.root = Path(self.workspace.name)

    def test_prompt_uses_prior_dialogue_and_current_terms(self):
        ctx = TranslationContext(
            "姫子はここにいる。",
            context_before=["病院に着いた。"],
            context_after=["次の台詞"],
            glossary={"姫子": "姬子", "淡路島": "淡路岛"},
        )
        for model_id in (SAKURA, HY_MT2):
            user = model_request(model_id, ctx)["messages"][-1]["content"]
            self.assertIn("病院に着いた。", user)
            self.assertIn("姫子はここにいる。", user)
            self.assertIn("姬子", user)
            self.assertNotIn("次の台詞", user)
            self.assertNotIn("淡路島", user)

    def test_japanese_hook_dialogue_reaches_stable_without_stripping_text(self):
        lifecycle = DialogueLifecycleManager()
        snap = lifecycle.push_hook_text("「学校まで待とう。」", now=1.0)
        self.assertEqual(snap.visible_text, "「学校まで待とう。」")
        self.assertEqual(lifecycle.check_stable(now=1.4).state, "Stable")

    def test_japanese_uses_hy_mt2_when_sakura_is_unavailable(self):
        service = TranslationService(project_root=self.root)
        self.addCleanup(service.official_scripts.close)
        self.addCleanup(service.close)
        ctx = TranslationContext("雨がやむまで待とう。", dialogue_id="ja", dialogue_revision=4)
        with (
            patch.object(service.local_models, "available", side_effect=lambda mid: mid in (SAKURA, HY_MT2)),
            patch.object(
                service.local_models,
                "infer",
                side_effect=[
                    LocalModelError("Sakura not available"),
                    ("等雨停吧。", {"latency_ms": 10}),
                ],
            ) as infer,
        ):
            result = service.translate(ctx)
        self.assertEqual([call.args[0] for call in infer.call_args_list], [SAKURA, HY_MT2])
        self.assertEqual((result.model, result.dialogue_revision, result.translated_text), (HY_MT2, 4, "等雨停吧。"))

    def test_japanese_without_weights_reports_unavailable(self):
        service = TranslationService(project_root=self.root)
        self.addCleanup(service.official_scripts.close)
        self.addCleanup(service.close)
        ctx = TranslationContext("学校", language="ja")
        self.assertEqual(service.translate(ctx).provider, "unavailable")

    def test_sakura_context_response_only_returns_current_line(self):
        models = LocalModels(self.root)
        ctx = TranslationContext("雨がやむまで待とう。", context_before=["病院に着いた。"])
        payload = {"choices": [{"message": {"content": "到医院了。\n等雨停吧。"}}]}
        with (
            patch.object(models, "available", return_value=True),
            patch.object(models, "_load"),
            patch.object(models, "_request", return_value=payload),
        ):
            result, _ = models.infer(SAKURA, ctx)
        self.assertEqual(result, "等雨停吧。")

    def test_ignores_qwen_output_that_does_not_match_schema(self):
        models = LocalModels(self.root)
        manifest = models.qwen_manifest
        manifest.parent.mkdir(parents=True)
        manifest.touch()
        with (
            patch.object(models, "_ensure_ollama", return_value=True),
            patch("language_engine.local_models.stream", return_value='{"句子主干":"只返回一个字段"}'),
        ):
            self.assertEqual(models.analyze(TranslationContext("Wait here."), "在这等。"), {})

    def test_rejects_wrong_weight_without_publishing(self):
        target = self.root / "test.gguf"
        data = b"GGUFtest"
        target.write_bytes(data)
        self.assertEqual(verify_weight(target, hashlib.sha256(data).hexdigest())["bytes"], len(data))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            verify_weight(target, "0" * 64)

    def test_qwen_fallback_uses_same_validated_analysis_shape(self):
        models = LocalModels(self.root)
        expected = {field: "测试文本" for field in ("句子主干", "语法结构", "短语搭配", "易错点", "语境解释")}
        with (
            patch.object(models, "available", side_effect=lambda model_id: model_id == QWEN_GGUF),
            patch.object(models, "_analyze_gguf", return_value=expected) as backend,
        ):
            self.assertEqual(models.analyze(TranslationContext("Wait here."), "在这等。"), expected)
        self.assertIn("Wait here.", backend.call_args.args[0])
        self.assertEqual(models._gpu_layers(QWEN_GGUF), 0)

    def test_interrupted_weight_transfer_retains_the_existing_partial(self):
        target = model_path(self.root, SAKURA)
        target.parent.mkdir(parents=True)
        partial = target.with_suffix(".gguf.part")
        partial.write_bytes(b"GGUFpartial")
        with patch("deploy_local_models.subprocess.run") as curl, patch("deploy_local_models.time.sleep"):
            curl.return_value.returncode = 28
            with self.assertRaisesRegex(OSError, "已保留断点"):
                install_weight(self.root, SAKURA)
        self.assertEqual(partial.read_bytes(), b"GGUFpartial")
        self.assertFalse(target.exists())
        for call in curl.call_args_list:
            self.assertIn("--continue-at", call.args[0])
            self.assertIn(str(partial), call.args[0])

    def test_english_routes_to_hy_mt3_and_japanese_falls_back_from_sakura_to_hy_mt3(self):
        service = TranslationService(project_root=self.root)
        self.addCleanup(service.official_scripts.close)
        self.addCleanup(service.close)
        en_ctx = TranslationContext("She looked away, pretending not to notice.", dialogue_id="en-1", dialogue_revision=1)
        with (
            patch.object(service.local_models, "available", side_effect=lambda mid: mid == HY_MT3),
            patch.object(
                service.local_models,
                "infer",
                return_value=("她移开了目光，假装没注意到。", {"model": HY_MT3, "model_name": "Hy-MT3 1.8B", "quantization": "Q4_K_M", "latency_ms": 92, "gpu_layers": 99}),
            ) as infer,
        ):
            res = service.translate(en_ctx)
        self.assertEqual(infer.call_args.args[0], HY_MT3)
        self.assertEqual(res.provider, HY_MT3)
        self.assertIn("她移开了目光", res.translated_text)

        ja_ctx = TranslationContext("気がつけば、もう夕暮れだった。", dialogue_id="ja-1", dialogue_revision=2)
        with (
            patch.object(service.local_models, "available", side_effect=lambda mid: mid in (SAKURA, HY_MT3)),
            patch.object(
                service.local_models,
                "infer",
                side_effect=[
                    LocalModelError("Sakura crashed"),
                    ("不知不觉间，已是傍晚了。", {"model": HY_MT3, "latency_ms": 88, "gpu_layers": 99}),
                ],
            ) as infer_ja,
        ):
            res_ja = service.translate(ja_ctx)
        self.assertEqual([c.args[0] for c in infer_ja.call_args_list], [SAKURA, HY_MT3])
        self.assertEqual(res_ja.provider, HY_MT3)
        self.assertEqual(res_ja.dialogue_revision, 2)

    def test_vram_tight_downgrades_gpu_layers_and_qwen_stays_cpu_in_balanced_mode(self):
        models = LocalModels(self.root)
        with patch.object(models, "_free_gpu_mib", return_value=2400):
            self.assertEqual(models._gpu_layers(QWEN_GGUF), 0)
            self.assertLess(models._gpu_layers(SAKURA), 12)
        with patch.object(models, "_free_gpu_mib", return_value=7000):
            self.assertEqual(models._gpu_layers(HY_MT3), 99)
            self.assertEqual(models._gpu_layers(SAKURA), 24)
            self.assertEqual(models._gpu_layers(QWEN_GGUF), 0)
            models.set_resource_policy("performance", True)
            self.assertEqual(models._gpu_layers(SAKURA), 29)
            self.assertEqual(models._gpu_layers(QWEN_GGUF), 18)

    def test_cache_key_isolates_model_prompt_and_glossary_versions(self):
        service = TranslationService(project_root=self.root)
        self.addCleanup(service.official_scripts.close)
        self.addCleanup(service.close)
        c1 = TranslationContext("The waiting room was empty.", game="Narcissu", glossary={"waiting room": "候诊室"}, glossary_version="v1")
        c2 = TranslationContext("The waiting room was empty.", game="Narcissu", glossary={"waiting room": "候车室"}, glossary_version="v2")
        self.assertNotEqual(service._cache_key(c1, "auto"), service._cache_key(c2, "auto"))
        self.assertTrue(PROMPT_VERSION)

    def test_qwen_structured_validator_rejects_fabricated_english_collocations(self):
        src = "I couldn't help but wonder what she was thinking."
        payload = {
            "source_text": src,
            "natural_translation": "我忍不住想知道她在想什么。",
            "sentence_structure": "主谓宾复合句（含嵌入式疑问宾语从句）",
            "subject": "I",
            "predicate": "couldn't help but wonder",
            "object": "what she was thinking",
            "clauses": ["what she was thinking：宾语从句，作 wonder 宾语"],
            "grammar_points": ["couldn't help but + 动词原形"],
            "contextual_meanings": ["wonder：想知道、琢磨"],
            "phrases": ["couldn't help but wonder：忍不住想知道", "quantum entanglement：量子纠缠"],
            "collocations": ["help but do：忍不住做某事", "banana rocket：香蕉火箭"],
            "common_mistakes": ["but 后不可加 to"],
            "learning_notes": "注意陈述语序。",
        }
        cleaned = validate_structured_analysis(payload, src)
        self.assertIsNotNone(cleaned)
        self.assertEqual(len(cleaned["phrases"]), 1)
        self.assertEqual(len(cleaned["collocations"]), 1)
        self.assertNotIn("banana rocket", " ".join(cleaned["collocations"]))

    def test_collocation_and_clause_recognition_for_couldnt_help_but_wonder(self):
        s = "I couldn't help but wonder what she was thinking."
        exprs = extract_sentence_collocations(s, limit=5)
        texts = [e.text.lower() for e in exprs]
        cats = {e.text.lower(): e.category for e in exprs}
        self.assertTrue(any("couldn't help but wonder" in t for t in texts))
        self.assertTrue(any("what she was thinking" in t for t in texts))
        self.assertEqual(cats.get("what she was thinking"), "从句")

    def test_japanese_stage1_analyzer_uses_japanese_grammar_structure(self):
        service = TranslationService(project_root=self.root)
        self.addCleanup(service.official_scripts.close)
        self.addCleanup(service.close)
        analyzer = EnglishAnalyzer(library=None, translation_service=service)
        res = analyzer.analyze("別に、心配しているわけじゃないからね。", language="ja")
        self.assertIn("日语", res.skeleton.pattern_type)
        self.assertIn("主语省略", res.skeleton.subject)
        self.assertTrue(any("否定" in g.category or "终助词" in g.category for g in res.grammar_structures))

    def test_glossary_store_supports_category_gender_and_version_hash(self):
        import sqlite3

        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        store = ContextStore(conn)
        v0 = store.glossary_version("Narcissu")
        store.gloss("Narcissu", "Setsumi", "濑津美", category="character", gender="female", locked=True, notes="女主")
        v1 = store.glossary_version("Narcissu")
        self.assertNotEqual(v0, v1)
        rows = store.list_glossary("Narcissu")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["meaning"], "濑津美")
        self.assertEqual(rows[0]["gender"], "female")

    def test_model_crash_recovery_retries_once_cleanly(self):
        models = LocalModels(self.root)
        calls = {"n": 0}

        class FakeProc:
            def poll(self):
                return 1  # exited/crashed

            def terminate(self):
                pass

            def wait(self, timeout=4):
                return 1

        def fake_req(route, body=None, timeout=3):
            calls["n"] += 1
            if calls["n"] == 1:
                models._process = FakeProc()
                raise OSError("connection reset")
            return {"choices": [{"message": {"content": "恢复后的译文。"}}], "usage": {"completion_tokens": 6}}

        with (
            patch.object(models, "available", return_value=True),
            patch.object(models, "_load"),
            patch.object(models, "_request", side_effect=fake_req),
        ):
            text, _metrics = models.infer(HY_MT3, TranslationContext("Test line."))
        self.assertEqual(text, "恢复后的译文。")
        self.assertEqual(calls["n"], 2)

    def test_stale_revision_is_rejected_and_status_never_green_when_uninstalled(self):
        service = TranslationService(project_root=self.root)
        self.addCleanup(service.official_scripts.close)
        self.addCleanup(service.close)
        service.invalidate_dialogue("dlg-9", 5)
        self.assertTrue(service.is_stale("dlg-9", 4))
        self.assertFalse(service.is_stale("dlg-9", 5))
        st = service.local_models.status()
        for m in st["models"]:
            self.assertFalse(m["ready_green"])
            self.assertEqual(m["state"], "未安装")

    def test_gguf_header_inspector_rejects_invalid_and_parses_v3(self):
        bad = self.root / "bad.gguf"
        bad.write_bytes(b"NOTG1234")
        with self.assertRaises(ValueError):
            inspect_gguf_header(bad)
        import struct

        good = self.root / "mini.gguf"
        key = b"general.architecture"
        val = b"qwen3"
        buf = (
            b"GGUF"
            + struct.pack("<IQQ", 3, 1, 1)
            + struct.pack("<Q", len(key))
            + key
            + struct.pack("<I", 8)
            + struct.pack("<Q", len(val))
            + val
        )
        good.write_bytes(buf)
        meta = inspect_gguf_header(good)
        self.assertEqual(meta["gguf_version"], 3)
        self.assertEqual(meta["general.architecture"], "qwen3")
