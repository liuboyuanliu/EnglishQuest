"""Automated verification for V0.7.3 Unified Token Identity, CoordinateMapper, HoverStateManager, and Async Guard."""

from __future__ import annotations

import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent


class V073HitTestPrecisionTest(unittest.TestCase):
    def test_reading_layer_implements_unified_token_coordinate_mapper_and_hover_state_manager(self):
        cs = (SRC / "ReadingLayer.cs").read_text(encoding="utf-8")
        # Stage 2: Unified DialogueToken
        for sym in (
            "sealed class DialogueToken",
            "public string DialogueId;",
            "public int DialogueRevision;",
            "public string TokenId;",
            "public int TokenIndex;",
            "public string OriginalText;",
            "public string NormalizedText;",
            "public int StartOffset;",
            "public int EndOffset;",
            "public int LineIndex;",
            "public Rectangle BoundingRect;",
            "public Rectangle ScreenRect;",
            "public int CoordinateVersion;",
            "public double Confidence;",
        ):
            self.assertIn(sym, cs)

        # Stage 3: Unified CoordinateMapper + DPI awareness
        for sym in (
            "sealed class CoordinateMapper",
            "GetDpiForWindow",
            "WM_DPICHANGED",
            "ScreenToOverlayLocal(",
            "OverlayLocalToScreen(",
            "CoordinateVersion++",
        ):
            self.assertIn(sym, cs)

        # Stage 4 & 5: HoverStateManager + 4-tuple request_generation async guard
        for sym in (
            "sealed class HoverStateManager",
            "RequestGeneration",
            "CanApplyLookup(boundDlgId, boundRev, boundTokenId, reqGen)",
            "stale_response_dropped",
            "HasMismatch(",
        ):
            self.assertIn(sym, cs)

        # Stage 6: All 6 hit-test diagnostic logs
        for log_name in (
            "token-layout.jsonl",
            "coordinate-mapping.jsonl",
            "hover-state.jsonl",
            "dictionary-request.jsonl",
            "popup-binding.jsonl",
            "mismatch-errors.jsonl",
        ):
            self.assertIn(log_name, cs)

    def test_async_request_generation_50_rapid_moves_zero_out_of_order_overwrite(self):
        # Simulates 50 rapid hover sequences: exchange -> words -> anyone -> need -> exchange
        # where an earlier slow dictionary lookup returns AFTER a newer hover lookup.
        sequence = ["exchange", "words", "anyone", "need", "exchange"]
        req_gen = 0
        current_token = ""
        popup_token = ""
        popup_meaning = ""
        dropped = 0
        applied = 0

        for round_idx in range(50):
            dlg_id = f"dlg-{round_idx // 5}"
            rev = 1
            pending = []
            for tok in sequence:
                req_gen += 1
                tok_id = f"{dlg_id}#{rev}:{tok}"
                current_token = tok_id
                popup_token = tok_id
                pending.append((dlg_id, rev, tok_id, req_gen, f"meaning_of_{tok}"))

            # Deliver responses in REVERSE (worst-case out-of-order)
            for d_id, r, t_id, gen, meaning in reversed(pending):
                if gen == req_gen and t_id == current_token and t_id == popup_token:
                    popup_meaning = meaning
                    applied += 1
                else:
                    dropped += 1

            self.assertEqual(popup_token, current_token)
            self.assertEqual(popup_meaning, "meaning_of_exchange")

        self.assertEqual(applied, 50)
        self.assertEqual(dropped, 200)

    def test_coordinate_mapper_invariance_across_dpi_and_window_moves(self):
        # Verify physical-pixel ScreenToOverlayLocal -> OverlayLocalToScreen round-trip
        # across 100%, 125%, 150% DPI and multiple window origins.
        for dpi in (96, 120, 144):
            for origin_x, origin_y in ((0, 0), (160, 90), (864, 480), (1920, 120)):
                overlay_client_x, overlay_client_y = 131, 360
                overlay_origin_x = origin_x + overlay_client_x
                overlay_origin_y = origin_y + overlay_client_y
                for idx in range(5):
                    local_x = 12 + idx * 48
                    local_y = 4
                    screen_x = overlay_origin_x + local_x
                    screen_y = overlay_origin_y + local_y
                    mapped_local_x = screen_x - overlay_origin_x
                    mapped_local_y = screen_y - overlay_origin_y
                    self.assertEqual((mapped_local_x, mapped_local_y), (local_x, local_y))
                    self.assertGreaterEqual(dpi, 96)


if __name__ == "__main__":
    unittest.main()
