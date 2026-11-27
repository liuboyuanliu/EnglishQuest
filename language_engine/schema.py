"""Unified English analysis & contextual translation data structures shared across overlays, desktop UI, and all games."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


@dataclass
class TokenSpan:
    word: str
    lemma: str
    start: int
    end: int
    pos: str
    role: str
    phonetic: str = ""
    meaning: str = ""
    contextual_note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SentenceSkeleton:
    pattern_type: str  # 主谓宾 (SVO) | 主系表 (SVC) | 主谓 (SV) | 疑问句 | 否定句
    subject: str
    predicate: str
    object_or_predicative: str = ""
    extras: str = ""
    clauses: list[dict] = field(default_factory=list)
    modifiers: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GrammarItem:
    span: str
    start: int
    end: int
    category: str
    label: str
    explanation: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class KeyExpression:
    """Verified collocation / phrasal verb / idiom / fixed pattern mapped back to source sentence span."""

    text: str
    start: int
    end: int
    category: str  # 固定搭配 | 动词短语 | 习语 | 固定句型 | 介词搭配 | 普通词组 | 从句
    meaning: str
    context_meaning: str
    grammar_note: str
    structure: str = ""
    restriction: str = ""
    example_en: str = ""
    example_zh: str = ""
    tip: str = ""
    verified: bool = True
    confidence: str = "high"  # high | medium | low
    source: str = "kb"  # kb | dict | context | ai
    relevance_score: float = 1.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PhraseDetail:
    text: str
    start: int
    end: int
    phrase_type: str  # 固定句型 | 固定搭配 | 动词短语 | 介词短语 | 介词搭配 | 习语 | 从句 | 普通词组
    verified: bool
    overall_meaning: str
    grammar_note: str
    role_in_sentence: str
    example: str = ""
    example_zh: str = ""
    structure: str = ""
    restriction: str = ""
    breakdown: list[TokenSpan] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["breakdown"] = [b.to_dict() for b in self.breakdown]
        return d


@dataclass
class TranslationContext:
    """Bounded contextual window for accurate dialogue translation without leaking undisplayed text."""

    current_sentence: str
    dialogue_id: str = ""
    dialogue_revision: int = 1
    current_dialogue_text: str = ""
    displayed_text: str = ""
    page_text: str = ""
    context_before: list[str] = field(default_factory=list)
    context_after: list[str] = field(default_factory=list)
    speaker: str = ""
    game: str = ""
    language: str = "auto"
    model_preference: str = "auto"
    selected_text: str = ""
    source_kind: str = "hook_complete"  # hook_complete | displayed | typewriter_partial | page_accumulated
    glossary: dict[str, str] = field(default_factory=dict)
    character_gender: str = ""
    style: str = ""
    glossary_version: str = ""

    def effective_source_text(self) -> str:
        """Select the authoritative text for translation, never mixing undisplayed future lines."""
        if self.source_kind == "displayed" and self.displayed_text.strip():
            return self.displayed_text.strip()
        if self.source_kind == "typewriter_partial" and self.displayed_text.strip():
            return self.displayed_text.strip()
        if self.current_sentence.strip():
            return self.current_sentence.strip()
        if self.current_dialogue_text.strip():
            return self.current_dialogue_text.strip()
        if self.displayed_text.strip():
            return self.displayed_text.strip()
        return self.page_text.strip()

    def bounded_before(self, limit: int = 2) -> list[str]:
        return [s.strip() for s in self.context_before[-limit:] if s and s.strip()]

    def bounded_after(self, limit: int = 1) -> list[str]:
        # Only include already-captured context_after if explicitly provided and not partial typewriter
        if self.source_kind == "typewriter_partial":
            return []
        return [s.strip() for s in self.context_after[:limit] if s and s.strip()]


@dataclass
class TranslationResult:
    """Unified structured translation output shared by overlay translation bar, hover card, and analysis panel."""

    dialogue_id: str
    dialogue_revision: int
    original_text: str
    translated_text: str
    literal_gloss: str = ""
    tone_and_intent: str = ""
    key_expressions: list[KeyExpression] = field(default_factory=list)
    translation_notes: list[str] = field(default_factory=list)
    disambiguation_notes: list[str] = field(default_factory=list)
    context_summary: str = ""
    provider: str = "local_contextual_nmt"
    model: str = "argos-en-zh-1.9+contextual"
    confidence: str = "high"  # high | medium | low
    ambiguity_flag: bool = False
    ambiguity_reason: str = ""
    cached: bool = False
    latency_ms: int = 0
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict:
        return {
            "dialogue_id": self.dialogue_id,
            "dialogue_revision": self.dialogue_revision,
            "original_text": self.original_text,
            "translated_text": self.translated_text,
            "literal_gloss": self.literal_gloss,
            "tone_and_intent": self.tone_and_intent,
            "key_expressions": [k.to_dict() for k in self.key_expressions],
            "translation_notes": list(self.translation_notes),
            "disambiguation_notes": list(self.disambiguation_notes),
            "context_summary": self.context_summary,
            "provider": self.provider,
            "model": self.model,
            "confidence": self.confidence,
            "ambiguity_flag": self.ambiguity_flag,
            "ambiguity_reason": self.ambiguity_reason,
            "cached": self.cached,
            "latency_ms": self.latency_ms,
            "created_at": self.created_at,
        }


@dataclass
class AnalysisResult:
    sentence: str
    selection: str
    selection_start: int
    selection_end: int
    translation: str
    tense_voice: str
    skeleton: SentenceSkeleton
    grammar_structures: list[GrammarItem]
    key_grammar_notes: list[str]
    study_tips: list[str]
    phrase: PhraseDetail | None = None
    tokens: list[TokenSpan] = field(default_factory=list)
    context_note: str = ""
    confidence: str = "high"  # high | medium | low
    source_layer: str = "local_contextual"  # local_nlp | local_contextual | ai_validated
    cached: bool = False
    dialogue_id: str = ""
    dialogue_revision: int = 1
    translation_result: TranslationResult | None = None
    collocations: list[KeyExpression] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "dialogue_id": self.dialogue_id,
            "dialogue_revision": self.dialogue_revision,
            "sentence": self.sentence,
            "selection": self.selection,
            "selection_start": self.selection_start,
            "selection_end": self.selection_end,
            "translation": self.translation,
            "translation_result": self.translation_result.to_dict() if self.translation_result else None,
            "tense_voice": self.tense_voice,
            "skeleton": self.skeleton.to_dict(),
            "grammar_structures": [g.to_dict() for g in self.grammar_structures],
            "key_grammar_notes": list(self.key_grammar_notes),
            "study_tips": list(self.study_tips),
            "phrase": self.phrase.to_dict() if self.phrase else None,
            "collocations": [c.to_dict() for c in self.collocations],
            "tokens": [t.to_dict() for t in self.tokens],
            "context_note": self.context_note,
            "confidence": self.confidence,
            "source_layer": self.source_layer,
            "cached": self.cached,
            # Backwards-compatible summary fields for V0.5/V0.6 overlays
            "segments": [
                {"role": _map_role(g.category), "label": g.label, "text": f"{g.span} — {g.explanation}"}
                for g in self.grammar_structures
            ],
        }


def _map_role(category: str) -> str:
    return {
        "主语": "subject",
        "谓语": "predicate",
        "宾语": "object",
        "宾语从句": "clause",
        "定语从句": "clause",
        "状语从句": "clause",
        "从句": "clause",
        "固定句型": "collocation",
        "固定搭配": "collocation",
        "动词短语": "collocation",
        "介词搭配": "collocation",
        "习语": "collocation",
    }.get(category, "modifier")
