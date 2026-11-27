"""Adaptive context selection for bilingual (EN/JA -> ZH-CN) local LLM translation.

Classifies each dialogue line into one or more pragmatic categories:
- standalone            (独立句)
- ambiguous_word        (多义词句)
- pronoun_reference     (代词指代句)
- ja_omitted_subject    (日语省略主语句)
- continuous_dialogue   (连续对白)
- glossary_sensitive    (术语敏感句)
- multi_speaker         (多角色对话)

Ordinary standalone lines default to single-sentence translation to maximize speed and
prevent irrelevant history from poisoning translations (especially Sakura 7B pronoun drift).
Only relevant prior lines are injected when genuine contextual need exists.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .schema import TranslationContext

CATEGORY_LABELS = {
    "standalone": "独立句",
    "ambiguous_word": "多义词句",
    "pronoun_reference": "代词指代句",
    "ja_omitted_subject": "日语省略主语句",
    "continuous_dialogue": "连续对白",
    "glossary_sensitive": "术语敏感句",
    "multi_speaker": "多角色对话",
}

# --- English linguistic patterns ---
_EN_AMBIGUOUS_TERMS = (
    "waiting room",
    "discharge",
    "discharged",
    "admitted",
    "ward",
    "floor",
    "charge",
    "charged",
    "trial",
    "court",
    "case",
    "bar",
    "bank",
    "spring",
    "board",
    "station",
    "cell",
    "check",
    "match",
    "order",
    "pass",
    "play",
    "present",
    "record",
    "ring",
    "seal",
    "shot",
    "sign",
    "stage",
    "suit",
    "term",
    "track",
    "tracks",
    "train",
    "watch",
    "wave",
    "letter",
    "note",
    "line",
    "party",
    "plant",
    "plot",
    "post",
    "press",
    "pupil",
    "scale",
    "school",
    "score",
    "sentence",
    "shift",
    "sink",
    "spirit",
    "spot",
    "staff",
    "stand",
    "state",
    "stock",
    "strike",
    "subject",
    "table",
    "tap",
    "tear",
    "tie",
    "tip",
    "toast",
    "trunk",
    "yard",
    "panel",
    "light",
    "cold",
)
_EN_AMBIGUOUS_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w in sorted(_EN_AMBIGUOUS_TERMS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

_EN_DOMAIN_CUES = {
    "medical": re.compile(
        r"\b(?:hospital|hospitalized|clinic|doctor|nurse|patient|ward|bed|pill|medicine|outpatient|hospice|discharge|admitted|7th\s+floor|surgery|symptom|illness|fever|iv)\b",
        re.IGNORECASE,
    ),
    "rail": re.compile(
        r"\b(?:train|station|platform|ticket|rail|railway|subway|carriage|express|departure|track|tracks|conductor|commuter)\b",
        re.IGNORECASE,
    ),
    "air": re.compile(
        r"\b(?:airport|flight|gate|boarding|airline|plane|runway|terminal|luggage|pilot|passport)\b",
        re.IGNORECASE,
    ),
    "legal": re.compile(
        r"\b(?:court|judge|trial|jury|lawyer|verdict|guilty|innocent|witness|testimony|evidence|murder|suspect|detective|alibi|crime|culprit|execution)\b",
        re.IGNORECASE,
    ),
    "school": re.compile(
        r"\b(?:school|class|classmate|teacher|exam|midterm|midterms|semester|textbook|club|classroom|uniform|homework|student|grade|swimming\s+class)\b",
        re.IGNORECASE,
    ),
    "finance": re.compile(
        r"\b(?:bank|account|loan|money|cash|deposit|withdraw|interest|coin|yen|dollar|bill|pay|debt|credit|vault)\b",
        re.IGNORECASE,
    ),
    "stage": re.compile(
        r"\b(?:stage|curtain|audience|theater|theatre|concert|actor|actress|rehearsal|encore|spotlight|orchestra|script)\b",
        re.IGNORECASE,
    ),
    "nature": re.compile(
        r"\b(?:river|lake|mountain|forest|snow|rain|season|winter|summer|autumn|fall|spring|flower|bloom|sea|ocean|wind|sky|clouds)\b",
        re.IGNORECASE,
    ),
    "tech": re.compile(
        r"\b(?:battery|charger|power|voltage|circuit|cable|server|terminal|code|screen|signal|radio|electronic|bulletin|panel|license)\b",
        re.IGNORECASE,
    ),
}

_EN_PRONOUN_RE = re.compile(
    r"\b(?:he|him|his|she|her|hers|they|them|their|theirs|it|its|this|that|these|those|there|such)\b",
    re.IGNORECASE,
)
_EN_CONTINUATION_RE = re.compile(
    r"^(?:[\"'`“‘(]*\s*)(?:(?:and|but|or|so|yet|then|still|also|besides|anyway|however|though|although|even\s+so|well|wait|no|yes)\b|(?:\.\.\.|…|—|--))",
    re.IGNORECASE,
)
_EN_LOWERCASE_START_RE = re.compile(r"^(?:[\"'`“‘(]*\s*)[a-z]")
_EN_ELLIPTICAL_START_RE = re.compile(
    r"^(?:[\"'`“‘]*)(?:at\s+some\s+point|in\s+the\s+midst|for\s+those\s+who|became|turned\s+to|started|passed|hospitalized|discharged)\b",
    re.IGNORECASE,
)
_SPEAKER_PREFIX_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_ .-]{0,24}|[一-鿿ぁ-ゖァ-ヺ]{1,12})\s*[:：]\s*\S")
_EN_PROPER_NOUN_RE = re.compile(r"(?<!^)(?<![.!?\"'`“‘]\s)\b[A-Z][a-z]{2,}\b")
_EN_PERSON_CUES_RE = re.compile(
    r"\b(?:he|she|man|woman|boy|girl|doctor|nurse|mother|father|brother|sister|friend|classmate|teacher|stranger|protagonist|everyone|someone|nobody)\b",
    re.IGNORECASE,
)

# --- Japanese linguistic patterns ---
_JA_AMBIGUOUS_RE = re.compile(
    r"(?:待合室|かける|掛ける|とる|取る|つく|付く|着く|あう|合う|会う|ひく|引く|きる|切る|たつ|立つ|おく|置く|はし|あめ|かみ|さけ|はな|せい|わけ|ところ|ほう|さき|あと|うち|もと|こと|もの)"
)
_JA_DEMONSTRATIVE_RE = re.compile(
    r"(?:それ|これ|あれ|その|この|あの|そこ|ここ|あそこ|彼|彼女|あいつ|そいつ|こいつ|あの人|その人|あの子|その子|その件|そんな|そう|こう|ああ|そちら|こちら|あちら)"
)
_JA_EXPLICIT_SUBJECT_RE = re.compile(
    r"(?:私|わたし|ワタシ|僕|ぼく|ボク|俺|おれ|オレ|わし|ワシ|あたし|うち|自分|私たち|わたしたち|僕たち|俺たち|"
    r"あなた|あんた|君|きみ|キミ|お前|おまえ|貴方|貴様|てめえ|"
    r"彼|彼女|あいつ|そいつ|こいつ|あの人|その人|みんな|誰も|誰か|みんな|"
    r"[一-鿿ァ-ヺ]{1,8}(?:は|が|も))"
)
_JA_MAIN_CLAUSE_SUBJECT_CHECK = re.compile(
    r"(?:私|わたし|僕|ぼく|俺|おれ|わし|あたし|私たち|僕たち|俺たち|あなた|あんた|君|きみ|お前|おまえ|彼|彼女|あいつ|あの人|みんな|誰も|誰か)"
)
_JA_HEARSAY_RE = re.compile(r"(?:そうです|そうだ|って(?:。|$)|らしい|みたいだ|とのこと|と言っていた|と言った)")
_JA_SPOKEN_DIALOGUE_RE = re.compile(
    r"(?:の[？?]?$|のに[。！!]?$|よ[。！!]?$|ね[。！!]?$|かな[。？?]?$|じゃん[。！!]?$|ってば|わよ|かしら|"
    r"ないよ|ないの|ないか|ませんか|ですか|ください|ちょうだい|てくれ|てくれる|たくない|たい[。！!]?$|"
    r"こっち|そっち|まさか|べつに|別に|やっぱり|ほら|ええ、|うん、|いや、)"
)
_JA_CONTINUATION_RE = re.compile(
    r"^(?:[「『（(]*)(?:でも|だけど|しかし|それで|それに|だから|だって|というか|なら|じゃあ|じゃ|すると|そして|ただ|それでも|やっぱり|……|…|――|—|いや、|うん、|ええ、|そう、)"
)
_JA_NEUTRAL_NARRATION_RE = re.compile(
    r"(?:友人|隣人|相手|客|係員|仲間|受付の人|店員|見張り|職員|誰か|みんな)(?:は|が|に|を|から)"
)
_JA_EXPLICIT_GENDERED_REFERENT_RE = re.compile(
    r"(?:彼|彼女|兄|弟|父|母|姉|妹|お兄ちゃん|お姉ちゃん|お母さん|お父さん|少年|少女|男|女|男性|女性|先生|部長|先輩|後輩|隊長|陛下|師匠)"
)
_JA_NARRATION_END_RE = re.compile(r"(?:た|だった|ている|ていた|いた|した|れた|った)[。.]?$")
_JA_DIRECT_SPEECH_Q_RE = re.compile(
    r"(?:どうした(?:んだ|の|んですか)?[？?]?$|言ってるの[？?]?$|納得してるの[？?]?$|あるの[？?]?$|"
    r"だろうか?[。？?]?$|ないだろう[。！!]?$|でしょう[。？?]?$|じゃないか[。？?]?$|なのか[。？?]?$)"
)
_JA_CONCRETE_OBJ_LOC_DEMO_RE = re.compile(r"(?:それ|これ|あれ|そこ|ここ|あそこ|その件|この件|あの件)")


def detect_language_hint(ctx: TranslationContext) -> str:
    """Detect EN or JA for TranslationContext, falling back to history/Latin hints for numeric lines."""
    if ctx.language in ("en", "ja"):
        return ctx.language
    text = ctx.effective_source_text()
    if re.search(r"[ぁ-ゖァ-ヺｦ-ﾟ]", text):
        return "ja"
    if re.search(r"[A-Za-z]", text) and not re.search(r"[一-鿿]", text):
        return "en"
    # Stage-1 fix: numeric/symbol-only lines (e.g. "`237. 237.'") inherit from prior dialogue
    for prev in reversed(ctx.bounded_before(3)):
        if re.search(r"[ぁ-ゖァ-ヺｦ-ﾟ]", prev):
            return "ja"
        if re.search(r"[A-Za-z]", prev) and not re.search(r"[一-鿿]", prev):
            return "en"
    if text and not re.search(r"[一-鿿]", text) and re.search(r"[0-9A-Za-z]", text):
        return "en"
    return ""


@dataclass
class ContextSelectionDecision:
    category: str
    categories: list[str]
    inject_context: bool
    selected_history: list[str] = field(default_factory=list)
    selected_glossary: dict[str, str] = field(default_factory=dict)
    pronoun_guard: bool = False
    reason: str = ""
    language: str = ""

    def to_dict(self) -> dict:
        return {
            "category": self.category,
            "category_label": CATEGORY_LABELS.get(self.category, self.category),
            "categories": list(self.categories),
            "inject_context": self.inject_context,
            "selected_history_count": len(self.selected_history),
            "selected_glossary_count": len(self.selected_glossary),
            "pronoun_guard": self.pronoun_guard,
            "reason": self.reason,
            "language": self.language,
        }


class AdaptiveContextSelector:
    """Selects minimal, relevant prior dialogue lines only when genuine contextual need exists."""

    def __init__(self, max_history: int = 2, max_glossary: int = 12):
        self.max_history = max(1, min(3, max_history))
        self.max_glossary = max(1, max_glossary)

    def select(self, ctx: TranslationContext) -> ContextSelectionDecision:
        text = ctx.effective_source_text()
        lang = detect_language_hint(ctx)
        history = [line[:400] for line in ctx.bounded_before(3)]
        matched_glossary = self._match_glossary(text, ctx.glossary or {})

        categories: list[str] = []
        if matched_glossary:
            categories.append("glossary_sensitive")

        if self._is_multi_speaker(ctx, text, history):
            categories.append("multi_speaker")

        if self._is_continuous_dialogue(text, lang, history):
            categories.append("continuous_dialogue")

        if self._has_pronoun_reference(text, lang):
            categories.append("pronoun_reference")

        if lang == "ja" and self._is_ja_omitted_subject(text):
            categories.append("ja_omitted_subject")

        if self._has_ambiguous_word(text, lang):
            categories.append("ambiguous_word")

        # Determine which prior lines (if any) are genuinely helpful
        selected_history: list[str] = []
        pronoun_guard = False
        reasons: list[str] = []

        if history:
            if lang == "ja":
                selected_history, pronoun_guard, ja_reasons = self._select_ja_history(
                    ctx, text, history, categories, matched_glossary
                )
                reasons.extend(ja_reasons)
            else:
                selected_history, en_reasons = self._select_en_history(ctx, text, history, categories, matched_glossary)
                reasons.extend(en_reasons)
        elif lang == "ja" and ("ja_omitted_subject" in categories or _JA_HEARSAY_RE.search(text)):
            pronoun_guard = True
            reasons.append("日语无前文省略主语，启用防无依据增译人称保护")

        # Keep only categories that actually matter or triggered
        # If ambiguous_word had no disambiguating prior line, don't inject noise
        if not categories:
            primary = "standalone"
            reasons.append("独立句：优先单句翻译")
        else:
            # Priority order for primary label
            for pref in (
                "multi_speaker",
                "ambiguous_word",
                "pronoun_reference",
                "ja_omitted_subject",
                "continuous_dialogue",
                "glossary_sensitive",
            ):
                if pref in categories:
                    primary = pref
                    break
            else:
                primary = "standalone"

        # Downgrade to standalone if only ambiguous_word matched with no relevant history and no glossary
        if categories == ["ambiguous_word"] and not selected_history and not matched_glossary:
            categories = ["standalone"]
            primary = "standalone"
            reasons = ["多义词但前文无消歧线索，按独立句单句翻译"]

        inject_context = bool(selected_history)
        if not inject_context and matched_glossary and not reasons:
            reasons.append(f"术语敏感句：仅注入 {len(matched_glossary)} 条术语，跳过无关前文")
        elif not reasons:
            reasons.append(
                f"{CATEGORY_LABELS.get(primary, primary)}：{'注入相关前文' if inject_context else '单句翻译'}"
            )

        return ContextSelectionDecision(
            category=primary,
            categories=categories or ["standalone"],
            inject_context=inject_context,
            selected_history=selected_history[: self.max_history],
            selected_glossary=matched_glossary,
            pronoun_guard=pronoun_guard,
            reason="；".join(reasons),
            language=lang,
        )

    def _match_glossary(self, text: str, glossary: dict[str, str]) -> dict[str, str]:
        if not glossary or not text:
            return {}
        text_cf = text.casefold()
        matched: dict[str, str] = {}
        for key, value in glossary.items():
            if not key or not value or "\n" in key + value:
                continue
            if key.casefold() in text_cf:
                matched[key] = value
                if len(matched) >= self.max_glossary:
                    break
        return matched

    def _is_multi_speaker(self, ctx: TranslationContext, text: str, history: list[str]) -> bool:
        if ctx.speaker or getattr(ctx, "character_gender", ""):
            return True
        if _SPEAKER_PREFIX_RE.match(text):
            return True
        tagged_hist = [h for h in history if _SPEAKER_PREFIX_RE.match(h)]
        if tagged_hist:
            return True
        # Two consecutive quoted dialogue turns indicate multi-speaker back-and-forth
        if text.startswith(("「", '"', "“")) and any(h.startswith(("「", '"', "“")) for h in history[-2:]):
            return True
        return False

    def _is_continuous_dialogue(self, text: str, lang: str, history: list[str]) -> bool:
        if not history:
            return False
        s = text.strip()
        if lang == "ja":
            if _JA_CONTINUATION_RE.match(s):
                return True
            if len(s) <= 10 and not _JA_EXPLICIT_SUBJECT_RE.search(s) and not s.endswith(("？", "?", "！", "!")):
                return True
            return False
        if _EN_CONTINUATION_RE.match(s) or _EN_LOWERCASE_START_RE.match(s) or _EN_ELLIPTICAL_START_RE.match(s):
            return True
        # Very short EN elliptical reply (e.g. "Just one more.", "Not yet.")
        words = re.findall(r"[A-Za-z']+", s)
        if 1 <= len(words) <= 3 and not re.search(
            r"\b(?:is|are|was|were|am|have|has|had|do|does|did|will|would|can|could)\b", s, re.IGNORECASE
        ):
            return True
        return False

    def _has_pronoun_reference(self, text: str, lang: str) -> bool:
        if lang == "ja":
            return bool(_JA_DEMONSTRATIVE_RE.search(text))
        matches = [m.group(0).lower() for m in _EN_PRONOUN_RE.finditer(text)]
        if not matches:
            return False
        # Exclude purely dummy "it" in weather/time idioms like "It is raining", "It turned out"
        low = text.lower().strip()
        non_dummy = []
        for tok in matches:
            if tok == "it" and re.search(
                r"\bit\s+(?:seems?|seemed|looks?|looked|turned\s+out|was\s+(?:raining|snowing|cold|warm|dark|quiet|late|early|just\s+past))\b",
                low,
            ):
                continue
            if tok == "that" and re.search(
                r"\b(?:so|such|feel|feeling|believe|think|thought|know|knew|said|say|saw|heard|hope|wish|noticed|realized|seemed|fact|day|time)\s+that\b",
                low,
            ):
                continue
            non_dummy.append(tok)
        return bool(non_dummy)

    def _has_ambiguous_word(self, text: str, lang: str) -> bool:
        if lang == "ja":
            return bool(_JA_AMBIGUOUS_RE.search(text))
        return bool(_EN_AMBIGUOUS_RE.search(text))

    def _is_ja_omitted_subject(self, text: str) -> bool:
        if _JA_MAIN_CLAUSE_SUBJECT_CHECK.search(text):
            return False
        # Check if there is a clear noun+は/が outside a subordinate まで/から/けど/のに clause
        main_part = re.split(r"(?:まで|たら|なら|れば|のに|けど|けれど|が、|は、)", text)[-1]
        if _JA_EXPLICIT_SUBJECT_RE.search(main_part):
            return False
        # Literary/descriptive sentences with explicit inanimate topic/subject early (e.g., 窓の外では、冬の光が...)
        if re.search(r"[一-鿿]{1,6}は、.*[一-鿿]{1,6}が", text) or re.search(
            r"^[一-鿿ぁ-ゖァ-ヺ]{2,10}(?:は|が|だけが)", text
        ):
            if not _JA_HEARSAY_RE.search(text) and not _JA_SPOKEN_DIALOGUE_RE.search(text):
                return False
        return True

    def _en_domain_tags(self, text: str) -> set[str]:
        return {tag for tag, pat in _EN_DOMAIN_CUES.items() if pat.search(text)}

    @staticmethod
    def _expected_domains_for_ambiguous(text: str) -> set[str]:
        low = text.lower()
        mapping = {
            "waiting room": {"medical", "rail", "air"},
            "discharge": {"medical", "tech", "legal"},
            "discharged": {"medical", "legal"},
            "admitted": {"medical", "legal", "school"},
            "ward": {"medical", "legal"},
            "floor": {"medical", "finance", "stage"},
            "charge": {"tech", "legal", "finance"},
            "charged": {"tech", "legal", "finance"},
            "trial": {"legal", "tech", "medical"},
            "court": {"legal", "school"},
            "case": {"legal", "medical", "tech"},
            "bank": {"finance", "nature"},
            "spring": {"nature", "tech"},
            "station": {"rail", "tech", "legal"},
            "cell": {"legal", "medical", "tech"},
            "stage": {"stage", "medical"},
            "sentence": {"legal", "school"},
            "board": {"school", "rail", "air", "tech"},
            "panel": {"tech", "legal", "stage"},
            "cold": {"medical", "nature"},
            "tracks": {"rail", "nature", "stage"},
            "track": {"rail", "nature", "stage"},
        }
        expected: set[str] = set()
        for term, doms in mapping.items():
            if term in low:
                expected |= doms
        return expected

    def _en_content_words(self, text: str) -> set[str]:
        stop = {
            "the",
            "and",
            "for",
            "with",
            "that",
            "this",
            "from",
            "into",
            "about",
            "there",
            "their",
            "were",
            "been",
            "have",
            "just",
            "very",
            "more",
            "some",
            "only",
            "when",
            "then",
            "than",
            "what",
            "where",
            "which",
            "while",
            "could",
            "would",
            "should",
            "they",
            "them",
            "your",
        }
        return {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in stop}

    def _select_en_history(
        self,
        ctx: TranslationContext,
        text: str,
        history: list[str],
        categories: list[str],
        matched_glossary: dict[str, str],
    ) -> tuple[list[str], list[str]]:
        if not history:
            return [], []
        reasons: list[str] = []
        scored: list[tuple[float, int, str]] = []
        text_domains = self._en_domain_tags(text)
        text_words = self._en_content_words(text)
        need_person = bool(re.search(r"\b(?:he|him|his|she|her|hers|they|them|their)\b", text, re.IGNORECASE))
        need_thing_or_place = bool(re.search(r"\b(?:it|its|this|that|these|those|there)\b", text, re.IGNORECASE))

        for idx, line in enumerate(history):
            recency = (idx + 1) / len(history)  # 0.33 .. 1.0
            score = 0.0
            line_domains = self._en_domain_tags(line)

            if "multi_speaker" in categories:
                if _SPEAKER_PREFIX_RE.match(line) or idx == len(history) - 1:
                    score += 2.5 * recency

            if "continuous_dialogue" in categories and idx == len(history) - 1:
                score += 2.6

            if "ambiguous_word" in categories:
                if line_domains:
                    # Prefer domain cues directly relevant to the ambiguous word when known
                    relevant_domains = self._expected_domains_for_ambiguous(text)
                    if relevant_domains:
                        if line_domains & relevant_domains:
                            score += 3.2 * recency
                    else:
                        overlap_bonus = 1.5 if (text_domains & line_domains) else 1.1
                        score += 2.0 * overlap_bonus * recency
                elif text_words & self._en_content_words(line):
                    score += 1.4 * recency

            if "pronoun_reference" in categories:
                has_proper = bool(_EN_PROPER_NOUN_RE.search(line) or re.match(r"^[A-Z][a-z]{2,}\b", line))
                has_person = bool(_EN_PERSON_CUES_RE.search(line))
                if need_person and (has_proper or has_person):
                    score += 2.4 * recency
                elif need_thing_or_place and idx >= len(history) - 2:
                    score += 1.8 * recency

            if matched_glossary and any(k.casefold() in line.casefold() for k in matched_glossary):
                score += 0.8 * recency

            if score >= 1.2:
                scored.append((score, idx, line))

        if not scored:
            return [], []

        # Keep chronological order, take at most max_history highest-scoring lines
        # For continuous_dialogue alone or single strong ambiguous match, 1 line is cleaner than 2
        limit = (
            1
            if (set(categories) <= {"continuous_dialogue"} or set(categories) <= {"ambiguous_word"})
            else self.max_history
        )
        top = sorted(scored, key=lambda x: (-x[0], -x[1]))[:limit]
        chosen = [line for _, _, line in sorted(top, key=lambda x: x[1])]
        reasons.append(f"英译自适应选中 {len(chosen)}/{len(history)} 句相关前文")
        return chosen, reasons

    def _select_ja_history(
        self,
        ctx: TranslationContext,
        text: str,
        history: list[str],
        categories: list[str],
        matched_glossary: dict[str, str],
    ) -> tuple[list[str], bool, list[str]]:
        if not history:
            return [], ("ja_omitted_subject" in categories), []

        reasons: list[str] = []
        is_spoken = bool(_JA_SPOKEN_DIALOGUE_RE.search(text))
        is_hearsay = bool(_JA_HEARSAY_RE.search(text))
        is_cont = "continuous_dialogue" in categories
        is_omitted = "ja_omitted_subject" in categories

        # Guard: detect whether prior lines are third-person gender-neutral narration (Sakura pronoun hallucination trap!)
        last_line = history[-1]
        last_is_neutral_narration = bool(
            _JA_NEUTRAL_NARRATION_RE.search(last_line)
            and _JA_NARRATION_END_RE.search(last_line)
            and not _JA_EXPLICIT_GENDERED_REFERENT_RE.search(last_line)
        )
        has_gendered_referent_in_hist = any(_JA_EXPLICIT_GENDERED_REFERENT_RE.search(h) for h in history)

        # Guard 1: Quoted alternating-speaker dialogue in Sakura multi-line format lacks speaker tags
        # and causes Sakura to confuse Speaker A's gender/ending (e.g. わ -> 她) into Speaker B's reply.
        # Keep quoted direct dialogue single-line unless it carries a concrete object/location demonstrative
        # or explicit 3rd-person pronoun needing resolution.
        is_quoted_turn = text.strip().startswith(("「", "『"))
        is_direct_q = bool(_JA_DIRECT_SPEECH_Q_RE.search(text.strip().strip("「」『』")))
        has_concrete_demo = bool(_JA_CONCRETE_OBJ_LOC_DEMO_RE.search(text))

        if is_quoted_turn and not has_concrete_demo and not is_hearsay:
            return [], True, ["日文引号对话避免跨角色拼接引发 Sakura 人称串位，采用单句翻译"]

        # Guard 2: Direct 2nd-person spoken questions (e.g. そんな顔をしてどうしたんだ？) after 3rd-person
        # narration cause Sakura to rewrite 2nd-person into 3rd-person (她怎么了？). Keep single-line!
        if is_direct_q and not has_concrete_demo:
            return [], True, ["日文直接对话问句跳过旁白前文，避免 Sakura 误转为第三人称"]

        # Guard 3: Spoken dialogue (1st/2nd person tone like の？/のに/よ/ね) after neutral 3rd-person narration
        # WITHOUT concrete object/location demonstrative -> DO NOT inject narration
        if is_spoken and last_is_neutral_narration and not has_concrete_demo and not is_cont:
            return [], True, ["日文口语对白跳过中性第三人称旁白，防 Sakura 误增代词"]

        # Guard 4: Hearsay/omitted subject with ONLY neutral narration (e.g. 隣人が傘を預けた -> あとで取りに来るそうです)
        if is_hearsay and last_is_neutral_narration and not has_gendered_referent_in_hist and not has_concrete_demo:
            return [], True, ["日文传闻省略主语且前文无明确性别指代，跳过中性旁白"]

        # Guard 5: Pure glossary_sensitive or standalone with no coreference/continuation/ellipsis need -> skip history
        non_gloss = [c for c in categories if c != "glossary_sensitive"]
        if not non_gloss:
            return [], False, ["日文仅术语匹配，跳过无关历史对白"]

        # Score relevant prior lines conservatively for Sakura (multi-line doubles Sakura latency)
        scored: list[tuple[float, int, str]] = []
        for idx, line in enumerate(history):
            recency = (idx + 1) / len(history)
            score = 0.0
            is_neutral_narr = bool(
                _JA_NEUTRAL_NARRATION_RE.search(line)
                and _JA_NARRATION_END_RE.search(line)
                and not _JA_EXPLICIT_GENDERED_REFERENT_RE.search(line)
            )
            has_gendered = bool(_JA_EXPLICIT_GENDERED_REFERENT_RE.search(line))
            line_is_quoted = line.strip().startswith(("「", "『"))

            if is_cont and idx == len(history) - 1 and not is_neutral_narr and not line_is_quoted:
                score += 2.4

            if has_concrete_demo and not is_direct_q:
                score += 2.5 * recency

            if is_omitted and not is_spoken and not is_direct_q:
                if has_gendered:
                    score += 2.3 * recency
                elif not is_neutral_narr and not line_is_quoted and idx == len(history) - 1:
                    # Scene/location setup (e.g. 病院に着いた。 -> 雨がやむまで待とう。) without conflicting person
                    score += 1.6 * recency

            if score >= 1.4:
                scored.append((score, idx, line))

        pronoun_guard = bool(
            (is_omitted or is_hearsay)
            and not has_gendered_referent_in_hist
            and not ctx.speaker
            and not getattr(ctx, "character_gender", "")
        )

        if not scored:
            if pronoun_guard:
                reasons.append("日文无明确人物指代前文，采用单句翻译保持人称稳定")
            return [], pronoun_guard, reasons

        top = sorted(scored, key=lambda x: (-x[0], -x[1]))[:1]
        chosen = [line for _, _, line in sorted(top, key=lambda x: x[1])]
        reasons.append(f"日译自适应选中 {len(chosen)}/{len(history)} 句高相关前文")
        return chosen, pronoun_guard, reasons


DEFAULT_CONTEXT_SELECTOR = AdaptiveContextSelector()
