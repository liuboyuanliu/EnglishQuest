"""EnglishQuest V0.8.1 contextual translation, collocation, and sentence analysis engine."""

from .analyzer import EnglishAnalyzer, validate_ai_analysis
from .collocations import (
    COLLOCATION_KB,
    VALID_CATEGORIES,
    extract_sentence_collocations,
    rank_collocations_for_word,
    verify_collocation_consistency,
)
from .context_selector import AdaptiveContextSelector, ContextSelectionDecision
from .game_script_provider import OfficialScriptStore
from .schema import (
    AnalysisResult,
    GrammarItem,
    KeyExpression,
    PhraseDetail,
    SentenceSkeleton,
    TokenSpan,
    TranslationContext,
    TranslationResult,
)
from .translator import (
    LocalContextualNMTProvider,
    LocalOllamaProvider,
    TranslationProvider,
    TranslationService,
    validate_translation_fidelity,
)
from .zh_convert import trad_to_simp

__all__ = [
    "COLLOCATION_KB",
    "VALID_CATEGORIES",
    "AdaptiveContextSelector",
    "AnalysisResult",
    "ContextSelectionDecision",
    "EnglishAnalyzer",
    "GrammarItem",
    "KeyExpression",
    "LocalContextualNMTProvider",
    "LocalOllamaProvider",
    "OfficialScriptStore",
    "PhraseDetail",
    "SentenceSkeleton",
    "TokenSpan",
    "TranslationContext",
    "TranslationProvider",
    "TranslationResult",
    "TranslationService",
    "extract_sentence_collocations",
    "rank_collocations_for_word",
    "trad_to_simp",
    "validate_ai_analysis",
    "validate_translation_fidelity",
    "verify_collocation_consistency",
]
