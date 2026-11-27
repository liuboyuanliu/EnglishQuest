"""Register local games and keep V0.2 preferences separate from the legacy learning store."""

import hashlib
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path

from hook_feed import HookFeed
from locations import environment
from pons_reader import PonsEngineReader
from pons_text import PonsText
from seed import find_profile_for_exe
from texthook import DirectFeed, GenericDirectFeed, blocked_by_host, verified_profile
from texthook.windows import processes


def game_id(exe):
    return hashlib.sha256(str(exe.resolve()).casefold().encode()).hexdigest()[:24]


class Games:
    def __init__(self, root, src, standalone=False):
        self.root = root
        self.src = src
        self.db = sqlite3.connect(root / "data/reading.db")
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS game(id TEXT PRIMARY KEY,name TEXT,exe TEXT UNIQUE,
            steam TEXT DEFAULT '',recent REAL DEFAULT 0,seconds REAL DEFAULT 0,scene TEXT DEFAULT '',cover TEXT DEFAULT '')""")
        self.db.execute("CREATE TABLE IF NOT EXISTS trace(game TEXT PRIMARY KEY,path TEXT)")
        self.reader = None
        self.index = None
        self.feed = None
        self.retry_at = 0.0
        self.layer = None
        self.active = None
        self.seed_profile = None
        self.tick = 0
        self.session = ""
        self.started = 0
        self.standalone = standalone
        self.paused = False
        self.status = "等待 Narcissu 启动"
        self.target = None
        self.version_cache = {}
        self.next_scan = 0.0

    def register(self, exe, name="", steam="", cover=""):
        path = Path(exe)
        if (
            not path.is_absolute()
            or str(path).startswith("\\\\")
            or path.suffix.lower() != ".exe"
            or not path.is_file()
        ):
            raise ValueError("请选择本地游戏 exe")
        key = game_id(path)
        with self.db:
            self.db.execute(
                "INSERT INTO game(id,name,exe,steam,cover) VALUES(?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                (key, name or path.stem, str(path.resolve()), steam, cover),
            )
        return key

    def scan(self, folder):
        directory = Path(folder)
        if not directory.is_absolute() or not directory.is_dir() or str(directory).startswith("\\\\"):
            raise ValueError("请选择本地目录")
        steam = directory if directory.name.lower() == "steamapps" else directory / "steamapps"

        def executables(root):
            for subdir, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if d.lower() not in {"_commonredist", "redist", "prerequisites"}]
                for f in files:
                    if f.lower().endswith(".exe") and not re.search(
                        "unins|setup|crash|redist|helper|installer", f, re.IGNORECASE
                    ):
                        yield Path(subdir) / f

        count = 0
        if steam.is_dir():
            libraries = {steam}
            vdf = steam / "libraryfolders.vdf"
            if vdf.is_file():
                libraries.update(
                    Path(p.replace("\\\\", "\\")) / "steamapps"
                    for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf8", errors="replace"))
                )
            for lib in libraries:
                for m in lib.glob("appmanifest_*.acf"):
                    fields = dict(
                        re.findall(
                            r'"(appid|name|installdir)"\s+"([^"]+)"', m.read_text(encoding="utf8", errors="replace")
                        )
                    )
                    if not {"name", "installdir", "appid"} <= fields.keys():
                        continue
                    root = lib / "common" / fields["installdir"]
                    if not root.resolve().is_relative_to((lib / "common").resolve()):
                        continue
                    picks = sorted(executables(root), key=lambda x: (len(x.parts), -x.stat().st_size))
                    if picks:
                        art = steam.parent / "appcache/librarycache"
                        covers = [
                            art / (fields["appid"] + "_library_600x900.jpg"),
                            *list((art / fields["appid"]).glob("**/library_600x900.jpg")),
                        ]
                        self.register(
                            picks[0], fields["name"], fields["appid"], str(next((c for c in covers if c.is_file()), ""))
                        )
                        count += 1
        else:
            for exe in executables(directory):
                self.register(exe)
                count += 1
        return count

    def items(self, library):
        rows = [dict(r) for r in self.db.execute("SELECT * FROM game ORDER BY recent DESC,name")]
        for g in rows:
            g["words"] = library.db.execute(
                "SELECT count(distinct word) FROM example WHERE game IN (?,?,?)",
                (g["name"], g["scene"], "NarcissuQA" if Path(g["exe"]).stem.lower() == "narci2" else g["name"]),
            ).fetchone()[0]
            if self.standalone:
                profile = self.profile(Path(g["exe"]))
                g["version"] = profile.version["key"] if profile else ""
                g["method"] = "LunaHook / PONScripter2" if profile else "未适配"
                g["hook"] = self.status if self.active and self.active["id"] == g["id"] else "未连接"
        return rows

    def attach(self, key, launch=False):
        game = self.db.execute("SELECT * FROM game WHERE id=?", (key,)).fetchone()
        if not game:
            raise ValueError("未知游戏")
        exe = Path(game["exe"])
        if not exe.is_file():
            raise ValueError("游戏文件已移动")
        if self.standalone:
            if not self.profile(exe):
                raise ValueError("此游戏版本尚无经过验证的 Hook 配置")
            if launch and not any(path == exe for _, path in processes({exe.name.casefold()})):
                saves = self.root / "data/narcissu-saves"
                saves.mkdir(parents=True, exist_ok=True)
                subprocess.Popen(
                    [str(exe), "--window", "--save", str(saves)], cwd=exe.parent, env=environment(self.root)
                )
            self.paused = False
            self.next_scan = 0
            return True
        if launch:
            subprocess.Popen([str(exe)], cwd=exe.parent)
        if self.layer and self.layer.poll() is None:
            self.layer.terminate()
            self.layer.wait(4)
        self.active = game
        self.session = ""
        self.tick = 0
        self.seed_profile = find_profile_for_exe(exe)
        self.index = None
        if self.seed_profile and self.seed_profile.engine == "ponscripter":
            script = exe.parent / self.seed_profile.hook_settings.get("scriptFile", "0.utf")
            if script.is_file():
                try:
                    self.index = PonsEngineReader(script)
                except (OSError, UnicodeError):
                    pass
        layer = self.src / "ReadingLayer.exe"
        self.layer = subprocess.Popen(
            [str(layer), str(exe), str(self.root / "data" / ("layout-" + key + ".json")), str(os.getpid()), key],
            env=environment(self.root),
        )
        with self.db:
            self.db.execute("UPDATE game SET recent=? WHERE id=?", (time.time(), key))
        return True

    def line(self, data, gsm):
        if self.active is None or data.get("game") != self.active["id"]:
            return {}
        if self.standalone:
            if self.feed and (live := self.feed.latest):
                if getattr(self.feed, "lifecycle", None) is not None:
                    snap = self.feed.lifecycle.check_stable()
                    if snap is not None and snap.dialogue_id == live.get("dialogue_id"):
                        live = {**live, "lifecycle_state": snap.state}
                position = self.index.exact_location(live["text"]) if self.index else {}
                page_text = live.get("page_text") or getattr(self, "page_map", {}).get(live["text"], live["text"])
                return {
                    **live,
                    **position,
                    "page_text": page_text,
                    "game": self.active["name"],
                    "game_id": self.active["id"],
                }
            return {"text": "", "hook": "waiting", "hook_message": self.status, "game": self.active["name"]}
        now = time.monotonic()
        session = str(data["session"])
        if self.session != session:
            self.session = session
            self.started = time.time() - 1
            self.reader = None
            if self.seed_profile is None:
                self.seed_profile = find_profile_for_exe(self.active["exe"])

            trace = self.db.execute("SELECT path FROM trace WHERE game=?", (self.active["id"],)).fetchone()
            if trace and Path(self.active["exe"]).name.lower() == "narci2.exe" and Path(trace[0]).is_file():
                self.reader = PonsText(self.active["exe"], trace[0])
            if self.feed:
                self.feed.close()
                self.feed = None
            if self.seed_profile and self.seed_profile.engine == "ponscripter":
                reference = []
                if self.index and self.seed_profile.version:
                    for item in self.index.dialogue_index:
                        text = item["text"]
                        reference.append(text)
                        # PONS marks quotes in its script; GSM can expose those literal marks.
                        raw = item["raw"].removeprefix("^").partition("\\")[0]
                        if not any(mark in raw for mark in ("~", "^", "@")):
                            reference.append(raw)
                self.feed = HookFeed(self.active["exe"], self.seed_profile.version.get("key", ""), reference)

        if self.tick and now - self.tick < 3:
            with self.db:
                self.db.execute("UPDATE game SET seconds=seconds+? WHERE id=?", (now - self.tick, self.active["id"]))
        self.tick = now

        # Direct Text Hook Event Stream
        if self.feed and (live := self.feed.latest):
            location = self.index.exact_location(live["text"]) if self.index else {}
            page_text = getattr(self, "page_map", {}).get(live["text"], live["text"])
            return {
                **live,
                **location,
                "page_text": page_text,
                "game": self.active["name"],
                "game_id": self.active["id"],
            }

        if (
            Path(self.active["exe"]).name.casefold() == "narci2.exe"
            or self.seed_profile
            and not self.seed_profile.ocr_allowed
        ):
            connected = self.feed and self.feed.connected
            return {
                "status": "waiting_dialogue" if connected else "hook_disconnected",
                "text": "",
                "hook": "waiting" if connected else "disconnected",
                "game": self.active["name"],
            }

        if self.reader:
            line = self.reader.current(self.active["name"])
            if line:
                return line

        if gsm.is_file():
            from contextlib import closing

            with closing(sqlite3.connect(gsm.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
                row = db.execute(
                    "SELECT id,line_text,game_name,screenshot_path,audio_path FROM game_lines WHERE game_name IN (?,?,?) AND timestamp>=? ORDER BY timestamp DESC LIMIT 1",
                    (
                        self.active["name"],
                        self.active["scene"],
                        "NarcissuQA" if Path(self.active["exe"]).stem.lower() == "narci2" else self.active["name"],
                        self.started,
                    ),
                ).fetchone()
            if row:
                return dict(zip(("id", "text", "game", "screenshot", "audio"), row))
        return {}

    def supervise(self):
        if self.standalone:
            self.supervise_direct()
            return
        if (
            self.active is not None
            and self.layer
            and self.layer.poll() is not None
            and time.monotonic() >= self.retry_at
        ):
            self.retry_at = time.monotonic() + 10
            try:
                self.attach(self.active["id"])
            except (OSError, ValueError):
                pass

    def profile(self, exe):
        try:
            st = exe.stat()
            key = (exe, st.st_size, st.st_mtime_ns)
            if key not in self.version_cache:
                self.version_cache[key] = verified_profile(exe)
            return self.version_cache[key]
        except (OSError, ValueError):
            return None

    def scan_known(self):
        import winreg

        roots = {Path("F:/Steam"), Path("E:/steam"), Path("C:/Program Files (x86)/Steam")}
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as registry:
                roots.add(Path(winreg.QueryValueEx(registry, "SteamPath")[0]))
        except OSError:
            pass
        libraries = {base / "steamapps" for base in roots}
        for base in roots:
            try:
                vdf = (base / "steamapps/libraryfolders.vdf").read_text(encoding="utf8")
            except OSError:
                continue
            libraries.update(
                Path(p.replace("\\\\", "\\")) / "steamapps" for p in re.findall(r'"path"\s+"([^"]+)"', vdf)
            )
        count = 0
        for directory in libraries:
            exe = directory / "common/narcissu2/narci2.exe"
            if exe.is_file():
                art = directory.parent / "appcache/librarycache"
                covers = [art / "264380_library_600x900.jpg", *list((art / "264380").glob("**/library_600x900.jpg"))]
                self.register(exe, "Narcissu Side 2nd", "264380", str(next((p for p in covers if p.is_file()), "")))
                count += 1
        return count

    def reset_direct(self):
        if self.feed:
            self.feed.close()
            self.feed = None
        if self.layer:
            if self.layer.poll() is None:
                self.layer.terminate()
                self.layer.wait(3)
            self.layer = None
        self.active = self.target = None

    def direct_control(self, paused):
        self.paused = paused
        self.reset_direct()
        self.next_scan = 0
        self.status = "Hook 已停止" if paused else "正在重新连接"
        return {"status": self.status}

    def supervise_direct(self):
        if self.paused or time.monotonic() < self.next_scan:
            return
        self.next_scan = time.monotonic() + 0.5
        try:
            supported_exes = {"narci2.exe", "higurashiep05.exe", "ragingloop.exe"}
            targets = processes(supported_exes)
            if not targets:
                self.reset_direct()
                self.status = "等待已适配游戏启动（Narcissu / Higurashi Ep.5 / Raging Loop）"
                return
            # Prefer Narcissu if running, otherwise pick the first active supported Unity/Mono title
            narci = [t for t in targets if t[1] and t[1].name.casefold() == "narci2.exe"]
            chosen = narci[0] if len(narci) == 1 else targets[0]
            if not chosen[1]:
                self.reset_direct()
                self.status = "无法确认游戏可执行文件路径"
                return
            pid, exe = chosen
            exe_name = exe.name.casefold()
            if self.target != (pid, exe):
                self.reset_direct()
            if self.feed and self.feed.proc.poll() is not None:
                reason = self.feed.error or f"LunaHost 退出码 {self.feed.proc.returncode}"
                self.reset_direct()
                self.status = reason + "，正在重试"
                self.next_scan = time.monotonic() + 2
                return
            if not self.feed:
                if blocked_by_host():
                    self.status = "检测到其他 LunaHost 会话，请先关闭"
                    return
                if exe_name == "narci2.exe":
                    profile = verified_profile(exe)
                    if not profile:
                        self.status = "Narcissu EXE 指纹不匹配，无法附加"
                        return
                    index = PonsEngineReader(exe.parent / profile.hook_settings["scriptFile"])
                    self.index = index
                    # The script validates boundaries only. The feed emits only observed characters.
                    reference = []
                    self.page_map = {}
                    for item in index.dialogue_index:
                        text = item["text"]
                        if text.startswith("**%.") or "*ns" in text:
                            continue
                        if "^@^" in text:
                            parts = [p for p in text.split("^@^") if p]
                            acc = ""
                            for p in parts:
                                acc += p
                                reference.append(p)
                                self.page_map[p] = acc
                                ps = p.strip()
                                if ps:
                                    reference.append(ps)
                                    self.page_map[ps] = acc
                        else:
                            reference.append(text)
                        raw = item["raw"].removeprefix("^").partition("\\")[0]
                        if not any(mark in raw for mark in ("~", "^", "@")) and not raw.startswith("**%."):
                            reference.append(raw)
                    key = self.register(exe, "Narcissu Side 2nd")
                    self.active = self.db.execute("SELECT * FROM game WHERE id=?", (key,)).fetchone()
                    self.feed = DirectFeed(self.root, self.src, pid, profile, reference, page_map=self.page_map)
                else:
                    # Tier-B Unity/Mono adapters (Higurashi Ep.5 / Raging Loop) using verified LunaHostCLI32
                    from adapters.higurashi import HigurashiEp05Adapter
                    from adapters.raging_loop import RagingLoopAdapter

                    self.index = None
                    self.page_map = {}
                    if exe_name == "higurashiep05.exe":
                        adapter = HigurashiEp05Adapter()
                        refs = adapter.load_reference_lines(exe.parent)
                        title = "Higurashi When They Cry Hou - Ch.5 Meakashi"
                    else:
                        adapter = RagingLoopAdapter()
                        refs = []
                        title = "Raging Loop"
                    key = self.register(exe, title)
                    self.active = self.db.execute("SELECT * FROM game WHERE id=?", (key,)).fetchone()
                    self.feed = GenericDirectFeed(
                        self.root,
                        self.src,
                        pid,
                        adapter.adapter_id,
                        bits=32,
                        reference=refs,
                    )
                self.target = (pid, exe)
                with self.db:
                    self.db.execute("UPDATE game SET recent=? WHERE id=?", (time.time(), key))
            if not self.layer or self.layer.poll() is not None:
                key = self.active["id"]
                self.layer = subprocess.Popen(
                    [
                        str(self.src / "ReadingLayer.exe"),
                        str(exe),
                        str(self.root / "data" / f"layout-{key}.json"),
                        str(os.getpid()),
                        key,
                        "http://127.0.0.1:17842",
                        str(pid),
                    ],
                    env=environment(self.root),
                )
            self.feed.enable_streams()
            if self.feed.connected:
                self.status = f"LunaHook 已收到实时对白 · {self.active['name']} · PID {pid}"
            elif self.feed.error:
                self.status = self.feed.error
            elif time.monotonic() - self.feed.started > 20:
                self.status = f"PID {pid} 尚未收到完整对白，请确认已进入剧情界面"
            else:
                self.status = f"等待已验证的 LunaHook 对白 · {self.active['name']} · PID {pid}"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.reset_direct()
            self.status = f"Hook 失败：{exc}"
            self.next_scan = time.monotonic() + 5

    def close(self):
        if self.feed:
            self.feed.close()
        if self.layer and self.layer.poll() is None:
            self.layer.terminate()
        self.db.close()
