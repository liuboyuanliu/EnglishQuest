"""Extensible MetadataProvider & F-drive ArtworkCacheManager (Steam, SteamGridDB, Local Import)."""

from __future__ import annotations

import json
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class ArtworkCacheManager:
    """Stores all game artwork under F:\\英语\\data\\game-library\\artwork\\<game_id>\\."""

    def __init__(self, artwork_root: Path):
        self.root = Path(artwork_root)
        self.root.mkdir(parents=True, exist_ok=True)

    def game_dir(self, game_id: str) -> Path:
        d = self.root / game_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def import_local(self, game_id: str, kind: str, src_path: Path) -> Path:
        src = Path(src_path)
        if not src.is_file():
            raise FileNotFoundError(f"图片文件不存在：{src}")
        ext = src.suffix.lower() if src.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".ico") else ".jpg"
        dst = self.game_dir(game_id) / f"{kind}{ext}"
        shutil.copy2(src, dst)
        return dst

    def download_to_cache(self, game_id: str, kind: str, url: str, timeout: float = 4.0) -> Path | None:
        if not url or not url.startswith(("http://", "https://")):
            return None
        parsed = urllib.parse.urlparse(url)
        ext = Path(parsed.path).suffix.lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            ext = ".jpg"
        dst = self.game_dir(game_id) / f"{kind}{ext}"
        req = urllib.request.Request(url, headers={"User-Agent": "EnglishQuest/0.7.0"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read(12 * 1024 * 1024)
            if len(data) < 256:
                return None
            dst.write_bytes(data)
            return dst
        except (OSError, urllib.error.URLError, TimeoutError, ValueError):
            return None

    def cleanup_unused(self, valid_game_ids: set[str]) -> int:
        removed = 0
        if not self.root.is_dir():
            return 0
        for child in self.root.iterdir():
            if child.is_dir() and child.name not in valid_game_ids:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        return removed


class MetadataService:
    """Queries Steam Store + SteamGridDB (user API key) and manages offline-first artwork cache."""

    def __init__(self, db, cache: ArtworkCacheManager):
        self.db = db
        self.cache = cache
        self._search_cache: dict[tuple[str, str], list[dict]] = {}

    def search_candidates(self, game_name: str, app_id: str = "", timeout: float = 4.0) -> dict:
        """Return artwork & metadata candidates with confidence scores and provider attribution."""
        key = (game_name.strip().lower(), app_id.strip())
        if key in self._search_cache:
            return {"candidates": self._search_cache[key], "cached": True, "warnings": []}

        candidates: list[dict] = []
        warnings: list[str] = []

        # 1. Official Steam CDN candidates when AppID is known (high confidence)
        if app_id.strip().isdigit():
            aid = app_id.strip()
            candidates.extend(
                [
                    {
                        "game_name": game_name,
                        "kind": "cover",
                        "url": f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{aid}/library_600x900_2x.jpg",
                        "provider": "steam_store",
                        "confidence": 0.98,
                    },
                    {
                        "game_name": game_name,
                        "kind": "background",
                        "url": f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{aid}/library_hero.jpg",
                        "provider": "steam_store",
                        "confidence": 0.98,
                    },
                    {
                        "game_name": game_name,
                        "kind": "logo",
                        "url": f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{aid}/logo.png",
                        "provider": "steam_store",
                        "confidence": 0.95,
                    },
                ]
            )

        # 2. SteamGridDB (strictly uses user-configured API Key; never hardcoded!)
        sgdb_key = self.db.get_provider_api_key("steamgriddb")
        if sgdb_key:
            try:
                sgdb_items = self._query_steamgriddb(game_name, sgdb_key, timeout=timeout)
                candidates.extend(sgdb_items)
            except (OSError, urllib.error.URLError, TimeoutError, ValueError) as exc:
                warnings.append(f"SteamGridDB 请求失败或超时：{exc}")
        else:
            warnings.append("SteamGridDB 未配置 API Key（可在 设置 → 封面与元数据 中自行填写）。")

        self._search_cache[key] = candidates
        return {"candidates": candidates, "cached": False, "warnings": warnings}

    def _query_steamgriddb(self, game_name: str, api_key: str, timeout: float = 4.0) -> list[dict]:
        q = urllib.parse.quote(game_name)
        headers = {"Authorization": f"Bearer {api_key}", "User-Agent": "EnglishQuest/0.7.0"}
        req = urllib.request.Request(f"https://www.steamgriddb.com/api/v2/search/autocomplete/{q}", headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        games = payload.get("data") or []
        if not games:
            return []
        top = games[0]
        sgdb_id = top.get("id")
        matched_name = str(top.get("name") or game_name)
        conf = 0.95 if matched_name.lower() == game_name.lower() else 0.72
        results: list[dict] = []
        for endpoint, kind in (("grids", "cover"), ("heroes", "background"), ("logos", "logo")):
            r2 = urllib.request.Request(
                f"https://www.steamgriddb.com/api/v2/{endpoint}/game/{sgdb_id}", headers=headers
            )
            with urllib.request.urlopen(r2, timeout=timeout) as resp2:
                items = (json.loads(resp2.read().decode("utf-8")).get("data") or [])[:2]
            for it in items:
                if it.get("url"):
                    results.append(
                        {
                            "game_name": matched_name,
                            "kind": kind,
                            "url": str(it["url"]),
                            "provider": "steamgriddb",
                            "confidence": conf,
                        }
                    )
        return results

    def apply_artwork_candidate(
        self, game_id: str, kind: str, url: str, provider: str, is_manual: bool = False, confidence: float = 0.9
    ) -> dict:
        if not is_manual and confidence < 0.85:
            return {"applied": False, "reason": "low_confidence", "message": "匹配置信度不足，请人工确认后再绑定。"}
        cached = self.cache.download_to_cache(game_id, kind, url)
        if not cached:
            return {"applied": False, "reason": "download_failed", "message": "封面下载失败或网络超时，已保留原状态。"}
        stored = self.db.set_artwork(game_id, kind, str(cached), source_url=url, provider=provider, is_manual=is_manual)
        if not stored:
            return {"applied": False, "reason": "manual_protected", "message": "已保留用户手动设置的封面，未覆盖。"}
        return {"applied": True, "local_path": str(cached), "url": f"/v07/artwork/{game_id}/{kind}"}

    def import_local_artwork(self, game_id: str, kind: str, src_path: str) -> dict:
        cached = self.cache.import_local(game_id, kind, Path(src_path))
        self.db.set_artwork(game_id, kind, str(cached), provider="local_import", is_manual=True)
        return {"applied": True, "local_path": str(cached), "url": f"/v07/artwork/{game_id}/{kind}"}
