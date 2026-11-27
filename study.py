import sys
from datetime import UTC, datetime
from pathlib import Path

from core import normalize

sys.path.insert(0, str(Path(__file__).with_name("vendor")))
from fsrs import Card, Rating, Scheduler

STATES = ("new", "learning", "known", "difficult")


class Study:
    def __init__(self, library):
        self.db = library.db
        self.lex = library.lex
        self.scheduler = Scheduler(enable_fuzzing=False)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS study(word TEXT PRIMARY KEY,first_seen TEXT,last_seen TEXT,errors INTEGER DEFAULT 0,
            card TEXT,due TEXT);
        CREATE TABLE IF NOT EXISTS word_context(word TEXT,game TEXT,sentence TEXT,meaning TEXT DEFAULT '',
            PRIMARY KEY(word,game,sentence));
        CREATE TABLE IF NOT EXISTS exposure(seq INTEGER,word TEXT,PRIMARY KEY(seq,word));
        CREATE INDEX IF NOT EXISTS exposure_word ON exposure(word);
        CREATE TABLE IF NOT EXISTS review_log(event TEXT PRIMARY KEY,word TEXT,review TEXT);
        """)

    def seen(self, word, game, sentence, meaning=""):
        now = datetime.now(UTC).isoformat()
        with self.db:
            self.db.execute(
                "INSERT INTO study(word,first_seen,last_seen,due) VALUES(?,?,?,?) ON CONFLICT(word) DO UPDATE SET last_seen=excluded.last_seen,first_seen=coalesce(first_seen,excluded.first_seen)",
                (word, now, now, now),
            )
            self.db.execute("INSERT OR IGNORE INTO word_context VALUES(?,?,?,?)", (word, game, sentence, meaning))
        return self.db.execute(
            "SELECT meaning FROM word_context WHERE word=? AND game=? AND sentence=?", (word, game, sentence)
        ).fetchone()[0]

    def state(self, word, state):
        if state not in STATES:
            raise ValueError("无效状态")
        with self.db:
            self.db.execute(
                "INSERT INTO vocabulary(word,review) VALUES(?,?) ON CONFLICT(word) DO UPDATE SET review=excluded.review",
                (word, state),
            )

    def review(self, word, rating, event):
        word = normalize(word)
        if not event or not word:
            raise ValueError("无效复习")
        rating = Rating(int(rating))
        with self.db:
            if self.db.execute("SELECT 1 FROM review_log WHERE event=?", (event,)).fetchone():
                return
            row = self.db.execute("SELECT card FROM study WHERE word=?", (word,)).fetchone()
            now = datetime.now(UTC)
            card, log = self.scheduler.review_card(
                Card.from_json(row[0]) if row and row[0] else Card(), rating, review_datetime=now
            )
            error = int(rating == Rating.Again)
            self.db.execute(
                """INSERT INTO study(word,errors,card,due) VALUES(?,?,?,?) ON CONFLICT(word) DO UPDATE SET
                errors=errors+excluded.errors,card=excluded.card,due=excluded.due""",
                (word, error, card.to_json(), card.due.isoformat()),
            )
            self.db.execute("INSERT INTO review_log VALUES(?,?,?)", (event, word, log.to_json()))
            errors = self.db.execute("SELECT errors FROM study WHERE word=?", (word,)).fetchone()[0]
            state = "difficult" if error and errors >= 2 else ("known" if rating == Rating.Easy else "learning")
            self.db.execute(
                "INSERT INTO vocabulary(word,review) VALUES(?,?) ON CONFLICT(word) DO UPDATE SET review=excluded.review",
                (word, state),
            )

    def colors(self, sentence, seq=None):
        from core import TOKEN
        from word_tutor import word_form

        result = {}
        for match in TOKEN.finditer(sentence):
            word = normalize(match.group())
            canonical = word_form(word, sentence, match.start())
            row = self.lex.execute("SELECT base FROM entry WHERE word=?", (canonical,)).fetchone()
            lemma = row[0].split(",")[0] if row and row[0] else canonical
            with self.db:
                if seq is not None:
                    self.db.execute("INSERT OR IGNORE INTO exposure VALUES(?,?)", (seq, lemma))
                self.db.execute("INSERT OR IGNORE INTO vocabulary(word) VALUES(?)", (lemma,))
                self.db.execute(
                    "INSERT OR IGNORE INTO study(word,first_seen,due) VALUES(?,?,?)",
                    (lemma, datetime.now(UTC).isoformat(), datetime.now(UTC).isoformat()),
                )
            state = self.db.execute("SELECT review FROM vocabulary WHERE word=?", (lemma,)).fetchone()
            result[word] = state[0] if state else "new"
        return result

    def items(self):
        return [
            dict(
                zip(
                    (
                        "word",
                        "queries",
                        "state",
                        "first",
                        "last",
                        "errors",
                        "due",
                        "game",
                        "sentence",
                        "meaning",
                        "encounters",
                    ),
                    row,
                )
            )
            for row in self.db.execute("""SELECT v.word,v.queries,v.review,s.first_seen,s.last_seen,coalesce(s.errors,0),s.due,c.game,c.sentence,c.meaning,(SELECT count(*) FROM exposure e WHERE e.word=v.word) FROM vocabulary v
            LEFT JOIN study s ON v.word=s.word LEFT JOIN word_context c ON v.word=c.word
            ORDER BY coalesce(s.due,'') ASC,v.word""")
        ]
