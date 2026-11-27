"""Official Game Parallel Script Translation Store (Priority #1, Read-Only WAD/JSON/TSV + Auto Trad->Simp)."""

from __future__ import annotations

import csv
import json
import re
import sqlite3
import struct
from pathlib import Path

from .zh_convert import trad_to_simp

_NORM_RE = re.compile(r"[\s\"'`“”‘’.,!?;:…—\-()\[\]{}<>「」『』【】]+")


def normalize_match_key(text: str) -> str:
    """Normalize English dialogue line for resilient exact matching against official parallel scripts."""
    s = (text or "").strip().lower()
    s = s.replace("\r\n", " ").replace("\n", " ")
    s = re.sub(r"<[^>]+>", "", s)  # strip inline game tags like <CLT 04>
    return _NORM_RE.sub(" ", s).strip()


def _clean_game_script_line(text: str) -> str:
    s = (text or "").replace("\r\n", "\n").strip()
    s = re.sub(r"<CLT[^>]*>", "", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\s+\n", "\n", s)
    return s.strip()


def _parse_danganronpa_pak_strings(data: bytes) -> list[str]:
    """Read-only parser for Danganronpa 1/2 UTF-16LE .pak string tables inside AGAR WAD archives."""
    if len(data) < 8:
        return []
    count = struct.unpack("<I", data[:4])[0]
    if count == 0 or count > 50000 or 4 + count * 4 > len(data):
        return []
    offsets = list(struct.unpack(f"<{count}I", data[4 : 4 + count * 4]))
    if not offsets or offsets[0] < 4 + count * 4 or offsets[0] >= len(data):
        return []
    strings: list[str] = []
    for idx, off in enumerate(offsets):
        end = offsets[idx + 1] if idx + 1 < count else len(data)
        if off >= end or end > len(data):
            strings.append("")
            continue
        raw = data[off:end]
        # Strip UTF-16LE BOM and trailing null terminator
        if raw.startswith(b"\xff\xfe"):
            raw = raw[2:]
        if len(raw) % 2 == 1:
            raw = raw[:-1]
        try:
            s = raw.decode("utf-16-le", errors="ignore").rstrip("\x00")
        except Exception:
            s = ""
        strings.append(_clean_game_script_line(s))
    return strings


def _parse_danganronpa_script_bytes(name: str, data: bytes) -> list[str]:
    """Extract UTF-16LE strings from either a .pak table or a type-2 .lin dialogue script."""
    low = name.lower()
    if low.endswith(".lin"):
        if len(data) < 16:
            return []
        lin_type, _hdr_sz, txt_off, _total_sz = struct.unpack("<IIII", data[:16])
        if lin_type != 2 or txt_off >= len(data):
            return []
        return _parse_danganronpa_pak_strings(data[txt_off:])
    return _parse_danganronpa_pak_strings(data)


def _read_wad_index(wad_path: Path) -> tuple[int, dict[str, tuple[int, int]]]:
    """Read AGAR WAD file table (strictly read-only). Returns (data_base_offset, {rel_path: (size, rel_offset)})."""
    entries: dict[str, tuple[int, int]] = {}
    with wad_path.open("rb") as f:
        magic = f.read(4)
        if magic != b"AGAR":
            raise ValueError(f"非 Danganronpa AGAR WAD 文件：{wad_path.name}")
        _major, _minor, hdr_len = struct.unpack("<III", f.read(12))
        f.seek(16 + hdr_len)
        file_count = struct.unpack("<I", f.read(4))[0]
        for _ in range(file_count):
            nlen = struct.unpack("<I", f.read(4))[0]
            name = f.read(nlen).decode("utf-8", errors="replace")
            size, offset = struct.unpack("<QQ", f.read(16))
            entries[name] = (size, offset)
        # Skip directory entries to reach data payload start
        dir_count = struct.unpack("<I", f.read(4))[0]
        for _ in range(dir_count):
            dlen = struct.unpack("<I", f.read(4))[0]
            f.seek(dlen, 1)
            sub_count = struct.unpack("<I", f.read(4))[0]
            for _ in range(sub_count):
                slen = struct.unpack("<I", f.read(4))[0]
                f.seek(slen + 1, 1)
        data_base = f.tell()
    return data_base, entries


class OfficialScriptStore:
    """SQLite-backed official parallel EN->ZH-CN translation lookup per game."""

    def __init__(self, db_path: Path | None = None):
        from locations import resolve_root

        root = resolve_root()
        self.db_path = db_path or (root / "cache/official-scripts/official_translations.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.execute("PRAGMA temp_store=MEMORY")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS official_line (
                game_key TEXT NOT NULL,
                en_norm TEXT NOT NULL,
                en_text TEXT NOT NULL,
                zh_raw TEXT NOT NULL,
                zh_simp TEXT NOT NULL,
                source_file TEXT DEFAULT '',
                PRIMARY KEY (game_key, en_norm)
            );
            CREATE INDEX IF NOT EXISTS idx_official_game_norm ON official_line(game_key, en_norm);
            """
        )

    @staticmethod
    def game_key(game_name: str) -> str:
        low = (game_name or "").strip().lower()
        if "danganronpa 2" in low or "goodbye despair" in low or "dr2" in low:
            return "danganronpa_2"
        if "danganronpa" in low or "trigger happy" in low or "dr1" in low:
            return "danganronpa_1"
        if "narcissu" in low or "narci2" in low or "水仙" in low:
            return "narcissu"
        return re.sub(r"[^a-z0-9]+", "_", low).strip("_") or "default"

    def add_pairs(self, game_name: str, pairs: list[tuple[str, str]], source_file: str = "") -> int:
        """Insert EN -> ZH (Traditional or Simplified) pairs, automatically converting ZH to Simplified."""
        gkey = self.game_key(game_name)
        rows = []
        for en, zh in pairs:
            en_clean = _clean_game_script_line(en)
            zh_clean = _clean_game_script_line(zh)
            key = normalize_match_key(en_clean)
            if not key or not zh_clean:
                continue
            zh_simp = trad_to_simp(zh_clean)
            rows.append((gkey, key, en_clean, zh_clean, zh_simp, source_file))
        if not rows:
            return 0
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO official_line(game_key, en_norm, en_text, zh_raw, zh_simp, source_file) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def lookup(self, game_name: str, english_text: str) -> dict | None:
        """Look up an official parallel Simplified Chinese translation for `english_text`."""
        key = normalize_match_key(english_text)
        if not key:
            return None
        gkey = self.game_key(game_name)
        row = self.conn.execute(
            "SELECT en_text, zh_raw, zh_simp, source_file FROM official_line WHERE game_key=? AND en_norm=?",
            (gkey, key),
        ).fetchone()
        if not row and gkey != "default":
            # Also try game-agnostic fallback if user imported under generic key
            row = self.conn.execute(
                "SELECT en_text, zh_raw, zh_simp, source_file FROM official_line WHERE en_norm=? LIMIT 1",
                (key,),
            ).fetchone()
        if not row:
            return None
        return {
            "en_text": row[0],
            "zh_raw": row[1],
            "zh_simp": row[2],
            "converted_from_trad": row[1] != row[2],
            "source_file": row[3],
        }

    def import_file(self, game_name: str, path: Path) -> int:
        """Import a parallel bilingual JSON/TSV/CSV file (read-only) and convert ZH-TW -> ZH-CN."""
        ext = path.suffix.lower()
        pairs: list[tuple[str, str]] = []
        if ext == ".json":
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                pairs = [(str(k), str(v)) for k, v in data.items()]
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        en = item.get("en") or item.get("english") or item.get("source") or ""
                        zh = item.get("zh") or item.get("zh_tw") or item.get("zh_cn") or item.get("chinese") or ""
                        if en and zh:
                            pairs.append((str(en), str(zh)))
        elif ext in (".tsv", ".csv"):
            delim = "\t" if ext == ".tsv" else ","
            with path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f, delimiter=delim)
                for row in reader:
                    if len(row) >= 2 and row[0].strip() and row[1].strip():
                        if row[0].strip().lower() in ("en", "english", "source"):
                            continue
                        pairs.append((row[0], row[1]))
        else:
            raise ValueError(f"不支持的双语脚本格式：{ext}（支持 .json / .tsv / .csv）")
        return self.add_pairs(game_name, pairs, source_file=path.name)

    def index_danganronpa_wads(self, game_name: str, en_wad: Path, zh_wad: Path) -> int:
        """Index parallel English + Traditional Chinese .pak and .lin scripts from Danganronpa 1/2 WADs (read-only)."""
        en_base, en_idx = _read_wad_index(en_wad)
        zh_base, zh_idx = _read_wad_index(zh_wad)

        # Match script .pak / .lin files by filename suffix (e.g. Dr1/data/us/script/foo.lin <-> Dr1/data/zh/script/foo.lin)
        zh_by_tail: dict[str, tuple[int, int]] = {}
        for name, meta in zh_idx.items():
            low = name.lower()
            if (low.endswith(".pak") or low.endswith(".lin")) and "/script/" in low:
                tail = low.split("/script/", 1)[1]
                zh_by_tail[tail] = meta

        all_rows: list[tuple[str, str, str, str, str, str]] = []
        gkey = self.game_key(game_name)
        with en_wad.open("rb") as fen, zh_wad.open("rb") as fzh:
            for name, (esize, eoff) in en_idx.items():
                low = name.lower()
                if not (low.endswith(".pak") or low.endswith(".lin")) or "/script/" not in low:
                    continue
                tail = low.split("/script/", 1)[1]
                if tail not in zh_by_tail:
                    continue
                zsize, zoff = zh_by_tail[tail]
                fen.seek(en_base + eoff)
                en_strings = _parse_danganronpa_script_bytes(name, fen.read(esize))
                fzh.seek(zh_base + zoff)
                zh_strings = _parse_danganronpa_script_bytes(name, fzh.read(zsize))
                if en_strings and len(en_strings) == len(zh_strings):
                    for e, z in zip(en_strings, zh_strings):
                        en_clean = _clean_game_script_line(e)
                        zh_clean = _clean_game_script_line(z)
                        key = normalize_match_key(en_clean)
                        if key and zh_clean:
                            all_rows.append((gkey, key, en_clean, zh_clean, trad_to_simp(zh_clean), tail))
        if all_rows:
            with self.conn:
                self.conn.executemany(
                    "INSERT OR REPLACE INTO official_line(game_key, en_norm, en_text, zh_raw, zh_simp, source_file) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    all_rows,
                )
        return len(all_rows)

    def count(self, game_name: str = "") -> int:
        if game_name:
            return int(
                self.conn.execute(
                    "SELECT count(*) FROM official_line WHERE game_key=?", (self.game_key(game_name),)
                ).fetchone()[0]
            )
        return int(self.conn.execute("SELECT count(*) FROM official_line").fetchone()[0])

    def close(self):
        self.conn.close()
