"""Initialize the Narcissu window-capture source in the dedicated EnglishQuest OBS profile."""

import base64
import io
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np
import obsws_python as obs
from PIL import Image


def subtitle_band(image):
    # Narcissu letterboxes the illustrations. Detect the final dark panel and its English text.
    a = np.asarray(image.convert("L"))
    h, w = a.shape
    dark = np.mean(a < 55, axis=1)
    ink = np.sum(a > 155, axis=1)
    rows = np.where(
        (np.arange(h) > h * 0.33) & (np.arange(h) < h * 0.93) & (dark > 0.70) & (ink > w * 0.006) & (ink < w * 0.40)
    )[0]
    if not len(rows):
        raise ValueError("请在屏幕出现英文对白后重试")
    groups = np.split(rows, np.where(np.diff(rows) > 4)[0] + 1)
    groups = [g for g in groups if len(g) >= 5]
    if not groups:
        raise ValueError("未检测到英文字幕行")
    k = len(groups) - 1
    while k > 0 and groups[k][0] - groups[k - 1][-1] < max(26, h * 0.045):
        k -= 1
    y = max(0, int(groups[k][0]) - round(h * 0.015))
    while y > int(h * 0.48) and dark[y - 1] > 0.65:
        y -= 1
    return [0, y / h, 1, min(1 - y / h, 0.24)]


def configure(profile):
    settings = json.loads(
        (profile / "obs-studio/config/obs-studio/plugin_config/obs-websocket/config.json").read_text(
            encoding="utf-8-sig"
        )
    )
    client = obs.ReqClient(
        host="127.0.0.1", port=settings["server_port"], password=settings.get("server_password", ""), timeout=5
    )
    scene = "NarcissuQA"
    source = "NarcissuQAWindow"
    if scene not in [v["sceneName"] for v in client.get_scene_list().scenes]:
        client.create_scene(scene)
    if source not in [v["inputName"] for v in client.get_input_list().inputs]:
        client.create_input(scene, source, "window_capture", {}, True)
    windows = client.get_input_properties_list_property_items(source, "window").property_items
    matches = [v for v in windows if v["itemValue"].lower().endswith(":narci2.exe")]
    if len(matches) != 1:
        raise ValueError("需要唯一的 narci2.exe 游戏窗口")
    client.set_input_settings(
        source,
        {"window": matches[0]["itemValue"], "method": 2, "capture_audio": True, "client_area": True, "cursor": False},
        True,
    )
    client.set_current_program_scene(scene)
    time.sleep(1.5)
    for attempt in range(15):
        raw = client.get_source_screenshot(source, "png", None, None, -1).image_data
        im = Image.open(io.BytesIO(base64.b64decode(raw.partition(",")[2])))
        try:
            rect = subtitle_band(im)
            break
        except ValueError:
            if attempt == 14:
                raise
            time.sleep(0.4)
    dest = profile / "ocr_config" / (scene + ".json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        from locations import workspace

        backup_dir = workspace() / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / ("Narcissu-region-" + str(time.time_ns()) + ".json")
        backup.write_bytes(dest.read_bytes())
    payload = {
        "scene": scene,
        "language": "en",
        "window": None,
        "coordinate_system": "percentage",
        "rectangles": [{"monitor": {"index": 0}, "coordinates": rect, "is_excluded": False}],
    }
    pending = dest.with_suffix(".tmp")
    pending.write_text(json.dumps(payload), encoding="utf8")
    os.replace(pending, dest)
    return {"window": matches[0]["itemValue"], "size": im.size, "roi": rect}


class FullscreenReader:
    def __init__(self):
        self.engine = None
        self.previous = None
        self.candidate = ""
        self.changed = 0.0
        self.published = False

    def read(self, client):
        from GameSentenceMiner.owocr.owocr.ocr import ScreenAIOCR

        data = client.get_source_screenshot("NarcissuQAWindow", "png", None, None, -1).image_data
        image = Image.open(io.BytesIO(base64.b64decode(data.partition(",")[2])))
        try:
            _, y, _, height = subtitle_band(image)
        except ValueError:
            self.previous = None
            return None
        area = image.crop((0, int(y * image.height), image.width, int((y + height) * image.height)))
        signature = area.convert("L").resize((256, 64)).tobytes()
        if signature != self.previous:
            if self.engine is None:
                self.engine = ScreenAIOCR(lang="en")
            if not self.engine.available:
                raise RuntimeError("全屏识别需要 GSM ScreenAI")
            recognized, text, *_ = self.engine(area, language="en")
            self.previous = signature
            text = re.sub(r"\s*[|▏▸►▾]$", "", text.strip()) if recognized else ""
            if text != self.candidate:
                self.candidate = text
                self.changed = time.monotonic()
                self.published = False
        if not self.candidate or self.published or time.monotonic() - self.changed < 0.6:
            return None
        text = self.candidate
        self.published = True
        stamp = time.time()
        return (f"fullscreen-{time.time_ns()}", text, "NarcissuQA", "", stamp), data


def follow(profile, root, output, parent, interval):
    import sqlite3
    import subprocess
    from contextlib import closing

    import psutil
    import win32api
    import win32gui
    import win32process

    configure(profile)
    windows = []

    def find_window(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        try:
            if psutil.Process(pid).name().lower() == "narci2.exe":
                windows.append(hwnd)
        except psutil.Error:
            pass

    win32gui.EnumWindows(find_window, None)
    if len(windows) != 1:
        raise RuntimeError("无法唯一定位 Narcissu 窗口")
    hwnd = windows[0]
    clientsettings = json.loads(
        (profile / "obs-studio/config/obs-studio/plugin_config/obs-websocket/config.json").read_text(
            encoding="utf-8-sig"
        )
    )
    c = obs.ReqClient(
        host="127.0.0.1",
        port=clientsettings["server_port"],
        password=clientsettings.get("server_password", ""),
        timeout=4,
    )
    card = Path(__file__).with_name("GameCard.exe")
    if card.is_file():
        subprocess.Popen([str(card), str(hwnd), str(output), str(os.getpid())])
    last = None
    last_text = None
    fullscreen_reader = None
    started = time.time() - 1
    with closing(sqlite3.connect((profile / "gsm.db").as_uri() + "?mode=ro", uri=True, timeout=0.4)) as db:
        while psutil.pid_exists(parent) and win32gui.IsWindow(hwnd):
            time.sleep(interval)
            if win32gui.IsIconic(hwnd):
                continue
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Monitor"]
            fullscreen = left <= monitor[0] and top <= monitor[1] and right >= monitor[2] and bottom >= monitor[3]
            data = None
            if fullscreen:
                if fullscreen_reader is None:
                    fullscreen_reader = FullscreenReader()
                result = fullscreen_reader.read(c)
                if result is None:
                    continue
                row, data = result
            else:
                if fullscreen_reader is not None:
                    started = time.time()
                    fullscreen_reader = None
                row = db.execute(
                    "SELECT id,line_text,game_name,audio_path,timestamp FROM game_lines WHERE game_name=? AND timestamp>=? ORDER BY timestamp DESC LIMIT 1",
                    ("NarcissuQA", started),
                ).fetchone()
                if not row or row[0] == last or time.time() - row[4] < 0.55:
                    continue
            # A blinking advance marker is sometimes read as a vertical bar after punctuation.
            text = re.sub(r"""(?<=[.!?…"”'])\s*[|▏▸►▾]$""", "", row[1].strip())
            normalized = " ".join(text.split())
            if not normalized or normalized == last_text:
                last = row[0]
                continue
            if data is None:
                data = c.get_source_screenshot("NarcissuQAWindow", "png", None, None, -1).image_data
            folder = root / "screenshots" / "Narcissu"
            folder.mkdir(parents=True, exist_ok=True)
            shot = folder / (str(time.time_ns()) + ".png")
            shot.write_bytes(base64.b64decode(data.partition(",")[2]))
            payload = {
                "id": row[0],
                "text": text,
                "game": row[2],
                "audio": row[3] or "",
                "screenshot": str(shot),
                "timestamp": row[4],
            }
            pending = output.with_suffix(".tmp")
            pending.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf8")
            os.replace(pending, output)
            last = row[0]
            last_text = normalized


if __name__ == "__main__":
    from locations import workspace

    if len(sys.argv) == 5:
        follow(Path(sys.argv[1]), workspace(), Path(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]))
    else:
        print(json.dumps(configure(workspace() / "data/gsm-profile"), ensure_ascii=False))
