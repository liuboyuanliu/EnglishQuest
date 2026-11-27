"""V0.8.0 Contextual Translation, Collocation Ranking, Guardrails, In-Game Analysis Panel & Server API Tests."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import HTTPServer
from pathlib import Path

from core import Library
from dialogue import ContextStore
from language_engine import (
    VALID_CATEGORIES,
    EnglishAnalyzer,
    TranslationContext,
    TranslationService,
    rank_collocations_for_word,
    validate_translation_fidelity,
    verify_collocation_consistency,
)
from lessons import Lessons
from locations import temp_root
from models_api import Models
from reading_lookup import lookup as reading_lookup
from server import handler as server_handler
from study import Study
from tutor import init_collection

ROOT = Path(__file__).resolve().parent
GOLDEN_DIR = ROOT / "golden_datasets"


def _compute_panel_bounds_py(
    desired_w: int,
    desired_h: int,
    safe: tuple[int, int, int, int] | None,
    game: tuple[int, int, int, int],
    work: tuple[int, int, int, int],
    preferred_side: str = "right",
    manual_pos: tuple[int, int] | None = None,
    collapsed: bool = False,
):
    """Exact mirror of InGameAnalysisPanel.ComputePanelBounds in ReadingLayer.cs for deterministic geometry testing."""
    margin, gap = 10, 12
    wx, wy, ww, wh = work
    w_right, w_bottom = wx + ww, wy + wh
    gx, gy, gw, gh = game
    g_right = gx + gw

    def intersects(a, b):
        if b is None:
            return False
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        return not (ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay)

    if collapsed:
        pw, ph = min(126, max(96, desired_w)), 38
        px = max(wx + margin, gx + margin) if preferred_side == "left" else min(w_right - pw - margin, g_right - pw - margin)
        py = max(wy + margin, gy + 16)
        pill = (px, py, pw, ph)
        if safe and intersects(pill, safe):
            pill = (px, max(wy + margin, safe[1] - ph - gap), pw, ph)
        return pill, "collapsed_pill", intersects(pill, safe), False

    tw = max(280, min(520, desired_w))
    th = max(320, min(wh - margin * 2, desired_h))

    if manual_pos is not None:
        mx = max(wx + margin, min(w_right - tw - margin, manual_pos[0]))
        my = max(wy + margin, min(w_bottom - th - margin, manual_pos[1]))
        mr = (mx, my, tw, th)
        if not intersects(mr, safe):
            return mr, "manual", False, False

    right_start = (safe[0] + safe[2] + gap) if safe else (g_right - tw - margin)
    right_avail = w_right - right_start - margin
    left_avail = (safe[0] - wx - margin - gap) if safe else (gx - wx - margin)
    top_avail = (safe[1] - wy - margin - gap) if safe else (wh - margin * 2)
    dock_y = max(wy + margin, min(w_bottom - th - margin, gy + 12))

    order = ("left", "right") if preferred_side == "left" else ("right", "left")
    for side in order:
        if side == "right" and right_avail >= 270:
            w = min(tw, right_avail)
            r = (right_start, dock_y, w, th)
            if not intersects(r, safe):
                return r, ("right_narrow" if w < tw else "right"), False, False
        if side == "left" and left_avail >= 270:
            w = min(tw, left_avail)
            r = (safe[0] - w - gap, dock_y, w, th)
            if not intersects(r, safe):
                return r, ("left_narrow" if w < tw else "left"), False, False

    if top_avail >= 220 and safe is not None:
        h = min(th, top_avail)
        w = min(tw, max(280, ww - margin * 2))
        rx = max(wx + margin, min(w_right - w - margin, g_right - w - margin))
        above = (rx, safe[1] - h - gap, w, h)
        if not intersects(above, safe):
            return above, "above_right", False, False

    cw, ch = 122, 36
    cx = max(wx + margin, min(w_right - cw - margin, g_right - cw - margin))
    cy = wy + margin
    fb = (cx, cy, cw, ch)
    return fb, "auto_collapsed", intersects(fb, safe), True


class V08ContextualTranslationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from _test_fixtures import attach_stub_nmt_if_unavailable, ensure_ecdict_db

        cls.tmp = tempfile.TemporaryDirectory(dir=temp_root())
        cls.root = Path(cls.tmp.name)
        cls.ecdict = ensure_ecdict_db()
        cls.lib = Library(cls.ecdict, cls.root / "learning.db", cls.root)
        init_collection(cls.lib.db)
        cls.translator = TranslationService(library=cls.lib)
        attach_stub_nmt_if_unavailable(cls.translator)
        cls.analyzer = EnglishAnalyzer(cls.lib, translation_service=cls.translator)

    @classmethod
    def tearDownClass(cls):
        cls.translator.close()
        cls.translator.official_scripts.close()
        cls.lib.db.close()
        cls.lib.lex.close()
        cls.tmp.cleanup()

    def test_01_contextual_disambiguation_waiting_room(self):
        # Medical context -> 候诊室
        res_med = self.translator.translate(
            TranslationContext(
                current_sentence="The waiting room was empty except for an old man.",
                context_before=["Hospitalized, discharged, outpatient care."],
                dialogue_id="dlg-med",
                dialogue_revision=1,
                game="Narcissu Side 2nd",
            )
        )
        self.assertIn("候诊室", res_med.translated_text)
        self.assertNotIn("候车室", res_med.translated_text)
        self.assertFalse(res_med.ambiguity_flag)

        # Rail context -> 候车室
        res_rail = self.translator.translate(
            TranslationContext(
                current_sentence="The waiting room was crowded with commuters.",
                context_before=["The train to Tokyo departs from Platform 3."],
                dialogue_id="dlg-rail",
                dialogue_revision=1,
            )
        )
        self.assertIn("候车室", res_rail.translated_text)

        # Air context -> 候机室
        res_air = self.translator.translate(
            TranslationContext(
                current_sentence="The waiting room overlooked the runway.",
                context_before=["Flight JL402 is now boarding at Gate 12."],
                dialogue_id="dlg-air",
                dialogue_revision=1,
            )
        )
        self.assertIn("候机室", res_air.translated_text)

        # No context -> explicitly flagged as ambiguous instead of pretending certainty
        res_none = self.translator.translate(
            TranslationContext(
                current_sentence="The waiting room was quiet.",
                dialogue_id="dlg-ambig",
                dialogue_revision=1,
            )
        )
        self.assertTrue(res_none.ambiguity_flag)
        self.assertEqual(res_none.confidence, "medium")
        self.assertIn("waiting room", res_none.ambiguity_reason)

    def test_02_idiom_and_literary_naturalness(self):
        # Idiom: Break a leg must NEVER be translated literally as 打断一条腿
        r1 = self.translator.translate(
            TranslationContext(
                current_sentence="Break a leg tonight!",
                context_before=["The stage curtain is about to rise."],
                dialogue_id="dlg-idiom1",
            )
        )
        self.assertNotIn("打断", r1.translated_text)
        self.assertNotIn("腿", r1.translated_text)
        self.assertTrue(any(k in r1.translated_text for k in ("祝", "顺利", "好运")))

        # Literary Narcissu collocation: exchange words with anyone -> 交谈 (NOT 交换言论)
        r2 = self.translator.translate(
            TranslationContext(
                current_sentence="The need to exchange words with anyone.",
                context_before=["Numerous seasons, white overcast skies."],
                dialogue_id="dlg-narc1",
                game="Narcissu Side 2nd",
            )
        )
        self.assertTrue(
            any(k in r2.translated_text for k in ("交谈", "交流", "搭话", "说话")),
            f"Unexpected translation: {r2.translated_text}",
        )
        self.assertNotIn("交换言论", r2.translated_text)
        self.assertNotIn("交换词汇", r2.translated_text)

        # Key expressions must map back to exact character spans in original_text
        self.assertTrue(len(r2.key_expressions) >= 1)
        ke = r2.key_expressions[0]
        self.assertEqual(r2.original_text[ke.start : ke.end], ke.text)

    def test_03_structured_translation_result_schema(self):
        ctx = TranslationContext(
            current_sentence="I couldn't help but wonder what she was thinking.",
            dialogue_id="dlg-struct-1",
            dialogue_revision=2,
            game="Narcissu Side 2nd",
        )
        res = self.translator.translate(ctx)
        d = res.to_dict()
        required = {
            "dialogue_id",
            "dialogue_revision",
            "original_text",
            "translated_text",
            "literal_gloss",
            "key_expressions",
            "translation_notes",
            "context_summary",
            "provider",
            "model",
            "confidence",
            "created_at",
        }
        self.assertTrue(required.issubset(d.keys()))
        self.assertEqual(d["dialogue_id"], "dlg-struct-1")
        self.assertEqual(d["dialogue_revision"], 2)
        self.assertTrue(
            any(k in d["translated_text"] for k in ("忍不住", "不禁", "情不自禁")),
            f"Unexpected translation: {d['translated_text']}",
        )

    def test_04_cache_hit_context_isolation_and_revision_invalidation(self):
        ctx_v1 = TranslationContext(
            current_sentence="The waiting room was quiet.",
            context_before=["Hospitalized, discharged, outpatient care."],
            dialogue_id="dlg-cache-1",
            dialogue_revision=1,
        )
        r1 = self.translator.translate(ctx_v1)
        self.assertFalse(r1.cached)
        self.assertIn("候诊室", r1.translated_text)

        # Exact same sentence + context -> cache hit
        r1_hit = self.translator.translate(ctx_v1)
        self.assertTrue(r1_hit.cached)
        self.assertEqual(r1_hit.translated_text, r1.translated_text)

        # Context changes -> MUST NOT reuse old cache!
        ctx_v2 = TranslationContext(
            current_sentence="The waiting room was quiet.",
            context_before=["The train to Tokyo departs from Platform 3."],
            dialogue_id="dlg-cache-1",
            dialogue_revision=2,
        )
        r2 = self.translator.translate(ctx_v2)
        self.assertFalse(r2.cached)
        self.assertIn("候车室", r2.translated_text)
        self.assertTrue(self.translator.is_stale("dlg-cache-1", 1))
        self.assertFalse(self.translator.is_stale("dlg-cache-1", 2))

        stats = self.translator.stats()
        self.assertGreaterEqual(stats["cache_hits"], 1)
        self.assertGreater(stats["cache_hit_rate"], 0.0)

    def test_05_collocation_recognition_and_anti_pollution_ranking(self):
        sent = "The need to exchange words with anyone."
        ranked = rank_collocations_for_word("exchange", "exchange", sent, offset=12, library=self.lib, limit=5)
        self.assertTrue(len(ranked) >= 1)
        self.assertIn("exchange words", ranked[0].text.lower())
        self.assertEqual(ranked[0].category, "固定搭配")
        self.assertTrue(ranked[0].verified)
        self.assertTrue(ranked[0].example_en and ranked[0].example_zh)
        # Ensure unrelated finance jargon does NOT pollute results
        all_texts = [c.text.lower() for c in ranked]
        self.assertNotIn("exchange tax", all_texts)
        self.assertNotIn("exchange area", all_texts)

        # Verify reading_lookup uses contextual ranking too
        lk = reading_lookup(self.lib, {"word": "exchange", "sentence": sent, "offset": 12})
        self.assertIn("exchange words", lk["collocations"][0].lower())
        self.assertTrue(len(lk["ranked_collocations"]) >= 1)

    def test_06_golden_40_collocations_suite(self):
        items = json.loads((GOLDEN_DIR / "v08_golden_collocations.json").read_text(encoding="utf-8"))
        self.assertEqual(len(items), 40)
        passed = 0
        for item in items:
            sent = item["sentence"]
            qw = item["query_word"]
            offset = sent.lower().find(qw.lower())
            ranked = rank_collocations_for_word(qw, qw.lower(), sent, offset=offset, library=self.lib, limit=5)
            self.assertTrue(len(ranked) >= 1, f"{item['id']} returned no collocations")
            top = ranked[0]
            self.assertIn(top.category, VALID_CATEGORIES)
            self.assertEqual(top.category, item["expected_category"], f"{item['id']} category mismatch: {top.category}")
            self.assertTrue(
                item["expected_phrase"].lower() in top.text.lower() or item["expected_phrase"].lower() in top.structure.lower(),
                f"{item['id']} expected {item['expected_phrase']} got {top.text}",
            )
            self.assertTrue(top.meaning and top.context_meaning and top.structure and top.example_en and top.example_zh)
            all_low = [c.text.lower() for c in ranked]
            for bad in item["forbidden_pollutants"]:
                self.assertNotIn(bad.lower(), all_low, f"{item['id']} polluted by {bad}")
            passed += 1
        self.assertEqual(passed, 40)

    def test_07_ai_guardrails_fidelity_and_collocation_consistency(self):
        # Catch English code-switching leak like qwen2.5:3b's "我不禁 wonder 她在想什么"
        ok, issues = validate_translation_fidelity(
            "I couldn't help but wonder what she was thinking.",
            "我不禁 wonder 她在想什么。",
        )
        self.assertFalse(ok)
        self.assertTrue(any("英文" in i for i in issues))

        # Catch dropped negation
        ok2, issues2 = validate_translation_fidelity(
            "I didn't see anyone in the room.",
            "我在房间里看到了所有人。",
        )
        self.assertFalse(ok2)
        self.assertTrue(any("否定" in i for i in issues2))

        # Catch dropped 'except for' clause like qwen2.5:0.5b's truncation
        ok3, issues3 = validate_translation_fidelity(
            "The waiting room was empty except for an old man.",
            "候诊室里空无一人。",
        )
        self.assertFalse(ok3)
        self.assertTrue(any("except for" in i for i in issues3))

        # Reject fabricated collocations & downgrade unverified ones
        checked = verify_collocation_consistency(
            [
                {"text": "ghost phrase not in sentence", "category": "习语", "meaning": "编造"},
                {"text": "white overcast", "category": "习语", "meaning": "白色阴天"},
                {"text": "exchange words", "category": "固定搭配", "meaning": "交谈"},
            ],
            "Numerous seasons, white overcast skies passed without the need to exchange words.",
            library=self.lib,
        )
        texts = [c.text for c in checked]
        self.assertNotIn("ghost phrase not in sentence", texts)
        unv = next(c for c in checked if c.text == "white overcast")
        self.assertFalse(unv.verified)
        self.assertEqual(unv.category, "普通词组")
        ver = next(c for c in checked if c.text == "exchange words")
        self.assertTrue(ver.verified)
        self.assertEqual(ver.category, "固定搭配")

    def test_08_ingame_panel_safe_area_multidpi_and_source_invariants(self):
        # 1. Standard 1920x1080 with 800x600 Narcissu centered -> docks cleanly on right, zero overlap
        safe = (691, 600, 540, 180)
        game = (560, 240, 800, 600)
        work = (0, 0, 1920, 1040)
        bounds, place, overlaps, auto_col = _compute_panel_bounds_py(392, 520, safe, game, work, "right")
        self.assertFalse(overlaps)
        self.assertFalse(auto_col)
        self.assertEqual(place, "right")
        self.assertGreaterEqual(bounds[0], safe[0] + safe[2])

        # 2. Right side tight -> falls back to left side with zero overlap
        safe_right = (1320, 600, 540, 180)
        bounds2, place2, overlaps2, _ = _compute_panel_bounds_py(392, 520, safe_right, (1100, 240, 800, 600), work, "right")
        self.assertFalse(overlaps2)
        self.assertEqual(place2, "left")

        # 3. 150% DPI narrow screen where neither side fits -> docks above safe area, zero overlap
        work_150 = (0, 0, 1280, 720)
        safe_wide = (120, 480, 1040, 200)
        bounds3, place3, overlaps3, _ = _compute_panel_bounds_py(420, 440, safe_wide, (100, 60, 1080, 640), work_150, "right")
        self.assertFalse(overlaps3)
        self.assertEqual(place3, "above_right")

        # 4. Ultra-tight viewport -> auto-collapses to non-overlapping pill
        work_tiny = (0, 0, 800, 320)
        safe_tiny = (40, 100, 720, 200)
        bounds4, place4, overlaps4, auto_col4 = _compute_panel_bounds_py(392, 400, safe_tiny, (0, 0, 800, 320), work_tiny, "right")
        self.assertTrue(auto_col4)
        self.assertEqual(place4, "auto_collapsed")
        self.assertFalse(overlaps4)

        # 5. Verify ReadingLayer.cs architectural invariants (non-activating, hotkeys, dedup, popover coordination)
        cs = (ROOT / "ReadingLayer.cs").read_text(encoding="utf-8")
        self.assertIn("sealed class InGameAnalysisPanel : NonActivatingOverlay", cs)
        self.assertIn("WriteDeduplicated(\"token-layout.jsonl\"", cs)
        self.assertIn("RegisterHotKey(Handle, 5, 0x4001, 0x41)", cs)  # Alt+A
        self.assertIn("RegisterHotKey(Handle, 3, 0x4001, 0x44)", cs)  # Alt+D preserved
        self.assertIn("RegisterHotKey(Handle, 4, 0x4006, 0x7B)", cs)  # Ctrl+Shift+F12 preserved
        self.assertIn("if (popover.Visible) popover.Dismiss();", cs)  # Popover coordination
        self.assertIn("NotifyNewDialogue(", cs)  # Non-jumping update banner

    def test_09_server_http_endpoints_v08(self):
        # Create thread-safe SQLite connections for background HTTPServer thread
        import sqlite3

        srv_tmp = tempfile.TemporaryDirectory(dir=temp_root())
        srv_root = Path(srv_tmp.name)
        srv_lib = Library(self.ecdict, srv_root / "learning.db", srv_root)
        srv_lib.lex.close()
        srv_lib.db.close()
        srv_lib.lex = sqlite3.connect(self.ecdict.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
        srv_lib.db = sqlite3.connect(srv_root / "learning.db", check_same_thread=False)
        init_collection(srv_lib.db)
        from _test_fixtures import attach_stub_nmt_if_unavailable
        from language_engine import OfficialScriptStore

        srv_official = OfficialScriptStore(srv_root / "official.db")
        srv_translator = TranslationService(library=srv_lib, official_scripts=srv_official)
        attach_stub_nmt_if_unavailable(srv_translator)
        srv_analyzer = EnglishAnalyzer(srv_lib, translation_service=srv_translator)
        settings = {
            "gsm": srv_root / "gsm.db",
            "file": srv_root / "gsm.txt",
            "root": srv_root,
            "prefs_file": srv_root / "prefs.json",
            "capture": None,
            "games": None,
            "standalone": False,
            "lessons": Lessons(translator=srv_translator),
            "context": ContextStore(srv_lib.db),
            "study": Study(srv_lib),
            "models": Models(srv_lib.db),
            "translator": srv_translator,
            "analyzer": srv_analyzer,
        }
        srv = HTTPServer(("127.0.0.1", 0), server_handler(srv_lib, settings))
        port = srv.server_port
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"

            def post(path, payload):
                req = urllib.request.Request(
                    base + path,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": base},
                )
                with urllib.request.urlopen(req, timeout=10) as r:
                    return json.loads(r.read().decode("utf-8"))

            def get(path):
                with urllib.request.urlopen(base + path, timeout=10) as r:
                    return json.loads(r.read().decode("utf-8"))

            tr = post(
                "/reading/translate",
                {
                    "sentence": "The need to exchange words with anyone.",
                    "context_before": ["Numerous seasons, white overcast skies."],
                    "dialogue_id": "http-dlg-1",
                    "dialogue_revision": 1,
                    "game": "Narcissu Side 2nd",
                },
            )
            self.assertTrue(
                any(k in tr["translated_text"] for k in ("交谈", "交流", "搭话", "说话")),
                f"Unexpected translation: {tr['translated_text']}",
            )
            self.assertEqual(tr["dialogue_id"], "http-dlg-1")

            an = post(
                "/reading/analyze",
                {
                    "sentence": "The need to exchange words with anyone.",
                    "context_before": ["Numerous seasons, white overcast skies."],
                    "dialogue_id": "http-dlg-1",
                    "dialogue_revision": 1,
                    "game": "Narcissu Side 2nd",
                },
            )
            self.assertEqual(an["translation"], tr["translated_text"])
            self.assertTrue(an["translation_result"]["cached"])  # Unified cache shared!
            self.assertTrue(len(an["collocations"]) >= 1)

            stats = get("/v08/translation/stats")
            self.assertGreaterEqual(stats["total_requests"], 2)

            # Verify /reading/lesson async background thread (used by blurred TranslationBar) succeeds with clean UTF-8
            job = post(
                "/reading/lesson",
                {
                    "sentence": "My English textbook, from my first year midterms onwards, remained brand new.",
                    "game": "Narcissu Side 2nd",
                    "seq": 0,
                    "provider": "offline",
                    "word": "",
                    "teacher": False,
                },
            )
            self.assertIn("job", job)
            import time

            lesson_res = {}
            for _ in range(40):
                lesson_res = post("/reading/result", {"job": job["job"]})
                if not lesson_res.get("pending"):
                    break
                time.sleep(0.05)
            self.assertIn("text", lesson_res, f"Blurred translation job failed: {lesson_res}")
            self.assertNotIn("\ufffd", lesson_res["text"])
            self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in lesson_res["text"]))
        finally:
            srv.shutdown()
            srv.server_close()
            if "launcher_db" in settings and hasattr(settings["launcher_db"], "conn"):
                settings["launcher_db"].conn.close()
            srv_official.close()
            srv_lib.db.close()
            srv_lib.lex.close()
            srv_tmp.cleanup()

    def test_10_danganronpa_official_trad_to_simp_priority(self):
        from language_engine import OfficialScriptStore, trad_to_simp

        # 1. Verify Traditional -> Simplified conversion quality on Danganronpa terminology
        simp = trad_to_simp("歡迎來到希望之峰學園！這場學級裁判的真相究竟是什麼？請找出兇手與證據！")
        self.assertIn("欢迎来到希望之峰学园", simp)
        self.assertIn("学级裁判", simp)
        self.assertIn("什么", simp)
        self.assertIn("凶手", simp)
        self.assertIn("证据", simp)
        self.assertNotIn("學", simp)
        self.assertNotIn("證", simp)

        # 2. Verify OfficialScriptStore takes Priority #1 over machine translation
        store = OfficialScriptStore(self.root / "official_test.db")
        try:
            n = store.add_pairs(
                "Danganronpa Trigger Happy Havoc",
                [
                    (
                        "Welcome to Hope's Peak Academy! The class trial is about to begin!",
                        "歡迎來到希望之峰學園！學級裁判馬上就要開始了！",
                    ),
                ],
                source_file="test_script.pak",
            )
            self.assertEqual(n, 1)
            svc = TranslationService(library=self.lib, official_scripts=store)
            res = svc.translate(
                TranslationContext(
                    current_sentence="Welcome to Hope's Peak Academy! The class trial is about to begin!",
                    game="Danganronpa Trigger Happy Havoc",
                    dialogue_id="dr1-1",
                    dialogue_revision=1,
                )
            )
            self.assertEqual(res.provider, "game_official_script")
            self.assertEqual(res.confidence, "high")
            self.assertIn("希望之峰学园", res.translated_text)
            self.assertIn("学级裁判", res.translated_text)
            self.assertIn("繁", res.translation_notes[0])
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
