"""Offline EnglishQuest dictionary and learning store (GPL-3.0)."""

import csv
import hashlib
import os
import re
import sqlite3
import tempfile
from pathlib import Path

TOKEN = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")


def normalize(text):
    return " ".join(text.lower().replace("’", "'").split())


def build_dictionary(source, target):
    db = sqlite3.connect(target)
    with db, open(source, encoding="utf-8-sig", newline="") as stream:
        db.executescript("""
            CREATE TABLE entry(word TEXT PRIMARY KEY, ipa TEXT, pos TEXT, zh TEXT, base TEXT);
            CREATE TABLE form(surface TEXT, lemma TEXT);
            CREATE TABLE cefr(word TEXT,pos TEXT,level TEXT,PRIMARY KEY(word,pos,level));
            CREATE TABLE tags(word TEXT PRIMARY KEY, tag TEXT);
        """)
        for dataset in ("cefrj-vocabulary-profile-1.5.csv", "octanove-vocabulary-profile-c1c2-1.0.csv"):
            with Path(__file__).with_name(dataset).open(encoding="utf-8-sig", newline="") as reference:
                for item in csv.DictReader(reference):
                    db.executemany(
                        "INSERT OR IGNORE INTO cefr VALUES(?,?,?)",
                        [(normalize(word), item["pos"], item["CEFR"]) for word in item["headword"].split("/")],
                    )
        for row in csv.DictReader(stream):
            word = normalize(row["word"])
            if row.get("tag"):
                db.execute("INSERT OR IGNORE INTO tags VALUES(?,?)", (word, row["tag"]))
            forms = dict(part.split(":", 1) for part in row["exchange"].split("/") if ":" in part)
            db.execute(
                "INSERT OR IGNORE INTO entry VALUES(?,?,?,?,?)",
                (
                    word,
                    row["phonetic"],
                    row["pos"]
                    or " / ".join(
                        dict.fromkeys(
                            re.findall(
                                r"(?:^|\\n)(n|vt|vi|v|adj|a|adv|prep|conj|pron|num|interj)\.", row["translation"]
                            )
                        )
                    ),
                    row["translation"].replace(r"\n", "\n"),
                    forms.get("0", ""),
                ),
            )
            for kind, value in forms.items():
                if kind in ("p", "d", "i", "3", "r", "t", "s"):
                    db.executemany(
                        "INSERT INTO form VALUES(?,?)",
                        [(normalize(v), word) for v in value.split(",")],
                    )
        db.execute("CREATE INDEX form_lookup ON form(surface)")
    db.close()


COMMON = {
    "go": ["go home", "go ahead", "go wrong"],
    "run": ["run away", "run out of", "run into trouble"],
    "give": ["give up", "give someone a hand"],
    "take": ["take a break", "take part in", "take care of"],
    "make": ["make a decision", "make a mistake", "make progress"],
    "keep": ["keep quiet", "keep in touch", "keep an eye on"],
    "look": ["look for", "look after", "look forward to"],
}


def archive_media(value, directory, extensions):
    if not value or value.startswith(("//", "\\\\")):
        return value
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() not in extensions or not path.is_file():
        return value
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        with path.open("rb") as src, pending.open("wb") as dest:
            while block := src.read(1024 * 1024):
                digest.update(block)
                dest.write(block)
        target = directory / (digest.hexdigest() + path.suffix.lower())
        os.replace(pending, target)
        return str(target)
    finally:
        pending.unlink(missing_ok=True)


class Library:
    def __init__(self, dictionary, learning, storage=None):
        self.lex = sqlite3.connect(
            Path(dictionary).resolve().as_uri() + "?mode=ro",
            uri=True,
            check_same_thread=False,
        )
        self.lex.execute("PRAGMA temp_store=MEMORY")
        self.db = sqlite3.connect(learning)
        self.db.execute("PRAGMA temp_store=MEMORY")
        storage = Path(storage or Path(learning).resolve().parent)
        self.screenshots = storage / "screenshots"
        self.recordings = storage / "recordings"
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS vocabulary(word TEXT PRIMARY KEY, queries INTEGER DEFAULT 0,
                favorite INTEGER DEFAULT 0, review TEXT DEFAULT 'new');
            CREATE TABLE IF NOT EXISTS example(word TEXT, sentence TEXT, game TEXT, screenshot TEXT,
                audio TEXT, UNIQUE(word,sentence,game,screenshot,audio));
        """)

    def entry(self, surface):
        key = normalize(surface)
        row = self.lex.execute("SELECT * FROM entry WHERE word=?", (key,)).fetchone()
        base = row[4].split(",")[0] if row and row[4] else None
        if not row or base:
            if not base:
                match = self.lex.execute(
                    "SELECT lemma FROM form WHERE surface=? ORDER BY lemma LIMIT 1",
                    (key,),
                ).fetchone()
                base = match[0] if match else None
            row = self.lex.execute("SELECT * FROM entry WHERE word=?", (base,)).fetchone() or row
        return row

    def lookup(self, surface):
        key = normalize(surface)
        row = self.entry(key)
        if not row and " " in key:
            parts = key.split()
            for idx, part in enumerate(parts):
                base = self.entry(part)
                if base and base[0] != part:
                    candidate = " ".join([*parts[:idx], base[0], *parts[idx + 1 :]])
                    row = self.entry(candidate)
                    if row:
                        break
        if row:
            with self.db:
                self.db.execute(
                    """INSERT INTO vocabulary(word,queries) VALUES(?,1)
                    ON CONFLICT(word) DO UPDATE SET queries=queries+1""",
                    (row[0],),
                )
        return row

    def phrases(self, word):
        start = word + " "
        rows = [
            r[0]
            for r in self.lex.execute(
                "SELECT word FROM entry WHERE word>=? AND word<? ORDER BY length(word),word LIMIT 5",
                (start, word + "!"),
            )
        ]

        return list(dict.fromkeys(COMMON.get(word, []) + rows))[:5]

    def save(self, word, sentence, game="", screenshot="", audio=""):
        screenshot = archive_media(screenshot, self.screenshots, {".png", ".jpg", ".jpeg", ".webp", ".gif"})
        audio = archive_media(
            audio,
            self.recordings,
            {".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac", ".aac"},
        )
        with self.db:
            self.db.execute(
                """INSERT INTO vocabulary(word,favorite) VALUES(?,1)
                ON CONFLICT(word) DO UPDATE SET favorite=1""",
                (word,),
            )
            self.db.execute(
                "INSERT OR IGNORE INTO example VALUES(?,?,?,?,?)",
                (word, sentence, game, screenshot, audio),
            )

    def favorites(self):
        return self.db.execute("""SELECT word,sentence,game,queries,review,screenshot,audio FROM vocabulary
            JOIN example USING(word) WHERE favorite=1 ORDER BY example.rowid DESC""").fetchall()


if __name__ == "__main__":
    import sys

    build_dictionary(*sys.argv[1:])
