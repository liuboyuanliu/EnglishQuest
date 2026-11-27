"""EnglishQuest V0.7 Universal Game Launcher backend package."""

from .db import LauncherDB, make_game_id
from .metadata import ArtworkCacheManager, MetadataService
from .runner import GameSessionManager
from .scanner import identify_game, parse_acf_manifest, parse_vdf_library_paths, scan_folder_games, scan_steam_libraries

__all__ = [
    "ArtworkCacheManager",
    "GameSessionManager",
    "LauncherDB",
    "MetadataService",
    "identify_game",
    "make_game_id",
    "parse_acf_manifest",
    "parse_vdf_library_paths",
    "scan_folder_games",
    "scan_steam_libraries",
]
