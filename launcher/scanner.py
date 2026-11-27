"""Steam (libraryfolders.vdf + appmanifest_*.acf) and user-selected folder EXE scanner."""

from __future__ import annotations

import re
from pathlib import Path

SKIP_EXE_PATTERNS = (
    "unins",
    "setup",
    "install",
    "redist",
    "dxsetup",
    "vcredist",
    "crash",
    "report",
    "updater",
    "launcher_helper",
    "unitycrashhandler",
    "ue4prereq",
)

ACF_KV_RE = re.compile(r'"([^"]+)"\s+"([^"]*)"')


def parse_vdf_library_paths(vdf_text: str) -> list[Path]:
    """Parse Steam libraryfolders.vdf and extract all configured Steam library root folders."""
    paths: list[Path] = []
    for key, val in ACF_KV_RE.findall(vdf_text):
        if key.lower() == "path" and val:
            cleaned = val.replace("\\\\", "\\")
            p = Path(cleaned)
            if p not in paths:
                paths.append(p)
    return paths


def parse_acf_manifest(acf_text: str) -> dict:
    """Parse a Steam appmanifest_*.acf file for AppID, name, and installdir."""
    out: dict[str, str] = {}
    for key, val in ACF_KV_RE.findall(acf_text):
        lk = key.lower()
        if lk in ("appid", "name", "installdir", "lastplayed", "sizeondisk") and lk not in out:
            out[lk] = val
    return out


def pick_primary_exe(game_dir: Path, game_name: str = "") -> Path | None:
    """Heuristically pick the most likely primary game executable inside a game directory."""
    if not game_dir.is_dir():
        return None
    candidates: list[tuple[int, Path]] = []
    name_norm = re.sub(r"[^a-z0-9]", "", game_name.lower())
    for exe in game_dir.glob("*.exe"):
        stem = exe.stem.lower()
        if any(bad in stem for bad in SKIP_EXE_PATTERNS):
            continue
        score = 10
        if name_norm and (stem in name_norm or name_norm in stem):
            score += 40
        try:
            if exe.stat().st_size > 1_000_000:
                score += 15
        except OSError:
            pass
        candidates.append((score, exe))
    if not candidates:
        for exe in game_dir.glob("*/*.exe"):
            stem = exe.stem.lower()
            if any(bad in stem for bad in SKIP_EXE_PATTERNS):
                continue
            candidates.append((5, exe))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1].name.lower()))
    return candidates[0][1]


def find_steam_local_artwork(steam_root: Path, app_id: str) -> dict[str, str]:
    """Locate locally cached Steam artwork in appcache/librarycache without network access."""
    found: dict[str, str] = {}
    if not app_id:
        return found
    cache_dir = steam_root / "appcache/librarycache"
    if not cache_dir.is_dir():
        return found
    patterns = {
        "cover": [f"{app_id}_library_600x900.jpg", f"{app_id}/library_600x900.jpg", f"{app_id}/library_capsule.jpg"],
        "background": [f"{app_id}_library_hero.jpg", f"{app_id}/library_hero.jpg"],
        "hero": [f"{app_id}_library_hero.jpg", f"{app_id}/library_hero.jpg"],
        "logo": [f"{app_id}_logo.png", f"{app_id}/logo.png"],
        "icon": [f"{app_id}_icon.jpg", f"{app_id}/icon.jpg"],
    }
    for kind, rels in patterns.items():
        for rel in rels:
            cand = cache_dir / rel
            if cand.is_file():
                found[kind] = str(cand)
                break
    return found


def identify_game(
    exe_path: str,
    platform: str = "standalone",
    app_id: str = "",
    raw_name: str = "",
    install_dir: str = "",
) -> dict:
    """Unified game identification flow (never relies solely on EXE filename when metadata is available)."""
    p = Path(exe_path) if exe_path else None
    exe_name = p.name.casefold() if p else ""
    folder_name = Path(install_dir).name if install_dir else (p.parent.name if p else "")

    name = raw_name.strip() or folder_name or (p.stem if p else "Unknown Game")
    adapter_id = ""
    adapter_tier = "D"
    confidence = 0.7

    if exe_name == "narci2.exe" or app_id == "264380" or "narcissu" in name.casefold():
        name = raw_name.strip() or "Narcissu Side 2nd"
        adapter_id = "narcissu-side-2nd"
        adapter_tier = "A"
        confidence = 1.0
        if not app_id:
            app_id = "264380"
    elif app_id:
        confidence = 0.92
        adapter_tier = "C"

    return {
        "name": name,
        "exe_path": str(p) if p else "",
        "install_dir": install_dir or (str(p.parent) if p else ""),
        "platform": platform,
        "app_id": app_id,
        "adapter_id": adapter_id,
        "adapter_tier": adapter_tier,
        "args": "--window" if exe_name == "narci2.exe" else "",
        "confidence": confidence,
    }


def scan_steam_libraries(steam_roots: list[Path] | None = None) -> list[dict]:
    """Scan Steam libraryfolders.vdf + appmanifest_*.acf for installed games."""
    roots: list[Path] = []
    if steam_roots:
        roots.extend(Path(r) for r in steam_roots)
    else:
        for cand in (Path("F:/Steam"), Path("E:/Steam"), Path("D:/Steam"), Path("C:/Program Files (x86)/Steam")):
            if cand.is_dir() and cand not in roots:
                roots.append(cand)
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as reg:
                reg_path = Path(winreg.QueryValueEx(reg, "SteamPath")[0])
                if reg_path.is_dir() and reg_path not in roots:
                    roots.insert(0, reg_path)
        except OSError:
            pass

    discovered: list[dict] = []
    seen_app_ids: set[str] = set()
    for root in roots:
        vdf = root / "steamapps/libraryfolders.vdf"
        lib_roots = [root]
        if vdf.is_file():
            try:
                for p in parse_vdf_library_paths(vdf.read_text(encoding="utf-8", errors="replace")):
                    if p.is_dir() and p not in lib_roots:
                        lib_roots.append(p)
            except OSError:
                pass
        for lib_root in lib_roots:
            steamapps = lib_root / "steamapps"
            if not steamapps.is_dir():
                continue
            for acf in sorted(steamapps.glob("appmanifest_*.acf")):
                try:
                    info = parse_acf_manifest(acf.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
                app_id = info.get("appid", "")
                if not app_id or app_id in seen_app_ids or app_id == "228980":  # Skip Steamworks Common Redist
                    continue
                seen_app_ids.add(app_id)
                install_dir = steamapps / "common" / info.get("installdir", "")
                exe = pick_primary_exe(install_dir, info.get("name", ""))
                game = identify_game(
                    exe_path=str(exe) if exe else "",
                    platform="steam",
                    app_id=app_id,
                    raw_name=info.get("name", ""),
                    install_dir=str(install_dir),
                )
                game["local_artwork"] = find_steam_local_artwork(root, app_id)
                discovered.append(game)
    return discovered


def scan_folder_games(folder_path: Path, max_depth: int = 2) -> list[dict]:
    """Scan ONLY a user-selected directory for standalone EXE games (never whole-drive scanning)."""
    root = Path(folder_path)
    if not root.is_dir():
        return []
    found: list[dict] = []
    seen_dirs: set[str] = set()

    def _walk(cur: Path, depth: int) -> None:
        if depth > max_depth:
            return
        exe = pick_primary_exe(cur, cur.name)
        if exe and str(cur).lower() not in seen_dirs:
            seen_dirs.add(str(cur).lower())
            found.append(
                identify_game(exe_path=str(exe), platform="standalone", raw_name=cur.name, install_dir=str(cur))
            )
            return
        try:
            for sub in sorted(cur.iterdir()):
                if sub.is_dir() and not sub.name.startswith("."):
                    _walk(sub, depth + 1)
        except OSError:
            pass

    _walk(root, 0)
    return found
