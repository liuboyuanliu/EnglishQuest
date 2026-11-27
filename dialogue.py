"""Local dialogue history, translation memory and per-game terminology."""

import hashlib
import json
import re

from core import normalize

MEDICAL = r"\b(?:surg\w*|hospitals?|clinics?|nurses?|doctors?|physicians?|patients?|oncolog\w*|dentists?|receptionist|outpatient|pediatric\w*|ward|examination|radiology|therapist|medic\w*|icu|operating room|prescription)\b"
RAIL = r"\b(?:trains?|railway|platform|railroad|bus|coach station|conductor|station|ticket office|track)\b"
AIR = r"\b(?:airport|boarding|flights?|airline|terminal|gate\s*\d+|aircraft|runway)\b"

SPECIAL_EXPRESSIONS = [
    (r"\b(?:7th floor|seventh floor)\b", "7楼", "7楼（临终关怀病房）"),
    (r"\bbreak a leg\b", "break a leg", "祝演出顺利 / 祝好运"),
    (r"\bon the house\b", "on the house", "由店家免费招待"),
    (r"\bpiece of cake\b", "piece of cake", "小菜一碟 / 轻而易举"),
    (r"\briver banks?\b", "river bank", "河岸"),
    (r"\bblood banks?\b", "blood bank", "血库"),
    (r"\bcentral banks?\b", "central bank", "中央银行"),
]


def context_term(sentence, before, after):
    terms = {}
    if re.search(r"\bwaiting rooms?\b", sentence, re.IGNORECASE):
        found = False
        for fragment in [sentence, *reversed(before), *after]:
            for pattern, target in [(MEDICAL, "候诊室"), (RAIL, "候车室"), (AIR, "候机室")]:
                if re.search(pattern, fragment, re.IGNORECASE):
                    terms["waiting room"] = target
                    found = True
                    break
            if found:
                break
        if not found:
            terms["waiting room"] = "等候室"
    for pattern, term_key, meaning in SPECIAL_EXPRESSIONS:
        if re.search(pattern, sentence, re.IGNORECASE):
            terms[term_key] = meaning
    return terms


def apply_terms(text, terms, source):
    for term, meaning in terms.items():
        if term.casefold() == "waiting room":
            text = re.sub(
                r"(?:候车|候诊|候机|候客|等候|等待|候诊等候)(?:的)?(?:房间|大厅|室|厅|区)",
                lambda _, value=meaning: value,
                text,
            )
        if normalize(source).strip(".!?") == normalize(term):
            text = meaning
        elif meaning not in text:
            text += f"\n{term} · {meaning}"
    return text


class ContextStore:
    def __init__(self, db):
        self.db = db
        db.executescript("""
        CREATE TABLE IF NOT EXISTS dialogue(seq INTEGER PRIMARY KEY,game TEXT,session TEXT,line_id TEXT,sentence TEXT);
        CREATE INDEX IF NOT EXISTS dialogue_context ON dialogue(game,session,seq);
        CREATE TABLE IF NOT EXISTS glossary(game TEXT,term TEXT,meaning TEXT,PRIMARY KEY(game,term));
        CREATE TABLE IF NOT EXISTS glossary_meta(
            game TEXT NOT NULL,
            term TEXT NOT NULL,
            category TEXT DEFAULT 'term',
            gender TEXT DEFAULT '',
            locked INTEGER DEFAULT 1,
            notes TEXT DEFAULT '',
            PRIMARY KEY(game, term)
        );
        CREATE TABLE IF NOT EXISTS confirmed(signature TEXT PRIMARY KEY,game TEXT,sentence TEXT,translation TEXT);
        """)

    def observe(self, data):
        game, session, sentence = (str(data[k]) for k in ("game", "session", "sentence"))
        last = self.db.execute(
            "SELECT seq,sentence,line_id FROM dialogue WHERE game=? AND session=? ORDER BY seq DESC LIMIT 1",
            (game, session),
        ).fetchone()
        event_id = str(data.get("id", ""))
        if last and (last[2] == event_id if event_id else last[1] == sentence):
            if last[1] != sentence:
                with self.db:
                    self.db.execute("UPDATE dialogue SET sentence=? WHERE seq=?", (sentence, last[0]))
                    if self.db.execute("SELECT 1 FROM sqlite_schema WHERE name='exposure'").fetchone():
                        self.db.execute("DELETE FROM exposure WHERE seq=?", (last[0],))
            return last[0]
        with self.db:
            return self.db.execute(
                "INSERT INTO dialogue(game,session,line_id,sentence) VALUES(?,?,?,?)",
                (game, session, str(data.get("id", "")), sentence),
            ).lastrowid

    def prepare(self, game, sentence, seq=0):
        before = []
        after = []
        ref = self.db.execute(
            "SELECT session FROM dialogue WHERE seq=? AND game=? AND sentence=?", (seq, game, sentence)
        ).fetchone()
        if ref:
            for op, order, dest in [("<", "DESC", before), (">", "ASC", after)]:
                rows = self.db.execute(
                    f"SELECT sentence FROM dialogue WHERE game=? AND session=? AND seq{op}? ORDER BY seq {order} LIMIT 2",
                    (game, ref[0], seq),
                ).fetchall()
                dest.extend(r[0] for r in rows)
            before.reverse()
        signature = hashlib.sha256(json.dumps([game, before, sentence, after], ensure_ascii=False).encode()).hexdigest()
        terms = context_term(sentence, before, after)
        for term, meaning in self.db.execute("SELECT term,meaning FROM glossary WHERE game=?", (game,)):
            matches = (
                term in sentence if re.search(r"[ぁ-ヺ一-鿿ｦ-ﾟ]", term)
                else re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", sentence, re.IGNORECASE)
            )
            if matches:
                terms[term] = meaning
        entry = self.db.execute("SELECT translation FROM confirmed WHERE signature=?", (signature,)).fetchone()
        hint = ""
        if terms.get("waiting room") == "等候室" and not before and not after:
            hint = "提示：当前缺少上下文，等候室可能指医院候诊室、车站候车室或机场候机室。"
        return {
            "game": game,
            "sentence": sentence,
            "before": before,
            "after": after,
            "terms": terms,
            "signature": signature,
            "confirmed": entry[0] if entry else "",
            "hint": hint,
        }

    def save(self, context, translation):
        if not translation.strip():
            raise ValueError("译文为空")
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO confirmed VALUES(?,?,?,?)",
                (context["signature"], context["game"], context["sentence"], translation.strip()),
            )

    def gloss(self, game, term, meaning, *, category="term", gender="", locked=True, notes=""):
        if not term.strip():
            raise ValueError("术语为空")
        key = term.strip() if re.search(r"[ぁ-ヺ一-鿿ｦ-ﾟ]", term) else normalize(term)
        with self.db:
            if meaning.strip():
                self.db.execute("INSERT OR REPLACE INTO glossary VALUES(?,?,?)", (game, key, meaning.strip()))
                self.db.execute(
                    "INSERT OR REPLACE INTO glossary_meta(game,term,category,gender,locked,notes) VALUES(?,?,?,?,?,?)",
                    (game, key, str(category or "term"), str(gender or ""), 1 if locked else 0, str(notes or "")),
                )
            else:
                self.db.execute("DELETE FROM glossary WHERE game=? AND term=?", (game, key))
                self.db.execute("DELETE FROM glossary_meta WHERE game=? AND term=?", (game, key))

    def list_glossary(self, game):
        rows = self.db.execute(
            """SELECT g.term, g.meaning, COALESCE(m.category,'term'), COALESCE(m.gender,''),
                      COALESCE(m.locked,1), COALESCE(m.notes,'')
               FROM glossary g
               LEFT JOIN glossary_meta m ON g.game=m.game AND g.term=m.term
               WHERE g.game=? ORDER BY g.term""",
            (game,),
        ).fetchall()
        return [
            {"term": r[0], "meaning": r[1], "category": r[2], "gender": r[3], "locked": bool(r[4]), "notes": r[5]}
            for r in rows
        ]

    def glossary_version(self, game):
        items = self.list_glossary(game)
        return hashlib.sha1(json.dumps(items, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]
