"""EnglishQuest loopback service. Run with --gsm-db to select a GSM profile."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from adapters import AdapterRegistry
from anki_bridge import add_note as anki_add_note
from anki_bridge import test_connection as anki_test_connection
from capture import WindowsCapture
from core import TOKEN, Library, normalize
from diagnostics import InputStateManager, MouseDiagnosticsLogger, observe_win32_mouse_state
from dialogue import ContextStore
from games import Games
from language_engine import EnglishAnalyzer, TranslationContext, TranslationService
from language_engine.local_models import MODEL_FILES as LOCAL_MODEL_FILES
from language_engine.local_models import MODELS as LOCAL_MODELS
from launcher import (
    ArtworkCacheManager,
    GameSessionManager,
    LauncherDB,
    MetadataService,
    identify_game,
    scan_folder_games,
    scan_steam_libraries,
)
from lessons import Lessons
from locations import ROOT as PROJECT_ROOT
from locations import environment, workspace
from models_api import Models
from reading_lookup import lookup as reading_lookup
from reading_migrate import import_legacy
from study import Study
from tutor import init_collection, save_sentence, word_notes

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"


def latest(path):
    if not path.is_file():
        return {"status": "等待 GSM 数据库。请启动 GSM，或在设置中指定 gsm.db。"}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as conn:
        row = conn.execute("""SELECT id,line_text,game_name,screenshot_path,audio_path
            FROM game_lines ORDER BY timestamp DESC,rowid DESC LIMIT 1""").fetchone()
    return (
        dict(zip(("id", "text", "game", "screenshot", "audio"), row)) if row else {"status": "等待 GSM 识别第一句台词"}
    )


def handler(library, settings):
    hook_rows = {}
    project_root = Path(settings["root"]) if settings.get("root") else PROJECT_ROOT
    if "translator" not in settings:
        settings["translator"] = TranslationService(library=library, project_root=project_root)
    translator = settings["translator"]
    if "analyzer" not in settings:
        settings["analyzer"] = EnglishAnalyzer(library, translation_service=translator)
    analyzer = settings["analyzer"]
    if settings.get("lessons") is not None and getattr(settings["lessons"], "translator", None) is None:
        settings["lessons"].translator = translator
    registry = settings.setdefault(
        "registry",
        AdapterRegistry(
            data_dir=Path(settings["root"]) / "data" if settings.get("root") else None,
            plugin_dir=Path(settings["root"]) / "plugins/adapters" if settings.get("root") else None,
        ),
    )
    data_root = Path(settings["root"]) / "data" if settings.get("root") else ROOT / "data"
    diag_root = (
        Path(settings["root"]) / "diagnostics/mouse-input" if settings.get("root") else ROOT / "diagnostics/mouse-input"
    )
    diag_logger = settings.setdefault("diag_logger", MouseDiagnosticsLogger(diag_root))
    input_mgr = settings.setdefault("input_mgr", InputStateManager(diag_logger))
    launcher_db = settings.setdefault("launcher_db", LauncherDB(data_root / "launcher.db"))
    artwork_cache = settings.setdefault("artwork_cache", ArtworkCacheManager(data_root / "game-library/artwork"))
    metadata_svc = settings.setdefault("metadata_svc", MetadataService(launcher_db, artwork_cache))
    session_mgr = settings.setdefault(
        "session_mgr",
        GameSessionManager(
            launcher_db,
            registry,
            settings.get("games"),
            diag_logger,
            input_mgr,
            on_idle_cleanup=translator.local_models.close,
            on_game_pid_change=translator.local_models.set_active_game_pid,
        ),
    )
    launcher_prefs_file = settings.setdefault("launcher_prefs_file", data_root / "launcher-settings.json")
    translation_prefs_file = data_root / "translation-models.json"
    try:
        translation_prefs = json.loads(translation_prefs_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        translation_prefs = {}
    if not isinstance(translation_prefs, dict):
        translation_prefs = {}

    def translation_profile(payload):
        saved = translation_prefs.get(str(payload.get("game_id") or ""), {})
        if not isinstance(saved, dict):
            saved = {}
        return {
            "language": str(payload.get("language") or saved.get("language") or "auto"),
            "model_preference": str(payload.get("model_preference") or saved.get("model_preference") or "auto"),
        }

    if launcher_db.count_games() == 0:
        # Auto-seed Narcissu if present on disk so first-time launch showcases a ready game card
        for cand_exe in (
            Path("C:/Program Files (x86)/Steam/steamapps/common/narcissu2/narci2.exe"),
            Path("D:/Steam/steamapps/common/narcissu2/narci2.exe"),
            Path("E:/Steam/steamapps/common/narcissu2/narci2.exe"),
            Path("F:/Steam/steamapps/common/narcissu2/narci2.exe"),
        ):
            if cand_exe.is_file():
                info = identify_game(str(cand_exe), platform="steam", app_id="264380", raw_name="Narcissu Side 2nd")
                info.update(
                    description="关于告别、旅程与银色轿车的经典短篇视觉小说双部曲（Narcissu 1st & 2nd），支持 A 级原生 LunaHook 与原位沉浸查词。",
                    developer="stage-nana",
                    publisher="Sekai Project",
                    genres="Visual Novel, Kinetic Novel, Drama",
                    release_date="2007-05-15",
                )
                saved_g = launcher_db.upsert_game(info)
                # Import local Steam librarycache artwork if available on F:
                for kind, rels in (
                    ("cover", ["264380_library_600x900.jpg", "264380/library_600x900.jpg"]),
                    ("background", ["264380_library_hero.jpg", "264380/library_hero.jpg"]),
                ):
                    for rel in rels:
                        art_p = Path("F:/Steam/appcache/librarycache") / rel
                        if art_p.is_file():
                            dst = artwork_cache.import_local(saved_g["id"], kind, art_p)
                            launcher_db.set_artwork(
                                saved_g["id"], kind, str(dst), provider="steam_local", is_manual=False
                            )
                            break
                break

    def hook_row(data, sentence):
        event_id = data.get("id")
        row = hook_rows.get((data.get("game"), event_id))
        if not row or (row["text"] != sentence and row.get("page_text") != sentence):
            if data.get("hook_event") or str(data.get("game", "")).casefold().startswith("narcissu"):
                raise ValueError("当前对白缺少已验证的 Hook 事件")
            return {}
        return row

    class Handler(BaseHTTPRequestHandler):
        def answer(self, data, mime="application/json", status=200):
            payload = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if self.headers.get("Host") != f"{HOST}:{self.server.server_port}":
                return self.answer({}, status=403)
            assets = {
                "/": ("ui/index.html", "text/html"),
                "/classic": ("index.html", "text/html"),
                "/v06/style.css": ("ui/style.css", "text/css"),
                "/v06/app.js": ("ui/app.js", "text/javascript"),
                "/qa.js": ("qa.js", "text/javascript"),
                "/app.js": ("app.js", "text/javascript"),
            }
            if self.path in assets:
                filename, mime = assets[self.path]
                target = ROOT / filename
                if not target.is_file() and filename == "ui/index.html":
                    target = ROOT / "index.html"
                return self.answer(target.read_bytes(), mime)
            if self.path == "/line":
                try:
                    games = settings.get("games")
                    if games and games.active:
                        line = games.line({"game": games.active["id"], "session": games.session}, settings["gsm"])
                        if line:
                            return self.answer(line)
                        if games.seed_profile and not games.seed_profile.ocr_allowed:
                            return self.answer(
                                {
                                    "status": "waiting_dialogue",
                                    "text": "",
                                    "hook": "waiting",
                                    "game": games.active["name"],
                                }
                            )
                    if settings.get("standalone"):
                        return self.answer({"status": games.status, "text": ""})
                    capture = settings.get("capture")
                    return self.answer(capture.latest() if capture and capture.process else latest(settings["gsm"]))
                except sqlite3.Error:
                    return self.answer({"status": "GSM 数据库暂不可读，请核对路径。"})
            if self.path == "/qa/settings":
                return self.answer(settings["models"].public())
            if self.path == "/qa/study":
                return self.answer(settings["study"].items())
            if self.path == "/hook/status" and settings.get("standalone"):
                games = settings["games"]
                return self.answer(
                    {
                        "status": games.status,
                        "game_id": games.active["id"] if games.active else "",
                        "pid": games.feed.pid if games.feed else None,
                    }
                )
            if self.path == "/reading/hook-diagnostics":
                games = settings.get("games")
                feed = games.feed if games else None
                return self.answer(
                    {
                        "connected": bool(feed and feed.connected),
                        "status": getattr(games, "status", ""),
                        "pid": getattr(feed, "pid", None),
                        "host_pid": feed.proc.pid if getattr(feed, "proc", None) else None,
                        "capture_point": "CLI 输出字节",
                        "upstream_missing_char_status": "未确定（仅采集 LunaHost CLI 输出字节，无更上游证据）",
                        "events": list(feed.recent.copy()) if feed else [],
                    }
                )
            if self.path == "/reading/sentences":
                rows = library.db.execute("SELECT * FROM tutor_sentence ORDER BY rowid DESC")
                columns = [item[0] for item in rows.description]
                return self.answer([dict(zip(columns, row)) for row in rows])
            if self.path == "/qa/history":
                return self.answer(
                    [
                        dict(zip(("seq", "game", "sentence"), r))
                        for r in library.db.execute(
                            "SELECT seq,game,sentence FROM dialogue ORDER BY seq DESC LIMIT 100"
                        )
                    ]
                )
            if self.path == "/games":
                return self.answer(settings["games"].items(library))
            if self.path.startswith("/cover/"):
                row = settings["games"].db.execute("SELECT cover FROM game WHERE id=?", (self.path[7:],)).fetchone()
                if row and row[0] and Path(row[0]).is_file():
                    return self.answer(Path(row[0]).read_bytes(), "image/jpeg")
                return self.answer({}, status=404)
            if self.path == "/favorites":
                return self.answer(library.favorites())
            if self.path == "/settings":
                return self.answer(str(settings["gsm"]))
            if self.path == "/reading/preferences":
                pfile = settings["prefs_file"]
                defaults = {
                    "immersive_enabled": True,
                    "learning_mode": True,
                    "auto_locate": True,
                    "hover_lookup": True,
                    "hover_delay_ms": 150,
                    "click_lookup": True,
                    "phrase_drag": True,
                    "translation_mode": "blurred",
                    "translation_position": "auto_below",
                    "translation_hover_reveal": True,
                    "popup_position": "auto",
                    "popup_alpha": 0.95,
                    "popup_font_size": 10.0,
                    "highlight_color": "crimson",
                    "phrase_highlight_color": "amber",
                    "accent": "en-US",
                    "ai_context": False,
                    "anki_url": "http://127.0.0.1:8765",
                    "box_x": 0.16375,
                    "box_y": 0.600,
                    "box_w": 0.675,
                    "box_h": 0.36,
                    "trans_y_offset": 16,
                    "trans_font_size": 13.5,
                    "trans_alpha": 0.95,
                    "blur_level": 2,
                    "new_word_highlight": False,
                    "debug_hitboxes": False,
                    "analysis_panel_width": 392,
                    "analysis_panel_side": "right",
                    "analysis_panel_pinned": False,
                    "analysis_panel_expanded": False,
                    "analysis_panel_hotkey": "Alt+A",
                    "analysis_panel_positions": {},
                }
                if pfile.is_file():
                    try:
                        defaults.update(json.loads(pfile.read_text(encoding="utf-8")))
                    except (OSError, ValueError):
                        pass
                return self.answer(defaults)
            if self.path == "/v06/adapters":
                return self.answer(registry.list_adapters())
            if self.path == "/v06/processes":
                from texthook.windows import processes as win_processes

                rows = [{"pid": pid, "exe": exe, "name": Path(exe).name} for pid, exe in win_processes(None)]
                return self.answer(rows[:60])
            if self.path == "/v06/stats":
                vocab_total = library.db.execute("SELECT count(*) FROM vocabulary").fetchone()[0]
                known_total = library.db.execute("SELECT count(*) FROM vocabulary WHERE review='known'").fetchone()[0]
                learning_total = library.db.execute(
                    "SELECT count(*) FROM vocabulary WHERE review='learning'"
                ).fetchone()[0]
                fav_total = library.db.execute("SELECT count(*) FROM example").fetchone()[0]
                sent_total = library.db.execute("SELECT count(*) FROM tutor_sentence").fetchone()[0]
                query_sum = library.db.execute("SELECT coalesce(sum(queries), 0) FROM vocabulary").fetchone()[0]
                dialogue_total = library.db.execute("SELECT count(*) FROM dialogue").fetchone()[0]
                games_list = settings["games"].items(library) if settings.get("games") else []
                return self.answer(
                    {
                        "vocab_total": vocab_total,
                        "known_total": known_total,
                        "learning_total": learning_total,
                        "new_total": max(0, vocab_total - known_total - learning_total),
                        "favorites_total": fav_total,
                        "sentences_total": sent_total,
                        "queries_total": query_sum,
                        "dialogue_total": dialogue_total,
                        "games": games_list,
                    }
                )
            if self.path == "/v06/overview":
                games_obj = settings.get("games")
                recent = [
                    dict(zip(("seq", "game", "sentence"), r))
                    for r in library.db.execute("SELECT seq,game,sentence FROM dialogue ORDER BY seq DESC LIMIT 8")
                ]
                return self.answer(
                    {
                        "version": "0.6.0-Universal",
                        "hook_status": getattr(games_obj, "status", "待机"),
                        "active_game": games_obj.active["name"] if games_obj and games_obj.active else "",
                        "active_pid": games_obj.feed.pid if games_obj and games_obj.feed else None,
                        "adapters": registry.list_adapters(),
                        "favorites_total": library.db.execute("SELECT count(*) FROM example").fetchone()[0],
                        "vocab_total": library.db.execute("SELECT count(*) FROM vocabulary").fetchone()[0],
                        "known_total": library.db.execute(
                            "SELECT count(*) FROM vocabulary WHERE review='known'"
                        ).fetchone()[0],
                        "sentences_total": library.db.execute("SELECT count(*) FROM tutor_sentence").fetchone()[0],
                        "recent_dialogues": recent,
                    }
                )
            if self.path == "/v07/ping":
                return self.answer({"ok": True, "version": "0.8.1-Intelligent-Inference"})
            if self.path == "/v08/translation/stats":
                return self.answer(translator.stats())
            if self.path == "/v08/local-models":
                return self.answer(translator.local_models.status())
            if self.path == "/v08/analysis/stats":
                return self.answer(translator.local_models.analysis_coordinator.stats())
            if self.path == "/v08/vram/telemetry":
                return self.answer(translator.local_models.vram_telemetry())
            if self.path.startswith("/v08/glossary"):
                from urllib.parse import parse_qs, urlparse

                qs = parse_qs(urlparse(self.path).query)
                gname = (qs.get("game") or [""])[0]
                ctx_store = settings.get("context")
                return self.answer(
                    {
                        "game": gname,
                        "version": ctx_store.glossary_version(gname) if (gname and ctx_store) else "",
                        "terms": ctx_store.list_glossary(gname) if (gname and ctx_store) else [],
                    }
                )
            if self.path == "/v07/diagnostics/status":
                return self.answer(
                    {
                        "diag_dir": str(diag_logger.dir),
                        "snapshot": observe_win32_mouse_state(0),
                        "overlay_active": input_mgr.overlay_active,
                        "emergency_hotkey": "Ctrl+Shift+F12",
                    }
                )

            def enrich_game_adapter(game_row: dict | None) -> dict | None:
                if not game_row:
                    return game_row
                adapter = registry.get(str(game_row.get("adapter_id") or "")) or registry.resolve_for_process(
                    0, str(game_row.get("exe_path") or ""), str(game_row.get("name") or "")
                )
                if adapter is not None:
                    info = adapter.to_dict()
                    game_row["adapter_info"] = info
                    if not game_row.get("adapter_id"):
                        game_row["adapter_id"] = adapter.adapter_id
                    game_row["adapter_tier"] = adapter.tier
                return game_row

            if self.path.startswith("/v07/games"):
                from urllib.parse import parse_qs, urlparse

                qs = parse_qs(urlparse(self.path).query)
                fmode = (qs.get("filter") or ["all"])[0]
                qtext = (qs.get("q") or [""])[0]
                games_rows = [
                    enrich_game_adapter(g) for g in launcher_db.list_games(filter_mode=fmode, query=qtext, limit=300)
                ]
                return self.answer(
                    {
                        "games": games_rows,
                        "running": session_mgr.running_game_ids(),
                    }
                )
            if self.path.startswith("/v07/game/"):
                gid = self.path[len("/v07/game/") :].strip("/")
                g = enrich_game_adapter(launcher_db.get_game(gid))
                if g:
                    g["translation_profile"] = translation_profile({"game_id": gid})
                return self.answer(g if g else {"error": "未找到该游戏"}, status=200 if g else 404)
            if self.path.startswith("/v07/artwork/"):
                parts = self.path[len("/v07/artwork/") :].strip("/").split("/")
                if len(parts) == 2:
                    g = launcher_db.get_game(parts[0])
                    art = (g or {}).get("artwork", {}).get(parts[1])
                    if art and art.get("local_path") and Path(art["local_path"]).is_file():
                        p = Path(art["local_path"])
                        mime = {
                            ".png": "image/png",
                            ".webp": "image/webp",
                            ".ico": "image/x-icon",
                        }.get(p.suffix.lower(), "image/jpeg")
                        return self.answer(p.read_bytes(), mime)
                return self.answer({}, status=404)
            if self.path == "/v07/providers":
                return self.answer(launcher_db.get_providers())
            if self.path == "/v07/launcher-settings":
                l_defaults = {
                    "theme": "dark",
                    "accent_color": "#5bb8c9",
                    "bg_blur": 18,
                    "card_size": "medium",
                    "view_mode": "grid",
                    "animations": True,
                    "startup_view": "home",
                    "auto_connect_adapter": True,
                    "manual_artwork_priority": True,
                    "artwork_cache_dir": str(artwork_cache.root),
                    "scan_dirs": [],
                }
                if launcher_prefs_file.is_file():
                    try:
                        l_defaults.update(json.loads(launcher_prefs_file.read_text(encoding="utf-8")))
                    except (OSError, ValueError):
                        pass
                return self.answer(l_defaults)
            self.answer({}, status=404)

        def do_POST(self):
            authority = f"{HOST}:{self.server.server_port}"
            if (
                self.headers.get("Host") != authority
                or self.headers.get("Origin") != "http://" + authority
                or self.headers.get_content_type() != "application/json"
            ):
                return self.answer({}, status=403)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 65536:
                    return self.answer({}, status=413)
                data = json.loads(self.rfile.read(length))
                if settings.get("standalone"):
                    if self.path in ("/hook/stop", "/hook/reconnect"):
                        return self.answer(settings["games"].direct_control(self.path == "/hook/stop"))
                    if self.path == "/games/scan-known":
                        return self.answer({"found": settings["games"].scan_known()})
                    if self.path.startswith("/capture/") or self.path in ("/settings", "/games/trace"):
                        return self.answer({"error": "独立模式使用 LunaHook 文本源"}, status=409)
                if self.path == "/games/scan":
                    return self.answer({"found": settings["games"].scan(data["path"])})
                if self.path == "/games/add":
                    return self.answer({"id": settings["games"].register(data["path"], data.get("name", ""))})
                if self.path in ("/games/attach", "/games/launch"):
                    return self.answer(settings["games"].attach(data["id"], self.path.endswith("/launch")))
                if self.path == "/games/trace":
                    path = Path(data["path"])
                    if (
                        not path.is_absolute()
                        or str(path).startswith("//")
                        or str(path).startswith("\\\\")
                        or not path.is_file()
                        or path.name.lower() != "stdout.txt"
                    ):
                        raise ValueError("请选择游戏已有的 stdout.txt")
                    games = settings["games"]
                    with games.db:
                        games.db.execute("INSERT OR REPLACE INTO trace VALUES(?,?)", (data["id"], str(path)))
                    games.session = ""
                    return self.answer(True)
                if self.path == "/games/scene":
                    games = settings["games"]
                    with games.db:
                        games.db.execute("UPDATE game SET scene=? WHERE id=?", (str(data["scene"]), data["id"]))
                    return self.answer(True)
                if self.path == "/reading/current":
                    row = settings["games"].line(data, settings["gsm"])
                    capture = settings["capture"]
                    if not row and capture and capture.process and capture.process.poll() is None:
                        sample = capture.latest()
                        if sample.get("game") in (
                            data.get("title"),
                            settings["games"].active["name"] if settings["games"].active else None,
                        ):
                            row = sample
                    if row.get("hook_event"):
                        hook_rows[row["game"], row["id"]] = row
                        if len(hook_rows) > 512:
                            hook_rows.pop(next(iter(hook_rows)))
                    return self.answer(row)
                context = settings["context"]
                study = settings["study"]
                models = settings["models"]
                if self.path == "/qa/model":
                    models.save(data)
                    return self.answer({"saved": True})
                if self.path == "/qa/probe":
                    if data.get("teacher"):
                        hook_row(data, data["sentence"])
                    p = data["provider"]
                    return self.answer(settings["lessons"].start("OK", p, config=models.config(p), probe=True))
                if self.path == "/qa/observe":
                    seq = context.observe(data)
                    return self.answer({"seq": seq, "states": study.colors(data["sentence"], seq)})
                if self.path == "/qa/gloss":
                    context.gloss(data["game"], data["term"], data["meaning"])
                    return self.answer({"saved": True})
                if self.path in ("/reading/lesson", "/qa/context", "/qa/confirm"):
                    ctx = context.prepare(str(data.get("game", "")), data["sentence"], int(data.get("seq", 0)))
                    if self.path == "/qa/context":
                        return self.answer(ctx)
                    if self.path == "/qa/confirm":
                        if data.get("signature") != ctx["signature"]:
                            return self.answer({"error": "上下文已更新，请重新载入"}, status=409)
                        context.save(ctx, data["translation"])
                        return self.answer({"saved": True})
                    if data.get("teacher"):
                        hook_row(data, data["sentence"])
                    p = data["provider"]
                    ctx["dialogue_id"] = str(data.get("dialogue_id") or data.get("id") or "")
                    ctx["dialogue_revision"] = int(data.get("dialogue_revision") or data.get("revision") or 1)
                    ctx["displayed_text"] = str(data.get("displayed_text") or data["sentence"])
                    ctx["page_text"] = str(data.get("page_text") or data["sentence"])
                    ctx["speaker"] = str(data.get("speaker") or "")
                    ctx.update(translation_profile(data))
                    ctx["source_kind"] = str(data.get("source_kind") or "hook_complete")
                    return self.answer(
                        settings["lessons"].start(
                            data["sentence"],
                            p,
                            data.get("word", ""),
                            ctx,
                            models.config(p) if p != "offline" else None,
                            teacher=bool(data.get("teacher")),
                        )
                    )
                if self.path == "/qa/review":
                    study.review(data["word"], data["rating"], data["event"])
                    return self.answer({"saved": True})
                if self.path == "/qa/state":
                    study.state(normalize(data["word"]), data["state"])
                    return self.answer({"saved": True})
                if self.path == "/qa/meaning":
                    with library.db:
                        library.db.execute(
                            "UPDATE word_context SET meaning=? WHERE word=? AND game=? AND sentence=?",
                            (data["meaning"], data["word"], data["game"], data["sentence"]),
                        )
                    return self.answer({"saved": True})
                if self.path == "/reading/sentence-edit":
                    translation = str(data["translation"]).strip()
                    if not translation:
                        raise ValueError("译文为空")
                    with library.db:
                        library.db.execute(
                            "UPDATE tutor_sentence SET translation=? WHERE game=? AND signature=?",
                            (translation, data["game"], data["signature"]),
                        )
                    return self.answer({"saved": True})
                if self.path == "/reading/sentence-delete":
                    with library.db:
                        library.db.execute(
                            "DELETE FROM tutor_sentence WHERE game=? AND signature=?", (data["game"], data["signature"])
                        )
                    return self.answer({"saved": True})
                if self.path == "/reading/sentence-save":
                    ctx = context.prepare(data["game"], data["text"], int(data["seq"]))
                    event = hook_row(data, data["text"])
                    saved = {**data}
                    if event:
                        saved.update(event)
                        saved["event_id"] = event["id"]
                        saved["scene"] = event.get("chapter") or event.get("scene", "")
                        saved["screenshot"] = event.get("screenshot") or data.get("screenshot", "")
                        saved["audio"] = event.get("audio") or data.get("audio", "")
                    return self.answer(save_sentence(library, saved, ctx))
                if self.path == "/reading/lookup":
                    hook_row(data, data["sentence"])
                    result = reading_lookup(library, data)
                    meaning = study.seen(result["word"], str(data.get("game", "")), data["sentence"])
                    ctx = context.prepare(str(data.get("game", "")), data["sentence"], int(data.get("seq", 0)))
                    notes = word_notes(
                        result["word"], data["sentence"], data["word"], int(data["offset"]), ctx["terms"]
                    )
                    if (
                        notes
                        and not result["dictionary_hit"]
                        and any(k.casefold() == data["word"].casefold() for k in ctx["terms"])
                    ):
                        result["display"] = "来源 · 本地语境术语表"
                    if meaning:
                        notes.insert(0, "已确认语境义 · " + meaning)
                    encounters = library.db.execute(
                        "SELECT count(*) FROM exposure JOIN dialogue USING(seq) WHERE word=? AND game=?",
                        (result["word"], str(data.get("game", ""))),
                    ).fetchone()[0]
                    raw_meaning = str(result.get("meaning") or "").strip()
                    compact_lines = list(dict.fromkeys(ln.strip() for ln in raw_meaning.splitlines() if ln.strip()))
                    if meaning:
                        compact_meaning = meaning
                    elif compact_lines:
                        compact_meaning = "；".join(compact_lines[:2])
                    else:
                        compact_meaning = "词典未收录"
                    if len(compact_meaning) > 78:
                        compact_meaning = compact_meaning[:76].rstrip("；;，, ") + "…"
                    ranked = result.get("ranked_collocations") or []
                    collocs = result.get("collocations") or []
                    result["compact_meaning"] = compact_meaning
                    if ranked:
                        top_c = ranked[0]
                        top_label = top_c.get("text") or ""
                        top_zh = (top_c.get("meaning") or "").split("；")[0][:24]
                        result["top_collocation"] = f"{top_label}（{top_zh}）" if top_zh else top_label
                    else:
                        result["top_collocation"] = " · ".join(collocs[:2]) if collocs else ""
                    result["encounters"] = encounters
                    result["display"] = "\n".join(
                        [*notes, result["display"], f"本游戏遇到 {encounters} 条对白", "游戏原句 · " + data["sentence"]]
                    )
                    return self.answer(result)
                if self.path == "/reading/cancel":
                    return self.answer(settings["lessons"].cancel(data["job"]))
                if self.path == "/reading/result":
                    return self.answer(settings["lessons"].result(data["job"]))
                if self.path == "/reading/master":
                    with library.db:
                        library.db.execute(
                            "UPDATE vocabulary SET review='known' WHERE word=?", (normalize(data["word"]),)
                        )
                    return self.answer({"saved": True})
                if self.path == "/reading/save":
                    library.save(*(data.get(k) or "" for k in ("word", "text", "game", "screenshot", "audio")))
                    return self.answer({"saved": True})
                if self.path == "/v08/local-models/test":
                    model_id = str(data.get("model") or "")
                    text = str(data.get("text") or "").strip()
                    lang = str(data.get("language") or "auto")
                    if model_id not in LOCAL_MODELS or not 0 < len(text) <= 1000:
                        return self.answer({"error": "请选择模型并输入 1–1000 个字符。"}, status=400)
                    return self.answer(
                        {
                            "job": translator.local_models.submit(
                                translator.local_models.infer, model_id, TranslationContext(text, language=lang)
                            )
                        }
                    )
                if self.path == "/v08/local-models/test-analysis":
                    text = str(data.get("text") or "").strip()
                    lang = str(data.get("language") or "auto")
                    if not 0 < len(text) <= 1000:
                        return self.answer({"error": "请输入 1–1000 个字符进行句子分析测试。"}, status=400)
                    return self.answer(
                        {
                            "job": translator.local_models.submit(
                                translator.local_models.analyze, TranslationContext(text, language=lang), ""
                            )
                        }
                    )
                if self.path == "/v08/local-models/start":
                    model_id = str(data.get("model") or "")
                    if model_id not in LOCAL_MODEL_FILES:
                        return self.answer({"error": "无效的模型 ID。"}, status=400)
                    return self.answer(
                        {"job": translator.local_models.submit(translator.local_models.start_model, model_id)}
                    )
                if self.path == "/v08/local-models/reload":
                    model_id = str(data.get("model") or "")
                    if model_id not in LOCAL_MODEL_FILES:
                        return self.answer({"error": "无效的模型 ID。"}, status=400)
                    return self.answer(
                        {"job": translator.local_models.submit(translator.local_models.reload_model, model_id)}
                    )
                if self.path == "/v08/local-models/scan":
                    verify_hash = bool(data.get("verify_hash", False))
                    return self.answer(
                        {"job": translator.local_models.submit(translator.local_models.scan_and_verify, verify_hash)}
                    )
                if self.path == "/v08/local-models/import":
                    model_id = str(data.get("model") or "")
                    src_path = str(data.get("path") or "").strip()
                    if model_id not in LOCAL_MODEL_FILES or not src_path:
                        return self.answer({"error": "请指定模型与有效本地文件路径。"}, status=400)
                    return self.answer(
                        {
                            "job": translator.local_models.submit(
                                translator.local_models.import_local_file, model_id, src_path
                            )
                        }
                    )
                if self.path == "/v08/local-models/config":
                    mode = str(data.get("resource_mode") or "balanced")
                    auto_res = bool(data.get("auto_resource", True))
                    return self.answer(translator.local_models.set_resource_policy(mode, auto_res))
                if self.path == "/v08/local-models/poll":
                    return self.answer(translator.local_models.poll(str(data.get("job") or "")))
                if self.path == "/v08/analysis/preanalyze":
                    sentence_str = str(data.get("sentence") or data.get("text") or "").strip()
                    if not sentence_str or len(sentence_str) > 1000:
                        return self.answer({"queued": False})
                    game_str = str(data.get("game") or "")
                    tprof = translation_profile(data)
                    ctx_db = context.prepare(game_str, sentence_str, int(data.get("seq") or 0)) if game_str else {}
                    ctx_before = list(data.get("context_before") or ctx_db.get("before") or [])
                    glossary = dict(ctx_db.get("terms") or {})
                    glossary.update(dict(data.get("glossary") or {}))
                    pre_job = translator.local_models.submit_preanalysis(
                        TranslationContext(
                            sentence_str,
                            dialogue_id=str(data.get("dialogue_id") or data.get("id") or ""),
                            dialogue_revision=int(data.get("dialogue_revision") or data.get("revision") or 1),
                            context_before=ctx_before,
                            game=game_str,
                            language=tprof["language"],
                            glossary=glossary,
                            glossary_version=context.glossary_version(game_str) if game_str else "",
                        ),
                        str(data.get("current_translation") or "")[:2000],
                    )
                    return self.answer({"queued": bool(pre_job), "job": pre_job or ""})
                if self.path == "/v08/analysis/phrase":
                    sentence_str = str(data.get("sentence") or data.get("text") or "").strip()
                    phrase_str = str(data.get("phrase") or data.get("selection") or "").strip()
                    if not sentence_str or not phrase_str:
                        return self.answer({"error": "请提供原句与待分析短语。"}, status=400)
                    tprof = translation_profile(data)
                    job = translator.local_models.submit_phrase_analysis(
                        TranslationContext(
                            sentence_str,
                            dialogue_id=str(data.get("dialogue_id") or ""),
                            dialogue_revision=int(data.get("dialogue_revision") or 1),
                            game=str(data.get("game") or ""),
                            language=tprof["language"],
                            selected_text=phrase_str,
                        ),
                        phrase_str,
                    )
                    return self.answer({"job": job})
                if self.path == "/v08/analysis/cancel":
                    return self.answer(
                        translator.local_models.cancel_analysis(
                            job_id=str(data.get("job") or ""),
                            active_dialogue_id=str(data.get("dialogue_id") or ""),
                            active_revision=int(data.get("dialogue_revision") or data.get("revision") or 0),
                        )
                    )
                if self.path == "/v08/local-models/unload":
                    return self.answer({"job": translator.local_models.submit(translator.local_models.close)})
                if self.path == "/v08/glossary":
                    gname = str(data.get("game") or "").strip()
                    term = str(data.get("term") or "").strip()
                    meaning = str(data.get("meaning") or "")
                    if not gname or not term:
                        return self.answer({"error": "请指定游戏名称与术语。"}, status=400)
                    context.gloss(
                        gname,
                        term,
                        meaning,
                        category=str(data.get("category") or "term"),
                        gender=str(data.get("gender") or ""),
                        locked=bool(data.get("locked", True)),
                        notes=str(data.get("notes") or ""),
                    )
                    return self.answer(
                        {"ok": True, "version": context.glossary_version(gname), "terms": context.list_glossary(gname)}
                    )
                if self.path == "/reading/translate":
                    sentence_str = str(data.get("sentence") or data.get("text") or "")
                    game_str = str(data.get("game") or "")
                    seq_val = int(data.get("seq") or 0)
                    ctx_db = context.prepare(game_str, sentence_str, seq_val) if game_str and sentence_str else {}
                    ctx_before = list(data.get("context_before") or ctx_db.get("before") or [])
                    ctx_after = list(data.get("context_after") or ctx_db.get("after") or [])
                    glossary = dict(ctx_db.get("terms") or {})
                    glossary.update(dict(data.get("glossary") or {}))
                    t_ctx = TranslationContext(
                        current_sentence=sentence_str,
                        dialogue_id=str(data.get("dialogue_id") or data.get("id") or ""),
                        dialogue_revision=int(data.get("dialogue_revision") or data.get("revision") or 1),
                        current_dialogue_text=str(data.get("current_dialogue_text") or sentence_str),
                        displayed_text=str(data.get("displayed_text") or sentence_str),
                        page_text=str(data.get("page_text") or sentence_str),
                        context_before=ctx_before,
                        context_after=ctx_after,
                        speaker=str(data.get("speaker") or ""),
                        game=game_str,
                        **translation_profile(data),
                        selected_text=str(data.get("selection") or ""),
                        source_kind=str(data.get("source_kind") or "hook_complete"),
                        glossary=glossary,
                        character_gender=str(data.get("character_gender") or ""),
                        style=str(data.get("style") or ""),
                        glossary_version=context.glossary_version(game_str) if game_str else "",
                    )
                    prov_mode = str(data.get("provider") or "auto")
                    if data.get("async"):
                        return self.answer({"job": translator.submit(t_ctx, provider_mode=prov_mode)})
                    return self.answer(translator.translate(t_ctx, provider_mode=prov_mode).to_dict())
                if self.path == "/reading/translate/poll":
                    return self.answer(translator.poll(str(data.get("job") or "")))
                if self.path == "/v08/official-script/import":
                    src_file = Path(str(data.get("path") or ""))
                    if not src_file.is_file():
                        return self.answer({"error": "未找到官方双语脚本文件"}, status=400)
                    imported = translator.official_scripts.import_file(str(data.get("game") or ""), src_file)
                    return self.answer({"ok": True, "imported": imported})
                if self.path == "/v08/official-script/index-wad":
                    en_wad = Path(str(data.get("en_wad") or ""))
                    zh_wad = Path(str(data.get("zh_wad") or ""))
                    if not en_wad.is_file() or not zh_wad.is_file():
                        return self.answer({"error": "请提供有效的英文与繁体中文 WAD 文件路径"}, status=400)
                    indexed = translator.official_scripts.index_danganronpa_wads(
                        str(data.get("game") or "Danganronpa"), en_wad, zh_wad
                    )
                    return self.answer({"ok": True, "indexed": indexed})
                if self.path in ("/reading/analyze", "/v06/analyze"):
                    sentence_str = str(data.get("sentence") or data.get("text") or "")
                    sel_str = str(data.get("selection") or "")
                    offset_val = int(data.get("offset", -1))
                    game_str = str(data.get("game") or "")
                    seq_val = int(data.get("seq") or 0)
                    ctx_db = context.prepare(game_str, sentence_str, seq_val) if game_str and sentence_str else {}
                    ctx_before = list(data.get("context_before") or ctx_db.get("before") or [])
                    ctx_after = list(data.get("context_after") or ctx_db.get("after") or [])
                    glossary = dict(ctx_db.get("terms") or {})
                    glossary.update(dict(data.get("glossary") or {}))
                    res = analyzer.analyze(
                        sentence_str,
                        sel_str,
                        offset_val,
                        ctx_before,
                        dialogue_id=str(data.get("dialogue_id") or data.get("id") or ""),
                        dialogue_revision=int(data.get("dialogue_revision") or data.get("revision") or 1),
                        game=game_str,
                        **translation_profile(data),
                        speaker=str(data.get("speaker") or ""),
                        context_after=ctx_after,
                        displayed_text=str(data.get("displayed_text") or sentence_str),
                        page_text=str(data.get("page_text") or sentence_str),
                        source_kind=str(data.get("source_kind") or "hook_complete"),
                        glossary=glossary,
                        glossary_version=context.glossary_version(game_str) if game_str else "",
                        provider=str(data.get("provider") or "auto"),
                    )
                    analysis = res.to_dict()
                    if (
                        data.get("deep_analysis") is True
                        and 0 < len(sentence_str) <= 1000
                        and translator.local_models.analysis_available()
                    ):
                        tprof = translation_profile(data)
                        analysis["analysis_job"] = translator.local_models.submit_analysis(
                            TranslationContext(
                                sentence_str,
                                dialogue_id=str(data.get("dialogue_id") or data.get("id") or ""),
                                dialogue_revision=int(data.get("dialogue_revision") or data.get("revision") or 1),
                                context_before=ctx_before,
                                game=game_str,
                                language=tprof["language"],
                                glossary=glossary,
                                glossary_version=context.glossary_version(game_str) if game_str else "",
                            ),
                            str(data.get("current_translation") or res.translation)[:2000],
                        )
                    return self.answer(analysis)
                if self.path == "/v06/wizard/save":
                    saved_adapter = registry.save_custom_game(data)
                    if settings.get("games") and data.get("exe") and Path(str(data["exe"])).is_file():
                        settings["games"].register(Path(str(data["exe"])), str(data.get("name") or "Custom Game"))
                    return self.answer({"saved": True, "adapter": saved_adapter})
                if self.path == "/v07/scan/steam":
                    found = scan_steam_libraries()
                    imported = []
                    for item in found:
                        saved = launcher_db.upsert_game(item)
                        for kind, src_art in (item.get("local_artwork") or {}).items():
                            try:
                                dst = artwork_cache.import_local(saved["id"], kind, Path(src_art))
                                launcher_db.set_artwork(
                                    saved["id"], kind, str(dst), provider="steam_local", is_manual=False
                                )
                            except OSError:
                                pass
                        imported.append(launcher_db.get_game(saved["id"]))
                    return self.answer({"count": len(imported), "games": imported})
                if self.path == "/v07/scan/folder":
                    folder = Path(str(data.get("folder") or "").strip())
                    if not folder.is_dir():
                        return self.answer({"error": "请选择有效的本地文件夹路径。"}, status=400)
                    found = scan_folder_games(folder)
                    imported = [launcher_db.upsert_game(item) for item in found]
                    return self.answer({"count": len(imported), "games": imported})
                if self.path == "/v07/game/save":
                    saved = launcher_db.upsert_game(data)
                    if data.get("adapter_tier") and data.get("adapter_tier") != "A" and data.get("exe_path"):
                        registry.save_custom_game(
                            {
                                "adapter_id": saved.get("adapter_id") or f"custom-{saved['id']}",
                                "name": saved["name"],
                                "exe": saved["exe_path"],
                                "tier": saved["adapter_tier"],
                            }
                        )
                    return self.answer({"saved": True, "game": saved})
                if self.path == "/v07/game/favorite":
                    ok = launcher_db.set_favorite(str(data["id"]), bool(data["favorite"]))
                    return self.answer({"ok": ok})
                if self.path == "/v08/game/translation-profile":
                    gid = str(data.get("id") or "")
                    language = str(data.get("language") or "auto")
                    model = str(data.get("model_preference") or "auto")
                    if (
                        not launcher_db.get_game(gid)
                        or language not in ("auto", "en", "ja")
                        or model not in ("auto", "legacy", *LOCAL_MODELS)
                    ):
                        return self.answer({"error": "游戏语言或模型选择无效。"}, status=400)
                    profile = {"language": language, "model_preference": model}
                    next_prefs = {**translation_prefs, gid: profile}
                    translation_prefs_file.parent.mkdir(parents=True, exist_ok=True)
                    pending = translation_prefs_file.with_suffix(".tmp")
                    pending.write_text(json.dumps(next_prefs, ensure_ascii=False, indent=2), encoding="utf-8")
                    pending.replace(translation_prefs_file)
                    translation_prefs[gid] = profile
                    return self.answer(profile)
                if self.path == "/v07/game/remove":
                    ok = launcher_db.remove_game(str(data["id"]))
                    return self.answer(
                        {"ok": ok, "note": "仅从 EnglishQuest 游戏库移除，未删除本地游戏文件与学习记录。"}
                    )
                if self.path == "/v07/game/launch":
                    res = session_mgr.launch_game(
                        str(data["id"]), enable_learning=bool(data.get("enable_learning", True))
                    )
                    return self.answer(res, status=200 if res.get("ok") else 400)
                if self.path == "/v07/metadata/search":
                    return self.answer(
                        metadata_svc.search_candidates(str(data.get("name") or ""), str(data.get("app_id") or ""))
                    )
                if self.path == "/v07/artwork/apply":
                    return self.answer(
                        metadata_svc.apply_artwork_candidate(
                            str(data["game_id"]),
                            str(data["kind"]),
                            str(data["url"]),
                            str(data.get("provider") or "steam_store"),
                            is_manual=bool(data.get("is_manual", True)),
                            confidence=float(data.get("confidence", 0.95)),
                        )
                    )
                if self.path == "/v07/artwork/import":
                    return self.answer(
                        metadata_svc.import_local_artwork(str(data["game_id"]), str(data["kind"]), str(data["path"]))
                    )
                if self.path == "/v07/artwork/reset":
                    launcher_db.clear_manual_artwork(str(data["game_id"]), str(data["kind"]))
                    return self.answer({"ok": True})
                if self.path == "/v07/artwork/cleanup":
                    removed = artwork_cache.cleanup_unused(launcher_db.valid_game_ids())
                    return self.answer({"removed": removed})
                if self.path == "/v07/providers":
                    launcher_db.update_provider(
                        str(data["provider_id"]),
                        enabled=data.get("enabled"),
                        api_key=data.get("api_key"),
                    )
                    return self.answer({"saved": True, "providers": launcher_db.get_providers()})
                if self.path == "/v07/launcher-settings":
                    launcher_prefs_file.parent.mkdir(parents=True, exist_ok=True)
                    launcher_prefs_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                    return self.answer({"saved": True})
                if self.path == "/v07/diagnostics/export":
                    bundle = diag_logger.export_bundle()
                    return self.answer({"ok": True, "path": str(bundle)})
                if self.path == "/v07/input/emergency-recover":
                    res = input_mgr.cleanup("emergency_hotkey")
                    return self.answer({"ok": True, "released": res})
                if self.path == "/reading/preferences":
                    pfile = settings["prefs_file"]
                    pfile.parent.mkdir(parents=True, exist_ok=True)
                    pfile.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                    return self.answer({"saved": True})
                if self.path == "/anki/test":
                    return self.answer(anki_test_connection(str(data.get("url") or "http://127.0.0.1:8765")))
                if self.path == "/anki/add":
                    return self.answer(
                        anki_add_note(
                            settings["root"],
                            data,
                            url=str(data.get("url") or "http://127.0.0.1:8765"),
                        )
                    )
                if self.path == "/capture/narcissu":
                    return self.answer(
                        settings["capture"].start_narcissu(
                            float(data["interval"]), diagnostic=bool(data.get("diagnostic", False))
                        )
                    )
                if self.path == "/capture/start":
                    return self.answer(settings["capture"].start(float(data["interval"])))
                if self.path == "/capture/stop":
                    settings["capture"].stop()
                    return self.answer(True)
                if self.path == "/lookup":
                    word = normalize(data["word"])
                    row = library.lookup(word)
                    return self.answer(
                        {
                            "entry": row,
                            "phrases": library.phrases(row[0]) if row else [],
                        }
                    )
                if self.path == "/tokens":
                    return self.answer([m.group() for m in TOKEN.finditer(data["text"])])
                if self.path == "/save":
                    library.save(*(data[k] or "" for k in ("word", "text", "game", "screenshot", "audio")))
                    return self.answer(True)
                if self.path == "/settings":
                    path = Path(data["path"])
                    if not path.is_absolute() or str(path).startswith("\\\\") or not path.is_file():
                        raise ValueError()
                    latest(path)
                    settings["file"].write_text(str(path), encoding="utf8")
                    settings["gsm"] = path
                    return self.answer(True)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                return self.answer({"error": "请核对数据及 GSM 数据库路径。"}, status=400)
            self.answer({}, status=404)

        def log_message(self, *args):
            pass

    return Handler


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gsm-db", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--standalone", action="store_true")
    parser.add_argument("--launcher-owned", action="store_true")
    args = parser.parse_args()
    root = workspace()
    os.environ.update(environment(root))
    home = root / "data"
    home.mkdir(parents=True, exist_ok=True)
    config = home / "gsm-path.txt"
    gsm_text = config.read_text(encoding="utf8").strip() if config.exists() else ""
    gsm = args.gsm_db or (Path(gsm_text) if gsm_text else home / "gsm-profile" / "gsm.db")
    library = Library(ROOT / "ecdict.db", home / "learning.db", root)
    if root == PROJECT_ROOT:
        import_legacy(library, root / "tests/Narcissu/data/learning.db", root / "backups")
    init_collection(library.db)
    capture = None if args.standalone else WindowsCapture(root)
    games = Games(root, ROOT, standalone=args.standalone)
    with HTTPServer(
        (HOST, 17842 if args.standalone else 17841),
        handler(
            library,
            {
                "gsm": gsm,
                "file": config,
                "root": root,
                "prefs_file": home / "immersive-prefs.json",
                "capture": capture,
                "games": games,
                "standalone": args.standalone,
                "lessons": Lessons(),
                "context": ContextStore(library.db),
                "study": Study(library),
                "models": Models(library.db),
            },
        ),
    ) as server:
        server.service_actions = games.supervise
        if args.standalone:
            games.scan_known()
        elif not args.no_browser:
            edge = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
            if edge.is_file():
                subprocess.Popen(
                    [
                        str(edge),
                        "--user-data-dir=" + str(root / "cache/edge"),
                        "--no-first-run",
                        "--app=http://127.0.0.1:17841/",
                    ],
                    env=environment(root),
                )
            else:
                print("请在 GSM 自定义悬浮页中打开 http://127.0.0.1:17841/")
        try:
            if args.launcher_owned:

                def monitor_launcher():
                    sys.stdin.readline()
                    server.shutdown()

                threading.Thread(target=monitor_launcher, daemon=True).start()
            games.supervise()
            server.serve_forever(poll_interval=0.15 if args.standalone else 0.5)
        finally:
            if capture:
                capture.stop()
            games.close()
