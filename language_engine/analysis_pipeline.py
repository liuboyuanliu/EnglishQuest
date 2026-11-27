"""Stage 3 Fast Qwen3 Analysis Pipeline:
- LRU AnalysisCache (versioned by model, prompt, glossary, and dialogue text)
- IncrementalStructuredAnalysisParser (strictly emits ONLY complete, schema-validated fields; NEVER partial JSON)
- AnalysisCoordinator (foreground + low-priority background pre-analysis + on-demand phrase analysis,
  in-flight request deduplication, stale request cancellation, TTFT telemetry)
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .schema import TranslationContext

ANALYSIS_FIELDS_STRUCTURED = (
    "source_text",
    "natural_translation",
    "sentence_structure",
    "subject",
    "predicate",
    "object",
    "clauses",
    "grammar_points",
    "contextual_meanings",
    "phrases",
    "collocations",
    "common_mistakes",
    "learning_notes",
)
STR_FIELDS = frozenset(
    {"source_text", "natural_translation", "sentence_structure", "subject", "predicate", "object", "learning_notes"}
)
LIST_FIELDS = frozenset(
    {"clauses", "grammar_points", "contextual_meanings", "phrases", "collocations", "common_mistakes"}
)
PHRASE_ANALYSIS_FIELDS = ("phrase", "meaning", "grammar_role", "contextual_nuance", "common_mistake")

_STOP_EN = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "one",
        "someone",
        "something",
        "sb",
        "sth",
        "verb",
        "noun",
        "adj",
        "adv",
        "prep",
        "conj",
        "clause",
    }
)


def phrase_analysis_schema() -> dict:
    return {
        "type": "object",
        "required": list(PHRASE_ANALYSIS_FIELDS),
        "properties": {
            "phrase": {"type": "string", "maxLength": 160},
            "meaning": {"type": "string", "maxLength": 140},
            "grammar_role": {"type": "string", "maxLength": 140},
            "contextual_nuance": {"type": "string", "maxLength": 180},
            "common_mistake": {"type": "string", "maxLength": 160},
        },
        "additionalProperties": False,
    }


def validate_phrase_analysis(payload: dict, sentence: str, phrase: str) -> dict | None:
    """Validate compact on-demand phrase analysis payload."""
    if not isinstance(payload, dict) or set(payload.keys()) != set(PHRASE_ANALYSIS_FIELDS):
        return None
    for k in PHRASE_ANALYSIS_FIELDS:
        v = payload.get(k)
        if not isinstance(v, str) or not v.strip():
            return None
    cleaned = {k: payload[k].strip()[:220] for k in PHRASE_ANALYSIS_FIELDS}
    cleaned["phrase"] = phrase.strip() or cleaned["phrase"]
    # Guard against echoing Japanese kana as Chinese meaning
    if re.search(r"[ぁ-ゖァ-ヺ]", sentence) and re.search(r"[ぁ-ゖァ-ヺ]{3,}", cleaned["meaning"]):
        return None
    return cleaned


def _ground_filter_list(items: list[str], source_text: str, is_en: bool, src_tokens: set[str]) -> list[str]:
    kept: list[str] = []
    for item in items:
        s = item.strip()
        if not s:
            continue
        if is_en:
            head = re.split(r"[:：(\（—\-]", s, maxsplit=1)[0]
            latin_words = [w for w in re.findall(r"[a-z]{3,}", head.lower()) if w not in _STOP_EN]
            if latin_words and not any(
                w in src_tokens
                or any(st.startswith(w[:4]) or w.startswith(st[:4]) for st in src_tokens if len(st) >= 4)
                for w in latin_words
            ):
                continue
        kept.append(s)
    return kept


class IncrementalStructuredAnalysisParser:
    """Safely extracts and validates completed top-level JSON fields from a streaming Qwen3 token stream.

    Strict invariant: NEVER emits incomplete strings, incomplete arrays, or unvalidated JSON fragments.
    """

    def __init__(self, source_text: str, language: str = ""):
        self.source_text = (source_text or "").strip()
        self.language = language
        self._is_ja = language == "ja" or bool(re.search(r"[ぁ-ゖァ-ヺ]", self.source_text))
        self._is_en = (not self._is_ja) and bool(re.search(r"[A-Za-z]", self.source_text))
        self._src_tokens = set(re.findall(r"[a-z]+", self.source_text.lower()))
        self._buf = ""
        self._validated: dict[str, Any] = {}
        self._seen_keys: set[str] = set()

    @property
    def validated_fields(self) -> dict[str, Any]:
        return dict(self._validated)

    @property
    def progress(self) -> float:
        return round(min(1.0, len(self._validated) / len(ANALYSIS_FIELDS_STRUCTURED)), 2)

    def feed(self, chunk: str) -> dict[str, Any]:
        """Append a streaming chunk and return ONLY newly completed & validated fields."""
        if not chunk:
            return {}
        self._buf += chunk
        newly_validated: dict[str, Any] = {}
        for key, raw_val in self._extract_completed_top_level_pairs():
            if key in self._seen_keys:
                continue
            self._seen_keys.add(key)
            val = self._validate_field(key, raw_val)
            if val is not None:
                self._validated[key] = val
                newly_validated[key] = val
        return newly_validated

    def _extract_completed_top_level_pairs(self) -> list[tuple[str, Any]]:
        """Scan buffered JSON text and parse only top-level key:value pairs whose closing delimiter arrived."""
        s = self._buf
        start = s.find("{")
        if start < 0:
            return []
        i = start + 1
        n = len(s)
        pairs: list[tuple[str, Any]] = []

        while i < n:
            # Skip whitespace & commas between top-level fields
            while i < n and s[i] in " \t\r\n,":
                i += 1
            if i >= n or s[i] == "}":
                break
            if s[i] != '"':
                break
            # Parse key string
            key_end = self._scan_string(s, i)
            if key_end < 0:
                break
            try:
                key = json.loads(s[i : key_end + 1])
            except ValueError:
                break
            i = key_end + 1
            while i < n and s[i] in " \t\r\n":
                i += 1
            if i >= n or s[i] != ":":
                break
            i += 1
            while i < n and s[i] in " \t\r\n":
                i += 1
            if i >= n:
                break

            val_start = i
            val_end = self._scan_value(s, val_start)
            if val_end < 0:
                break  # Value not yet complete! Wait for more tokens.

            # Require a confirmed delimiter after the value (',' or '}') or closed string/array/object
            after = val_end + 1
            while after < n and s[after] in " \t\r\n":
                after += 1
            # For primitive tokens (numbers/bools/null), require explicit delimiter; for strings/arrays/objects, closing quote/bracket is definitive
            if s[val_start] not in ('"', "[", "{") and (after >= n or s[after] not in (",", "}")):
                break

            try:
                parsed = json.loads(s[val_start : val_end + 1])
            except ValueError:
                break
            pairs.append((str(key), parsed))
            i = after
        return pairs

    @staticmethod
    def _scan_string(s: str, start: int) -> int:
        i = start + 1
        n = len(s)
        escaped = False
        while i < n:
            ch = s[i]
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                return i
            i += 1
        return -1

    def _scan_value(self, s: str, start: int) -> int:
        n = len(s)
        if start >= n:
            return -1
        ch = s[start]
        if ch == '"':
            return self._scan_string(s, start)
        if ch in ("[", "{"):
            close = "]" if ch == "[" else "}"
            depth = 0
            i = start
            in_str = False
            escaped = False
            while i < n:
                c = s[i]
                if in_str:
                    if escaped:
                        escaped = False
                    elif c == "\\":
                        escaped = True
                    elif c == '"':
                        in_str = False
                else:
                    if c == '"':
                        in_str = True
                    elif c == ch:
                        depth += 1
                    elif c == close:
                        depth -= 1
                        if depth == 0:
                            return i
                i += 1
            return -1
        # Primitive value
        i = start
        while i < n and s[i] not in ",} \t\r\n":
            i += 1
        return i - 1 if i > start else -1

    def _validate_field(self, key: str, value: Any) -> Any | None:
        if key in STR_FIELDS:
            if not isinstance(value, str):
                return None
            cleaned = value.strip()
            if key == "source_text":
                return self.source_text or cleaned
            if key == "natural_translation":
                if not cleaned:
                    return None
                if self._is_ja and re.search(r"[ぁ-ゖァ-ヺ]{2,}", cleaned):
                    return None
                return cleaned[:240]
            if key == "sentence_structure":
                return cleaned[:160] if cleaned else None
            return cleaned[:180]
        if key in LIST_FIELDS:
            if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                return None
            if key in ("phrases", "collocations"):
                return _ground_filter_list(value, self.source_text, self._is_en, self._src_tokens)
            return [x.strip()[:120] for x in value if x.strip()]
        return None


class AnalysisCache:
    """Thread-safe bounded LRU cache for Qwen3 sentence & phrase analysis."""

    def __init__(self, max_entries: int = 256):
        self._max = max(16, max_entries)
        self._store: OrderedDict[str, dict] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def make_key(
        ctx: TranslationContext,
        *,
        model_fingerprint: str = "",
        prompt_version: str = "",
        mode: str = "sentence",
        selection: str = "",
    ) -> str:
        payload = {
            "src": ctx.effective_source_text(),
            "sel": (selection or ctx.selected_text or "").strip(),
            "lang": ctx.language,
            "game": ctx.game,
            "mode": mode,
            "model": model_fingerprint,
            "prompt": prompt_version,
            "gloss_ver": ctx.glossary_version,
        }
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    def get(self, key: str) -> dict | None:
        with self._lock:
            val = self._store.get(key)
            if val is None:
                self.misses += 1
                return None
            self.hits += 1
            self._store.move_to_end(key)
            return json.loads(json.dumps(val, ensure_ascii=False))

    def put(self, key: str, value: dict) -> None:
        if not value:
            return
        with self._lock:
            self._store[key] = json.loads(json.dumps(value, ensure_ascii=False))
            self._store.move_to_end(key)
            while len(self._store) > self._max:
                self._store.popitem(last=False)

    def stats(self) -> dict:
        with self._lock:
            total = self.hits + self.misses
            return {
                "entries": len(self._store),
                "hits": self.hits,
                "misses": self.misses,
                "hit_rate": round(self.hits / total, 4) if total else 0.0,
            }


@dataclass
class _AnalysisJob:
    job_id: str
    cache_key: str
    dialogue_id: str
    dialogue_revision: int
    priority: str  # "foreground" | "background" | "phrase"
    created_mono: float
    cancel_event: threading.Event = field(default_factory=threading.Event)
    done: bool = False
    cancelled: bool = False
    cached: bool = False
    partial_fields: dict[str, Any] = field(default_factory=dict)
    progress: float = 0.0
    result: dict | None = None
    error: str = ""
    ttft_ms: int | None = None
    total_ms: int = 0


class AnalysisCoordinator:
    """Coordinates cached, deduplicated, cancellable, staged-streaming Qwen3 analysis."""

    def __init__(
        self,
        runner: Callable[[TranslationContext, str, threading.Event, Callable[[dict, float], None]], dict],
        *,
        phrase_runner: Callable[[TranslationContext, str, threading.Event], dict] | None = None,
        cache: AnalysisCache | None = None,
        model_fingerprint_fn: Callable[[], str] | None = None,
        prompt_version: str = "v0.8.3-staged",
    ):
        self._runner = runner
        self._phrase_runner = phrase_runner
        self.cache = cache or AnalysisCache()
        self._fp_fn = model_fingerprint_fn or (lambda: "qwen3-4b-instruct-2507")
        self._prompt_version = prompt_version
        self._lock = threading.Lock()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="eq-analysis")
        self._jobs: dict[str, _AnalysisJob] = {}
        self._inflight_by_key: dict[str, str] = {}
        self._dedup_hits = 0
        self._cancelled_count = 0
        self._preanalysis_completed = 0
        self._ttft_samples: list[int] = []
        self._total_samples: list[int] = []

    def _prune_old_jobs(self) -> None:
        now = time.monotonic()
        stale = [jid for jid, j in self._jobs.items() if j.done and (now - j.created_mono) > 180]
        for jid in stale:
            self._jobs.pop(jid, None)

    def submit_foreground(self, ctx: TranslationContext, translation: str = "") -> str:
        """Submit high-priority user-requested analysis: checks cache, coalesces duplicates, cancels stale jobs."""
        key = self.cache.make_key(
            ctx,
            model_fingerprint=self._fp_fn(),
            prompt_version=self._prompt_version,
            mode="sentence",
        )
        cached = self.cache.get(key)
        if cached is not None:
            jid = uuid.uuid4().hex
            job = _AnalysisJob(
                job_id=jid,
                cache_key=key,
                dialogue_id=ctx.dialogue_id,
                dialogue_revision=ctx.dialogue_revision,
                priority="foreground",
                created_mono=time.monotonic(),
                done=True,
                cached=True,
                progress=1.0,
                result=cached,
                ttft_ms=0,
                total_ms=0,
            )
            with self._lock:
                self._prune_old_jobs()
                self._jobs[jid] = job
            return jid

        with self._lock:
            self._prune_old_jobs()
            # 1. Deduplicate against identical in-flight job (including promoting background pre-analysis!)
            existing_id = self._inflight_by_key.get(key)
            if existing_id and existing_id in self._jobs:
                existing = self._jobs[existing_id]
                if not existing.cancelled and not existing.done:
                    existing.priority = "foreground"
                    self._dedup_hits += 1
                    return existing_id

            # 2. Cancel older superseded foreground/background jobs so the new sentence runs immediately
            for other in self._jobs.values():
                if (
                    not other.done
                    and not other.cancelled
                    and other.cache_key != key
                    and other.priority in ("foreground", "background")
                ):
                    other.cancel_event.set()
                    other.cancelled = True
                    self._cancelled_count += 1

            jid = uuid.uuid4().hex
            job = _AnalysisJob(
                job_id=jid,
                cache_key=key,
                dialogue_id=ctx.dialogue_id,
                dialogue_revision=ctx.dialogue_revision,
                priority="foreground",
                created_mono=time.monotonic(),
            )
            self._jobs[jid] = job
            self._inflight_by_key[key] = jid

        self._pool.submit(self._run_sentence_job, job, ctx, translation)
        return jid

    def submit_preanalysis(self, ctx: TranslationContext, translation: str = "") -> str | None:
        """Low-priority background pre-analysis for settled dialogue; skipped if cached or foreground busy."""
        if not ctx.effective_source_text():
            return None
        key = self.cache.make_key(
            ctx,
            model_fingerprint=self._fp_fn(),
            prompt_version=self._prompt_version,
            mode="sentence",
        )
        if self.cache.get(key) is not None:
            return None
        with self._lock:
            self._prune_old_jobs()
            # Never compete with active foreground user analysis
            if any(
                not j.done and not j.cancelled and j.priority in ("foreground", "phrase") for j in self._jobs.values()
            ):
                return None
            if key in self._inflight_by_key:
                return self._inflight_by_key[key]
            # Cancel older background pre-analysis for previous dialogue
            for other in self._jobs.values():
                if not other.done and not other.cancelled and other.priority == "background":
                    other.cancel_event.set()
                    other.cancelled = True
                    self._cancelled_count += 1
            jid = uuid.uuid4().hex
            job = _AnalysisJob(
                job_id=jid,
                cache_key=key,
                dialogue_id=ctx.dialogue_id,
                dialogue_revision=ctx.dialogue_revision,
                priority="background",
                created_mono=time.monotonic(),
            )
            self._jobs[jid] = job
            self._inflight_by_key[key] = jid

        self._pool.submit(self._run_sentence_job, job, ctx, translation)
        return jid

    def submit_phrase_analysis(self, ctx: TranslationContext, phrase: str) -> str:
        """On-demand compact phrase analysis (cached & deduplicated)."""
        phrase_clean = (phrase or "").strip()
        key = self.cache.make_key(
            ctx,
            model_fingerprint=self._fp_fn(),
            prompt_version=self._prompt_version,
            mode="phrase",
            selection=phrase_clean,
        )
        cached = self.cache.get(key)
        if cached is not None:
            jid = uuid.uuid4().hex
            job = _AnalysisJob(
                job_id=jid,
                cache_key=key,
                dialogue_id=ctx.dialogue_id,
                dialogue_revision=ctx.dialogue_revision,
                priority="phrase",
                created_mono=time.monotonic(),
                done=True,
                cached=True,
                progress=1.0,
                result=cached,
                ttft_ms=0,
                total_ms=0,
            )
            with self._lock:
                self._jobs[jid] = job
            return jid

        with self._lock:
            existing_id = self._inflight_by_key.get(key)
            if existing_id and existing_id in self._jobs and not self._jobs[existing_id].cancelled:
                self._dedup_hits += 1
                return existing_id
            # Cancel background pre-analysis so phrase lookup isn't blocked
            for other in self._jobs.values():
                if not other.done and not other.cancelled and other.priority == "background":
                    other.cancel_event.set()
                    other.cancelled = True
                    self._cancelled_count += 1
            jid = uuid.uuid4().hex
            job = _AnalysisJob(
                job_id=jid,
                cache_key=key,
                dialogue_id=ctx.dialogue_id,
                dialogue_revision=ctx.dialogue_revision,
                priority="phrase",
                created_mono=time.monotonic(),
            )
            self._jobs[jid] = job
            self._inflight_by_key[key] = jid

        self._pool.submit(self._run_phrase_job, job, ctx, phrase_clean)
        return jid

    def cancel_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job and not job.done and not job.cancelled:
                job.cancel_event.set()
                job.cancelled = True
                self._cancelled_count += 1
                return True
            return False

    def cancel_stale(self, active_dialogue_id: str = "", active_revision: int = 0) -> int:
        cancelled = 0
        with self._lock:
            for job in self._jobs.values():
                if job.done or job.cancelled:
                    continue
                if active_dialogue_id and (
                    job.dialogue_id != active_dialogue_id or job.dialogue_revision < active_revision
                ):
                    job.cancel_event.set()
                    job.cancelled = True
                    self._cancelled_count += 1
                    cancelled += 1
        return cancelled

    def _run_sentence_job(self, job: _AnalysisJob, ctx: TranslationContext, translation: str) -> None:
        t0 = time.monotonic()

        def on_partial(fields: dict, progress: float) -> None:
            if not fields or job.cancel_event.is_set():
                return
            with self._lock:
                job.partial_fields.update(fields)
                job.progress = max(job.progress, min(0.95, float(progress)))
                if job.ttft_ms is None:
                    job.ttft_ms = round((time.monotonic() - t0) * 1000)

        try:
            if job.cancel_event.is_set():
                with self._lock:
                    job.cancelled = True
                    job.done = True
                return
            res = self._runner(ctx, translation, job.cancel_event, on_partial)
            elapsed = round((time.monotonic() - t0) * 1000)
            with self._lock:
                job.total_ms = elapsed
                if job.cancel_event.is_set() or job.cancelled:
                    job.cancelled = True
                    job.done = True
                elif isinstance(res, dict) and res:
                    if job.ttft_ms is None:
                        job.ttft_ms = elapsed
                    job.result = res
                    job.progress = 1.0
                    job.done = True
                    self.cache.put(job.cache_key, res)
                    self._ttft_samples.append(job.ttft_ms)
                    self._total_samples.append(elapsed)
                    if len(self._ttft_samples) > 100:
                        self._ttft_samples.pop(0)
                        self._total_samples.pop(0)
                    if job.priority == "background":
                        self._preanalysis_completed += 1
                else:
                    job.error = "未能生成有效结构化分析结果。"
                    job.done = True
        except Exception as exc:
            with self._lock:
                job.error = str(exc)
                job.done = True
        finally:
            with self._lock:
                if self._inflight_by_key.get(job.cache_key) == job.job_id:
                    self._inflight_by_key.pop(job.cache_key, None)

    def _run_phrase_job(self, job: _AnalysisJob, ctx: TranslationContext, phrase: str) -> None:
        t0 = time.monotonic()
        try:
            if not self._phrase_runner or job.cancel_event.is_set():
                with self._lock:
                    job.cancelled = job.cancel_event.is_set()
                    job.error = "" if job.cancelled else "短语深度分析不可用"
                    job.done = True
                return
            res = self._phrase_runner(ctx, phrase, job.cancel_event)
            elapsed = round((time.monotonic() - t0) * 1000)
            with self._lock:
                job.total_ms = elapsed
                job.ttft_ms = elapsed
                if job.cancel_event.is_set() or job.cancelled:
                    job.cancelled = True
                    job.done = True
                elif isinstance(res, dict) and res:
                    job.result = res
                    job.progress = 1.0
                    job.done = True
                    self.cache.put(job.cache_key, res)
                else:
                    job.error = "未能生成有效短语分析结果。"
                    job.done = True
        except Exception as exc:
            with self._lock:
                job.error = str(exc)
                job.done = True
        finally:
            with self._lock:
                if self._inflight_by_key.get(job.cache_key) == job.job_id:
                    self._inflight_by_key.pop(job.cache_key, None)

    def poll(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return {"error": "分析请求已过期。"}
            elapsed = round((time.monotonic() - job.created_mono) * 1000)
            if job.cancelled:
                return {
                    "pending": False,
                    "cancelled": True,
                    "error": "分析请求已被新对白取消。",
                    "dialogue_id": job.dialogue_id,
                    "dialogue_revision": job.dialogue_revision,
                }
            if not job.done:
                stage = "streaming_validated" if job.partial_fields else "analyzing"
                return {
                    "pending": True,
                    "stage": stage,
                    "progress": job.progress,
                    "partial_fields": dict(job.partial_fields),
                    "ttft_ms": job.ttft_ms,
                    "elapsed_ms": elapsed,
                    "dialogue_id": job.dialogue_id,
                    "dialogue_revision": job.dialogue_revision,
                }
            if job.error:
                return {
                    "pending": False,
                    "error": job.error,
                    "dialogue_id": job.dialogue_id,
                    "dialogue_revision": job.dialogue_revision,
                }
            return {
                "pending": False,
                "stage": "complete",
                "cached": job.cached,
                "progress": 1.0,
                "ttft_ms": job.ttft_ms,
                "total_ms": job.total_ms,
                "result": job.result,
                "dialogue_id": job.dialogue_id,
                "dialogue_revision": job.dialogue_revision,
            }

    def stats(self) -> dict:
        with self._lock:
            avg_ttft = round(sum(self._ttft_samples) / len(self._ttft_samples)) if self._ttft_samples else 0
            avg_total = round(sum(self._total_samples) / len(self._total_samples)) if self._total_samples else 0
            return {
                "cache": self.cache.stats(),
                "dedup_hits": self._dedup_hits,
                "cancelled_jobs": self._cancelled_count,
                "preanalysis_completed": self._preanalysis_completed,
                "avg_ttft_ms": avg_ttft,
                "avg_total_ms": avg_total,
            }

    def close(self) -> None:
        with self._lock:
            for j in self._jobs.values():
                if not j.done:
                    j.cancel_event.set()
                    j.cancelled = True
        self._pool.shutdown(wait=False, cancel_futures=True)
