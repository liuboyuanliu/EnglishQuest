import unittest

from dialogue_assembly import DialogueAssembler, decode_ligatures


class DialogueAssemblyTest(unittest.TestCase):
    def replay(self, line, parts):
        a = DialogueAssembler([line])
        return [r.text for i, text in enumerate(parts) if (r := a.push(text, "english", i * 0.01))]

    def test_characters_and_straight_quote(self):
        text = '"It\'s fine..."'
        self.assertEqual(self.replay(text, list(text)), [text])

    def test_overlap_and_multi_line(self):
        text = "Wait here.\nThen go."
        self.assertEqual(self.replay(text, ["Wait here.", "here.\nThen ", "go."]), [text])

    def test_full_replacement_and_repeat(self):
        text = "We're leaving now."
        self.assertEqual(self.replay(text, ["We're", "We're leaving", text, text]), [text])

    def test_missing_characters_are_never_supplied(self):
        self.assertEqual(self.replay("The traffic letter.", ["The traf", "c letter."]), [])

    def test_fast_distinct_lines_are_separate(self):
        a = DialogueAssembler(["Wait one minute.", "Do you see them?"])
        self.assertIsNone(a.push("Wait one", "en", 0))
        self.assertEqual(a.push("Do you see them?", "en", 0.01).text, "Do you see them?")

    def test_stream_restart_and_gap(self):
        for stream, moment in [("other", 0.01), ("en", 2)]:
            a = DialogueAssembler(["Go there."])
            self.assertIsNone(a.push("Go ", "en", 0))
            self.assertIsNone(a.push("there.", stream, moment))
        a = DialogueAssembler(["Go there."])
        a.push("Go ", "en", 0)
        a.reset()
        self.assertIsNone(a.push("there.", "en", 0.01))

    def test_ligature_requires_an_observed_glyph(self):
        self.assertEqual(decode_ligatures("Traﬃc ﬂoor stuﬀ."), "Traffic floor stuff.")
        self.assertEqual(decode_ligatures("fnished"), "fnished")

    def test_complete_next_line_wins_over_coincidental_overlap(self):
        a = DialogueAssembler(["Wait. Go!", "Go!"])
        a.push("Wait. ", "en", 0)
        self.assertEqual(a.push("Go!", "en", 0.01).text, "Go!")

    def test_prefix_ambiguity(self):
        a = DialogueAssembler(["Go.", "Go. Then wait."])
        self.assertIsNone(a.push("Go.", "en", 0))
        self.assertEqual(a.push(" Then wait.", "en", 0.3).text, "Go. Then wait.")
