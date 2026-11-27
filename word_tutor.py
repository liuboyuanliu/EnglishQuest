"""Small, reviewed overrides to the ECDICT form and phrase tables."""

import re

FORMS = {
    "went": "go",
    "experienced": "experience",
    "was": "be",
    "were": "be",
    "children": "child",
    "running": "run",
    "studies": "study",
    "bought": "buy",
}
PHRASES = {
    "give up": ("放弃", "She refused to give up."),
    "look forward to": ("期待", "I look forward to seeing you again."),
    "on the left": ("在左边", "The waiting room is on the left."),
    "be used to": ("习惯于（后接名词或动名词）", "She is used to working at night."),
    "take care of": ("照顾；处理", "He offered to take care of the children."),
}
IPA = {
    "go": ("ɡəʊ", "ɡoʊ"),
    "be": ("biː", "biː"),
    "child": ("tʃaɪld", "tʃaɪld"),
    "run": ("rʌn", "rʌn"),
    "study": ("ˈstʌdi", "ˈstʌdi"),
    "buy": ("baɪ", "baɪ"),
    "experience": ("ɪkˈspɪəriəns", "ɪkˈspɪriəns"),
    "good": ("ɡʊd", "ɡʊd"),
    "well": ("wel", "wel"),
}


def word_form(key, sentence="", offset=0):
    if key == "better":
        previous = re.findall(r"[A-Za-z]+", sentence[:offset].lower())
        if previous and previous[-1] in {
            "feel",
            "feels",
            "felt",
            "do",
            "did",
            "work",
            "worked",
            "play",
            "played",
            "slept",
            "heard",
            "hear",
            "understand",
            "perform",
        }:
            return "well"
        return "good"
    return FORMS.get(key, key)


def phrase_form(phrase, following=""):
    match = re.fullmatch(r"(?:am|is|are|was|were|be|been) used to", phrase)
    if match and not re.match(
        r"\s+(?:be|make|treat|open|cut|write|save|measure|build|drive|help|find)\b", following, re.IGNORECASE
    ):
        return "be used to"
    return phrase
