"""Verified Phrase & Collocation Recognition, Contextual Ranking, and Consistency Guard (V0.8.0)."""

from __future__ import annotations

import re

from .schema import KeyExpression

# Strict 7-category taxonomy required by V0.8.0:
# 1. 固定搭配 (Collocation)
# 2. 动词短语 (Phrasal Verb)
# 3. 习语 (Idiom)
# 4. 固定句型 (Pattern)
# 5. 介词搭配 (Prepositional Pattern)
# 6. 普通词组 (Free Combination)
# 7. 从句 (Clause)
VALID_CATEGORIES = {
    "固定搭配",
    "动词短语",
    "习语",
    "固定句型",
    "介词搭配",
    "普通词组",
    "从句",
}

# Domain jargon terms from ECDICT that frequently pollute literary / conversational game dialogue
_JARGON_NOISE_RE = re.compile(
    r"\b(?:tax|tariff|bureau|commission|broker|derivative|arbitrage|bond|equity|margin|ledger|audit|fiscal|"
    r"statute|ordinance|jurisdiction|theorem|coefficient|matrix|isotope|molecule|polymer|enzyme|syndrome|"
    r"voltage|impedance|bandwidth|protocol|register|compiler|subroutine|area|bank|fund|rate|quota|index)\b",
    re.IGNORECASE,
)
_FINANCE_CONTEXT_RE = re.compile(
    r"\b(?:bank|money|currency|stock|market|trade|dollar|yen|euro|price|buy|sell|economy|finance|tax|rate)\b",
    re.IGNORECASE,
)

# Curated, linguistically verified collocation & phrase knowledge base
COLLOCATION_KB: list[dict] = [
    # --- 固定句型 (Patterns) ---
    {
        "id": "couldnt_help_but",
        "regex": re.compile(r"\b(couldn't|could not|can't|cannot)\s+help\s+but\s+([a-z]+)\b", re.IGNORECASE),
        "headwords": ["help", "but", "could", "can"],
        "phrase_type": "固定句型",
        "pattern": "can't / couldn't help but + do",
        "meaning": "忍不住做某事；禁不住……",
        "context_meaning": "表示情感、念头或本能反应难以抑制，比 can't help doing 更偏书面细腻。",
        "grammar_note": "固定省略句型，but 后接不带 to 的动词原形。",
        "structure": "can't / couldn't help but + 动词原形",
        "restriction": "but 后必须接动词原形，不可接 to do 或 V-ing。",
        "example_en": "I couldn't help but smile when I read her letter.",
        "example_zh": "读到她的信时，我忍不住笑了出来。",
        "tip": "易错点：couldn't help but 后接动词原形（wonder），不能接 to wonder 或 wondering。",
        "why_notes": [
            "为什么用 couldn't：与主句过去语境保持时态一致，表示当时无法抑制某种想法或反应。",
            "为什么用 help but：can't/couldn't help but + 动词原形是固定句型，相当于 can't help + V-ing，语气更书面细腻。",
        ],
    },
    {
        "id": "cant_help_doing",
        "regex": re.compile(r"\b(couldn't|could not|can't|cannot)\s+help\s+([a-z]+ing)\b", re.IGNORECASE),
        "headwords": ["help", "could", "can"],
        "phrase_type": "固定句型",
        "pattern": "can't / couldn't help + V-ing",
        "meaning": "忍不住做某事；情不自禁地……",
        "context_meaning": "在否定句中 help 意为“避免/抑制”，表达无法控制某种举动。",
        "grammar_note": "help 在此作及物动词“避免”，后接动名词（V-ing）。",
        "structure": "can't / couldn't help + V-ing",
        "restriction": "不可与 can't help (to) do“不能帮忙做某事”混淆。",
        "example_en": "She couldn't help laughing at the joke.",
        "example_zh": "听到这个笑话，她忍不住笑了起来。",
        "tip": "对比记忆：can't help doing（忍不住做）vs can't help to do（帮不上忙做）。",
        "why_notes": ["help 在否定句中可作“避免”讲，后接动名词 V-ing。"],
    },
    {
        "id": "used_to_do",
        "regex": re.compile(r"\bused\s+to\s+([a-z]+)\b", re.IGNORECASE),
        "headwords": ["used", "use"],
        "phrase_type": "固定句型",
        "pattern": "used to + do",
        "meaning": "过去常常（现在不再如此）",
        "context_meaning": "强调过去持续的习惯或状态，并暗含如今已经改变。",
        "grammar_note": "情态动词短语，后接动词原形。",
        "structure": "主语 + used to + 动词原形",
        "restriction": "仅用于过去时，否定式为 didn't use to 或 used not to。",
        "example_en": "We used to walk along the river every evening.",
        "example_zh": "我们过去每天傍晚都会沿着河边散步。",
        "tip": "区分：used to do（过去常常）vs be used to doing（习惯于）。",
        "why_notes": ["used to + 动词原形只用于表达过去习惯或状态，暗含现在已经改变。"],
    },
    {
        "id": "be_supposed_to",
        "regex": re.compile(r"\b(?:am|is|are|was|were|be)\s+supposed\s+to\s+([a-z]+)\b", re.IGNORECASE),
        "headwords": ["suppose", "supposed"],
        "phrase_type": "固定句型",
        "pattern": "be supposed to + do",
        "meaning": "应该；按理应当；被期望……",
        "context_meaning": "表示按规定、约定或常理应当如此，过去式 was/were supposed to 常暗含“本应该（但实际上没有）”。",
        "grammar_note": "被动形态构成的半情态句型，后接动词原形。",
        "structure": "be supposed to + 动词原形",
        "restriction": "否定式 be not supposed to 常表“不允许/不应当”。",
        "example_en": "You were supposed to call me last night.",
        "example_zh": "你昨晚本该给我打电话的。",
        "tip": "was/were supposed to do 常用来表达落空的约定或责备。",
    },
    {
        "id": "no_wonder",
        "regex": re.compile(r"\b(?:it's\s+|it\s+is\s+)?no\s+wonder\b", re.IGNORECASE),
        "headwords": ["wonder", "no"],
        "phrase_type": "固定句型",
        "pattern": "(It's) no wonder (that) ...",
        "meaning": "难怪；不足为奇",
        "context_meaning": "表示知道了前因之后，对结果感到恍然大悟、毫不意外。",
        "grammar_note": "名词性固定句型，后常接可省略 that 的主语从句。",
        "structure": "(It's) no wonder (that) + 从句",
        "restriction": "wonder 在此处为不可数名词，不可加冠词 a。",
        "example_en": "No wonder she looked so tired this morning.",
        "example_zh": "难怪她今天早上看起来那么疲惫。",
        "tip": "注意此处 wonder 是名词“惊奇”，不是动词“想知道”。",
    },
    {
        "id": "by_the_time",
        "regex": re.compile(r"\bby\s+the\s+time\b", re.IGNORECASE),
        "headwords": ["time", "by"],
        "phrase_type": "固定句型",
        "pattern": "by the time + 从句",
        "meaning": "到……的时候（为止）",
        "context_meaning": "引出时间截止点，主句常用完成时表示在该时间点之前已完成的状态或动作。",
        "grammar_note": "名词短语充当从属连词，引导时间状语从句。",
        "structure": "by the time + 一般过去时/一般现在时，主句（过去完成时/将来完成时）",
        "restriction": "从句中通常不用将来时，而用一般现在时代替。",
        "example_en": "By the time he reached the station, the train had already left.",
        "example_zh": "等他赶到车站时，火车已经开走了。",
        "tip": "主从句时态呼应：从句过去时 → 主句常配过去完成时或表状态的过去时。",
    },
    {
        "id": "had_better",
        "regex": re.compile(r"\b(?:had|'d)\s+better\s+(?:not\s+)?([a-z]+)\b", re.IGNORECASE),
        "headwords": ["better", "had"],
        "phrase_type": "固定句型",
        "pattern": "had better (not) + do",
        "meaning": "最好（不）做某事",
        "context_meaning": "表达当下紧迫的建议或委婉警告，与过去时无关。",
        "grammar_note": "情态句型，后接动词原形，否定词 not 放在 better 之后。",
        "structure": "主语 + had better (not) + 动词原形",
        "restriction": "不可说 had better to do 或 hadn't better。",
        "example_en": "We'd better leave before it gets dark.",
        "example_zh": "天黑之前我们最好先走。",
        "tip": "这里的 had 不是过去时，而是固定情态表达。",
    },
    {
        "id": "would_rather",
        "regex": re.compile(r"\b(?:would|'d)\s+rather\s+(?:not\s+)?([a-z]+)\b", re.IGNORECASE),
        "headwords": ["rather", "would"],
        "phrase_type": "固定句型",
        "pattern": "would rather (not) + do (than do)",
        "meaning": "宁愿；更愿意",
        "context_meaning": "表达主观偏好或两害相权取其轻的选择。",
        "grammar_note": "情态表达，后接动词原形；比较两件事时用 than + 动词原形。",
        "structure": "would rather + do (+ than + do)",
        "restriction": "后接从句（would rather sb. did）时需用虚拟语气过去式。",
        "example_en": "I would rather stay home than go out in the rain.",
        "example_zh": "我宁愿待在家里，也不愿冒雨出门。",
        "tip": "否定形式是 would rather not do，不要写成 wouldn't rather。",
    },
    {
        "id": "have_nothing_to_do_with",
        "regex": re.compile(r"\b(?:have|has|had|having)\s+nothing\s+to\s+do\s+with\b", re.IGNORECASE),
        "headwords": ["nothing", "do", "with"],
        "phrase_type": "固定句型",
        "pattern": "have nothing to do with + n.",
        "meaning": "与……毫无关系",
        "context_meaning": "明确撇清关联或否认因果联系。",
        "grammar_note": "固定动词句型，后接名词、代词或动名词。",
        "structure": "have nothing / something / little to do with + 名词/代词",
        "restriction": "to do with 为固定搭配，不可省去 to。",
        "example_en": "This decision has nothing to do with you.",
        "example_zh": "这个决定和你毫无关系。",
        "tip": "同类替换：have something to do with（与……有关）。",
    },
    # --- 固定搭配 (Collocations) ---
    {
        "id": "exchange_words",
        "regex": re.compile(r"\bexchange(?:s|d|ing)?\s+words(?:\s+with\s+[A-Za-z']+)?\b", re.IGNORECASE),
        "headwords": ["exchange", "word", "words"],
        "phrase_type": "固定搭配",
        "pattern": "exchange words (with someone)",
        "meaning": "（与某人）交谈；搭话；交流言语",
        "context_meaning": "在日常或文学语境中指“与人交谈、说上几句话”（特定冲突语境下也可指“争执/拌嘴”），不可直译为“交换言论/词汇”。",
        "grammar_note": "动宾固定搭配，words 必须用复数，常与介词 with 连用引出交谈对象。",
        "structure": "exchange words (+ with + 某人)",
        "restriction": "word 在此搭配中通常用复数 words；若说 have a word with 则用单数。",
        "example_en": "They passed each other in the hallway without exchanging words.",
        "example_zh": "他们在走廊里擦肩而过，没有说过一句话。",
        "tip": "切忌逐词译成“交换单词/言论”，在叙述人际疏离时常译作“与人交谈/搭话”。",
        "why_notes": ["exchange words with someone 是自然固定搭配，意为“与某人交谈/搭话”，不能拆成 exchange + words 字面直译。"],
    },
    {
        "id": "look_forward_to",
        "regex": re.compile(r"\blook(?:s|ed|ing)?\s+forward\s+to\b", re.IGNORECASE),
        "headwords": ["look", "forward"],
        "phrase_type": "固定搭配",
        "pattern": "look forward to + n. / V-ing",
        "meaning": "期待；盼望",
        "context_meaning": "表达对即将发生之事怀有欣喜与期待。",
        "grammar_note": "这里的 to 是介词，不是不定式标记，因此后面必须接名词、代词或动名词（V-ing）。",
        "structure": "look forward to + 名词 / 动名词 (V-ing)",
        "restriction": "to 后不可接动词原形（如不能说 look forward to see）。",
        "example_en": "I look forward to seeing you.",
        "example_zh": "我期待与你见面。",
        "tip": "高频易错点：look forward to + doing（to 为介词），同类还有 be used to doing / pay attention to doing。",
        "why_notes": ["to 是介词而非不定式符号：look forward to 后接名词或 V-ing（如 seeing），不可接 see。"],
    },
    {
        "id": "be_used_to",
        "regex": re.compile(r"\b(?:am|is|are|was|were|be|been|get|got|getting)\s+used\s+to\b", re.IGNORECASE),
        "headwords": ["used", "get", "be"],
        "phrase_type": "固定搭配",
        "pattern": "be / get used to + n. / V-ing",
        "meaning": "习惯于……",
        "context_meaning": "be used to 强调“已经习惯的状态”，get used to 强调“逐渐适应的过程”。",
        "grammar_note": "used 为形容词“习惯的”，to 是介词，后接名词或动名词。",
        "structure": "be / get used to + 名词 / 动名词 (V-ing)",
        "restriction": "to 为介词，后面不能直接接动词原形。",
        "example_en": "I am used to waking up early.",
        "example_zh": "我已经习惯早起了。",
        "tip": "易混点：be used to + V-ing（习惯于）不同于 used to + do（过去常常）。",
        "why_notes": ["区分 be used to doing（习惯于）与 used to do（过去常常）。"],
    },
    {
        "id": "take_care_of",
        "regex": re.compile(r"\b(take|takes|took|taken|taking)\s+care\s+of\b", re.IGNORECASE),
        "headwords": ["take", "care"],
        "phrase_type": "固定搭配",
        "pattern": "take care of + n.",
        "meaning": "照顾；照料；负责处理",
        "context_meaning": "对人表示“悉心照料”，对事务表示“妥善处理”。",
        "grammar_note": "动词 + 名词 + 介词构成的固定短语，后接宾语。",
        "structure": "take care of + 人 / 事",
        "restriction": "care 为不可数名词，不可加 a 或复数。",
        "example_en": "He offered to take care of the children.",
        "example_zh": "他主动提出照顾孩子们。",
        "tip": "单独说 Take care! 意为“保重！/小心！”。",
    },
    {
        "id": "take_for_granted",
        "regex": re.compile(r"\b(take|takes|took|taken|taking)\s+.{1,24}?\s+for\s+granted\b", re.IGNORECASE),
        "headwords": ["take", "grant", "granted"],
        "phrase_type": "固定搭配",
        "pattern": "take ... for granted",
        "meaning": "把……视为理所当然",
        "context_meaning": "常带有反思或惋惜语气，指平时习以为常而未加珍惜。",
        "grammar_note": "及物动词搭配，宾语置于 take 与 for granted 之间；接从句时用 it 作形式宾语。",
        "structure": "take + sth. / it (that...) + for granted",
        "restriction": "granted 必须用过去分词形式，不可改为 grant。",
        "example_en": "We often take our health for granted until we lose it.",
        "example_zh": "我们常常把健康视为理所当然，直到失去才懂得珍惜。",
        "tip": "常见结构：take it for granted that ...。",
    },
    {
        "id": "make_up_mind",
        "regex": re.compile(r"\b(make|makes|made|making)\s+up\s+(?:my|your|his|her|its|our|their|one's)\s+mind\b", re.IGNORECASE),
        "headwords": ["make", "mind"],
        "phrase_type": "固定搭配",
        "pattern": "make up one's mind (to do)",
        "meaning": "下定决心；拿定主意",
        "context_meaning": "强调经过犹豫或思考后做出明确决定。",
        "grammar_note": "固定动词搭配，后常接不定式 to do 或疑问词从句。",
        "structure": "make up + 物主代词 + mind (+ to do)",
        "restriction": "主语为复数时可用 minds。",
        "example_en": "She finally made up her mind to leave the hospital.",
        "example_zh": "她终于下定决心离开医院。",
        "tip": "与 decide 相比，更强调“下定决心”的心理过程。",
    },
    {
        "id": "pay_attention_to",
        "regex": re.compile(r"\b(pay|pays|paid|paying)\s+(?:close\s+|much\s+|no\s+)?attention\s+to\b", re.IGNORECASE),
        "headwords": ["pay", "attention"],
        "phrase_type": "固定搭配",
        "pattern": "pay attention to + n. / V-ing",
        "meaning": "注意；关注；留心",
        "context_meaning": "指将注意力集中到某人、某事或细节上。",
        "grammar_note": "to 是介词，后接名词、代词或动名词（V-ing）。",
        "structure": "pay (close/no) attention to + 名词 / V-ing",
        "restriction": "attention 为不可数名词，修饰词放在 attention 前。",
        "example_en": "Please pay attention to what she is saying.",
        "example_zh": "请留心听她在说什么。",
        "tip": "注意动词必须搭配 pay，不能用 give 或 make。",
    },
    {
        "id": "make_sense",
        "regex": re.compile(r"\b(make|makes|made|making)\s+(?:any\s+|no\s+|little\s+|perfect\s+)?sense\b", re.IGNORECASE),
        "headwords": ["make", "sense"],
        "phrase_type": "固定搭配",
        "pattern": "make sense (to sb.)",
        "meaning": "有道理；讲得通；有意义",
        "context_meaning": "评价某个说法、行为或情况是否合乎逻辑、易于理解。",
        "grammar_note": "动宾固定搭配，通常不用被动语态。",
        "structure": "sth. + make(s) sense (+ to sb.)",
        "restriction": "不可按字面译作“制造感觉”。",
        "example_en": "That explanation makes no sense at all.",
        "example_zh": "那种解释根本讲不通。",
        "tip": "衍生搭配：make sense of sth.（弄懂/理解某事）。",
    },
    {
        "id": "keep_in_touch",
        "regex": re.compile(r"\b(keep|keeps|kept|keeping|stay|stayed)\s+in\s+touch(?:\s+with)?\b", re.IGNORECASE),
        "headwords": ["keep", "touch", "stay"],
        "phrase_type": "固定搭配",
        "pattern": "keep / stay in touch (with sb.)",
        "meaning": "（与某人）保持联系",
        "context_meaning": "指分开之后仍通过书信、电话或见面维持往来。",
        "grammar_note": "动词 + 介词短语构成的固定搭配，引出对象时用 with。",
        "structure": "keep / stay in touch (+ with + 某人)",
        "restriction": "touch 前不加冠词。",
        "example_en": "Promise me you'll keep in touch.",
        "example_zh": "答应我，你会保持联系。",
        "tip": "反义搭配：lose touch with（与……失去联系）。",
    },
    {
        "id": "keep_an_eye_on",
        "regex": re.compile(r"\b(keep|keeps|kept|keeping)\s+an\s+eye\s+on\b", re.IGNORECASE),
        "headwords": ["keep", "eye"],
        "phrase_type": "固定搭配",
        "pattern": "keep an eye on + n.",
        "meaning": "照看；留意；盯着",
        "context_meaning": "指暂时帮忙照看某人/某物，或持续留意动态。",
        "grammar_note": "固定动词搭配，后接名词或代词。",
        "structure": "keep an eye on + 人 / 物",
        "restriction": "习惯用单数 an eye，不可随意改成 eyes。",
        "example_en": "Could you keep an eye on my bag for a minute?",
        "example_zh": "能帮我看一下包吗？",
        "tip": "不可直译为“把一只眼睛放在……上”。",
    },
    {
        "id": "fall_asleep",
        "regex": re.compile(r"\b(fall|falls|fell|fallen|falling)\s+asleep\b", re.IGNORECASE),
        "headwords": ["fall", "asleep"],
        "phrase_type": "固定搭配",
        "pattern": "fall asleep",
        "meaning": "入睡；睡着",
        "context_meaning": "强调从清醒进入睡眠的瞬间动作。",
        "grammar_note": "系动词 fall + 表语形容词 asleep。",
        "structure": "主语 + fall asleep",
        "restriction": "短暂性动作，不能与 for two hours 等持续时间状语直接连用（持续状态用 be asleep）。",
        "example_en": "She fell asleep before the movie ended.",
        "example_zh": "电影还没演完她就睡着了。",
        "tip": "区分：fall asleep（动作：睡着）vs be asleep（状态：睡着了）。",
    },
    {
        "id": "change_ones_mind",
        "regex": re.compile(r"\b(change|changes|changed|changing)\s+(?:my|your|his|her|its|our|their|one's)\s+mind\b", re.IGNORECASE),
        "headwords": ["change", "mind"],
        "phrase_type": "固定搭配",
        "pattern": "change one's mind",
        "meaning": "改变主意；反悔",
        "context_meaning": "指推翻先前的决定或想法。",
        "grammar_note": "固定动宾搭配。",
        "structure": "change + 物主代词 + mind",
        "restriction": "注意物主代词需与主语人称一致。",
        "example_en": "Let me know if you change your mind.",
        "example_zh": "如果你改变主意了就告诉我。",
        "tip": "反义对照：make up one's mind（下定决心）。",
    },
    {
        "id": "on_the_healthy_side",
        "regex": re.compile(r"\bon\s+the\s+([a-z]+)\s+side\b", re.IGNORECASE),
        "headwords": ["side", "healthy"],
        "phrase_type": "固定搭配",
        "pattern": "on the + adj. + side",
        "meaning": "偏……；算得上……（委婉说法）",
        "context_meaning": "英语中极常见的委婉程度表达（如 not on the healthy side 意为“算不上健康/身子偏弱”）。",
        "grammar_note": "介词短语作表语，用“偏向某一侧”来缓和语气。",
        "structure": "be (not) on the + 形容词 + side",
        "restriction": "形容词通常置于 the 与 side 之间。",
        "example_en": "Since I was a child, I wasn't on the healthy side.",
        "example_zh": "打从小时候起，我的身体就不算健康。",
        "tip": "切忌直译成“在健康的那一边”，译作“偏……/算不上……”更自然。",
    },
    {
        "id": "brand_new",
        "regex": re.compile(r"\bbrand[\s-]new\b", re.IGNORECASE),
        "headwords": ["brand", "new"],
        "phrase_type": "固定搭配",
        "pattern": "brand new",
        "meaning": "崭新的；全新的（几乎没用过）",
        "context_meaning": "强调物品全新如初，在文学语境中常暗示“一直被闲置、未曾翻动”。",
        "grammar_note": "复合形容词，可作定语或表语。",
        "structure": "remain / be + brand new",
        "restriction": "作前置定语时常带连字符 brand-new。",
        "example_en": "My English textbook remained brand new.",
        "example_zh": "我的英语课本一直崭新如初。",
        "tip": "不要把 brand 误理解成“品牌”，此处是强化“崭新”的固定搭配。",
    },
    # --- 动词短语 (Phrasal Verbs) ---
    {
        "id": "give_up",
        "regex": re.compile(r"\b(give|gives|gave|given|giving)\s+up\b", re.IGNORECASE),
        "headwords": ["give", "up"],
        "phrase_type": "动词短语",
        "pattern": "give up (+ n. / V-ing)",
        "meaning": "放弃；戒除；认输",
        "context_meaning": "表示停止尝试、放弃希望或戒掉某种习惯。",
        "grammar_note": "动词 + 副词构成的短语动词，后接名词或动名词；代词作宾语须放在中间。",
        "structure": "give up + 名词 / V-ing；give + 代词 + up",
        "restriction": "代词宾语必须中置：give it up（不能说 give up it）。",
        "example_en": "Never give up trying.",
        "example_zh": "永远不要放弃尝试。",
        "tip": "代词宾语中置：give it up；后接动词须用 V-ing。",
        "why_notes": ["短语动词 give up 整体表“放弃”，不可按字面拆成“给 + 向上”。"],
    },
    {
        "id": "turn_out",
        "regex": re.compile(r"\b(turn|turns|turned|turning)\s+out\b", re.IGNORECASE),
        "headwords": ["turn", "out"],
        "phrase_type": "动词短语",
        "pattern": "turn out (to be / that ...)",
        "meaning": "结果是；原来是；证明是",
        "context_meaning": "引出与原先预料不同的最终结果或真相。",
        "grammar_note": "作系动词短语使用，无被动语态，常接 to be + 表语或 that 从句。",
        "structure": "turn out (to be) + n./adj.；It turns/turned out that ...",
        "restriction": "主动形式表结果，不可用被动语态（不能说 was turned out）。",
        "example_en": "It turned out to be a misunderstanding.",
        "example_zh": "结果证明这只是一场误会。",
        "tip": "常见结构：It turns/turned out that ...（结果竟然是……）。",
        "why_notes": ["turn out 主动形式表“结果证明是”，不用被动语态。"],
    },
    {
        "id": "go_on",
        "regex": re.compile(r"\b(go|goes|went|gone|going)\s+on\b", re.IGNORECASE),
        "headwords": ["go", "on"],
        "phrase_type": "动词短语",
        "pattern": "go on (+ doing / to do)",
        "meaning": "继续；发生",
        "context_meaning": "What's going on? 意为“怎么了/发生什么事了”；go on doing 表“继续做同一件事”。",
        "grammar_note": "不及物短语动词，接动名词与不定式含义不同。",
        "structure": "go on doing（继续同一件事）vs go on to do（接着做另一件事）",
        "restriction": "不可混淆 doing 与 to do 的语义区别。",
        "example_en": "What is going on here?",
        "example_zh": "这里发生什么事了？",
        "tip": "区分：go on doing（继续同一件事）vs go on to do（转做下一件事）。",
        "why_notes": ["go on 根据语境可表“继续进行”或“（某事）正在发生”。"],
    },
    {
        "id": "find_out",
        "regex": re.compile(r"\b(find|finds|found|finding)\s+out\b", re.IGNORECASE),
        "headwords": ["find", "out"],
        "phrase_type": "动词短语",
        "pattern": "find out (+ n. / 从句)",
        "meaning": "查明；弄清楚；发现（真相/信息）",
        "context_meaning": "强调经过打听、调查、经历或思考后得知事实真相。",
        "grammar_note": "及物动词短语，常接疑问词引导的宾语从句。",
        "structure": "find out + 事实/信息 / wh-从句",
        "restriction": "侧重“得知信息”，找到遗失物品用 find 而非 find out。",
        "example_en": "I want to find out what happened.",
        "example_zh": "我想弄清楚到底发生了什么。",
        "tip": "find 找具体物品，find out 查明真相或信息。",
        "why_notes": ["find 侧重找到具体物品，find out 侧重查明真相或信息。"],
    },
    {
        "id": "figure_out",
        "regex": re.compile(r"\b(figure|figures|figured|figuring)\s+out\b", re.IGNORECASE),
        "headwords": ["figure", "out"],
        "phrase_type": "动词短语",
        "pattern": "figure out + n. / 从句",
        "meaning": "弄明白；想通；算出",
        "context_meaning": "强调经过思考、推理后终于理解某人或某事。",
        "grammar_note": "可分动词短语，代词宾语中置（figure it out）。",
        "structure": "figure out + 问题 / wh-从句；figure + 代词 + out",
        "restriction": "不可将 figure 单独按“数字/身材”直译。",
        "example_en": "I still can't figure out why he left without saying goodbye.",
        "example_zh": "我还是想不通他为什么不辞而别。",
        "tip": "口语极高频，比 understand 更强调“琢磨透、想明白”。",
    },
    {
        "id": "end_up",
        "regex": re.compile(r"\b(end|ends|ended|ending)\s+up\b", re.IGNORECASE),
        "headwords": ["end", "up"],
        "phrase_type": "动词短语",
        "pattern": "end up + V-ing / adj. / prep.",
        "meaning": "最终落得……；结果变成……",
        "context_meaning": "常指事情的发展出乎意料，最终走到某种境地。",
        "grammar_note": "短语动词，后常接动名词 V-ing、形容词或介词短语。",
        "structure": "end up + V-ing / with + n. / in + 地点或状态",
        "restriction": "后接动词时必须用 V-ing，不用不定式。",
        "example_en": "We took a wrong turn and ended up by the sea.",
        "example_zh": "我们拐错了弯，结果最后开到了海边。",
        "tip": "常带“阴差阳错/不知不觉就落得如此”的语气。",
    },
    {
        "id": "run_out_of",
        "regex": re.compile(r"\b(run|runs|ran|running)\s+out\s+of\b", re.IGNORECASE),
        "headwords": ["run", "out"],
        "phrase_type": "动词短语",
        "pattern": "run out of + n.",
        "meaning": "用完；耗尽",
        "context_meaning": "主语通常是人或容器，表示某物（时间、耐心、物资等）消耗殆尽。",
        "grammar_note": "三词动词短语，后接被耗尽的名词。",
        "structure": "人 + run out of + 物（对比：物 + run out）",
        "restriction": "主动形式，不能说 be run out of。",
        "example_en": "We are running out of time.",
        "example_zh": "我们的时间不多了。",
        "tip": "对比：Time is running out.（物作主语不用 of）vs We ran out of time.（人作主语用 of）。",
    },
    {
        "id": "put_up_with",
        "regex": re.compile(r"\b(put|puts|putting)\s+up\s+with\b", re.IGNORECASE),
        "headwords": ["put", "up", "with"],
        "phrase_type": "动词短语",
        "pattern": "put up with + n. / V-ing",
        "meaning": "忍受；容忍",
        "context_meaning": "指勉强忍耐令人不快的人、声音或处境。",
        "grammar_note": "不可分三词动词短语，相当于 tolerate。",
        "structure": "put up with + 名词 / 动名词",
        "restriction": "宾语必须放在 with 之后。",
        "example_en": "I don't know how you put up with that noise every day.",
        "example_zh": "我真不知道你每天怎么忍受那种噪音的。",
        "tip": "口语中极常用于否定句 can't put up with（受不了）。",
    },
    {
        "id": "get_along_with",
        "regex": re.compile(r"\b(get|gets|got|gotten|getting)\s+along(?:\s+well)?\s+with\b", re.IGNORECASE),
        "headwords": ["get", "along"],
        "phrase_type": "动词短语",
        "pattern": "get along (well) with + sb.",
        "meaning": "与某人和睦相处；进展顺利",
        "context_meaning": "描述人际关系融洽程度或某项事务的进展。",
        "grammar_note": "动词短语，可用 well / badly 修饰。",
        "structure": "get along (+ well/badly) + with + 人/事",
        "restriction": "英式英语也常说 get on with。",
        "example_en": "She gets along well with everyone in her class.",
        "example_zh": "她和班上每个人都相处得很好。",
        "tip": "引出相处对象时不要漏掉介词 with。",
    },
    {
        "id": "come_across",
        "regex": re.compile(r"\b(come|comes|came|coming)\s+across\b", re.IGNORECASE),
        "headwords": ["come", "across"],
        "phrase_type": "动词短语",
        "pattern": "come across + n.",
        "meaning": "偶然遇见；无意中发现",
        "context_meaning": "强调不期而遇，也可表“给人留下……印象”（come across as）。",
        "grammar_note": "不可分动词短语，不用被动语态。",
        "structure": "come across + 人/物；come across as + adj./n.",
        "restriction": "不可拆开把宾语放中间。",
        "example_en": "I came across an old photograph while cleaning the room.",
        "example_zh": "打扫房间时，我偶然翻出了一张旧照片。",
        "tip": "注意区分 come across（偶遇）与 come across as（给人的印象是）。",
    },
    {
        "id": "get_rid_of",
        "regex": re.compile(r"\b(get|gets|got|gotten|getting)\s+rid\s+of\b", re.IGNORECASE),
        "headwords": ["get", "rid"],
        "phrase_type": "动词短语",
        "pattern": "get rid of + n.",
        "meaning": "摆脱；除去；丢掉",
        "context_meaning": "指摆脱困扰、习惯、情绪或不需要的物品。",
        "grammar_note": "固定动词短语，后接名词、代词或动名词。",
        "structure": "get rid of + 名词 / V-ing",
        "restriction": "rid 为过去分词形容词，不可加 s 或变化。",
        "example_en": "He couldn't get rid of the feeling that something was wrong.",
        "example_zh": "他怎么也摆脱不了那种不对劲的感觉。",
        "tip": "状态表达可用 be rid of（已摆脱）。",
    },
    {
        "id": "pass_away",
        "regex": re.compile(r"\b(pass|passes|passed|passing)\s+away\b", re.IGNORECASE),
        "headwords": ["pass", "away"],
        "phrase_type": "动词短语",
        "pattern": "pass away",
        "meaning": "去世；逝世（委婉语）",
        "context_meaning": "对“死亡”的温和委婉表达，在医疗/告别题材作品中高频出现。",
        "grammar_note": "不及物动词短语，不接宾语。",
        "structure": "人 + pass away",
        "restriction": "不能直接带宾语，也不用于无生命物体。",
        "example_en": "Her grandmother passed away peacefully last winter.",
        "example_zh": "她的祖母去年冬天安详离世了。",
        "tip": "不要与 pass by（经过）或 pass out（昏倒）混淆。",
    },
    {
        "id": "show_up",
        "regex": re.compile(r"\b(show|shows|showed|shown|showing)\s+up\b", re.IGNORECASE),
        "headwords": ["show", "up"],
        "phrase_type": "动词短语",
        "pattern": "show up",
        "meaning": "出现；露面；到场",
        "context_meaning": "常用于约定见面时“最终来了/没露面”。",
        "grammar_note": "不及物动词短语，口语常用。",
        "structure": "主语 + show up (+ 地点/时间)",
        "restriction": "偏口语，相当于 appear / arrive。",
        "example_en": "Everyone was worried when he didn't show up.",
        "example_zh": "他没露面时，大家都很担心。",
        "tip": "不要按字面拆成“展示 + 向上”。",
    },
    {
        "id": "deal_with",
        "regex": re.compile(r"\b(deal|deals|dealt|dealing)\s+with\b", re.IGNORECASE),
        "headwords": ["deal", "with"],
        "phrase_type": "动词短语",
        "pattern": "deal with + n.",
        "meaning": "处理；应对；涉及",
        "context_meaning": "对问题表“妥善处理”，对人表“打交道”，对作品表“以……为题材”。",
        "grammar_note": "不及物动词 deal + 介词 with。",
        "structure": "deal with + 问题 / 人 / 主题",
        "restriction": "提问方式常用 How do you deal with ...?（不用 what）。",
        "example_en": "She didn't know how to deal with the silence.",
        "example_zh": "她不知道该如何面对这片沉默。",
        "tip": "记住搭配：How to deal with vs What to do with。",
    },
    # --- 介词搭配 (Prepositional Patterns) ---
    {
        "id": "out_of_breath",
        "regex": re.compile(r"\bout\s+of\s+breath\b", re.IGNORECASE),
        "headwords": ["breath", "out"],
        "phrase_type": "介词搭配",
        "pattern": "out of breath",
        "meaning": "上气不接下气；喘不过气来",
        "context_meaning": "形容奔跑、爬楼或激动后呼吸急促的状态。",
        "grammar_note": "介词短语，在句中常作表语或伴随状语。",
        "structure": "be / get / arrive + out of breath",
        "restriction": "breath 为不可数名词，不加冠词。",
        "example_en": "He ran up the stairs and arrived out of breath.",
        "example_zh": "他跑上楼梯，到的时候已经气喘吁吁。",
        "tip": "同类介词搭配：out of sight（看不见）、out of control（失控）。",
        "why_notes": ["out of 表示“脱离/耗尽某种状态”，与 breath 搭配表“喘不过气”。"],
    },
    {
        "id": "in_order_to",
        "regex": re.compile(r"\bin\s+order\s+to\b", re.IGNORECASE),
        "headwords": ["order", "in"],
        "phrase_type": "介词搭配",
        "pattern": "in order to + do",
        "meaning": "为了……（表目的）",
        "context_meaning": "清晰引出动作的目的，语气比单独的 to 更正式。",
        "grammar_note": "复合介词/目的引导结构，后接动词原形；否定式为 in order not to。",
        "structure": "in order (not) to + 动词原形",
        "restriction": "否定词 not 必须放在 to 之前。",
        "example_en": "She left early in order to catch the first train.",
        "example_zh": "为了赶上头班车，她很早就出发了。",
        "tip": "否定结构：in order not to do（不要写成 in order to not do）。",
        "why_notes": ["in order to 明确引出动作目的，可置于句首或句中。"],
    },
    {
        "id": "at_least",
        "regex": re.compile(r"\bat\s+least\b", re.IGNORECASE),
        "headwords": ["least", "at"],
        "phrase_type": "介词搭配",
        "pattern": "at least",
        "meaning": "至少；起码",
        "context_meaning": "给出最低数量下限，或表达“退一步讲总归……”的宽慰语气。",
        "grammar_note": "固定介词短语，在句中作状语修饰数量或整句。",
        "structure": "at least + 数量 / 句子",
        "restriction": "不可省略介词 at。",
        "example_en": "At least we tried our best.",
        "example_zh": "至少我们已经尽力了。",
        "tip": "反义搭配：at most（至多）。",
        "why_notes": ["at least 用于给出最低限度或退一步的安慰。"],
    },
    {
        "id": "instead_of",
        "regex": re.compile(r"\binstead\s+of\b", re.IGNORECASE),
        "headwords": ["instead", "of"],
        "phrase_type": "介词搭配",
        "pattern": "instead of + n. / V-ing",
        "meaning": "代替；而不是",
        "context_meaning": "表示选择了前者而未选择后者。",
        "grammar_note": "复合介词搭配，后接名词、代词或动名词（V-ing）。",
        "structure": "instead of + 名词 / 代词 / V-ing",
        "restriction": "of 后接动词必须用 -ing 形式，不可直接接动词原形。",
        "example_en": "We walked instead of taking a bus.",
        "example_zh": "我们步行去的，没有坐公交车。",
        "tip": "instead 单独作副词用（常放句末），instead of 后必须接宾语。",
        "why_notes": ["instead 单独作副词用，instead of 后必须接宾语。"],
    },
    {
        "id": "in_the_midst_of",
        "regex": re.compile(r"\bin\s+the\s+midst\s+of\b", re.IGNORECASE),
        "headwords": ["midst", "in"],
        "phrase_type": "介词搭配",
        "pattern": "in the midst of + n.",
        "meaning": "在……之中；正值……当中",
        "context_meaning": "带有较强画面感与文学色彩，表示置身于某种景物、季节或事件之中。",
        "grammar_note": "复合介词短语，后接名词或动名词。",
        "structure": "in the midst of + 名词短语",
        "restriction": "midst 前通常保留定冠词 the。",
        "example_en": "In the midst of that pure white sky of the rainy season.",
        "example_zh": "在梅雨季那片纯白的天空之下。",
        "tip": "比 in the middle of 更具书面和文学氛围。",
    },
    {
        "id": "at_some_point",
        "regex": re.compile(r"\bat\s+some\s+point\b", re.IGNORECASE),
        "headwords": ["point", "some"],
        "phrase_type": "介词搭配",
        "pattern": "at some point",
        "meaning": "不知从何时起；在某个时候",
        "context_meaning": "回忆往事时常译作“不知什么时候起”，表达模糊的时间节点。",
        "grammar_note": "时间状语介词短语，常置于句首或句末。",
        "structure": "at some point (+ in time / in the past)",
        "restriction": "搭配介词为 at，不可替换为 in。",
        "example_en": "At some point, we became mere acquaintances.",
        "example_zh": "不知从何时起，我们只剩点头之交。",
        "tip": "不要生硬译成“在某一点上”，按语境译为“不知什么时候/在某个时刻”。",
    },
    {
        "id": "in_spite_of",
        "regex": re.compile(r"\bin\s+spite\s+of\b", re.IGNORECASE),
        "headwords": ["spite", "in"],
        "phrase_type": "介词搭配",
        "pattern": "in spite of + n. / V-ing",
        "meaning": "尽管；虽然；不顾",
        "context_meaning": "引导让步关系，相当于 despite。",
        "grammar_note": "复合介词短语，后接名词短语或动名词，不能直接接完整句子。",
        "structure": "in spite of + 名词 / V-ing（接句子用 in spite of the fact that）",
        "restriction": "不能像 although 那样直接引导从句。",
        "example_en": "In spite of the cold, she opened the window.",
        "example_zh": "尽管天气很冷，她还是打开了窗户。",
        "tip": "注意 despite 后不加 of，而 in spite 后必须加 of。",
    },
    {
        "id": "even_so",
        "regex": re.compile(r"\beven\s+so\b", re.IGNORECASE),
        "headwords": ["even", "so"],
        "phrase_type": "介词搭配",
        "pattern": "even so",
        "meaning": "即便如此；尽管这样",
        "context_meaning": "承接上文转折，强调虽然存在前文不利条件，结果依然如此。",
        "grammar_note": "副词性连接短语，常放句首并用逗号隔开。",
        "structure": "(But) even so, + 句子",
        "restriction": "so 指代前文所述情况。",
        "example_en": "But even so, I went to grade school normally.",
        "example_zh": "但即便如此，我还是像平常一样上了小学。",
        "tip": "与 even though 不同，even so 本身不引导从句，而是独立作转折状语。",
    },
    {
        "id": "in_the_beginning",
        "regex": re.compile(r"\bin\s+the\s+beginning\b", re.IGNORECASE),
        "headwords": ["beginning", "begin"],
        "phrase_type": "介词搭配",
        "pattern": "in the beginning",
        "meaning": "起初；一开始",
        "context_meaning": "常与后文的转折（后来情况发生变化）形成对比。",
        "grammar_note": "时间状语介词短语，不接 of。",
        "structure": "In the beginning, + 句子",
        "restriction": "后接 of + 名词时应用 at the beginning of。",
        "example_en": "In the beginning, everyone in the class came to visit me each day.",
        "example_zh": "起初，班里的每个人每天都会来看望我。",
        "tip": "区分：in the beginning（起初，单独使用）vs at the beginning of（在……之初）。",
    },
    {
        "id": "at_a_loss",
        "regex": re.compile(r"\bat\s+a\s+loss\b", re.IGNORECASE),
        "headwords": ["loss", "at"],
        "phrase_type": "介词搭配",
        "pattern": "be at a loss (for words / what to do)",
        "meaning": "不知所措；茫然；语塞",
        "context_meaning": "形容面对突发情况时一时不知如何应对或开口。",
        "grammar_note": "介词短语作表语，常接 for words 或不定式。",
        "structure": "be at a loss (+ for words / + wh- to do)",
        "restriction": "不可漏掉不定冠词 a。",
        "example_en": "I was at a loss for words when I heard the news.",
        "example_zh": "听到这个消息时，我一时语塞。",
        "tip": "不要误译为“处于亏损状态”（金融语境 sell at a loss 才指亏本）。",
    },
    {
        "id": "after_all",
        "regex": re.compile(r"\bafter\s+all\b", re.IGNORECASE),
        "headwords": ["after", "all"],
        "phrase_type": "介词搭配",
        "pattern": "after all",
        "meaning": "毕竟；终究",
        "context_meaning": "置于句首/句中常表解释原因（“毕竟……”）；置于句末常表结果与预期相反（“最终还是……”）。",
        "grammar_note": "介词短语作话语标记/状语。",
        "structure": "After all, ...（毕竟）/ ... after all.（终究）",
        "restriction": "不可按字面译作“在所有之后”。",
        "example_en": "Don't be too hard on yourself; you're only human, after all.",
        "example_zh": "别对自己太苛刻，毕竟你只是个普通人。",
        "tip": "根据位置判断译为“毕竟”还是“到底/终究”。",
    },
    {
        "id": "for_good",
        "regex": re.compile(r"\bfor\s+good\b", re.IGNORECASE),
        "headwords": ["good", "for"],
        "phrase_type": "介词搭配",
        "pattern": "for good",
        "meaning": "永远地；永久地；一劳永逸地",
        "context_meaning": "表示某种离开或改变是彻底且不再回头的。",
        "grammar_note": "固定介词短语，作状语常置于句末。",
        "structure": "动词 + for good",
        "restriction": "不要误译为“为了好/做好事”。",
        "example_en": "She decided to leave the city for good.",
        "example_zh": "她决定永远离开这座城市。",
        "tip": "相当于 permanently / forever。",
    },
    {
        "id": "in_vain",
        "regex": re.compile(r"\bin\s+vain\b", re.IGNORECASE),
        "headwords": ["vain", "in"],
        "phrase_type": "介词搭配",
        "pattern": "in vain",
        "meaning": "徒劳地；白费力气地",
        "context_meaning": "表示付出了努力却没有达到预期效果。",
        "grammar_note": "固定介词短语，作方式/结果状语。",
        "structure": "try / wait / search + in vain",
        "restriction": "vain 前不加冠词。",
        "example_en": "He tried in vain to open the locked door.",
        "example_zh": "他试图推开那扇锁着的门，却徒劳无功。",
        "tip": "文学作品中常见，译为“徒劳/白费功夫”。",
    },
    # --- 习语 (Idioms) ---
    {
        "id": "break_a_leg",
        "regex": re.compile(r"\bbreak\s+a\s+leg\b", re.IGNORECASE),
        "headwords": ["break", "leg"],
        "phrase_type": "习语",
        "pattern": "break a leg",
        "meaning": "祝演出顺利；祝你好运",
        "context_meaning": "演艺圈与日常口语中的反话祝福语，绝对不能按字面译成“打断一条腿”。",
        "grammar_note": "祈使句习语，整体表达美好祝愿。",
        "structure": "Break a leg (+ 时间/场合)!",
        "restriction": "仅作祝福习语，不可随意替换其中的名词或冠词。",
        "example_en": "Break a leg tonight! You've rehearsed so hard.",
        "example_zh": "祝你今晚演出顺利！你排练得这么刻苦。",
        "tip": "经典习语，字面直译会完全背离原意。",
    },
    {
        "id": "on_the_house",
        "regex": re.compile(r"\bon\s+the\s+house\b", re.IGNORECASE),
        "headwords": ["house", "on"],
        "phrase_type": "习语",
        "pattern": "on the house",
        "meaning": "店家免费招待；算店里的",
        "context_meaning": "在餐厅、咖啡馆、酒吧场景中指某份食物或饮品由店主请客。",
        "grammar_note": "介词结构习语，常作表语。",
        "structure": "sth. + is/are + on the house",
        "restriction": "house 在此指“店家/餐馆”，非字面“房子上”。",
        "example_en": "This cup of coffee is on the house.",
        "example_zh": "这杯咖啡算店里请你的。",
        "tip": "切忌译成“在房子上”。",
    },
    {
        "id": "once_in_a_blue_moon",
        "regex": re.compile(r"\bonce\s+in\s+a\s+blue\s+moon\b", re.IGNORECASE),
        "headwords": ["moon", "blue", "once"],
        "phrase_type": "习语",
        "pattern": "once in a blue moon",
        "meaning": "千载难逢；极其罕见地",
        "context_meaning": "形容某事发生的频率极低，几乎难得一见。",
        "grammar_note": "固定习语，在句中作频率状语。",
        "structure": "动词短语 + once in a blue moon",
        "restriction": "不可拆解为字面“蓝月亮”。",
        "example_en": "He visits his hometown once in a blue moon.",
        "example_zh": "他难得回一次老家。",
        "tip": "习语需整体记忆，在句中相当于 very rarely。",
        "why_notes": ["英语习语，用来形容某事极其罕见。"],
    },
    {
        "id": "break_the_ice",
        "regex": re.compile(r"\bbreak(?:s|ing)?\s+the\s+ice\b|\bbroke\s+the\s+ice\b|\bbroken\s+the\s+ice\b", re.IGNORECASE),
        "headwords": ["break", "ice"],
        "phrase_type": "习语",
        "pattern": "break the ice",
        "meaning": "打破僵局；缓解初次见面的尴尬",
        "context_meaning": "指主动开口或活跃气氛，消除陌生人之间的拘谨与沉默。",
        "grammar_note": "动宾结构习语，动词 break 随时态变化。",
        "structure": "break the ice (+ with + 方式)",
        "restriction": "定冠词 the 通常不可省略。",
        "example_en": "She told a funny story to break the ice.",
        "example_zh": "她讲了个有趣的故事来打破僵局。",
        "tip": "派生词：icebreaker（破冰活动/开场白）。",
        "why_notes": ["比喻性习语，指消除陌生或拘谨的气氛。"],
    },
    {
        "id": "piece_of_cake",
        "regex": re.compile(r"\b(?:a\s+)?piece\s+of\s+cake\b", re.IGNORECASE),
        "headwords": ["piece", "cake"],
        "phrase_type": "习语",
        "pattern": "a piece of cake",
        "meaning": "小菜一碟；轻而易举的事",
        "context_meaning": "口语中形容某项任务极其简单、毫不费力。",
        "grammar_note": "名词性习语，常作表语。",
        "structure": "sth. + is + a piece of cake",
        "restriction": "偏口语，正式书面语可用 straightforward / effortless。",
        "example_en": "The exam was a piece of cake.",
        "example_zh": "这次考试简直小菜一碟。",
        "tip": "口语习语，不要按字面理解成“一块蛋糕”。",
        "why_notes": ["口语常用习语，形容任务非常简单。"],
    },
    {
        "id": "under_the_weather",
        "regex": re.compile(r"\bunder\s+the\s+weather\b", re.IGNORECASE),
        "headwords": ["weather", "under"],
        "phrase_type": "习语",
        "pattern": "be / feel under the weather",
        "meaning": "身体不舒服；有点小病；精神欠佳",
        "context_meaning": "委婉表达感冒、疲惫或轻微不适。",
        "grammar_note": "介词结构习语，作表语。",
        "structure": "feel / be + under the weather",
        "restriction": "不可按字面译作“在天气下面”。",
        "example_en": "I'm feeling a bit under the weather today.",
        "example_zh": "我今天觉得有点不太舒服。",
        "tip": "日常及医院/校园对白中常见。",
    },
    {
        "id": "sooner_or_later",
        "regex": re.compile(r"\bsooner\s+or\s+later\b", re.IGNORECASE),
        "headwords": ["sooner", "later", "soon", "late"],
        "phrase_type": "习语",
        "pattern": "sooner or later",
        "meaning": "迟早；早晚有一天",
        "context_meaning": "表示某件事无论拖延多久，终究一定会发生。",
        "grammar_note": "并列副词习语，作时间状语。",
        "structure": "Sooner or later, + 句子 / 句子 + sooner or later",
        "restriction": "词序固定，不可倒置为 later or sooner。",
        "example_en": "Sooner or later, the truth will come out.",
        "example_zh": "真相迟早会水落石出。",
        "tip": "固定词序：sooner 在前，later 在后。",
    },
    {
        "id": "have_no_choice_but_to",
        "regex": re.compile(r"\b(?:have|has|had|having)\s+no\s+choice\s+but\s+to\s+[a-z]+\b", re.IGNORECASE),
        "headwords": ["choice", "have", "but"],
        "phrase_type": "固定句型",
        "pattern": "have no choice but to + 动词原形",
        "meaning": "别无选择，只好做某事",
        "context_meaning": "强调客观形势所迫，只能采取某种行动或接受现实。",
        "grammar_note": "but 在此相当于 except，因前面无实义动词 do，故后接带 to 的不定式（to + 动词原形）。",
        "structure": "主语 + have/had no choice but to + 动词原形",
        "restriction": "不可省略 to（区别于 can't help but do 与 do nothing but do）。",
        "example_en": "She had no choice but to accept the truth.",
        "example_zh": "她别无选择，只能接受真相。",
        "tip": "对比记忆：have no choice but to do（带 to）vs couldn't help but do（不带 to）。",
    },
    {
        "id": "not_until_that",
        "regex": re.compile(r"\bit\s+(?:wasn't|was\s+not|isn't|is\s+not)\s+until\b.+?\bthat\b", re.IGNORECASE),
        "headwords": ["until", "that", "not"],
        "phrase_type": "固定句型",
        "pattern": "It wasn't until ... that ...",
        "meaning": "直到……才……（强调句型）",
        "context_meaning": "强调某个关键时间节点或事件发生之后，主句动作才实现。",
        "grammar_note": "由 It is/was not until + 时间状语 + that + 主句 构成强调句，that 后使用肯定陈述语序。",
        "structure": "It wasn't until + 时间/从句 + that + 肯定主句",
        "restriction": "not 已前移至 until 前，that 后的从句不可再重复否定。",
        "example_en": "It wasn't until that moment that I realized what she meant.",
        "example_zh": "直到那一刻我才明白她是什么意思。",
        "tip": "易错点：that 不能误换为 when，且主句不再重复否定词。",
    },
    {
        "id": "turn_down",
        "regex": re.compile(r"\b(?:turn|turns|turned|turning)\s+down\b", re.IGNORECASE),
        "headwords": ["turn", "down"],
        "phrase_type": "动词短语",
        "pattern": "turn down (+ 提议/邀请/音量)",
        "meaning": "拒绝（提议/邀请）；调低（音量）",
        "context_meaning": "在对话与职场/剧情语境中常指委婉或果断地拒绝某项提议、机会或请求。",
        "grammar_note": "可分动词短语，名词宾语可放中间或后面，代词宾语必须放中间（turn it down）。",
        "structure": "turn down + 名词 / turn + 代词 + down",
        "restriction": "代词作宾语须中置：turn it down（不可说 turn down it）。",
        "example_en": "He turned down the offer without hesitation.",
        "example_zh": "他毫不犹豫地拒绝了这个提议。",
        "tip": "一词多义：接 offer/invitation 表“拒绝”，接 volume/heat 表“调小”。",
    },
    {
        "id": "look_away",
        "regex": re.compile(r"\b(?:look|looks|looked|looking)\s+away\b", re.IGNORECASE),
        "headwords": ["look", "away"],
        "phrase_type": "动词短语",
        "pattern": "look away (from ...)",
        "meaning": "移开视线；把目光转向别处",
        "context_meaning": "在文学与游戏对白中常暗示回避眼神、害羞、心虚或刻意装作没看见。",
        "grammar_note": "不及物动词短语，若接具体回避对象需加介词 from。",
        "structure": "主语 + look away (+ from + 宾语)",
        "restriction": "不及物，不直接接宾语。",
        "example_en": "She looked away, pretending not to notice.",
        "example_zh": "她移开了目光，假装没注意到。",
        "tip": "常见描写搭配：look away（移开视线）vs look up（抬头看/查阅）。",
    },
    {
        "id": "for_some_reason",
        "regex": re.compile(r"\bfor\s+some\s+reason\b", re.IGNORECASE),
        "headwords": ["reason", "some"],
        "phrase_type": "固定搭配",
        "pattern": "for some reason",
        "meaning": "不知为何；出于某种原因",
        "context_meaning": "表达说话人说不清具体缘由的直觉或莫名其妙的感受。",
        "grammar_note": "介词短语作句子状语，常置于句首并用逗号隔开。",
        "structure": "For some reason, + 主句",
        "restriction": "reason 用单数，介词固定用 for。",
        "example_en": "For some reason, I felt as though I had seen her before.",
        "example_zh": "不知为何，我感觉好像之前见过她。",
        "tip": "同义表达：somehow / for one reason or another。",
    },
    {
        "id": "as_though",
        "regex": re.compile(r"\bas\s+(?:though|if)\b", re.IGNORECASE),
        "headwords": ["as", "though", "if"],
        "phrase_type": "固定搭配",
        "pattern": "as though / as if + 从句",
        "meaning": "好像；仿佛",
        "context_meaning": "引出与现实可能不同或带主观印象的比喻/假设性感觉。",
        "grammar_note": "复合连词，常位于 feel / look / seem / sound 等感官系动词后；表达非真实假设时从句常用虚拟语气（过去式/过去完成式）。",
        "structure": "feel / look / seem + as though / as if + 从句",
        "restriction": "与过去事实相反或虚拟印象常用 had done。",
        "example_en": "I felt as though I had seen her before.",
        "example_zh": "我感觉仿佛以前见过她。",
        "tip": "as though 与 as if 语义几乎完全相同，as though 略偏书面文学。",
    },
    {
        "id": "if_only",
        "regex": re.compile(r"\bif\s+only\b", re.IGNORECASE),
        "headwords": ["if", "only"],
        "phrase_type": "固定句型",
        "pattern": "If only + 主语 + 虚拟动词（did / had done / would do）",
        "meaning": "要是……就好了；但愿……",
        "context_meaning": "强烈表达对过去或现状的遗憾与未能实现的愿望。",
        "grammar_note": "引导虚拟感叹句：对过去遗憾用 had + 过去分词，对现在遗憾用一般过去式。",
        "structure": "If only + 主语 + had done / were / did ...",
        "restriction": "注意区分 if only（要是……就好了）与 only if（只有当……才）。",
        "example_en": "If only I had understood her feelings sooner.",
        "example_zh": "要是我能早点明白她的感受就好了。",
        "tip": "高频混淆：if only（但愿/要是）vs only if（只有……才，置句首需主句倒装）。",
    },
    {
        "id": "without_hesitation",
        "regex": re.compile(r"\bwithout\s+hesitation\b", re.IGNORECASE),
        "headwords": ["without", "hesitation"],
        "phrase_type": "介词搭配",
        "pattern": "without hesitation",
        "meaning": "毫不犹豫地；干脆利落地",
        "context_meaning": "修饰动作非常果断，没有一丝迟疑。",
        "grammar_note": "介词短语作方式状语，hesitation 为不可数抽象名词，不加冠词。",
        "structure": "动词 + without hesitation",
        "restriction": "固定零冠词搭配，不说 without a hesitation。",
        "example_en": "He turned down the offer without hesitation.",
        "example_zh": "他毫不犹豫地拒绝了这个提议。",
        "tip": "同义副词：unhesitatingly / immediately。",
    },
]

# Build fast headword index for O(1) lookup by lemma/word
_HEADWORD_INDEX: dict[str, list[dict]] = {}
for _entry in COLLOCATION_KB:
    for _hw in _entry["headwords"]:
        _HEADWORD_INDEX.setdefault(_hw.lower(), []).append(_entry)


def _entry_to_key_expression(
    entry: dict,
    text: str,
    start: int,
    end: int,
    relevance: float = 1.0,
    source: str = "kb",
) -> KeyExpression:
    return KeyExpression(
        text=text,
        start=start,
        end=end,
        category=entry["phrase_type"],
        meaning=entry["meaning"],
        context_meaning=entry["context_meaning"],
        grammar_note=entry["grammar_note"],
        structure=entry.get("structure", entry["pattern"]),
        restriction=entry.get("restriction", ""),
        example_en=entry.get("example_en", ""),
        example_zh=entry.get("example_zh", ""),
        tip=entry.get("tip", ""),
        verified=True,
        confidence="high",
        source=source,
        relevance_score=relevance,
    )


def extract_sentence_collocations(
    sentence: str,
    library=None,
    context_before: list[str] | None = None,
    limit: int = 5,
) -> list[KeyExpression]:
    """Extract verified collocations/phrases actually present in `sentence`, mapped to exact spans."""
    if not sentence or not sentence.strip():
        return []
    found: list[KeyExpression] = []
    seen_spans: set[tuple[int, int]] = set()
    seen_ids: set[str] = set()

    # Priority 1: Curated verified KB matches directly in sentence
    for entry in COLLOCATION_KB:
        for m in entry["regex"].finditer(sentence):
            span = (m.start(), m.end())
            if span in seen_spans or entry["id"] in seen_ids:
                continue
            # Skip sub-match inside an already matched longer expression
            if any(s <= m.start() and e >= m.end() for s, e in seen_spans):
                continue
            seen_spans.add(span)
            seen_ids.add(entry["id"])
            found.append(
                _entry_to_key_expression(
                    entry,
                    text=m.group(0),
                    start=m.start(),
                    end=m.end(),
                    relevance=1.0,
                    source="kb",
                )
            )

    # Priority 1.5: Embedded wh-interrogative object clauses (e.g. "wonder what she was thinking", "realized what she meant")
    if len(found) < limit:
        for m in re.finditer(
            r"\b(wonder(?:s|ed|ing)?|know(?:s|ing)?|knew|realiz(?:e|es|ed|ing)|understand(?:s|ing)?|understood|"
            r"remember(?:s|ed|ing)?|ask(?:s|ed|ing)?|tell(?:s|ing)?|told|explain(?:s|ed|ing)?|see(?:s|ing)?|saw)\s+"
            r"((?:what|why|how|where|who|whether)\s+[A-Za-z][A-Za-z'’\-\s]{2,48}?)(?=[.,!?;:\"”'\n]|$)",
            sentence,
            re.IGNORECASE,
        ):
            verb = m.group(1)
            clause = m.group(2).strip()
            c_start, c_end = m.start(2), m.start(2) + len(clause)
            wh_word = clause.split()[0].lower()
            if len(clause.split()) < 3:
                continue
            if any(s <= c_start and e >= c_end for s, e in seen_spans):
                continue
            seen_spans.add((c_start, c_end))
            found.append(
                KeyExpression(
                    text=clause,
                    start=c_start,
                    end=c_end,
                    category="从句",
                    meaning=f"由 {wh_word} 引导的嵌入式疑问从句，作动词 {verb} 的宾语",
                    context_meaning=f"整体充当 {verb} 的宾语，保持陈述语序（主语在动词前），表达“{verb} 的具体内容”。",
                    grammar_note=f"宾语从句结构：{verb} + {wh_word} + 主语 + 谓语（不可用疑问倒装语序）。",
                    structure=f"{verb} + {wh_word} + 主语 + 谓语",
                    restriction="嵌入式疑问从句必须使用陈述语序（如 what she was thinking，不能说 what was she thinking）。",
                    example_en="I couldn't help but wonder what she was thinking.",
                    example_zh="我忍不住想知道她当时在想什么。",
                    tip=f"易错点：{wh_word} 引导的宾语从句须保持陈述语序，且时态需与主句过去时呼应。",
                    verified=True,
                    confidence="high",
                    source="kb",
                    relevance_score=0.95,
                )
            )
            if len(found) >= limit:
                break

    # Priority 2: Verified multi-word ECDICT entries actually occurring in sentence (2-3 word windows)
    if library is not None and len(found) < limit:
        token_matches = list(re.finditer(r"[A-Za-z]+(?:['’-][A-Za-z]+)*", sentence))
        for width in (3, 2):
            for i in range(0, len(token_matches) - width + 1):
                c_start = token_matches[i].start()
                c_end = token_matches[i + width - 1].end()
                if any(not (c_end <= s or c_start >= e) for s, e in seen_spans):
                    continue
                raw_span = sentence[c_start:c_end]
                norm = " ".join(raw_span.lower().replace("\u2019", "'").split())
                if norm in ("in the", "of the", "to the", "on the", "at the", "for the", "with the", "from the", "and the"):
                    continue
                try:
                    row = library.lex.execute("SELECT word, pos, zh FROM entry WHERE word=?", (norm,)).fetchone()
                except Exception:
                    row = None
                if row and row[2]:
                    zh = str(row[2]).splitlines()[0].strip()
                    if not zh or _JARGON_NOISE_RE.search(norm):
                        continue
                    seen_spans.add((c_start, c_end))
                    pos = str(row[1] or "")
                    cat = "动词短语" if pos.startswith("v") else "固定搭配"
                    found.append(
                        KeyExpression(
                            text=raw_span,
                            start=c_start,
                            end=c_end,
                            category=cat,
                            meaning=zh[:80],
                            context_meaning=f"本句中作为{cat}整体理解：{zh[:60]}",
                            grammar_note="本地词典收录的多词词组，请结合整句语境理解。",
                            structure=norm,
                            restriction="按词典固定形式使用。",
                            example_en="",
                            example_zh="",
                            verified=True,
                            confidence="medium",
                            source="dict",
                            relevance_score=0.82,
                        )
                    )
                    if len(found) >= limit:
                        break
            if len(found) >= limit:
                break

    found.sort(key=lambda item: (-item.relevance_score, item.start))
    return found[:limit]


def rank_collocations_for_word(
    word: str,
    lemma: str,
    sentence: str,
    offset: int = -1,
    library=None,
    context_before: list[str] | None = None,
    limit: int = 5,
) -> list[KeyExpression]:
    """Rank collocations for a queried word using the 5-tier contextual priority order.

    Priority:
    1. Collocations actually appearing in the current sentence covering/near the queried word.
    2. Collocations matching the word's POS / syntactic pattern in the current sentence.
    3. Collocations semantically relevant to current context.
    4. High-frequency curated collocations for this headword.
    5. Filtered ECDICT supplemental collocations (excluding unrelated domain jargon).
    """
    low_word = (word or "").lower().replace("\u2019", "'").strip()
    low_lemma = (lemma or low_word).lower().replace("\u2019", "'").strip()
    ranked: list[KeyExpression] = []
    seen_patterns: set[str] = set()

    def _add(expr: KeyExpression):
        key = expr.structure.lower().strip() or expr.text.lower().strip()
        if key in seen_patterns:
            return
        seen_patterns.add(key)
        ranked.append(expr)

    # Tier 1: Expressions actually present in the current sentence that involve this word/offset
    sent_exprs = extract_sentence_collocations(sentence, library=library, context_before=context_before, limit=8)
    for expr in sent_exprs:
        span_low = expr.text.lower()
        covers_offset = offset >= 0 and expr.start <= offset < expr.end
        mentions_word = bool(re.search(rf"\b(?:{re.escape(low_word)}|{re.escape(low_lemma)})\b", span_low))
        if covers_offset or mentions_word:
            if expr.category == "从句":
                expr.relevance_score = 0.92 if covers_offset else 0.88
            else:
                expr.relevance_score = 1.0 if covers_offset else 0.97
            _add(expr)

    # Tier 2 & 4: Curated KB entries indexed by headword (scored higher if POS/context aligns)
    full_ctx = " ".join([*(context_before or []), sentence or ""])
    cand_entries: list[dict] = []
    seen_entry_ids: set[str] = set()
    for entry in _HEADWORD_INDEX.get(low_lemma, []) + _HEADWORD_INDEX.get(low_word, []):
        if entry["id"] not in seen_entry_ids:
            seen_entry_ids.add(entry["id"])
            cand_entries.append(entry)
    for entry in cand_entries:
        if entry["pattern"].lower() in seen_patterns:
            continue
        score = 0.72
        # Boost if related preposition/neighbor appears near the word in sentence
        if sentence and any(
            hw != low_lemma and re.search(rf"\b{re.escape(hw)}\b", sentence, re.IGNORECASE)
            for hw in entry["headwords"]
        ):
            score = 0.85
        _add(
            _entry_to_key_expression(
                entry,
                text=entry["pattern"],
                start=-1,
                end=-1,
                relevance=score,
                source="kb",
            )
        )

    # Tier 5: Filtered ECDICT supplemental collocations (only if NO in-sentence or KB collocation was found)
    has_sentence_match = any(c.start >= 0 for c in ranked)
    if library is not None and not has_sentence_match and len(ranked) < min(limit, 3) and low_lemma and " " not in low_lemma:
        is_finance_ctx = bool(_FINANCE_CONTEXT_RE.search(full_ctx))
        start_prefix = low_lemma + " "
        rows = library.lex.execute(
            "SELECT word, pos, zh FROM entry WHERE word>=? AND word<? ORDER BY length(word), word LIMIT 25",
            (start_prefix, low_lemma + "!"),
        ).fetchall()
        for r_word, r_pos, r_zh in rows:
            if len(ranked) >= limit:
                break
            w_str = str(r_word or "").strip()
            if not w_str or w_str.lower() in seen_patterns:
                continue
            # Filter out domain jargon (e.g., "exchange tax", "exchange area") unless context matches
            if not is_finance_ctx and _JARGON_NOISE_RE.search(w_str):
                continue
            # Skip overly rare 4+ word technical compounds or proper nouns
            if len(w_str.split()) > 3 or not r_zh:
                continue
            zh_first = str(r_zh).splitlines()[0].strip()
            if not zh_first:
                continue
            # Prefer expressions sharing a content word with the current sentence
            overlap = any(
                tok != low_lemma and re.search(rf"\b{re.escape(tok)}\b", sentence or "", re.IGNORECASE)
                for tok in w_str.split()
                if len(tok) > 2
            )
            score = 0.78 if overlap else 0.45
            _add(
                KeyExpression(
                    text=w_str,
                    start=-1,
                    end=-1,
                    category="固定搭配",
                    meaning=zh_first[:64],
                    context_meaning=f"词典常见补充搭配：{zh_first[:60]}",
                    grammar_note="本地词典补充搭配（非本句直接出现，供拓展对比）。",
                    structure=w_str,
                    restriction="",
                    example_en="",
                    example_zh="",
                    verified=True,
                    confidence="medium",
                    source="dict",
                    relevance_score=score,
                )
            )

    ranked.sort(key=lambda item: (-item.relevance_score, item.start if item.start >= 0 else 9999))
    return ranked[:limit]


def verify_collocation_consistency(
    candidates: list[dict],
    sentence: str,
    library=None,
) -> list[KeyExpression]:
    """Cross-check AI or external collocation proposals against source sentence & local dictionary.

    Never allows fabricated idioms: unverified items are downgraded to `普通词组` with `verified=False`.
    """
    src_low = (sentence or "").lower()
    verified_list: list[KeyExpression] = []
    for item in candidates or []:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        idx = src_low.find(text.lower())
        if idx < 0:
            # Reject spans that do not exist in the source sentence
            continue
        end = idx + len(text)
        cat = str(item.get("category") or "普通词组")
        if cat not in VALID_CATEGORIES:
            cat = "普通词组"

        # Verify against curated KB or local dictionary
        kb_hit = next((e for e in COLLOCATION_KB if e["regex"].search(text)), None)
        dict_hit = None
        if kb_hit is None and library is not None:
            dict_hit = library.lookup(text.lower())

        if kb_hit is not None:
            verified_list.append(
                _entry_to_key_expression(kb_hit, sentence[idx:end], idx, end, relevance=0.98, source="kb")
            )
        elif dict_hit is not None and dict_hit[3]:
            verified_list.append(
                KeyExpression(
                    text=sentence[idx:end],
                    start=idx,
                    end=end,
                    category=cat,
                    meaning=str(item.get("meaning") or str(dict_hit[3]).splitlines()[0])[:80],
                    context_meaning=str(item.get("context_meaning") or item.get("meaning") or "")[:120],
                    grammar_note=str(item.get("grammar_note") or "经本地词典校验的多词表达。"),
                    structure=str(item.get("structure") or text),
                    restriction=str(item.get("restriction") or ""),
                    example_en=str(item.get("example_en") or ""),
                    example_zh=str(item.get("example_zh") or ""),
                    verified=True,
                    confidence="medium",
                    source="ai",
                    relevance_score=0.85,
                )
            )
        else:
            # No dictionary or KB backing -> downgrade to unverified 普通词组
            verified_list.append(
                KeyExpression(
                    text=sentence[idx:end],
                    start=idx,
                    end=end,
                    category="普通词组" if cat != "从句" else "从句",
                    meaning=str(item.get("meaning") or "（暂无词典固定词条，按语境组合理解）")[:80],
                    context_meaning=str(item.get("context_meaning") or "低置信度可能搭配，建议结合整句理解。")[:120],
                    grammar_note=str(item.get("grammar_note") or "未在本地固定搭配库中找到直接依据，已标注为普通词组/可能搭配。"),
                    structure=str(item.get("structure") or text),
                    restriction="",
                    example_en=str(item.get("example_en") or ""),
                    example_zh=str(item.get("example_zh") or ""),
                    verified=False,
                    confidence="low",
                    source="ai",
                    relevance_score=0.55,
                )
            )
    return verified_list
