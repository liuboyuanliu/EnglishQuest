"""Conservative finite-clause analysis. Unsupported structures remain unconfirmed."""

import re

SUBJECT = r"(?:I|you|he|she|it|we|they|(?:the|a|an|my|his|her|our|their) [a-z]+|[A-Z][a-z]+)"
CLAUSE = re.compile(r"(?P<subject>" + SUBJECT + r")\s+(?P<predicate>.+)", re.IGNORECASE)
BOUNDARY = re.compile(r"\b(before|after|when|while|until|because|although|if|that)\b", re.IGNORECASE)
IRREGULAR = {
    "finished",
    "arrived",
    "went",
    "bought",
    "left",
    "saw",
    "had",
    "was",
    "were",
    "did",
    "made",
    "ran",
    "came",
    "took",
    "said",
}
PARTICIPLES = {"done", "gone", "seen", "bought", "left", "made", "run", "come", "taken", "said", "written", "read"}
BASE = {
    "work",
    "works",
    "play",
    "plays",
    "study",
    "studies",
    "finish",
    "finishes",
    "arrive",
    "arrives",
    "wait",
    "waits",
    "go",
    "goes",
    "run",
    "runs",
    "read",
    "reads",
    "live",
    "lives",
    "am",
    "is",
    "are",
    "have",
    "has",
    "do",
    "does",
    "need",
    "needs",
    "like",
    "likes",
}


def verbal_group(text):
    words = re.findall(r"[a-z]+(?:'[a-z]+)?", text.lower())
    if not words:
        return None
    first = words[0]
    tail = [w for w in words[1:] if w not in {"not", "never", "already", "just", "still"}]
    second, third = (tail + ["", ""])[:2]
    if first in {"have", "has", "had"} and second == "been" and third.endswith("ing"):
        return ("过去" if first == "had" else "现在") + "完成进行时", "主动语态"
    if first in {"have", "has", "had"} and (second.endswith("ed") or second in PARTICIPLES | {"been"}):
        voice = "被动语态" if second == "been" and (third.endswith("ed") or third in PARTICIPLES) else ""
        return ("过去" if first == "had" else "现在") + "完成时", voice
    if first in {"am", "is", "are", "was", "were"} and second.endswith("ing"):
        return ("过去" if first in {"was", "were"} else "现在") + "进行时", "主动语态"
    if first == "will" and (second in BASE or second in {"be", "buy", "see", "leave", "come", "find", "take", "make"}):
        return "一般将来时", "被动语态" if second == "be" and (third.endswith("ed") or third in PARTICIPLES) else ""
    if first in {"am", "is", "are", "was", "were"} and (second.endswith("ed") or second in PARTICIPLES):
        return ("一般过去时" if first in {"was", "were"} else "一般现在时"), "语态待确认（可能是被动式或形容词表语）"
    if first in IRREGULAR or first.endswith("ed") and len(first) > 3:
        return "一般过去时", ""
    if first in BASE:
        return "一般现在时", ""
    return None


def finite_clauses(sentence):
    pieces = BOUNDARY.split(sentence.strip().rstrip(".!?"))
    if len(pieces) > 3:
        return []
    clauses = []
    for index in range(0, len(pieces), 2):
        original = pieces[index].strip(" ,")
        match = CLAUSE.fullmatch(original)
        if not match or not (group := verbal_group(match["predicate"])):
            return []
        clauses.append(
            {
                "text": original,
                "subject": match["subject"],
                "tense": group[0],
                "voice": group[1],
                "link": pieces[index - 1] if index else "",
            }
        )
    return clauses


def verify_lesson(fields, sentence, headings, confirmed="", local_translation=""):
    result = {field: str(fields.get(field) or "").strip() for field in headings}
    clauses = finite_clauses(sentence)
    if clauses:
        result["时态和语态"] = "；".join(
            f"{c['link'] + ' 从句' if c['link'] else '主句'}「{c['text']}」：{c['tense']}"
            + ("、" + c["voice"] if c["voice"] else "")
            for c in clauses
        )
        result["主语"] = "；".join(c["subject"] for c in clauses)
        if len(clauses) == 2 and clauses[1]["link"].lower() != "that":
            result["从句"] = f"{clauses[1]['link']} 引导的从句 · {clauses[1]['text']}"
    else:
        result["时态和语态"] = "待确认" + (" · " + result["时态和语态"] if result["时态和语态"] else "")
    result["中文翻译"] = confirmed or (
        "待确认 · " + result["中文翻译"]
        if re.search(r"[\u3400-\u9fff]", result["中文翻译"])
        else "待确认 · " + local_translation
        if local_translation
        else "待确认 · 暂无可靠译文"
    )
    for field in headings:
        if field in ("时态和语态", "中文翻译") or (field == "主语" and clauses):
            continue
        if field == "从句" and len(clauses) == 2 and clauses[1]["link"].lower() != "that":
            continue
        candidate = result[field]
        if field == "句子主干" and candidate:
            source = set(re.findall(r"[a-z]+", sentence.lower()))
            observed = set(re.findall(r"[a-z]+", candidate.lower()))
            if observed - source:
                candidate = ""
        result[field] = "待确认" + (" · " + candidate if candidate else "")
    return result
