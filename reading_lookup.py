"""Offline lookup anchored to the clicked word's actual span."""

import re

from core import TOKEN, normalize
from language_engine.collocations import rank_collocations_for_word
from phrase_grammar import match_phrase_pattern
from word_tutor import IPA, PHRASES, phrase_form, word_form

_LEX_CACHE = {}


def lookup(library, data):
    sentence, surface = str(data["sentence"]), str(data["word"])
    key = normalize(surface)
    offset = int(data["offset"])
    canonical = phrase_form(word_form(key, sentence, offset), sentence[offset + len(surface) :])
    reviewed = PHRASES.get(canonical)
    cache_key = (id(library), canonical, key)
    if cache_key in _LEX_CACHE:
        row = _LEX_CACHE[cache_key]
    else:
        row = library.lookup(canonical)
        if reviewed and not row:
            row = (canonical, "", "短语", reviewed[0], "")
        if not row and key.endswith("'s") and len(key) > 2:
            row = library.lookup(key[:-2])
        if len(_LEX_CACHE) > 512:
            _LEX_CACHE.clear()
        _LEX_CACHE[cache_key] = row
    if not row:
        with library.db:
            library.db.execute(
                "INSERT INTO vocabulary(word,queries) VALUES(?,1) ON CONFLICT(word) DO UPDATE SET queries=queries+1",
                (key,),
            )
    else:
        with library.db:
            library.db.execute(
                "INSERT INTO vocabulary(word,queries) VALUES(?,1) ON CONFLICT(word) DO UPDATE SET queries=queries+1",
                (row[0],),
            )
    lemma = row[0] if row else key
    pattern = match_phrase_pattern(library, surface) or (
        match_phrase_pattern(library, sentence) if len(key.split()) > 1 else None
    )
    answer = []
    spans = list(TOKEN.finditer(sentence))
    idx = next((i for i, m in enumerate(spans) if m.start() == offset), -1)
    if idx >= 0 and row and len(key.split()) == 1:
        for width in (4, 3, 2):
            for start in range(max(0, idx - width + 1), min(idx + 1, len(spans) - width + 1)):
                chunk = spans[start : start + width]
                phrase = normalize(sentence[chunk[0].start() : chunk[-1].end()])
                approved = PHRASES.get(phrase_form(phrase, sentence[chunk[-1].end() :]))
                if approved:
                    answer.append("本句搭配  " + phrase + "\n" + approved[0])
                    break
                candidate = library.lex.execute(
                    "SELECT word,zh FROM entry WHERE word IN (?,?) ORDER BY word LIMIT 1",
                    (
                        phrase,
                        normalize(
                            sentence[chunk[0].start() : offset] + lemma + sentence[spans[idx].end() : chunk[-1].end()]
                        ),
                    ),
                ).fetchone()
                if candidate:
                    answer.append("本句搭配  " + candidate[0] + "\n" + candidate[1].splitlines()[0])
                    break
            if answer:
                break
    if row:
        pronunciation = IPA.get(lemma)
        ipa = (
            f"英 /{pronunciation[0]}/  美 /{pronunciation[1]}/"
            if pronunciation
            else (f"ECDICT 音标 /{row[1]}/（未区分口音）" if row[1] else "暂缺音标")
        )
        answer.insert(0, f"原形 {lemma} · 当前词形 {surface}\n{ipa} · {row[2]}")
        answer.append("词典释义  " + (reviewed[0] if reviewed else row[3]))
        if reviewed:
            answer.append("英文例句  " + reviewed[1])
        tag = library.lex.execute("SELECT tag FROM tags WHERE word=?", (lemma,)).fetchone()
        levels = library.lex.execute("SELECT pos,level FROM cefr WHERE word=? ORDER BY level,pos", (lemma,)).fetchall()
        if levels:
            answer.append("CEFR  " + " / ".join(f"{pos} {level}" for pos, level in levels))
        if tag and "cet4" in tag[0].lower().split():
            answer.append("CET-4 · 词表收录；结合本句辨认词性和搭配")
        state = library.db.execute("SELECT review FROM vocabulary WHERE word=?", (lemma,)).fetchone()
        if state:
            answer.append(
                "掌握状态  "
                + {"new": "新词", "learning": "学习中", "known": "已掌握", "difficult": "经常出错"}.get(
                    state[0], state[0]
                )
            )
        if not any(item.startswith("本句搭配") for item in answer):
            related = library.phrases(lemma)
            if related:
                answer.append("相关搭配  " + " · ".join(related))
        example = library.db.execute(
            "SELECT sentence FROM example WHERE word=? AND sentence<>? ORDER BY rowid DESC LIMIT 1", (lemma, sentence)
        ).fetchone()
        if example:
            answer.append("收藏例句  " + example[0])
    else:
        answer.append("词典未收录  " + surface)
    if pattern:
        answer.insert(
            0,
            f"固定句型  {pattern['pattern']}\n整体释义  {pattern['overall_meaning']}\n用法  {pattern['usage']}",
        )
    uk_ipa = us_ipa = ipa_text = pos_text = meaning_text = mastery_text = ""
    queries = 0
    favorited = False
    collocations = []
    ranked_collocations = []
    if row:
        pronunciation = IPA.get(lemma)
        if pronunciation:
            uk_ipa, us_ipa = f"/{pronunciation[0]}/", f"/{pronunciation[1]}/"
            ipa_text = f"英 {uk_ipa}  美 {us_ipa}"
        elif row[1]:
            ipa_text = f"/{row[1]}/"
        pos_text = str(row[2] or "")
        meaning_text = str(reviewed[0] if reviewed else row[3] or "")
    ranked_objs = rank_collocations_for_word(
        surface,
        lemma,
        sentence,
        offset=offset,
        library=library,
        context_before=list(data.get("context_before") or []),
        limit=5,
    )
    ranked_collocations = [c.to_dict() for c in ranked_objs]
    collocations = [c.text for c in ranked_objs] or (library.phrases(lemma) if row else [])
    if ranked_objs and not any(item.startswith("本句搭配") for item in answer):
        in_sent = [c for c in ranked_objs if c.start >= 0]
        if in_sent:
            top = in_sent[0]
            answer = [item for item in answer if not item.startswith("相关搭配")]
            insert_pos = 1 if len(answer) > 1 else 0
            answer.insert(insert_pos, f"本句搭配  {top.text}（{top.category}）\n{top.meaning}")
        else:
            answer = [
                ("相关搭配  " + " · ".join(c.text for c in ranked_objs[:3]))
                if item.startswith("相关搭配")
                else item
                for item in answer
            ]
    vrow = library.db.execute("SELECT review, queries FROM vocabulary WHERE word=?", (lemma,)).fetchone()
    if vrow:
        mastery_text = str(vrow[0] or "")
        queries = int(vrow[1] or 0)
    favorited = bool(library.db.execute("SELECT 1 FROM example WHERE word=? LIMIT 1", (lemma,)).fetchone())
    contractions = {
        "couldn't": "could not 的缩写（过去式否定：不能/无法）",
        "wouldn't": "would not 的缩写（过去将来否定）",
        "shouldn't": "should not 的缩写（不应该）",
        "don't": "do not 的缩写（一般现在时否定）",
        "doesn't": "does not 的缩写（三单否定）",
        "didn't": "did not 的缩写（过去时否定）",
        "can't": "cannot 的缩写（不能）",
        "won't": "will not 的缩写（不会）",
        "isn't": "is not 的缩写（不是）",
        "aren't": "are not 的缩写（不是）",
        "wasn't": "was not 的缩写（过去不是）",
        "weren't": "were not 的缩写（过去不是）",
        "haven't": "have not 的缩写（尚未）",
        "hasn't": "has not 的缩写（尚未）",
        "hadn't": "had not 的缩写（过去尚未）",
        "i'm": "I am 的缩写",
        "you're": "you are 的缩写",
        "we're": "we are 的缩写",
        "they're": "they are 的缩写",
        "it's": "it is / it has 的缩写",
        "that's": "that is 的缩写",
        "there's": "there is 的缩写",
        "i've": "I have 的缩写",
        "i'll": "I will 的缩写",
        "i'd": "I would / I had 的缩写",
    }
    breakdown = []
    phrase_tokens = re.findall(r"[A-Za-z]+(?:['’-][A-Za-z]+)*", surface)
    is_phrase = len(phrase_tokens) >= 2
    if is_phrase:
        for tok in phrase_tokens[:10]:
            t_low = tok.lower().replace("\u2019", "'")
            if t_low in contractions:
                breakdown.append(
                    {
                        "word": tok,
                        "lemma": t_low,
                        "phonetic": "",
                        "pos": "缩写",
                        "meaning": contractions[t_low],
                        "role": "缩写",
                    }
                )
                continue
            t_row = library.lookup(t_low)
            t_lem = str(t_row[0]) if t_row else t_low
            t_ipa = f"/{t_row[1]}/" if t_row and t_row[1] else ""
            t_pos = str(t_row[2] or "") if t_row else ""
            t_mean = str(t_row[3] or "").splitlines()[0][:64] if t_row and t_row[3] else ""
            role = "词组"
            if t_pos.startswith("v"):
                role = "动词"
            elif t_pos.startswith("n"):
                role = "名词"
            elif t_pos.startswith("adj"):
                role = "形容词"
            elif t_pos.startswith("adv"):
                role = "副词"
            elif t_pos.startswith(("prep", "conj")):
                role = "虚词"
            breakdown.append(
                {
                    "word": tok,
                    "lemma": t_lem,
                    "phonetic": t_ipa,
                    "pos": t_pos,
                    "meaning": t_mean or "（功能词/未收录）",
                    "role": role,
                }
            )
    phrase_verified = bool(is_phrase and (pattern or reviewed or (row and " " in str(row[0]))))
    return {
        "word": lemma,
        "surface": surface,
        "uk_ipa": uk_ipa,
        "us_ipa": us_ipa,
        "phonetic": ipa_text,
        "pos": pos_text,
        "meaning": meaning_text,
        "mastery": mastery_text,
        "queries": queries,
        "favorited": favorited,
        "collocations": collocations,
        "ranked_collocations": ranked_collocations,
        "phrase_pattern": pattern,
        "phrase_verified": phrase_verified,
        "is_phrase": is_phrase,
        "breakdown": breakdown,
        "dictionary_hit": bool(row),
        "display": "\n".join(answer),
    }
