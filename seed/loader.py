"""
MeguLit The Seed Profile Loader for EnglishQuest.
Resolves game and version profiles based on executable hash, script fingerprints, and metadata.
"""

import hashlib
import json
from pathlib import Path

SEED_ROOT = Path(__file__).parent

def file_sha256(path):
    p = Path(path)
    if not p.is_file():
        return ""
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()

class SeedProfile:
    def __init__(self, game_doc, version_doc=None):
        self.game = game_doc
        self.version = version_doc or {}
        self.slug = game_doc.get("slug", "")
        self.engine = game_doc.get("engine", "")
        self.status = game_doc.get("status", "skeleton")
        self.settings = game_doc.get("settings", {})

        # Merge version layer settings over game layer settings
        v_settings = self.version.get("settings", {})
        for section, sec_data in v_settings.items():
            if section not in self.settings:
                self.settings[section] = {}
            if isinstance(sec_data, dict):
                self.settings[section].update(sec_data)
            else:
                self.settings[section] = sec_data

    @property
    def hook_settings(self):
        return self.settings.get("hook", {})

    @property
    def ocr_allowed(self):
        return self.hook_settings.get("ocrAllowed", True)

    @property
    def hook_code(self):
        return self.hook_settings.get("hookCode", "")

    @property
    def hook_engine(self):
        return self.hook_settings.get("engine", "")

def find_profile_for_exe(exe_path):
    """
    Find matching The Seed game profile for a given executable path.
    Matches by exe SHA256 or matching rules (match.exe, match.titles).
    """
    exe = Path(exe_path)
    if not exe.is_file():
        return None

    exe_hash = file_sha256(exe)

    # Scan seed profiles under SEED_ROOT
    for game_file in SEED_ROOT.glob("*/*/game.json"):
        try:
            game_doc = json.loads(game_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        builds = [b.lower() for b in game_doc.get("builds", [])]
        match = game_doc.get("match", {})
        match_exe = match.get("exe", "").lower()

        is_match = False
        if exe_hash in builds:
            is_match = True
        elif match_exe and match_exe == exe.name.lower():
            # Check script fingerprint if available
            prints = game_doc.get("prints", {})
            if "script" in prints:
                script_path = exe.parent / game_doc.get("settings", {}).get("hook", {}).get("scriptFile", "0.utf")
                if script_path.is_file() and file_sha256(script_path) == prints["script"].lower():
                    is_match = True
            else:
                is_match = True

        if is_match:
            # Check if version layer exists
            version_file = game_file.parent / "versions" / f"{exe_hash}.json"
            version_doc = {}
            if version_file.is_file():
                try:
                    version_doc = json.loads(version_file.read_text(encoding="utf-8"))
                except Exception:
                    pass
            return SeedProfile(game_doc, version_doc)

    return None
