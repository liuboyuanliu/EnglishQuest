"""Portable workspace and cache locations shared by EnglishQuest services and scripts.

Resolution order for the data/model root directory:
1. ``ENGLISHQUEST_HOME`` environment variable (if set)
2. ``EQ_ROOT`` environment variable (legacy alias, if set)
3. Directory containing this file (portable mode by default)
"""

from __future__ import annotations

import os
from pathlib import Path


def resolve_root() -> Path:
    """Return the active EnglishQuest home directory (portable across drives/installs)."""
    env_home = (os.environ.get("ENGLISHQUEST_HOME") or os.environ.get("EQ_ROOT") or "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return Path(__file__).resolve().parent


ROOT = resolve_root()


def workspace() -> Path:
    """Return active runtime workspace, enforcing isolation when ``ENGLISHQUEST_TEST_ROOT`` is set."""
    base = resolve_root()
    raw = (os.environ.get("ENGLISHQUEST_TEST_ROOT") or "").strip()
    if not raw:
        return base
    candidate = Path(raw).expanduser().resolve()
    if candidate != base and not candidate.is_relative_to(base / "tests"):
        raise ValueError(f"测试目录必须位于 {base / 'tests'} 下（或通过 ENGLISHQUEST_HOME 指定根目录）")
    return candidate


def temp_root() -> Path:
    """Return a writable temporary directory inside the active workspace."""
    d = workspace() / "temp"
    d.mkdir(parents=True, exist_ok=True)
    return d


def environment(root: Path) -> dict[str, str]:
    locations = {
        "TEMP": "temp",
        "TMP": "temp",
        "TMPDIR": "temp",
        "APPDATA": "cache/roaming",
        "LOCALAPPDATA": "cache/local",
        "USERPROFILE": "cache/home",
        "HOME": "cache/home",
        "XDG_CACHE_HOME": "cache",
        "UV_CACHE_DIR": "cache/uv",
        "PIP_CACHE_DIR": "cache/pip",
        "npm_config_cache": "cache/npm",
        "ELECTRON_CACHE": "cache/electron",
        "OLLAMA_MODELS": "models/ollama",
        "SQLITE_TMPDIR": "temp",
        "NUMBA_CACHE_DIR": "cache/numba",
        "HF_HOME": "models/huggingface",
        "TORCH_HOME": "models/torch",
        "GSM_SHARED_DATA_DIR": "data/gsm-shared",
        "PYTHONPYCACHEPREFIX": "cache/pycache",
    }
    result = os.environ.copy()
    for key, relative in locations.items():
        directory = root / relative
        directory.mkdir(parents=True, exist_ok=True)
        result[key] = str(directory)
    result["PYTHONNOUSERSITE"] = "1"
    return result
