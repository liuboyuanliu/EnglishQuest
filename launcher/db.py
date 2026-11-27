"""Dedicated SQLite persistence for EnglishQuest V0.7 Universal Game Launcher."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    exe_path TEXT NOT NULL DEFAULT '',
    install_dir TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT 'standalone',
    app_id TEXT NOT NULL DEFAULT '',
    adapter_id TEXT NOT NULL DEFAULT '',
    adapter_tier TEXT NOT NULL DEFAULT 'D',
    favorite INTEGER NOT NULL DEFAULT 0,
    launch_count INTEGER NOT NULL DEFAULT 0,
    total_playtime_sec INTEGER NOT NULL DEFAULT 0,
    last_played_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS game_metadata (
    game_id TEXT PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
    description TEXT NOT NULL DEFAULT '',
    developer TEXT NOT NULL DEFAULT '',
    publisher TEXT NOT NULL DEFAULT '',
    genres TEXT NOT NULL DEFAULT '',
    release_date TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'local',
    confidence REAL NOT NULL DEFAULT 1.0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS game_artwork (
    game_id TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    local_path TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT 'local',
    is_manual INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (game_id, kind)
);

CREATE TABLE IF NOT EXISTS game_launch_profiles (
    game_id TEXT PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
    exe_path TEXT NOT NULL DEFAULT '',
    working_dir TEXT NOT NULL DEFAULT '',
    args TEXT NOT NULL DEFAULT '',
    auto_attach_adapter INTEGER NOT NULL DEFAULT 1,
    enable_learning INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS game_play_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL DEFAULT '',
    duration_sec INTEGER NOT NULL DEFAULT 0,
    adapter_id TEXT NOT NULL DEFAULT '',
    words_looked_up INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS game_learning_stats (
    game_id TEXT PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
    total_study_sec INTEGER NOT NULL DEFAULT 0,
    words_queried INTEGER NOT NULL DEFAULT 0,
    words_favorited INTEGER NOT NULL DEFAULT 0,
    phrases_favorited INTEGER NOT NULL DEFAULT 0,
    sentences_favorited INTEGER NOT NULL DEFAULT 0,
    words_mastered INTEGER NOT NULL DEFAULT 0,
    last_studied_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS metadata_providers (
    provider_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    api_key TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 10,
    config_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_games_last_played ON games(last_played_at DESC);
CREATE INDEX IF NOT EXISTS idx_games_favorite ON games(favorite DESC, name ASC);
CREATE INDEX IF NOT EXISTS idx_sessions_game ON game_play_sessions(game_id, started_at DESC);
"""


def make_game_id(exe_path: str, app_id: str = "", platform: str = "standalone") -> str:
    seed = f"{platform}:{app_id}" if app_id else f"exe:{Path(exe_path).as_posix().lower()}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


class LauncherDB:
    """Manages launcher.db without modifying or rebuilding learning.db."""

    def __init__(self, db_path: Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self._seed_providers()

    def close(self) -> None:
        self.conn.close()

    def _seed_providers(self) -> None:
        defaults = [
            ("steam_local", "Steam 本地缓存", 1, "", 1),
            ("steam_store", "Steam 商店公开元数据", 1, "", 2),
            ("steamgriddb", "SteamGridDB（需自行填写 API Key）", 1, "", 3),
            ("local_import", "本地图片手动导入", 1, "", 0),
        ]
        with self.conn:
            for pid, name, en, key, prio in defaults:
                self.conn.execute(
                    "INSERT OR IGNORE INTO metadata_providers(provider_id, display_name, enabled, api_key, priority) VALUES(?,?,?,?,?)",
                    (pid, name, en, key, prio),
                )

    def upsert_game(self, data: dict) -> dict:
        now = datetime.now(UTC).isoformat()
        exe_path = str(data.get("exe_path") or data.get("exe") or "").strip()
        platform = str(data.get("platform") or "standalone").strip()
        app_id = str(data.get("app_id") or "").strip()
        gid = str(data.get("id") or "").strip() or make_game_id(exe_path or str(data.get("name", "")), app_id, platform)
        name = str(data.get("name") or (Path(exe_path).stem if exe_path else "Untitled Game")).strip()
        install_dir = str(data.get("install_dir") or (str(Path(exe_path).parent) if exe_path else "")).strip()
        adapter_id = str(data.get("adapter_id") or "").strip()
        adapter_tier = str(data.get("adapter_tier") or "D").upper()
        if adapter_tier not in ("A", "B", "C", "D"):
            adapter_tier = "D"

        with self.conn:
            existing = self.conn.execute("SELECT id, created_at FROM games WHERE id=?", (gid,)).fetchone()
            if existing:
                self.conn.execute(
                    """UPDATE games SET name=?, exe_path=?, install_dir=?, platform=?, app_id=?,
                       adapter_id=?, adapter_tier=?, updated_at=? WHERE id=?""",
                    (name, exe_path, install_dir, platform, app_id, adapter_id, adapter_tier, now, gid),
                )
            else:
                self.conn.execute(
                    """INSERT INTO games(id, name, exe_path, install_dir, platform, app_id, adapter_id, adapter_tier,
                       favorite, launch_count, total_playtime_sec, last_played_at, created_at, updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        gid,
                        name,
                        exe_path,
                        install_dir,
                        platform,
                        app_id,
                        adapter_id,
                        adapter_tier,
                        int(bool(data.get("favorite", False))),
                        int(data.get("launch_count", 0)),
                        int(data.get("total_playtime_sec", 0)),
                        str(data.get("last_played_at") or ""),
                        now,
                        now,
                    ),
                )
            self.conn.execute(
                """INSERT INTO game_launch_profiles(game_id, exe_path, working_dir, args, auto_attach_adapter, enable_learning)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(game_id) DO UPDATE SET
                     exe_path=excluded.exe_path,
                     working_dir=excluded.working_dir,
                     args=excluded.args,
                     auto_attach_adapter=excluded.auto_attach_adapter,
                     enable_learning=excluded.enable_learning""",
                (
                    gid,
                    exe_path,
                    str(data.get("working_dir") or install_dir),
                    str(data.get("args") or ""),
                    int(bool(data.get("auto_attach_adapter", True))),
                    int(bool(data.get("enable_learning", True))),
                ),
            )
            self.conn.execute("INSERT OR IGNORE INTO game_learning_stats(game_id) VALUES(?)", (gid,))
            if any(k in data for k in ("description", "developer", "publisher", "genres", "release_date")):
                self.set_metadata(gid, data)
        return self.get_game(gid)

    def set_metadata(self, game_id: str, meta: dict) -> None:
        now = datetime.now(UTC).isoformat()
        with self.conn:
            self.conn.execute(
                """INSERT INTO game_metadata(game_id, description, developer, publisher, genres, release_date, source, confidence, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(game_id) DO UPDATE SET
                     description=CASE WHEN excluded.description<>'' THEN excluded.description ELSE game_metadata.description END,
                     developer=CASE WHEN excluded.developer<>'' THEN excluded.developer ELSE game_metadata.developer END,
                     publisher=CASE WHEN excluded.publisher<>'' THEN excluded.publisher ELSE game_metadata.publisher END,
                     genres=CASE WHEN excluded.genres<>'' THEN excluded.genres ELSE game_metadata.genres END,
                     release_date=CASE WHEN excluded.release_date<>'' THEN excluded.release_date ELSE game_metadata.release_date END,
                     source=excluded.source,
                     confidence=excluded.confidence,
                     updated_at=excluded.updated_at""",
                (
                    game_id,
                    str(meta.get("description") or ""),
                    str(meta.get("developer") or ""),
                    str(meta.get("publisher") or ""),
                    str(meta.get("genres") or ""),
                    str(meta.get("release_date") or ""),
                    str(meta.get("source") or "local"),
                    float(meta.get("confidence", 1.0)),
                    now,
                ),
            )

    def set_artwork(
        self,
        game_id: str,
        kind: str,
        local_path: str,
        source_url: str = "",
        provider: str = "local",
        is_manual: bool = False,
    ) -> bool:
        """Store artwork while strictly preserving manual user selections against auto-overwrite."""
        now = datetime.now(UTC).isoformat()
        with self.conn:
            existing = self.conn.execute(
                "SELECT is_manual FROM game_artwork WHERE game_id=? AND kind=?", (game_id, kind)
            ).fetchone()
            if existing and existing["is_manual"] and not is_manual:
                return False  # Manual user artwork has highest priority!
            self.conn.execute(
                """INSERT INTO game_artwork(game_id, kind, local_path, source_url, provider, is_manual, updated_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(game_id, kind) DO UPDATE SET
                     local_path=excluded.local_path,
                     source_url=excluded.source_url,
                     provider=excluded.provider,
                     is_manual=excluded.is_manual,
                     updated_at=excluded.updated_at""",
                (game_id, kind, str(local_path), str(source_url), str(provider), int(bool(is_manual)), now),
            )
        return True

    def clear_manual_artwork(self, game_id: str, kind: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM game_artwork WHERE game_id=? AND kind=?", (game_id, kind))

    def set_favorite(self, game_id: str, favorite: bool) -> bool:
        with self.conn:
            cur = self.conn.execute(
                "UPDATE games SET favorite=?, updated_at=? WHERE id=?",
                (int(bool(favorite)), datetime.now(UTC).isoformat(), game_id),
            )
            return cur.rowcount > 0

    def remove_game(self, game_id: str) -> bool:
        """Remove ONLY from EnglishQuest library; NEVER deletes actual game files or learning.db."""
        with self.conn:
            cur = self.conn.execute("DELETE FROM games WHERE id=?", (game_id,))
            return cur.rowcount > 0

    def start_session(self, game_id: str, adapter_id: str = "") -> int:
        now = datetime.now(UTC).isoformat()
        with self.conn:
            self.conn.execute(
                "UPDATE games SET launch_count=launch_count+1, last_played_at=?, updated_at=? WHERE id=?",
                (now, now, game_id),
            )
            cur = self.conn.execute(
                "INSERT INTO game_play_sessions(game_id, started_at, adapter_id) VALUES(?,?,?)",
                (game_id, now, adapter_id),
            )
            return int(cur.lastrowid)

    def end_session(self, session_id: int, duration_sec: int, words_looked_up: int = 0) -> None:
        now = datetime.now(UTC).isoformat()
        dur = max(0, int(duration_sec))
        with self.conn:
            row = self.conn.execute("SELECT game_id FROM game_play_sessions WHERE id=?", (session_id,)).fetchone()
            if not row:
                return
            gid = row["game_id"]
            self.conn.execute(
                "UPDATE game_play_sessions SET ended_at=?, duration_sec=?, words_looked_up=? WHERE id=?",
                (now, dur, int(words_looked_up), session_id),
            )
            self.conn.execute(
                "UPDATE games SET total_playtime_sec=total_playtime_sec+?, last_played_at=?, updated_at=? WHERE id=?",
                (dur, now, now, gid),
            )
            self.conn.execute(
                """UPDATE game_learning_stats
                   SET total_study_sec=total_study_sec+?, words_queried=words_queried+?, last_studied_at=?
                   WHERE game_id=?""",
                (dur, int(words_looked_up), now, gid),
            )

    def get_game(self, game_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM games WHERE id=?", (game_id,)).fetchone()
        if not row:
            return None
        return self._hydrate_game(dict(row))

    def list_games(self, filter_mode: str = "all", query: str = "", limit: int = 200, offset: int = 0) -> list[dict]:
        sql = "SELECT * FROM games WHERE 1=1"
        params: list = []
        if filter_mode == "recent":
            sql += " AND last_played_at <> ''"
        elif filter_mode == "favorite":
            sql += " AND favorite = 1"
        if query:
            sql += " AND lower(name) LIKE ?"
            params.append(f"%{query.lower()}%")
        if filter_mode == "recent":
            sql += " ORDER BY last_played_at DESC, name ASC"
        else:
            sql += " ORDER BY favorite DESC, last_played_at DESC, name ASC"
        sql += " LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        rows = [dict(r) for r in self.conn.execute(sql, params).fetchall()]
        return [self._hydrate_game(r) for r in rows]

    def _hydrate_game(self, g: dict) -> dict:
        gid = g["id"]
        meta = self.conn.execute("SELECT * FROM game_metadata WHERE game_id=?", (gid,)).fetchone()
        profile = self.conn.execute("SELECT * FROM game_launch_profiles WHERE game_id=?", (gid,)).fetchone()
        stats = self.conn.execute("SELECT * FROM game_learning_stats WHERE game_id=?", (gid,)).fetchone()
        arts = self.conn.execute(
            "SELECT kind, local_path, source_url, provider, is_manual FROM game_artwork WHERE game_id=?", (gid,)
        ).fetchall()
        art_map = {}
        for a in arts:
            p = a["local_path"]
            # Never crash if cached file is missing on disk; expose availability cleanly
            exists = bool(p and Path(p).is_file())
            art_map[a["kind"]] = {
                "local_path": p if exists else "",
                "url": f"/v07/artwork/{gid}/{a['kind']}" if exists else "",
                "source_url": a["source_url"],
                "provider": a["provider"],
                "is_manual": bool(a["is_manual"]),
                "cached": exists,
            }
        g["favorite"] = bool(g["favorite"])
        g["metadata"] = (
            dict(meta)
            if meta
            else {"description": "", "developer": "", "publisher": "", "genres": "", "release_date": ""}
        )
        g["launch_profile"] = (
            dict(profile)
            if profile
            else {
                "exe_path": g["exe_path"],
                "working_dir": g["install_dir"],
                "args": "",
                "auto_attach_adapter": 1,
                "enable_learning": 1,
            }
        )
        g["learning_stats"] = (
            dict(stats)
            if stats
            else {
                "total_study_sec": 0,
                "words_queried": 0,
                "words_favorited": 0,
                "sentences_favorited": 0,
                "words_mastered": 0,
            }
        )
        g["artwork"] = art_map
        g["exe_exists"] = bool(g["exe_path"] and Path(g["exe_path"]).is_file())
        return g

    def get_providers(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM metadata_providers ORDER BY priority ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["enabled"] = bool(d["enabled"])
            d["has_api_key"] = bool(d["api_key"])
            d["api_key_masked"] = ("••••" + d["api_key"][-4:]) if len(d["api_key"]) >= 4 else ""
            d.pop("api_key", None)
            out.append(d)
        return out

    def get_provider_api_key(self, provider_id: str) -> str:
        row = self.conn.execute("SELECT api_key FROM metadata_providers WHERE provider_id=?", (provider_id,)).fetchone()
        return str(row["api_key"]) if row else ""

    def update_provider(self, provider_id: str, enabled: bool | None = None, api_key: str | None = None) -> None:
        with self.conn:
            if enabled is not None:
                self.conn.execute(
                    "UPDATE metadata_providers SET enabled=? WHERE provider_id=?", (int(bool(enabled)), provider_id)
                )
            if api_key is not None:
                self.conn.execute(
                    "UPDATE metadata_providers SET api_key=? WHERE provider_id=?", (api_key.strip(), provider_id)
                )

    def valid_game_ids(self) -> set[str]:
        return {r["id"] for r in self.conn.execute("SELECT id FROM games").fetchall()}

    def count_games(self) -> int:
        return int(self.conn.execute("SELECT count(*) FROM games").fetchone()[0])

    def seed_benchmark_games(self, count: int) -> float:
        """Helper for 20/50/100 virtual game library performance tests."""
        t0 = time.perf_counter()
        for i in range(count):
            self.upsert_game(
                {
                    "id": f"bench-{i:04d}",
                    "name": f"Virtual Novel #{i + 1:03d}",
                    "exe_path": str((self.path.parent / f"mock_games/vn_{i:03d}/game.exe")),
                    "platform": "steam" if i % 2 == 0 else "standalone",
                    "app_id": str(500000 + i) if i % 2 == 0 else "",
                    "adapter_tier": ("A", "B", "C", "D")[i % 4],
                    "favorite": i % 7 == 0,
                    "total_playtime_sec": (i + 1) * 320,
                    "description": f"Synthetic benchmark entry #{i + 1} for library rendering & query performance.",
                }
            )
        return (time.perf_counter() - t0) * 1000.0
