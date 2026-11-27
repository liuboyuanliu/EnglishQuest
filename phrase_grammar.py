"""Fast local phrase-pattern and color-tagged sentence syntax analyzer for V0.5 Immersive."""

import re

from grammar import BOUNDARY, finite_clauses

PHRASE_PATTERNS = [
    (
        re.compile(r"\b(couldn't|could not|can't|cannot)\s+help\s+but\s+([a-z]+)\b", re.IGNORECASE),
        lambda m, lib: {
            "pattern": f"{m.group(1).lower()} help but + 动词原形",
            "overall_meaning": f"忍不住{_zh_head(lib, m.group(2)) or m.group(2)}",
            "breakdown": [
                f"{m.group(1)} help but：忍不住、情不自禁",
                f"{m.group(2)}：{_zh_head(lib, m.group(2)) or '动词原形'}",
            ],
            "usage": "表示情不自禁做某事，but 后接不带 to 的动词原形。",
        },
    ),
    (
        re.compile(r"\bused\s+to\s+([a-z]+)\b", re.IGNORECASE),
        lambda m, lib: {
            "pattern": "used to + 动词原形",
            "overall_meaning": f"过去常常{_zh_head(lib, m.group(1)) or m.group(1)}",
            "breakdown": ["used to：过去习惯/曾经", f"{m.group(1)}：{_zh_head(lib, m.group(1)) or '动词原形'}"],
            "usage": "表示过去持续的习惯或状态，现在已不再如此。",
        },
    ),
    (
        re.compile(r"\b(in\s+order\s+to|so\s+as\s+to)\s+([a-z]+)\b", re.IGNORECASE),
        lambda m, lib: {
            "pattern": f"{m.group(1).lower()} + 动词原形",
            "overall_meaning": f"为了{_zh_head(lib, m.group(2)) or m.group(2)}",
            "breakdown": [
                f"{m.group(1)}：为了（目的状语）",
                f"{m.group(2)}：{_zh_head(lib, m.group(2)) or '动词原形'}",
            ],
            "usage": "引导目的不定式短语，说明动作目的。",
        },
    ),
    (
        re.compile(r"\bout\s+of\s+breath\b", re.IGNORECASE),
        lambda m, lib: {
            "pattern": "out of breath",
            "overall_meaning": "上气不接下气、喘不过气",
            "breakdown": ["out of：缺乏、脱离", "breath：呼吸、气息"],
            "usage": "常作表语或状语（如 get out of breath 跑得气喘吁吁）。",
        },
    ),
    (
        re.compile(r"\bgoing\s+on\b", re.IGNORECASE),
        lambda m, lib: {
            "pattern": "go on / what's going on",
            "overall_meaning": "发生、继续进行",
            "breakdown": ["going：进行", "on：持续"],
            "usage": "What's going on? 意为“怎么了/发生什么事了？”。",
        },
    ),
    (
        re.compile(r"\bat\s+least\b", re.IGNORECASE),
        lambda m, lib: {
            "pattern": "at least",
            "overall_meaning": "至少、起码",
            "breakdown": ["at：在……程度", "least：最少"],
            "usage": "作状语修饰全句或数量，表达最低限度。",
        },
    ),
    (
        re.compile(r"\binstead\s+of\b", re.IGNORECASE),
        lambda m, lib: {
            "pattern": "instead of + 名词/动名词",
            "overall_meaning": "而不是、代替",
            "breakdown": ["instead：代替", "of：介词，后接名词或 V-ing"],
            "usage": "介词短语，引出被替代的对象。",
        },
    ),
]


def _zh_head(library, word):
    if not library:
        return ""
    row = library.lookup(word.lower())
    if not row or not row[3]:
        return ""
    first = str(row[3]).splitlines()[0]
    first = re.sub(r"^[a-z]+\.\s*", "", first).strip()
    return first.split("；")[0].split(";")[0].split("，")[0].strip()


def match_phrase_pattern(library, text):
    for rx, builder in PHRASE_PATTERNS:
        m = rx.search(text)
        if m:
            return builder(m, library)
    return None


def analyze_syntax(library, text, sentence=""):
    """Return local phrase breakdown and color-tagged sentence syntax segments."""
    target = (text or sentence).strip()
    full = (sentence or text).strip()
    pattern = match_phrase_pattern(library, target) or (match_phrase_pattern(library, full) if full != target else None)
    clauses = finite_clauses(full)
    segments = []
    if clauses:
        for idx, c in enumerate(clauses):
            if c["link"]:
                segments.append({"role": "clause", "label": "从句引导词", "text": c["link"]})
            segments.append({"role": "subject", "label": "主语", "text": c["subject"]})
            pred = c["text"][len(c["subject"]) :].strip()
            if pred:
                words = pred.split()
                verb = words[0] if words else pred
                rest = " ".join(words[1:]) if len(words) > 1 else ""
                segments.append({"role": "predicate", "label": "谓语", "text": verb})
                if rest:
                    segments.append({"role": "object", "label": "宾语/补语/状语", "text": rest})
    else:
        # Fallback lightweight clause/modifier split for conversational lines
        parts = BOUNDARY.split(full)
        if len(parts) > 1:
            for i, part in enumerate(parts):
                p = part.strip(" ,")
                if not p:
                    continue
                if i % 2 == 1:
                    segments.append({"role": "clause", "label": "从句连接词", "text": p})
                else:
                    segments.append(
                        {
                            "role": "subject" if i == 0 else "modifier",
                            "label": "主干" if i == 0 else "从句内容",
                            "text": p,
                        }
                    )
        else:
            segments.append({"role": "subject", "label": "原句", "text": full})

    if pattern:
        segments.append(
            {"role": "collocation", "label": "固定句型", "text": f"{pattern['pattern']} → {pattern['overall_meaning']}"}
        )

    tense_summary = (
        "；".join(
            f"{(c['link'] + '从句') if c['link'] else '主句'}：{c['tense']}"
            + (f"（{c['voice']}）" if c["voice"] else "")
            for c in clauses
        )
        if clauses
        else "口语/非典型句式（可点击 AI 语境精讲进一步解析）"
    )
    return {
        "target": target,
        "sentence": full,
        "pattern": pattern,
        "tense_voice": tense_summary,
        "segments": segments,
    }
