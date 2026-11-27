"""Standalone LunaHost transport for the EnglishQuest reading feed."""

import json
import re
import struct
import subprocess
import threading
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from dialogue_assembly import DialogueAssembler, decode_ligatures, strip_control_codes
from dialogue_lifecycle import DialogueLifecycleManager
from locations import ROOT, environment
from seed import file_sha256, find_profile_for_exe

from .windows import processes

FRAME = re.compile(r"^\[#([0-9a-fA-F]+)\|([^\]]+)\] (.*)$")
HOSTS = {"lunahostcli32.exe", "lunahostcli64.exe", "lunahost32.exe", "lunahost64.exe"}


def verified_profile(exe):
    profile = find_profile_for_exe(exe)
    if not profile or not profile.version:
        return None
    version = profile.version
    fingerprint = file_sha256(exe)
    if (
        version.get("key") != fingerprint
        or version.get("prints", {}).get("exe") != fingerprint
        or version.get("exe", "").casefold() != Path(exe).name.casefold()
        or not version.get("settings", {}).get("hook", {}).get("lunaStream")
    ):
        return None
    with Path(exe).open("rb") as image:
        if image.read(2) != b"MZ":
            return None
        image.seek(60)
        position = image.read(4)
        if len(position) != 4:
            return None
        image.seek(struct.unpack("<I", position)[0])
        header = image.read(6)
        if len(header) != 6:
            return None
        signature, machine = struct.unpack("<4sH", header)
    arch = {0x14C: "x86", 0x8664: "x64"}.get(machine)
    if signature == b"PE\0\0" and arch and arch == version["prints"].get("pe_architecture"):
        return profile
    return None


class CallbackStream:
    def __init__(self, pid, stream, version, reference, record, lifecycle=None):
        self.pid = pid
        self.stream = stream
        self.version = version
        self.record = record
        self.assembler = DialogueAssembler(reference, gap_ms=3500)
        self.lifecycle = lifecycle
        self.session = uuid.uuid4().hex
        self.count = 0
        self.previous = None
        self.page_advanced = False

    def push(self, wire):
        message = wire.decode("utf-16-le").lstrip("\ufeff").rstrip("\r\n")
        match = FRAME.fullmatch(message)
        if not match:
            if message:
                self.record({"stage": "host", "pid": self.pid, "message": message})
            return None
        context = match[2].split(":")
        if len(context) < 7:
            return None
        _, pid, address, ctx, ctx2, name, *_ = context
        selected = (
            int(pid, 16) == self.pid
            and name == self.stream["name"]
            and int(ctx, 16) == int(self.stream["ctx"], 16)
            and int(ctx2, 16) == int(self.stream["ctx2"], 16)
        )
        raw = match[3]
        entry = {
            "stage": "callback",
            "capture_point": "luna_host_cli_stdout_bytes",
            "capture_point_label": "CLI 输出字节",
            "upstream_missing_char_status": "undetermined",
            "pid": self.pid,
            "wire_pid": pid,
            "address": address,
            "stream": f"{name} ({ctx}:{ctx2})",
            "selected": selected,
            "wire_hex": wire.hex(),
            "decoded": raw,
            "codepoints": [f"U+{ord(char):04X}" for char in raw],
        }
        result = None
        self.page_advanced = False
        if selected:
            captured_at = datetime.now(UTC).isoformat()
            normalized = decode_ligatures(strip_control_codes(raw))
            if self.previous == normalized:
                entry["duplicate"] = True
            else:
                assembly = self.assembler.push(
                    normalized, (self.pid, address, ctx, ctx2), time.monotonic(), captured_at
                )
                entry.update(normalized=normalized, complete=assembly.text if assembly else None)
                self.previous = normalized
                if assembly:
                    self.count += 1
                    result = {
                        "id": f"luna-{self.session}-{self.count}",
                        "text": assembly.text,
                        "raw_text": raw,
                        "hook_event": "luna_callback",
                        "source": f"LunaHook / {entry['stream']}",
                        "pid": self.pid,
                        "version": self.version,
                        "captured_at": assembly.first_at,
                    }
                    if self.lifecycle is not None:
                        snap = self.lifecycle.push_hook_text(
                            raw,
                            visible_text=assembly.text,
                            is_complete=True,
                            source=result["source"],
                            hook_event="luna_callback",
                        )
                        if snap is not None:
                            result.update(
                                {
                                    "dialogue_id": snap.dialogue_id,
                                    "revision": snap.revision,
                                    "lifecycle_state": snap.state,
                                    "visible_text": snap.visible_text,
                                    "page_text": snap.page_text,
                                    "displayed_chars": snap.displayed_chars,
                                    "is_complete": snap.is_complete,
                                }
                            )
                    entry["id"] = result["id"]
                elif self.lifecycle is not None and normalized.strip():
                    pending_vis = self.assembler.pending or normalized
                    snap = self.lifecycle.push_hook_text(
                        raw,
                        visible_text=pending_vis,
                        source=f"LunaHook / {entry['stream']}",
                        hook_event="luna_callback",
                    )
                    if snap is not None:
                        self.count += 1
                        result = {
                            "id": f"luna-{self.session}-{self.count}",
                            "text": snap.complete_text or snap.visible_text,
                            "raw_text": raw,
                            "hook_event": "luna_callback",
                            "source": f"LunaHook / {entry['stream']}",
                            "pid": self.pid,
                            "version": self.version,
                            "captured_at": captured_at,
                            "dialogue_id": snap.dialogue_id,
                            "revision": snap.revision,
                            "lifecycle_state": snap.state,
                            "visible_text": snap.visible_text,
                            "page_text": snap.page_text,
                            "displayed_chars": snap.displayed_chars,
                            "is_complete": snap.is_complete,
                        }
                        entry["id"] = result["id"]
                        entry["lifecycle_state"] = snap.state
                else:
                    # Selected game dialogue stream emitted new text that is not yet complete;
                    # signal DirectFeed to clear any stale previous-page line immediately.
                    self.page_advanced = True
        self.record(entry)
        return result


def local_components(package, bits, root=ROOT):
    package = Path(package)
    manifest = package / "LunaHook-manifest.json"
    if not manifest.is_file():
        manifest = package.parent / "texthook_manifest.json"
    wanted = (f"LunaHostCLI{bits}.exe", f"LunaHook{bits}.dll", f"LunaHost{bits}.dll")
    if not manifest.is_file():
        raise FileNotFoundError(
            f"缺少 LunaHook 校验清单（LunaHook-manifest.json）。请重新运行 EnglishQuest 安装包修复安装目录：{package}"
        )
    rows = json.loads(manifest.read_text(encoding="utf-8"))["files"]
    expected = {
        Path(row["path"]).name: row["sha256"]
        for row in rows
        if row["path"].startswith("luna_builds/") and Path(row["path"]).name in wanted
    }
    candidates = [
        package / "components/lunahook/luna_builds",
        package / "luna_builds",
        Path(root) / "components/lunahook/luna_builds",
    ]
    if expected.keys() != set(wanted):
        raise FileNotFoundError(f"LunaHook 校验清单缺少 {bits} 位组件记录，请重新安装 EnglishQuest。")
    for directory in candidates:
        if all((directory / name).is_file() and file_sha256(directory / name) == expected[name] for name in wanted):
            return directory
    primary = candidates[-1]
    missing = [
        name for name in wanted if not (primary / name).is_file() or file_sha256(primary / name) != expected[name]
    ]
    raise FileNotFoundError(
        f"缺少已校验的 LunaHook {bits} 位组件（{', '.join(missing)}）。"
        f"请重新运行 EnglishQuest 安装包修复，或将已校验的组件放入 {primary} 或 {candidates[0]}。"
    )


class DirectFeed:
    def __init__(self, root, components, pid, profile, reference, page_map=None):
        self.root = root
        self.pid = pid
        self.connected = False
        self.latest = None
        self.error = ""
        self.recent = deque(maxlen=64)
        self.started = time.monotonic()
        self.closed = threading.Event()
        self.log = root / "logs/standalone-lunahook.jsonl"
        self.log.parent.mkdir(parents=True, exist_ok=True)
        if self.log.exists() and self.log.stat().st_size > 16 * 1024 * 1024:
            self.log.replace(self.log.with_suffix(".previous.jsonl"))
        bits = {"x86": 32, "x64": 64}[profile.version["prints"]["pe_architecture"]]
        components = local_components(components, bits)
        cli = components / f"LunaHostCLI{bits}.exe"
        if not all(
            path.is_file() for path in (cli, components / f"LunaHook{bits}.dll", components / f"LunaHost{bits}.dll")
        ):
            raise FileNotFoundError(f"LunaHook {bits} 位组件缺失")
        self.lifecycle = DialogueLifecycleManager(reference, page_map=page_map, diag_root=root)
        self.stream = CallbackStream(
            pid,
            profile.hook_settings["lunaStream"],
            profile.version["key"],
            reference,
            self.record,
            lifecycle=self.lifecycle,
        )
        self.proc = subprocess.Popen(
            [str(cli)],
            cwd=components,
            env=environment(root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.thread = threading.Thread(target=self.receive, daemon=True)
        self.thread.start()
        try:
            self.send(f"attach -P{pid}")
        except OSError:
            self.close()
            raise

    def record(self, event):
        event = {"time": datetime.now(UTC).isoformat(), "host_pid": self.proc.pid, **event}
        self.recent.append(event)
        try:
            with self.log.open("a", encoding="utf8") as log:
                log.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def send(self, command):
        self.proc.stdin.write((command + "\n").encode("utf-16-le"))
        self.proc.stdin.flush()

    def receive(self):
        pending = bytearray()
        try:
            while chunk := self.proc.stdout.read1(8192):
                pending.extend(chunk)
                while (end := pending.find(b"\x0a\x00")) >= 0:
                    while end >= 0 and end % 2:
                        end = pending.find(b"\x0a\x00", end + 1)
                    if end < 0:
                        break
                    wire = bytes(pending[: end + 2])
                    del pending[: end + 2]
                    try:
                        event = self.stream.push(wire)
                    except (ValueError, UnicodeError) as exc:
                        self.record(
                            {"stage": "decode_error", "pid": self.pid, "wire_hex": wire.hex(), "error": str(exc)}
                        )
                        continue
                    if event and not self.closed.is_set():
                        self.connected = True
                        self.latest = event
                    elif self.stream.page_advanced and not self.closed.is_set():
                        self.latest = None
                if len(pending) > 1024 * 1024:
                    raise ValueError("LunaHost CLI 输出缺少事件边界")
        except (OSError, ValueError) as exc:
            self.error = str(exc)
        finally:
            self.connected = False
            self.latest = None

    def enable_streams(self):
        if not getattr(self, "enabled", False) and time.monotonic() - self.started >= 1:
            self.enabled = True
            self.send("showall")

    def close(self):
        self.closed.set()
        if self.proc.poll() is None:
            try:
                self.send(f"detach -P{self.pid}")
                self.proc.stdin.close()
                self.proc.wait(timeout=0.6)
            except (OSError, subprocess.TimeoutExpired):
                if self.proc.poll() is None:
                    self.proc.terminate()
                    self.proc.wait(timeout=3)
        self.thread.join(timeout=2)
        self.proc.stdin.close()
        self.proc.stdout.close()


_NOISE_STREAM_RE = re.compile(
    r"^(?:Assets/|Scripts/|UnityEngine\.|System\.|Mono\.|http://|https://|[A-Z]:\\|"
    r"[0-9.,:%/+\-\s]+$|[A-Za-z0-9_./\\-]{2,}\.(?:dll|exe|txt|png|jpg|ogg|wav|mp4|assets|unity3d)$)",
    re.IGNORECASE,
)
_JA_CHAR_RE = re.compile(r"[ぁ-ゖァ-ヺ一-鿿]")
_EN_SENT_RE = re.compile(r"[A-Za-z]{2,}\s+[A-Za-z]{2,}")


class AutoSelectCallbackStream:
    """Unity/Mono & multi-game LunaHook callback filter that auto-locks onto dialogue text streams."""

    def __init__(self, pid: int, version: str, reference: list[str] | None, record, lifecycle=None):
        self.pid = pid
        self.version = version
        self.record = record
        self.lifecycle = lifecycle
        self.session = uuid.uuid4().hex
        self.count = 0
        self.previous = None
        self.page_advanced = False
        self._locked_stream: tuple[str, str, str] | None = None
        self._ref_set = {r.strip() for r in (reference or []) if r and r.strip()}
        self._stream_scores: dict[tuple[str, str, str], int] = {}

    @staticmethod
    def _clean_text(raw: str) -> str:
        s = strip_control_codes(raw or "")
        s = re.sub(r"</?(?:color|size|b|i)(?:=[^>]*)?>", "", s)
        return s.strip().lstrip("\u3000")

    def _looks_like_dialogue(self, text: str) -> tuple[bool, int]:
        if not text or len(text) < 2 or len(text) > 500:
            return False, 0
        if _NOISE_STREAM_RE.match(text):
            return False, 0
        if text in self._ref_set:
            return True, 10
        if self._ref_set and any(text in r or r in text for r in list(self._ref_set)[:2000] if len(r) >= 4):
            return True, 6
        if _JA_CHAR_RE.search(text) and len(text) >= 3:
            # Exclude pure menu/system labels like "セーブ" "ロード" "コンフィグ"
            if len(text) <= 5 and not any(p in text for p in ("。", "、", "？", "?", "！", "!", "…", "「", "」")):
                return False, 0
            return True, 3
        if _EN_SENT_RE.search(text) and len(text) >= 8:
            return True, 2
        return False, 0

    def push(self, wire: bytes):
        message = wire.decode("utf-16-le").lstrip("\ufeff").rstrip("\r\n")
        match = FRAME.fullmatch(message)
        if not match:
            if message:
                self.record({"stage": "host", "pid": self.pid, "message": message})
            return None
        context = match[2].split(":")
        if len(context) < 7:
            return None
        _, pid_hex, _address, ctx, ctx2, name, *_ = context
        if int(pid_hex, 16) != self.pid:
            return None
        raw = match[3]
        cleaned = self._clean_text(raw)
        stream_key = (name, ctx, ctx2)
        ok, score = self._looks_like_dialogue(cleaned)
        selected = False
        if self._locked_stream is not None:
            selected = (stream_key == self._locked_stream) and ok
        elif ok:
            self._stream_scores[stream_key] = self._stream_scores.get(stream_key, 0) + score
            if self._stream_scores[stream_key] >= 6 or score >= 3:
                if score >= 6 or self._stream_scores[stream_key] >= 9:
                    self._locked_stream = stream_key
                selected = True

        entry = {
            "stage": "callback",
            "capture_point": "luna_host_cli_stdout_bytes",
            "pid": self.pid,
            "stream": f"{name} ({ctx}:{ctx2})",
            "selected": selected,
            "decoded": cleaned[:200],
        }
        result = None
        self.page_advanced = False
        if selected and cleaned and cleaned != self.previous:
            self.previous = cleaned
            self.count += 1
            captured_at = datetime.now(UTC).isoformat()
            result = {
                "id": f"luna-auto-{self.session}-{self.count}",
                "text": cleaned,
                "raw_text": raw,
                "hook_event": "luna_callback",
                "source": f"LunaHook / {entry['stream']}",
                "pid": self.pid,
                "version": self.version,
                "captured_at": captured_at,
                "is_complete": True,
                "lifecycle_state": "Stable",
                "visible_text": cleaned,
                "page_text": cleaned,
            }
            if self.lifecycle is not None:
                snap = self.lifecycle.push_hook_text(
                    raw,
                    visible_text=cleaned,
                    is_complete=True,
                    source=result["source"],
                    hook_event="luna_callback",
                )
                if snap is not None:
                    result.update(
                        {
                            "dialogue_id": snap.dialogue_id,
                            "revision": snap.revision,
                            "lifecycle_state": snap.state,
                            "visible_text": snap.visible_text,
                            "page_text": snap.page_text,
                            "displayed_chars": snap.displayed_chars,
                            "is_complete": snap.is_complete,
                        }
                    )
            entry["id"] = result["id"]
        self.record(entry)
        return result


class GenericDirectFeed(DirectFeed):
    """LunaHostCLI transport for Unity/Mono and multi-game adapters (Higurashi Ep.5, Raging Loop)."""

    def __init__(self, root, components, pid: int, adapter_id: str, bits: int = 32, reference: list[str] | None = None):
        self.root = root
        self.pid = pid
        self.connected = False
        self.latest = None
        self.error = ""
        self.recent = deque(maxlen=64)
        self.started = time.monotonic()
        self.closed = threading.Event()
        self.log = root / "logs/standalone-lunahook.jsonl"
        self.log.parent.mkdir(parents=True, exist_ok=True)
        comp_dir = local_components(components, bits)
        cli = comp_dir / f"LunaHostCLI{bits}.exe"
        if not all(
            path.is_file() for path in (cli, comp_dir / f"LunaHook{bits}.dll", comp_dir / f"LunaHost{bits}.dll")
        ):
            raise FileNotFoundError(f"LunaHook {bits} 位组件缺失")
        self.lifecycle = DialogueLifecycleManager(reference or [], diag_root=root)
        self.stream = AutoSelectCallbackStream(pid, adapter_id, reference or [], self.record, lifecycle=self.lifecycle)
        self.proc = subprocess.Popen(
            [str(cli)],
            cwd=comp_dir,
            env=environment(root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.thread = threading.Thread(target=self.receive, daemon=True)
        self.thread.start()
        try:
            self.send(f"attach -P{pid}")
        except OSError:
            self.close()
            raise


def blocked_by_host(own_pid=None):
    return any(pid != own_pid for pid, _ in processes(HOSTS))
