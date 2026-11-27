"""Receive only live, game-attributed text hook events from the local GSM TextFeed."""

import json
import os
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from dialogue_assembly import DialogueAssembler, decode_ligatures
from vendor.websocket import WebSocketException, WebSocketTimeoutException, create_connection


class HookFeed:
    def __init__(self, exe, version, reference=None):
        self.exe = Path(exe).name.casefold()
        self.version = version
        self.latest = None
        self.connected = False
        self.assembler = None
        if reference is not None:
            try:
                gap = min(5000, max(100, int(os.getenv("EQ_HOOK_FRAGMENT_GAP_MS", "400"))))
            except ValueError:
                gap = 400
            self.assembler = DialogueAssembler(reference, gap)
        self.recent = deque(maxlen=128)
        self.revisions = {}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.receive, daemon=True)
        self.thread.start()

    def accept(self, event):
        started = time.perf_counter_ns()
        kind = event.get("event", "")
        row = event.get("data") or {}
        if not isinstance(row, dict) or row.get("source") != "texthook":
            return
        source = row.get("source_display_name") or ""
        if not isinstance(source, str):
            return
        if self.exe not in [part.strip().casefold() for part in source.split("·")]:
            return
        if kind == "text_v2_expire":
            if self.latest and self.latest["id"] == row.get("id"):
                self.latest = None
        elif (
            kind in ("text_v2_append", "text_v2_update", "text_v2_freeze")
            and row.get("id")
            and isinstance(row.get("text"), str)
        ):
            raw = row.get("raw_text", row["text"])
            # GSM sends Unicode JSON. Remove embedded C0 controls except whitespace; keep punctuation and quotes.
            display = "".join(c for c in row["text"] if c in "\t\n\r" or ord(c) >= 32 and ord(c) != 127)
            if not display and not getattr(self, "assembler", None):
                return
            captured_at = row.get("captured_at", "")
            received_at = time.time_ns()
            try:
                gsm_to_feed_ms = (received_at / 1e9 - datetime.fromisoformat(captured_at).timestamp()) * 1000
            except (ValueError, TypeError):
                gsm_to_feed_ms = None
            assembler = getattr(self, "assembler", None)
            if assembler is not None:
                if self.revisions.get(row["id"]) == raw:
                    return
                self.revisions[row["id"]] = raw
                if len(self.revisions) > 256:
                    self.revisions.pop(next(iter(self.revisions)))
                current_id = (row.get("session_id"), row.get("source_instance"), source)
                raw_display = (
                    "".join(c for c in raw if c in "\t\n\r" or ord(c) >= 32 and ord(c) != 127)
                    if isinstance(raw, str)
                    else display
                )
                # raw_text retains boundary whitespace when GSM processing trims it.
                decoded = decode_ligatures(raw_display)
                assembly = assembler.push(decoded, current_id, time.monotonic(), captured_at)
                self.recent.append(
                    {
                        "id": row["id"],
                        "observation_ids": row.get("observation_ids", []),
                        "revision": row.get("revision"),
                        "captured_at": captured_at,
                        "received_at_ns": received_at,
                        "gsm_capture_to_feed_ms": gsm_to_feed_ms,
                        "source": source,
                        "raw": raw,
                        "processed": display,
                        "decoded": decoded,
                        "complete": assembly.text if assembly else None,
                    }
                )
                if not assembly:
                    return
                display, captured_at = assembly.text, assembly.first_at
            self.latest = {
                "id": row["id"],
                "text": display,
                "raw_text": raw,
                "hook_event": kind,
                "source": source,
                "scene": row.get("scene", ""),
                "version": self.version,
                "feed_processing_us": (time.perf_counter_ns() - started) // 1000,
                "captured_at": captured_at,
                "gsm_capture_to_feed_ms": gsm_to_feed_ms,
                "observation_ids": row.get("observation_ids", []),
            }

    def receive(self):
        while not self.stop.is_set():
            sock = None
            try:
                port = int(os.getenv("EQ_GSM_PORT", "7275"))
                sock = create_connection(f"ws://127.0.0.1:{port}/ws/texthooker", timeout=1, http_no_proxy=["127.0.0.1"])
                self.connected = True
                sock.send(json.dumps({"event": "text_v2_snapshot_request", "max_lines": 1}))
                while not self.stop.is_set():
                    try:
                        payload = sock.recv()
                    except WebSocketTimeoutException:
                        continue
                    if not payload:
                        break
                    event = json.loads(payload)
                    if isinstance(event, dict):
                        self.accept(event)
            except (OSError, ValueError, WebSocketException):
                pass
            finally:
                self.connected = False
                self.latest = None
                if self.assembler:
                    self.assembler.reset()
                self.revisions.clear()
                if sock:
                    sock.close(timeout=0)
            self.stop.wait(1)

    def close(self):
        self.stop.set()
