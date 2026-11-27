"""Three-layer contextual English analysis engine (Local NLP + Contextual + AI Validation)."""

from __future__ import annotations

import re
from collections import OrderedDict

from .collocations import COLLOCATION_KB, extract_sentence_collocations
from .schema import (
    AnalysisResult,
    GrammarItem,
    PhraseDetail,
    SentenceSkeleton,
    TokenSpan,
    TranslationContext,
    TranslationResult,
)
from .translator import TranslationService

TOKEN_RE = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")

CONTRACTIONS: dict[str, tuple[str, str]] = {
    "couldn't": ("could not", "could not 的缩写（过去时情态否定：不能/无法）"),
    "wouldn't": ("would not", "would not 的缩写（过去将来/委婉否定）"),
    "shouldn't": ("should not", "should not 的缩写（不应该）"),
    "can't": ("cannot", "cannot 的缩写（不能）"),
    "don't": ("do not", "do not 的缩写（一般现在时否定）"),
    "doesn't": ("does not", "does not 的缩写（第三人称单数否定）"),
    "didn't": ("did not", "did not 的缩写（一般过去时否定）"),
    "won't": ("will not", "will not 的缩写（一般将来时否定）"),
    "isn't": ("is not", "is not 的缩写（否定系动词）"),
    "aren't": ("are not", "are not 的缩写（否定系动词）"),
    "wasn't": ("was not", "was not 的缩写（过去式否定系动词）"),
    "weren't": ("were not", "were not 的缩写（过去式否定系动词）"),
    "haven't": ("have not", "have not 的缩写（现在完成时否定）"),
    "hasn't": ("has not", "has not 的缩写（现在完成时三单否定）"),
    "hadn't": ("had not", "had not 的缩写（过去完成时否定）"),
    "i'm": ("I am", "I am 的缩写"),
    "you're": ("you are", "you are 的缩写"),
    "we're": ("we are", "we are 的缩写"),
    "they're": ("they are", "they are 的缩写"),
    "he's": ("he is / he has", "he is 或 he has 的缩写"),
    "she's": ("she is / she has", "she is 或 she has 的缩写"),
    "it's": ("it is / it has", "it is 或 it has 的缩写"),
    "that's": ("that is", "that is 的缩写"),
    "there's": ("there is", "there is 的缩写"),
    "i've": ("I have", "I have 的缩写"),
    "i'll": ("I will", "I will 的缩写"),
    "i'd": ("I would / I had", "I would 或 I had 的缩写"),
}

# Curated multi-word knowledge base strictly classified into the 7 required phrase categories
PHRASE_KB: list[dict] = [
    {
        "regex": re.compile(r"\b(couldn't|could not|can't|cannot)\s+help\s+but\s+([a-z]+)\b", re.IGNORECASE),
        "phrase_type": "固定句型",
        "pattern": "couldn't / can't help but + 动词原形",
        "meaning": "忍不住做某事；禁不住……",
        "grammar": "help but 构成固定省略结构（but 后接不带 to 的动词原形），表示情感或反应难以抑制。",
        "why_notes": [
            "为什么用 couldn't：与主句过去语境保持时态一致，表示当时无法抑制某种想法或反应。",
            "为什么用 help but：can't/couldn't help but + 动词原形是固定句型，相当于 can't help + V-ing，语气更书面细腻。",
        ],
        "example": "I couldn't help but smile when I read her letter.",
        "tip": "易错点：couldn't help but 后必须接动词原形（wonder），不能接 to wonder 或 wondering。",
    },
    {
        "regex": re.compile(r"\b(couldn't|could not|can't|cannot)\s+help\s+([a-z]+ing)\b", re.IGNORECASE),
        "phrase_type": "固定句型",
        "pattern": "can't / couldn't help + V-ing",
        "meaning": "忍不住做某事；情不自禁地……",
        "grammar": "help 在此表示“避免/抑制”，后面直接接动名词（V-ing）。",
        "why_notes": ["help 在否定句中可作“避免”讲，后接动名词 V-ing。"],
        "example": "She couldn't help laughing at the joke.",
        "tip": "对比记忆：can't help doing（直接接 -ing）vs can't help but do（接动词原形）。",
    },
    {
        "regex": re.compile(r"\blook(?:s|ed|ing)?\s+forward\s+to\b", re.IGNORECASE),
        "phrase_type": "固定搭配",
        "pattern": "look forward to + 名词 / 动名词 (V-ing)",
        "meaning": "期待；盼望",
        "grammar": "to 在这里是介词，而不是不定式符号，因此后面通常接名词或动名词（V-ing），不能接动词原形。",
        "why_notes": [
            "to 是介词而非不定式符号：look forward to 后接名词或 V-ing（如 seeing），不可接 see。",
        ],
        "example": "I look forward to seeing you.",
        "tip": "高频考点：look forward to + doing（to 为介词），同类还有 be used to doing / pay attention to doing。",
    },
    {
        "regex": re.compile(r"\b(?:am|is|are|was|were|be|get|got)\s+used\s+to\b", re.IGNORECASE),
        "phrase_type": "固定搭配",
        "pattern": "be / get used to + 名词 / V-ing",
        "meaning": "习惯于……",
        "grammar": "used 为形容词“习惯的”，to 是介词，后面接名词或动名词。",
        "why_notes": ["区分 be used to doing（习惯于）与 used to do（过去常常）。"],
        "example": "I am used to waking up early.",
        "tip": "易混点：be used to + V-ing（习惯于）不同于 used to + do（过去常常）。",
    },
    {
        "regex": re.compile(r"\bused\s+to\s+([a-z]+)\b", re.IGNORECASE),
        "phrase_type": "固定句型",
        "pattern": "used to + 动词原形",
        "meaning": "过去常常（现在不再如此）",
        "grammar": "used to 作为情态短语，后接动词原形，强调过去与现在的对比。",
        "why_notes": ["used to + 动词原形只用于表达过去习惯或状态，暗含现在已经改变。"],
        "example": "We used to walk along the river every evening.",
        "tip": "否定形式为 didn't use to 或 used not to。",
    },
    {
        "regex": re.compile(r"\b(give|gave|given|giving)\s+up\b", re.IGNORECASE),
        "phrase_type": "动词短语",
        "pattern": "give up (+ n. / V-ing)",
        "meaning": "放弃；戒除",
        "grammar": "动词 + 副词构成的短语动词，后接名词或动名词；代词作宾语须放在中间（give it up）。",
        "why_notes": ["短语动词 give up 整体表“放弃”，不可按字面拆成“给 + 向上”。"],
        "example": "Never give up trying.",
        "tip": "代词宾语中置：give it up（不能说 give up it）。",
    },
    {
        "regex": re.compile(r"\b(turn|turns|turned|turning)\s+out\b", re.IGNORECASE),
        "phrase_type": "动词短语",
        "pattern": "turn out (to be / that ...)",
        "meaning": "结果是；原来是；证明是",
        "grammar": "作系动词短语使用，无被动语态，常接 to be + 表语或 that 从句。",
        "why_notes": ["turn out 主动形式表“结果证明是”，不用被动语态。"],
        "example": "It turned out to be a misunderstanding.",
        "tip": "常见结构：It turns/turned out that ...（结果竟然是……）。",
    },
    {
        "regex": re.compile(r"\b(go|goes|went|going)\s+on\b", re.IGNORECASE),
        "phrase_type": "动词短语",
        "pattern": "go on (+ doing / to do)",
        "meaning": "继续；发生",
        "grammar": "go on doing 表示继续做同一件事；go on to do 表示接着做另一件事。",
        "why_notes": ["go on 根据语境可表“继续进行”或“（某事）正在发生”。"],
        "example": "What is going on here?",
        "tip": "区分：go on doing（继续同一件事）vs go on to do（转做下一件事）。",
    },
    {
        "regex": re.compile(r"\b(find|finds|found|finding)\s+out\b", re.IGNORECASE),
        "phrase_type": "动词短语",
        "pattern": "find out (+ 宾语 / 从句)",
        "meaning": "查明；发现（真相/信息）",
        "grammar": "动词短语，强调经过打听、调查或思考后弄清楚事实。",
        "why_notes": ["find 侧重找到具体物品，find out 侧重查明真相或信息。"],
        "example": "I want to find out what happened.",
        "tip": "常接宾语从句：find out what / why / how ...。",
    },
    {
        "regex": re.compile(r"\bout\s+of\s+breath\b", re.IGNORECASE),
        "phrase_type": "介词短语",
        "pattern": "out of breath",
        "meaning": "上气不接下气；喘不过气来",
        "grammar": "介词短语，在句中常作表语或伴随状语。",
        "why_notes": ["out of 表示“脱离/耗尽某种状态”，与 breath 搭配表“喘不过气”。"],
        "example": "He ran up the stairs and arrived out of breath.",
        "tip": "同类介词短语：out of sight（看不见）、out of control（失控）。",
    },
    {
        "regex": re.compile(r"\bin\s+order\s+to\b", re.IGNORECASE),
        "phrase_type": "介词短语",
        "pattern": "in order to + 动词原形",
        "meaning": "为了……（表目的）",
        "grammar": "引导目的状语，比单独的 to 更正式清晰，否定式为 in order not to。",
        "why_notes": ["in order to 明确引出动作目的，可置于句首或句中。"],
        "example": "She left early in order to catch the first train.",
        "tip": "否定结构：in order not to do（not 放在 to 之前）。",
    },
    {
        "regex": re.compile(r"\bat\s+least\b", re.IGNORECASE),
        "phrase_type": "介词短语",
        "pattern": "at least",
        "meaning": "至少；起码",
        "grammar": "固定介词短语，在句中作状语修饰数量或整句语气。",
        "why_notes": ["at least 用于给出最低限度或退一步的安慰。"],
        "example": "At least we tried our best.",
        "tip": "反义搭配：at most（至多）。",
    },
    {
        "regex": re.compile(r"\binstead\s+of\b", re.IGNORECASE),
        "phrase_type": "介词短语",
        "pattern": "instead of + 名词 / V-ing",
        "meaning": "代替；而不是",
        "grammar": "复合介词短语，后接名词、代词或动名词（V-ing）。",
        "why_notes": ["instead 单独作副词用，instead of 后必须接宾语。"],
        "example": "We walked instead of taking a bus.",
        "tip": "介词 of 后接动词须用 -ing 形式。",
    },
    {
        "regex": re.compile(r"\bonce\s+in\s+a\s+blue\s+moon\b", re.IGNORECASE),
        "phrase_type": "习语",
        "pattern": "once in a blue moon",
        "meaning": "千载难逢；极少地",
        "grammar": "固定习语，在句中作频率状语，不可按字面“蓝月亮”理解。",
        "why_notes": ["英语习语，用来形容某事极其罕见。"],
        "example": "He visits his hometown once in a blue moon.",
        "tip": "习语需整体记忆，在句中相当于 very rarely。",
    },
    {
        "regex": re.compile(r"\bbreak\s+the\s+ice\b", re.IGNORECASE),
        "phrase_type": "习语",
        "pattern": "break the ice",
        "meaning": "打破僵局；缓解初次见面的尴尬",
        "grammar": "动宾结构习语，整体表示开启轻松对话。",
        "why_notes": ["比喻性习语，指消除陌生或拘谨的气氛。"],
        "example": "She told a funny story to break the ice.",
        "tip": "派生词：icebreaker（破冰活动/开场白）。",
    },
    {
        "regex": re.compile(r"\bpiece\s+of\s+cake\b", re.IGNORECASE),
        "phrase_type": "习语",
        "pattern": "a piece of cake",
        "meaning": "小菜一碟；轻而易举的事",
        "grammar": "名词性习语，常作表语。",
        "why_notes": ["口语常用习语，形容任务非常简单。"],
        "example": "The exam was a piece of cake.",
        "tip": "口语习语，正式书面语中建议用 effortless / straightforward。",
    },
]

# Contextual disambiguation rules for common polysemous words
POLYSEMY_RULES: dict[str, list[tuple[re.Pattern, str, str]]] = {
    "wonder": [
        (
            re.compile(r"\bwonder\s+(what|why|how|if|whether|who|where|when)\b", re.IGNORECASE),
            "v. 想知道；琢磨",
            "后接疑问词/whether 引导的宾语从句，作动词“想知道”讲",
        ),
        (
            re.compile(r"\b(a|the|no)\s+wonder\b", re.IGNORECASE),
            "n. 奇迹；难怪",
            "受冠词或 no 修饰，作名词“奇迹/难怪”讲",
        ),
    ],
    "like": [
        (
            re.compile(
                r"\b(looks?|feels?|seems?|sounds?|dressed|something|nothing|anything|was|were|is|are)\s+like\b",
                re.IGNORECASE,
            ),
            "prep. 像……一样",
            "位于系动词或不定代词后，作介词“像”讲而非动词“喜欢”",
        ),
        (
            re.compile(r"\b(would|'d|don't|didn't|really)\s+like\b", re.IGNORECASE),
            "v. 喜欢；想要",
            "受助动词修饰，作动词“喜欢/想要”讲",
        ),
    ],
    "right": [
        (
            re.compile(r"\bright\s+(now|here|there|away|after|before)\b", re.IGNORECASE),
            "adv. 就在；立刻；正好",
            "修饰时间/地点副词，作副词“正好/立刻”讲",
        ),
        (re.compile(r"\b(turn|on the|to the)\s+right\b", re.IGNORECASE), "n./adv. 右边；向右", "表示方向“右”"),
        (
            re.compile(r"\b(is|was|are|were|be|that's|you're)\s+right\b", re.IGNORECASE),
            "adj. 正确的；对的",
            "作表语，意为“正确的”",
        ),
    ],
    "still": [
        (
            re.compile(r"\b(stand|sit|stay|keep|hold)\s+still\b", re.IGNORECASE),
            "adj. 静止的；不动的",
            "位于站/坐/保持类动词后，作“静止不动的”讲",
        ),
        (re.compile(r"\bstill\s+[a-z]+", re.IGNORECASE), "adv. 仍然；还是", "修饰动词或形容词，作副词“仍然”讲"),
    ],
    "mean": [
        (
            re.compile(r"\b(is|was|so|very|too|be)\s+mean\b", re.IGNORECASE),
            "adj. 刻薄的；吝啬的",
            "作表语形容词，意为“刻薄的/小气的”",
        ),
        (
            re.compile(r"\b(don't|didn't|doesn't|what do|what does)\s+.*?\bmean\b", re.IGNORECASE),
            "v. 意思是；打算",
            "作动词“意思是/本意是”讲",
        ),
    ],
    "to": [
        (
            re.compile(r"\b(look(?:s|ed|ing)?\s+forward|used|object|devote|pay\s+attention)\s+to\b", re.IGNORECASE),
            "prep. （介词）向；对",
            "固定搭配中的介词 to，后面接名词或动名词 V-ing",
        ),
    ],
}

LINKING_VERBS = {
    "am",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "seem",
    "seemed",
    "seems",
    "become",
    "became",
    "feel",
    "felt",
    "look",
    "looked",
    "sound",
    "sounded",
    "remain",
    "remained",
}
AUX_MODALS = {
    "can",
    "could",
    "will",
    "would",
    "shall",
    "should",
    "may",
    "might",
    "must",
    "do",
    "does",
    "did",
    "have",
    "has",
    "had",
}
SUBJ_PRONOUNS = {"i", "you", "he", "she", "it", "we", "they", "who", "there"}
ADVERBIAL_CONJ = {
    "when",
    "while",
    "because",
    "although",
    "though",
    "if",
    "unless",
    "until",
    "before",
    "after",
    "since",
    "once",
    "whereas",
}
WH_WORDS = {"what", "why", "how", "where", "when", "who", "whom", "whose", "whether", "if"}


class EnglishAnalyzer:
    """Three-layer analyzer with LRU cache and strict span/structure verification."""

    def __init__(self, library=None, max_cache: int = 512, translation_service: TranslationService | None = None):
        self.library = library
        self.translation_service = translation_service or TranslationService(library=library)
        self._cache: OrderedDict[tuple, AnalysisResult] = OrderedDict()
        self._max_cache = max_cache

    def analyze(
        self,
        sentence: str,
        selection: str = "",
        offset: int = -1,
        context_before: list[str] | None = None,
        *,
        dialogue_id: str = "",
        dialogue_revision: int = 1,
        game: str = "",
        language: str = "auto",
        model_preference: str = "auto",
        speaker: str = "",
        context_after: list[str] | None = None,
        displayed_text: str = "",
        page_text: str = "",
        source_kind: str = "hook_complete",
        glossary: dict[str, str] | None = None,
        glossary_version: str = "",
        provider: str = "auto",
    ) -> AnalysisResult:
        sentence = (sentence or "").strip()
        selection = (selection or "").strip()
        ctx_tuple = tuple(context_before or ())
        ctx_after_tuple = tuple(context_after or ())
        gloss_tuple = tuple(sorted((glossary or {}).items()))
        cache_key = (
            dialogue_id,
            dialogue_revision,
            sentence,
            selection,
            offset,
            ctx_tuple,
            ctx_after_tuple,
            game,
            language,
            model_preference,
            speaker,
            source_kind,
            gloss_tuple,
            provider,
        )
        if cache_key in self._cache:
            cached = self._cache[cache_key]
            self._cache.move_to_end(cache_key)
            cached.cached = True
            return cached

        is_ja = language == "ja" or (language == "auto" and bool(re.search(r"[ぁ-ゖァ-ヺ]", sentence)))
        sel_start, sel_end = self._locate_span(sentence, selection, offset)
        if is_ja:
            tokens = []
            tense_voice, skeleton, grammar_items, key_notes, study_tips = self._analyze_japanese_local(sentence)
            collocations = []
            phrase_detail = None
            context_note = f"承接上文对白：“{context_before[-1][:72]}”" if context_before else "日语对白语法解析"
        else:
            tokens = self._analyze_tokens(sentence)
            tense_voice = self._detect_tense_voice(sentence)
            skeleton = self._extract_skeleton(sentence, tokens)
            grammar_items, key_notes, study_tips = self._analyze_grammar(sentence, tokens)
            collocations = extract_sentence_collocations(
                sentence,
                library=self.library,
                context_before=list(context_before or []),
                limit=5,
            )
            # Attach clause and modifier summaries into skeleton for structured UI rendering
            skeleton.clauses = [
                {"category": g.category, "label": g.label, "span": g.span, "explanation": g.explanation}
                for g in grammar_items
                if "从句" in g.category
            ]
            skeleton.modifiers = [
                {"category": g.category, "label": g.label, "span": g.span, "explanation": g.explanation}
                for g in grammar_items
                if g.category in ("介词搭配", "介词短语", "非谓语动词", "时态", "虚拟语气", "倒装", "并列结构")
            ]
            phrase_detail = self._analyze_phrase(sentence, selection, sel_start, sel_end, tokens) if selection else None
            context_note = self._build_context_note(sentence, selection, sel_start, sel_end, tokens, context_before or [])

        t_ctx = TranslationContext(
            current_sentence=sentence,
            dialogue_id=dialogue_id,
            dialogue_revision=dialogue_revision,
            current_dialogue_text=sentence,
            displayed_text=displayed_text or sentence,
            page_text=page_text or sentence,
            context_before=list(context_before or []),
            context_after=list(context_after or []),
            speaker=speaker,
            game=game,
            language=language,
            model_preference=model_preference,
            selected_text=selection,
            source_kind=source_kind,
            glossary=dict(glossary or {}),
            glossary_version=glossary_version,
        )
        trans_res: TranslationResult = self.translation_service.translate(t_ctx, provider_mode=provider)
        translation = trans_res.translated_text

        # Merge contextual disambiguation notes into key_notes
        for dn in trans_res.disambiguation_notes:
            if dn and dn not in key_notes:
                key_notes.append(dn)
        for tn in trans_res.translation_notes:
            if tn and tn not in study_tips:
                study_tips.append(tn)

        confidence = trans_res.confidence
        if not tokens and not is_ja:
            confidence = "low"
        elif phrase_detail and not phrase_detail.verified and len(TOKEN_RE.findall(selection)) >= 2:
            confidence = "medium"

        res = AnalysisResult(
            sentence=sentence,
            selection=selection or sentence,
            selection_start=sel_start,
            selection_end=sel_end,
            translation=translation,
            tense_voice=tense_voice,
            skeleton=skeleton,
            grammar_structures=grammar_items,
            key_grammar_notes=key_notes,
            study_tips=study_tips,
            phrase=phrase_detail,
            tokens=tokens,
            context_note=context_note or trans_res.context_summary,
            confidence=confidence,
            source_layer="local_contextual",
            cached=False,
            dialogue_id=dialogue_id,
            dialogue_revision=dialogue_revision,
            translation_result=trans_res,
            collocations=collocations,
        )
        self._cache[cache_key] = res
        if len(self._cache) > self._max_cache:
            self._cache.popitem(last=False)
        return res

    @staticmethod
    def _analyze_japanese_local(sentence: str) -> tuple[str, SentenceSkeleton, list[GrammarItem], list[str], list[str]]:
        """Fast Stage-1 Japanese grammatical structure analysis (particles, mood, politeness, ellipsis)."""
        s = sentence.strip()
        items: list[GrammarItem] = []
        notes: list[str] = []
        tips: list[str] = []

        # 1. Politeness / register
        if re.search(r"(?:です|ます|ました|ません|でしょうか|ください|ございます|いたします)", s):
            politeness = "敬体（丁寧语/敬语）"
            notes.append("句尾采用です/ます等敬体形式，表达礼貌或正式语气。")
        else:
            politeness = "简体（普通体/口语）"

        # 2. Subject / topic detection (主语省略检测)
        topic_m = re.search(r"([私僕俺彼彼女君あなた皆さん\u4e00-\u9fff]{1,6})(?:は|が)", s)
        if topic_m:
            subject_str = f"显性主题/主语：{topic_m.group(1)}（助词 {topic_m.group(0)[-1]}）"
        else:
            subject_str = "主语省略（日语常见，需结合上下文与说话人判断第一/二人称）"
            tips.append("主语省略：本句未显式写出主语，翻译时需结合前后文与人称语气补全，切勿无依据增译第三人称。")

        # 3. Core Japanese grammar patterns (句末语气 / 接续表达 / 否定 / 活用)
        ja_rules = [
            (r"(?:んだろう|のだろう|でしょう|だろう)", "句末语气", "推测/自问语气", "表示说话人的推测、感叹或自我追问。"),
            (r"(?:わけじゃない|わけではない)", "否定表达", "部分否定/委婉否认", "表示“并不是……”，常带傲娇或辩解语气。"),
            (r"(?:ても|でも)", "接续表达", "逆接条件（即使……也）", "表示让步或逆接条件，后项常接意外或困扰结果。"),
            (r"(?:ば|たら|なら|と)", "接续表达", "条件/契机接续", "连接前后分句，表示条件、假定或发现契机。"),
            (r"(?:ず|ずに|ないで)", "动词活用", "否定伴随（未做……而）", "表示在不做前项动作的状态下进行后项动作。"),
            (r"(?:ていた|ている|てる)", "动词活用", "持续/存续体（～ている）", "表示动作正在进行或结果状态持续存在。"),
            (r"(?:ておきたかった|ておく|とく)", "补助动词", "预先准备/留存（～ておく）", "表示提前做好某事或保留某种状态；接たい表“想事先……”。"),
            (r"(?:てもいい|ていい|いいかな)", "句末语气", "请求许可/试探", "表示委婉询问“可以……吗”。"),
            (r"(?:とは思わなかった|と思わなかった)", "引用与否定", "意外/没想到（～とは思わなかった）", "と引出思考内容，后接否定表出乎意料。"),
            (r"(?:からね|よね|かな|よ|ね|な)$", "终助词", "句末语气助词", "传递叮嘱、确认、商量或抒情等口语情绪色彩。"),
        ]
        clauses: list[dict] = []
        modifiers: list[dict] = []
        for pat, cat, label, expl in ja_rules:
            m = re.search(pat, s)
            if m:
                gi = GrammarItem(span=m.group(0), start=m.start(), end=m.end(), category=cat, label=label, explanation=expl)
                items.append(gi)
                entry = {"category": cat, "label": label, "span": m.group(0), "explanation": expl}
                if cat in ("接续表达", "引用与否定"):
                    clauses.append(entry)
                else:
                    modifiers.append(entry)

        # 4. Key particles summary
        particles = [p for p in ("は", "が", "を", "に", "で", "と", "から", "まで", "の", "も", "だけ") if p in s]
        if particles:
            notes.append("出现助词：" + " / ".join(particles[:6]))

        skeleton = SentenceSkeleton(
            pattern_type=f"日语主题-述语结构（{politeness}）",
            subject=subject_str,
            predicate=s[-12:] if len(s) > 12 else s,
            object_or_predicative="（日语以格助词标识成分，详见下方助词与活用节点）",
            clauses=clauses,
            modifiers=modifiers,
        )
        return politeness, skeleton, items, notes, tips

    def _locate_span(self, sentence: str, selection: str, offset: int) -> tuple[int, int]:
        if not selection:
            return 0, len(sentence)
        if offset >= 0 and sentence[offset : offset + len(selection)].lower() == selection.lower():
            return offset, offset + len(selection)
        idx = sentence.lower().find(selection.lower())
        if idx >= 0:
            return idx, idx + len(selection)
        return 0, len(sentence)

    def _lookup_word(self, word: str) -> tuple[str, str, str, str]:
        low = word.lower().replace("\u2019", "'")
        if low in CONTRACTIONS:
            return low, "", "缩写", CONTRACTIONS[low][1]
        if self.library is not None:
            row = self.library.lookup(low)
            if row:
                lemma = str(row[0] or low)
                ipa = f"/{row[1]}/" if row[1] else ""
                pos = str(row[2] or "")
                meaning = str(row[3] or "").splitlines()[0][:80]
                return lemma, ipa, pos, meaning
        return low, "", "", ""

    def _contextual_override(self, word: str, sentence: str) -> tuple[str, str]:
        low = word.lower().replace("\u2019", "'")
        for pat, meaning, note in POLYSEMY_RULES.get(low, []):
            if pat.search(sentence):
                return meaning, note
        return "", ""

    def _analyze_tokens(self, sentence: str) -> list[TokenSpan]:
        out: list[TokenSpan] = []
        for m in TOKEN_RE.finditer(sentence):
            w = m.group(0)
            lemma, ipa, pos, meaning = self._lookup_word(w)
            ctx_meaning, ctx_note = self._contextual_override(w, sentence)
            final_meaning = ctx_meaning or meaning or "（功能词/未收录）"
            role = self._pos_to_role(w, pos)
            out.append(
                TokenSpan(
                    word=w,
                    lemma=lemma,
                    start=m.start(),
                    end=m.end(),
                    pos=pos or role,
                    role=role,
                    phonetic=ipa,
                    meaning=final_meaning,
                    contextual_note=ctx_note,
                )
            )
        return out

    @staticmethod
    def _pos_to_role(word: str, pos: str) -> str:
        low = word.lower().replace("\u2019", "'")
        if low in CONTRACTIONS:
            return "缩写"
        if low in SUBJ_PRONOUNS:
            return "代词"
        if low in AUX_MODALS or low in LINKING_VERBS:
            return "动词/助动词"
        if pos.startswith("v"):
            return "动词"
        if pos.startswith("n"):
            return "名词"
        if pos.startswith("adj"):
            return "形容词"
        if pos.startswith("adv"):
            return "副词"
        if pos.startswith(("prep", "conj")):
            return "虚词"
        return "词项"

    def _detect_tense_voice(self, sentence: str) -> str:
        tags: list[str] = []
        if re.search(r"\b(was|were)\s+[a-z]+ing\b", sentence, re.IGNORECASE):
            tags.append("过去进行时")
        if re.search(r"\b(am|is|are)\s+[a-z]+ing\b", sentence, re.IGNORECASE):
            tags.append("现在进行时")
        if re.search(r"\bhad\s+[a-z]+(ed|en|t|n)\b", sentence, re.IGNORECASE):
            tags.append("过去完成时")
        elif re.search(r"\b(have|has|'ve)\s+[a-z]+(ed|en|t|n)\b", sentence, re.IGNORECASE):
            tags.append("现在完成时")
        if re.search(r"\b(will|would|'ll|'d)\b", sentence, re.IGNORECASE):
            tags.append("将来/情态时态")
        if re.search(r"\b(couldn't|could|was|were|did|didn't|[a-z]{3,}ed)\b", sentence, re.IGNORECASE) and not any(
            "过去" in t for t in tags
        ):
            tags.append("一般过去时")
        if not tags:
            tags.append("一般现在时")
        if re.search(r"\b(am|is|are|was|were|be|been|being)\s+[a-z]+(ed|en)\b", sentence, re.IGNORECASE):
            tags.append("被动语态")
        else:
            tags.append("主动语态")
        return " · ".join(dict.fromkeys(tags))

    def _extract_skeleton(self, sentence: str, tokens: list[TokenSpan]) -> SentenceSkeleton:
        stripped = sentence.strip()
        is_question = stripped.endswith("?")
        is_negative = bool(re.search(r"\b(not|never|no|none|neither|nor|[a-z]+n't)\b", sentence, re.IGNORECASE))

        # Special high-precision skeleton for couldn't help but + V + clause
        m_chb = re.search(
            r"^(?P<subj>[A-Za-z]+(?:\s+[A-Za-z]+){0,2})\s+"
            r"(?P<pred>(?:couldn't|could not|can't|cannot)\s+help\s+but\s+[a-z]+)"
            r"(?:\s+(?P<obj>.+?))?[.!?]?$",
            stripped,
            re.IGNORECASE,
        )
        if m_chb:
            return SentenceSkeleton(
                pattern_type="主谓宾 (SVO) · 固定否定句型",
                subject=m_chb.group("subj"),
                predicate=m_chb.group("pred"),
                object_or_predicative=(m_chb.group("obj") or "").strip(),
            )

        if not tokens:
            return SentenceSkeleton("未识别", "", "")

        # General heuristic: find first finite/aux/linking verb token
        verb_idx = -1
        for i, tok in enumerate(tokens):
            low = tok.word.lower().replace("\u2019", "'")
            if i > 0 and (low in CONTRACTIONS or low in AUX_MODALS or low in LINKING_VERBS or tok.pos.startswith("v")):
                verb_idx = i
                break

        if verb_idx == -1:
            verb_idx = min(1, len(tokens) - 1)

        subj_end = tokens[verb_idx - 1].end if verb_idx > 0 else tokens[0].end
        subject = sentence[:subj_end].strip(" ,\"'`")

        # Extend predicate across auxiliary/modal + main verb
        pred_end_idx = verb_idx
        while pred_end_idx + 1 < len(tokens):
            cur_low = tokens[pred_end_idx].word.lower().replace("\u2019", "'")
            nxt = tokens[pred_end_idx + 1]
            if (cur_low in AUX_MODALS or cur_low in CONTRACTIONS or cur_low in LINKING_VERBS) and (
                nxt.word.lower() in ("not", "never", "still", "just", "always", "help", "but")
                or nxt.pos.startswith("v")
            ):
                pred_end_idx += 1
                continue
            break

        predicate = sentence[tokens[verb_idx].start : tokens[pred_end_idx].end].strip()
        rest = sentence[tokens[pred_end_idx].end :].strip(" .!?\"'")
        v_low = tokens[verb_idx].word.lower()

        if is_question:
            ptype = "疑问句"
        elif v_low in LINKING_VERBS and pred_end_idx == verb_idx:
            ptype = "主系表 (SVC)"
        elif rest:
            ptype = "主谓宾 (SVO)" + (" · 否定句" if is_negative else "")
        else:
            ptype = "主谓 (SV)" + (" · 否定句" if is_negative else "")

        return SentenceSkeleton(
            pattern_type=ptype,
            subject=subject,
            predicate=predicate,
            object_or_predicative=rest,
        )

    def _analyze_grammar(
        self, sentence: str, tokens: list[TokenSpan]
    ) -> tuple[list[GrammarItem], list[str], list[str]]:
        items: list[GrammarItem] = []
        key_notes: list[str] = []
        tips: list[str] = []

        # 1. Contractions actually present
        for tok in tokens:
            low = tok.word.lower().replace("\u2019", "'")
            if low in CONTRACTIONS:
                items.append(
                    GrammarItem(
                        span=tok.word,
                        start=tok.start,
                        end=tok.end,
                        category="缩写",
                        label="缩写形式",
                        explanation=CONTRACTIONS[low][1],
                    )
                )

        # 2. Verified multi-word patterns/collocations/phrasal verbs/idioms (from unified COLLOCATION_KB)
        for entry in COLLOCATION_KB:
            m = entry["regex"].search(sentence)
            if m:
                items.append(
                    GrammarItem(
                        span=m.group(0),
                        start=m.start(),
                        end=m.end(),
                        category=entry["phrase_type"],
                        label=entry["phrase_type"],
                        explanation=f"{entry['pattern']}：{entry['meaning']}。{entry['grammar_note']}",
                    )
                )
                key_notes.extend(entry.get("why_notes", []))
                if entry.get("tip"):
                    tips.append(entry["tip"])

        # 3. Object clause (宾语从句) + declarative word order check
        m_obj = re.search(
            r"\b(wonder|know|knew|think|thought|see|saw|find out|found out|say|said|ask|asked|believe|remember)\s+"
            r"(?P<clause>(?:what|why|how|whether|if|that|who|where|when)\s+[A-Za-z']+(?:\s+[A-Za-z']+){1,10})",
            sentence,
            re.IGNORECASE,
        )
        if m_obj:
            clause = m_obj.group("clause").strip(" .,!?")
            c_start = m_obj.start("clause")
            c_end = c_start + len(clause)
            verb = m_obj.group(1)
            wh = clause.split()[0].lower()
            items.append(
                GrammarItem(
                    span=clause,
                    start=c_start,
                    end=c_end,
                    category="宾语从句",
                    label="宾语从句",
                    explanation=f"由 {wh} 引导，作动词 {verb} 的宾语，从句必须使用陈述语序（主语 + 谓语）。",
                )
            )
            key_notes.append(f"为什么 {verb} 后接 {wh}：{wh} 引导宾语从句，并在从句中承担具体语义成分。")
            m_decl = re.match(
                r"^(what|why|how|where|when|who)\s+(she|he|I|they|we|you|it)\s+(was|were|is|are)\s+([a-z]+ing)\b",
                clause,
                re.IGNORECASE,
            )
            if m_decl:
                subj, aux, ving = m_decl.group(2), m_decl.group(3), m_decl.group(4)
                key_notes.append(
                    f"为什么从句用 {subj} {aux} {ving} 而不是 {aux} {subj} {ving}：宾语从句必须保持陈述语序（主语在前、谓语在后），不能倒装成疑问语序。"
                )
                items.append(
                    GrammarItem(
                        span=f"{aux} {ving}",
                        start=sentence.find(f"{aux} {ving}", c_start),
                        end=sentence.find(f"{aux} {ving}", c_start) + len(f"{aux} {ving}"),
                        category="时态",
                        label="过去进行时" if aux.lower() in ("was", "were") else "现在进行时",
                        explanation=f"{aux} + {ving} 表示过去某一时刻正在进行的动作。"
                        if aux.lower() in ("was", "were")
                        else f"{aux} + {ving} 表示正在进行的动作。",
                    )
                )
            tips.append("宾语从句三要素：引导词准确、陈述语序（不倒装）、主从句时态呼应。")

        # 4. Attributive / relative clause (定语从句)
        m_rel = re.search(
            r"\b(?P<head>[A-Za-z]+)\s+(?P<clause>(?:who|which|that)\s+(?:would|was|were|is|are|has|have|had|[a-z]+s|[a-z]+ed)\b[^.,;!?]{2,60})",
            sentence,
        )
        if m_rel and m_rel.group("head").lower() not in (
            "know",
            "knew",
            "think",
            "thought",
            "said",
            "say",
            "believe",
            "hope",
            "wonder",
        ):
            clause = m_rel.group("clause").strip()
            items.append(
                GrammarItem(
                    span=clause,
                    start=m_rel.start("clause"),
                    end=m_rel.start("clause") + len(clause),
                    category="定语从句",
                    label="定语从句",
                    explanation=f"修饰先行词 {m_rel.group('head')}，限定或补充说明该名词的特征。",
                )
            )
            tips.append(f"定语从句紧跟先行词 {m_rel.group('head')}，翻译时常前置译为“……的{m_rel.group('head')}”。")

        # 5. Adverbial clause (状语从句)
        m_adv = re.search(
            r"\b(?P<conj>when|while|because|although|though|if|unless|until|before|after|since)\s+(?P<body>[A-Za-z']+[^,.;!?]{3,60})",
            sentence,
            re.IGNORECASE,
        )
        if m_adv and not (m_obj and m_adv.start() >= m_obj.start("clause")):
            span = m_adv.group(0).strip()
            conj = m_adv.group("conj").lower()
            kind = {
                "when": "时间",
                "while": "时间/对比",
                "before": "时间",
                "after": "时间",
                "until": "时间",
                "since": "时间/原因",
                "because": "原因",
                "although": "让步",
                "though": "让步",
                "if": "条件",
                "unless": "条件",
            }.get(conj, "状语")
            items.append(
                GrammarItem(
                    span=span,
                    start=m_adv.start(),
                    end=m_adv.start() + len(span),
                    category="状语从句",
                    label=f"{kind}状语从句",
                    explanation=f"由 {conj} 引导，交代主句动作发生的{kind}背景。",
                )
            )

        # 6. Non-finite verb (非谓语动词: to do / V-ing / V-ed) — only if present and not already explained as preposition to
        m_inf = re.search(r"\bto\s+([a-z]{2,})\b", sentence)
        if m_inf and not re.search(r"\b(look(?:s|ed|ing)?\s+forward|used)\s+to\b", sentence, re.IGNORECASE):
            w2 = m_inf.group(1).lower()
            if w2 not in (
                "the",
                "a",
                "an",
                "my",
                "his",
                "her",
                "our",
                "their",
                "this",
                "that",
                "me",
                "him",
                "us",
                "them",
                "school",
                "work",
                "bed",
                "home",
            ):
                items.append(
                    GrammarItem(
                        span=m_inf.group(0),
                        start=m_inf.start(),
                        end=m_inf.end(),
                        category="非谓语动词",
                        label="动词不定式",
                        explanation=f"to + {w2} 构成不定式结构，可作宾语、目的状语或补足语。",
                    )
                )

        # 7. Subjunctive mood (虚拟语气)
        m_subj = re.search(
            r"\b(if\s+I\s+were|wish\s+[A-Za-z]+\s+(?:were|had)|would\s+have\s+[a-z]+(?:ed|en))\b",
            sentence,
            re.IGNORECASE,
        )
        if m_subj:
            items.append(
                GrammarItem(
                    span=m_subj.group(0),
                    start=m_subj.start(),
                    end=m_subj.end(),
                    category="虚拟语气",
                    label="虚拟语气",
                    explanation="表示与事实相反的假设、愿望或未能实现的过去推测。",
                )
            )
            tips.append("虚拟语气中，与现在事实相反的 be 动词常用 were（如 If I were...）。")

        # 8. Inversion (倒装)
        m_inv = re.search(
            r"^(Never|Seldom|Rarely|Hardly|Not only|Only\s+\w+)\s+(have|has|had|did|do|does|was|were|will|would|can|could)\b",
            sentence.strip(),
            re.IGNORECASE,
        )
        if m_inv:
            items.append(
                GrammarItem(
                    span=m_inv.group(0),
                    start=m_inv.start(),
                    end=m_inv.end(),
                    category="倒装",
                    label="部分倒装",
                    explanation="否定副词或 Only + 状语置于句首，引发助动词提前至主语前的部分倒装。",
                )
            )
            tips.append("否定词/Only 放句首时记得将助动词提到主语前构成部分倒装。")

        # 9. Coordination (并列结构)
        m_coord = re.search(
            r"\b(not only\s+.+?\s+but\s+(?:also\s+)?|both\s+.+?\s+and\s+|either\s+.+?\s+or\s+|neither\s+.+?\s+nor\s+)\b",
            sentence,
            re.IGNORECASE,
        )
        if m_coord:
            items.append(
                GrammarItem(
                    span=m_coord.group(0).strip(),
                    start=m_coord.start(),
                    end=m_coord.end(),
                    category="并列结构",
                    label="并列连词结构",
                    explanation="连接两个语法地位对等的成分，前后词性或结构保持平行一致。",
                )
            )

        return items, list(dict.fromkeys(key_notes)), list(dict.fromkeys(tips))

    def _analyze_phrase(
        self, sentence: str, selection: str, start: int, end: int, sentence_tokens: list[TokenSpan]
    ) -> PhraseDetail:
        sel_tokens = [t for t in sentence_tokens if t.start >= start and t.end <= end]
        if not sel_tokens:
            sel_tokens = self._analyze_tokens(selection)

        # Check curated collocation KB on selection first
        for entry in COLLOCATION_KB:
            if entry["regex"].search(selection):
                return PhraseDetail(
                    text=selection,
                    start=start,
                    end=end,
                    phrase_type=entry["phrase_type"],
                    verified=True,
                    overall_meaning=entry["meaning"],
                    grammar_note=entry["grammar_note"],
                    role_in_sentence=self._describe_role(selection, sentence, start, end),
                    example=entry.get("example_en", ""),
                    example_zh=entry.get("example_zh", ""),
                    structure=entry.get("structure", entry["pattern"]),
                    restriction=entry.get("restriction", ""),
                    breakdown=sel_tokens,
                )

        # Check if selection itself is a clause (e.g., "what she was thinking")
        first_word = sel_tokens[0].word.lower() if sel_tokens else ""
        if len(sel_tokens) >= 3 and (first_word in WH_WORDS or first_word in ADVERBIAL_CONJ or first_word == "that"):
            ctype = "宾语/名词性从句" if first_word in WH_WORDS or first_word == "that" else "状语从句"
            return PhraseDetail(
                text=selection,
                start=start,
                end=end,
                phrase_type="从句",
                verified=True,
                overall_meaning=f"由 {first_word} 引导的{ctype}，在句中整体充当一个句子成分。",
                grammar_note="从句内部有自己的主语和谓语，整体保持陈述语序。",
                role_in_sentence=self._describe_role(selection, sentence, start, end),
                breakdown=sel_tokens,
            )

        # Check dictionary for multi-word phrase
        if self.library is not None and len(sel_tokens) >= 2:
            row = self.library.lookup(selection.lower())
            if row and row[3]:
                return PhraseDetail(
                    text=selection,
                    start=start,
                    end=end,
                    phrase_type="固定搭配",
                    verified=True,
                    overall_meaning=str(row[3]).splitlines()[0][:100],
                    grammar_note="本地词典已收录该词组，请结合整句语境理解。",
                    role_in_sentence=self._describe_role(selection, sentence, start, end),
                    breakdown=sel_tokens,
                )

        # Single word or unverified ordinary phrase -> NEVER fabricate an overall idiom meaning
        is_multi = len(sel_tokens) >= 2
        if is_multi:
            return PhraseDetail(
                text=selection,
                start=start,
                end=end,
                phrase_type="普通词组",
                verified=False,
                overall_meaning="暂无固定短语词条（未强行编造整体释义，以下为结合语境的逐词拆解）。",
                grammar_note="按词序与局部修饰关系组合理解。",
                role_in_sentence=self._describe_role(selection, sentence, start, end),
                breakdown=sel_tokens,
            )
        t0 = sel_tokens[0] if sel_tokens else None
        return PhraseDetail(
            text=selection,
            start=start,
            end=end,
            phrase_type="单词",
            verified=bool(t0 and t0.meaning and "未收录" not in t0.meaning),
            overall_meaning=t0.meaning if t0 else "",
            grammar_note=t0.contextual_note if t0 and t0.contextual_note else (f"词性：{t0.pos}" if t0 else ""),
            role_in_sentence=self._describe_role(selection, sentence, start, end),
            breakdown=sel_tokens,
        )

    @staticmethod
    def _describe_role(selection: str, sentence: str, start: int, end: int) -> str:
        before = sentence[:start].strip()
        if not before:
            return "位于句首，常充当主语或引导状语成分。"
        if re.search(r"\b(wonder|know|think|see|say|ask|find out)\s*$", before, re.IGNORECASE):
            return "紧跟及物动词后，充当宾语或宾语从句。"
        if re.search(r"\b(am|is|are|was|were|seem|become|feel)\s*$", before, re.IGNORECASE):
            return "紧跟系动词后，充当表语说明主语状态或特征。"
        if re.search(r"\b(in|on|at|for|with|from|to|of|by|about)\s*$", before, re.IGNORECASE):
            return "紧跟介词后，充当介词宾语。"
        return "在当前句中作为核心语义或修饰成分使用。"

    @staticmethod
    def _build_context_note(
        sentence: str, selection: str, start: int, end: int, tokens: list[TokenSpan], context_before: list[str]
    ) -> str:
        notes: list[str] = []
        for t in tokens:
            if t.start >= start and t.end <= end and t.contextual_note:
                notes.append(f"{t.word}：{t.contextual_note}")
        if context_before:
            prev = context_before[-1][:72]
            notes.append(f"承接上文对白：“{prev}”")
        return "；".join(notes)

    @staticmethod
    def _translate_sentence(sentence: str) -> str:
        low = sentence.strip().rstrip(".!?").lower()
        curated = {
            "i couldn't help but wonder what she was thinking": "我忍不住想知道她当时在想些什么。",
            "i look forward to seeing you": "我期待着见到你。",
        }
        if low in curated:
            return curated[low]
        return "（离线基础译文模式：请结合下方主干与逐词拆解理解）"


def validate_ai_analysis(ai_payload: dict, source_sentence: str) -> dict:
    """Layer-3 guardrail: reject fabricated spans/words not present in source_sentence."""
    src_low = source_sentence.lower()
    issues: list[str] = []
    cleaned_structures = []
    for item in ai_payload.get("grammar_structures", []) or []:
        span = str(item.get("span", "")).strip()
        if span and span.lower() not in src_low:
            issues.append(f"AI 引用了原文不存在的片段：{span}")
            continue
        cleaned_structures.append(item)
    validated = dict(ai_payload)
    validated["grammar_structures"] = cleaned_structures
    validated["validation_issues"] = issues
    validated["confidence"] = "low" if issues else str(ai_payload.get("confidence", "high"))
    if issues:
        validated["uncertainty_notice"] = "部分 AI 分析片段未在原文中找到，已自动过滤；请以本地校验结果为准。"
    return validated
