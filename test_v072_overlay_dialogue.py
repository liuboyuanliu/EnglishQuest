"""Automated regression tests for V0.7.2 Overlay Occlusion, Dialogue Lifecycle, and Continuous Hover fixes."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from dialogue_lifecycle import DialogueLifecycleManager
from locations import temp_root
from texthook import CallbackStream

SRC = Path(__file__).resolve().parent


class V072OverlayDialogueTest(unittest.TestCase):
    def test_typewriter_and_two_click_lifecycle_same_vs_new_instance(self):
        ref = [
            "I couldn't help but wonder what she was thinking.",
            "June, soon after entering middle school.",
            "The day after we ordered swimsuits for the swimming class that would start next month.",
            "In the midst of that pure white sky of the rainy season.",
        ]
        page_map = {
            "June, soon after entering middle school.": "June, soon after entering middle school.",
            "The day after we ordered swimsuits for the swimming class that would start next month.": (
                "June, soon after entering middle school. "
                "The day after we ordered swimsuits for the swimming class that would start next month."
            ),
        }
        with tempfile.TemporaryDirectory(dir=temp_root()) as tmp:
            mgr = DialogueLifecycleManager(ref, page_map=page_map, diag_root=Path(tmp), settle_ms=100)
            self.assertEqual(mgr.state, "Idle")

            # Typewriter progressive reveal -> SAME dialogue_id, incrementing revision
            s1 = mgr.push_hook_text("I couldn't", now=1.0)
            self.assertEqual(s1.state, "Revealing")
            self.assertEqual(s1.revision, 1)
            did1 = s1.dialogue_id

            s2 = mgr.push_hook_text("I couldn't help but", now=1.1)
            self.assertEqual(s2.dialogue_id, did1)
            self.assertEqual(s2.revision, 2)
            self.assertEqual(s2.state, "Revealing")

            # 1st click completes full sentence -> STILL SAME dialogue_id, now Stable
            s3 = mgr.push_hook_text("I couldn't help but wonder what she was thinking.", now=1.2)
            self.assertEqual(s3.dialogue_id, did1)
            self.assertEqual(s3.revision, 3)
            self.assertEqual(s3.state, "Stable")
            self.assertTrue(s3.is_complete)

            # 2nd click enters next dialogue -> NEW dialogue_id, revision resets to 1
            s4 = mgr.push_hook_text("June, soon after entering middle school.", now=2.0)
            self.assertNotEqual(s4.dialogue_id, did1)
            self.assertEqual(s4.revision, 1)
            did2 = s4.dialogue_id

            # Same-page ^@^ 1st-click expansion -> SAME dialogue_id (did2), accumulated page_text
            s5 = mgr.push_hook_text(
                " The day after we ordered swimsuits for the swimming class that would start next month.",
                now=2.5,
            )
            self.assertEqual(s5.dialogue_id, did2)
            self.assertEqual(s5.revision, 2)
            self.assertIn("June, soon after entering middle school.", s5.page_text)
            self.assertIn("ordered swimsuits", s5.page_text)

            # Next dialogue -> NEW dialogue_id
            s6 = mgr.push_hook_text("In the midst of that pure white sky of the rainy season.", now=3.5)
            self.assertNotEqual(s6.dialogue_id, did2)
            self.assertEqual(s6.revision, 1)

            # Menu hides dialogue
            mgr.mark_hidden("menu_detected")
            self.assertEqual(mgr.state, "Hidden")

            # Verify diagnostic JSONL log was written with transitions
            log_file = Path(tmp) / "diagnostics" / "dialogue-overlay" / "lifecycle.jsonl"
            self.assertTrue(log_file.is_file())
            rows = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            states_seen = {r["state"] for r in rows}
            self.assertTrue({"Detected", "Revealing", "Updated", "Stable", "Advancing", "Hidden"}.issubset(states_seen))

    def test_real_narcissu_20_continuous_lines_including_ligature_and_rubi_recovery(self):
        # 20 real Narcissu dialogue lines including dropped 'fi' ligature ('frst'), rubi prefix ('会釈'),
        # split typewriter chunks, contractions, punctuation, and multi-click ^@^ continuations.
        canonical_lines = [
            "`. Certainly, since I was a child, I wasn't on the healthy side.'",
            "But even so, I went to grade school normally. During summer vacation, I played until I was tanned very dark.",
            "June, soon after entering middle school.",
            "The day after we ordered swimsuits for the swimming class that would start next month.",
            "That time was the first time I experienced being admitted into a hospital.",
            "Just a little before the first semester midterms, a day where the rain that started to fall felt awfully cold.",
            "In the midst of that pure white sky of the rainy season.",
            "In the beginning, everyone in the class came to visit me each day.",
            "And when I was discharged from the hospital, during the weekends, they would come to my house to play.",
            ". But, that was just the beginning.",
            "Fall came, winter left. Hospitalized, discharged, outpatient care. and then starting again with hospitalization.",
            "Classmates who once were called friends.",
            "At some point, became acquaintances.",
            "And then, turned to strangers.",
            "With each turning of the seasons, it seemed that I was disappearing from their memories.",
            "`. It looks like, it makes them uncomfortable.'",
            "`For those who live normally, my very existence.'",
            "`That's why. I seem to have been erased.'",
            "I couldn't help but look out the window at the fading winter light.",
            "Even if nobody remembers, the road ahead is still there.",
        ]
        wire_inputs = [
            "`. Certainly, since I was a child, I wasn't on the healthy side.'",
            "But even so, I went to grade school normally. During summer vacation, I played until I was tanned very dark.",
            "June, soon after entering middle school.",
            " The day after we ordered swimsuits for the swimming class that would start next month.",
            "That time was the frst time I experienced being admitted into a hospital.",
            "Just a little before the frst semester midterms, a day where the rain that started to fall felt awfully cold.",
            "In the midst of that pure white sky of the rainy season.",
            "In the beginning, ev",
            "eryone in the class came to visit me each day.",
            "And when I was discharged from the hospital, during the weekends, they would come to my house to play.",
            ". But, that was just the beginning.",
            "Fall came, winter left. Hospitalized, discharged, outpatient care. and then starting again with hospitalization.",
            "会釈Classmates who once were called friends.",
            "At some point, became acquaintances.",
            "And then, turned to strangers.",
            "With each turning of the seasons, it seemed that I was disappearing from their memories.",
            "`. It looks like, it makes them uncomfortable.'",
            "`For those who live normally, my very existence.'",
            "`That's why. I seem to have been erased.'",
            "I couldn't help but look out the window at the fading winter light.",
            "Even if nobody remembers, the road ahead is still there.",
        ]
        events = []
        with tempfile.TemporaryDirectory(dir=temp_root()) as tmp:
            mgr = DialogueLifecycleManager(canonical_lines, diag_root=Path(tmp))
            stream = CallbackStream(
                0x630C,
                {"name": "PONScripter2", "ctx": "377AE", "ctx2": "0"},
                "v072",
                canonical_lines,
                events.append,
                lifecycle=mgr,
            )
            emitted = []
            for raw in wire_inputs:
                frame = f"[#B|B:630C:469460:377AE:0:PONScripter2:HC4*0@69460:narci2.exe] {raw}\r\n".encode("utf-16-le")
                res = stream.push(frame)
                if res:
                    emitted.append(res)

            # All 20 canonical sentences must be emitted (21 wire frames because line 8 arrived in 2 chunks)
            self.assertEqual(len(emitted), 21)
            texts = [r["text"] for r in emitted]
            self.assertIn("That time was the first time I experienced being admitted into a hospital.", texts)
            self.assertIn("Classmates who once were called friends.", texts)
            self.assertIn("In the beginning, everyone in the class came to visit me each day.", texts)
            # Chunk 1 + Chunk 2 of line 8 share the same dialogue_id and increment revision
            chunk1 = emitted[7]
            chunk2 = emitted[8]
            self.assertEqual(chunk1["dialogue_id"], chunk2["dialogue_id"])
            self.assertGreater(chunk2["revision"], chunk1["revision"])
            # Distinct consecutive dialogues receive distinct dialogue_ids
            distinct_ids = {r["dialogue_id"] for r in emitted}
            self.assertEqual(len(distinct_ids), 20)

    def test_ocr_supplement_expands_partial_hook_without_creating_duplicate_instance(self):
        mgr = DialogueLifecycleManager(["I couldn't help but wonder."])
        s1 = mgr.push_hook_text("I couldn't", now=1.0)
        s2 = mgr.push_ocr_supplement("I couldn't help but wonder.", now=1.2)
        self.assertEqual(s1.dialogue_id, s2.dialogue_id)
        self.assertEqual(s2.revision, 2)
        self.assertEqual(s2.visible_text, "I couldn't help but wonder.")
        self.assertEqual(s2.ocr_text, "I couldn't help but wonder.")

    def test_single_sided_quote_click_wait_fragment_accumulates_full_page_text(self):
        # Exact regression from real Narcissu photo 2:
        # 0.utf: "^``... It was there...^@^ that my time seems to have stopped.''\"
        p1 = '"... It was there...'
        p2 = ' that my time seems to have stopped."'
        page_map = {p1: p1, p2: p1 + p2, p2.strip(): p1 + p2}
        mgr = DialogueLifecycleManager([p1, p2, p2.strip()], page_map=page_map)
        s1 = mgr.push_hook_text("`. It was there.", now=1.0)
        s2 = mgr.push_hook_text(" that my time seems to have stopped.'", now=1.5)
        self.assertEqual(s1.dialogue_id, s2.dialogue_id)
        self.assertEqual(s2.revision, 2)
        self.assertEqual(s2.page_text, p1 + p2)

    def test_reading_layer_source_guarantees_compact_card_smart_bounds_and_revision_gating(self):
        cs = (SRC / "ReadingLayer.cs").read_text(encoding="utf-8")
        self.assertIn("ComputeSmartBounds(", cs)
        self.assertIn("dialogueSafeAreaScreen", cs)
        self.assertIn("PaintCompactCard(", cs)
        self.assertIn("PaintDetailPanel(", cs)
        self.assertIn("tok.DialogueRevision != currentRevision", cs)
        self.assertIn("hoverIdx = selStart = selEnd = activeWordIdx = -1;", cs)
        self.assertIn("WriteOverlayDiag(", cs)
        # Ensure zero intrusive mouse/click synthesis API calls (strip single-line comments)
        code_lines = "\n".join(ln.split("//")[0] for ln in cs.splitlines())
        for forbidden in ("mouse_event(", "SendInput(", "SetCursorPos(", "ClipCursor(", "SetWindowsHookEx("):
            self.assertNotIn(forbidden, code_lines)


if __name__ == "__main__":
    unittest.main()
