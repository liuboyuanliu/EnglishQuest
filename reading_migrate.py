"""Idempotent import of the explicitly retained Narcissu QA collection."""

import sqlite3
import time
from contextlib import closing
from pathlib import Path


def import_legacy(library, source, backup_dir):
    source = Path(source)
    if not source.is_file():
        return
    db = library.db
    db.execute("CREATE TABLE IF NOT EXISTS reading_import(source TEXT PRIMARY KEY)")
    key = str(source.resolve())
    if db.execute("SELECT 1 FROM reading_import WHERE source=?", (key,)).fetchone():
        return
    backup_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(backup_dir / f"learning-before-reading-{time.time_ns()}.db")) as backup:
        db.backup(backup)
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as old:
        old.execute("BEGIN")
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM reading_import WHERE source=?", (key,)).fetchone():
                return
            for row in old.execute("SELECT word,queries,favorite,review FROM vocabulary"):
                db.execute(
                    """INSERT INTO vocabulary(word,queries,favorite,review) VALUES(?,?,?,?)
                              ON CONFLICT(word) DO UPDATE SET queries=max(queries,excluded.queries),
                              favorite=max(favorite,excluded.favorite),
                              review=CASE WHEN review='new' THEN excluded.review ELSE review END""",
                    row,
                )
            db.executemany(
                "INSERT OR IGNORE INTO example(word,sentence,game,screenshot,audio) VALUES(?,?,?,?,?)",
                old.execute("SELECT word,sentence,game,screenshot,audio FROM example"),
            )
            db.execute("INSERT INTO reading_import VALUES(?)", (key,))
