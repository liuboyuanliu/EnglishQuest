"""Start an installed GSM in a dedicated EnglishQuest profile."""

import json
import subprocess
import sys
from pathlib import Path

from locations import environment, workspace


def connect_directory(location, target):
    """Link fresh upstream directories; preserve pre-existing profile contents."""
    if location.exists():
        return
    target.mkdir(parents=True, exist_ok=True)
    location.parent.mkdir(parents=True, exist_ok=True)
    import _winapi

    try:
        _winapi.CreateJunction(str(target), str(location))
    except FileExistsError:
        if not location.is_dir():
            raise


def prepare(home):
    profile = home / "data" / "gsm-profile"
    for folder in ("recordings", "logs", "temp"):
        connect_directory(profile / folder, home / folder)
    connect_directory(home / "cache/home/.config/screen_ai", home / "models/screen_ai")
    defaults = {
        "electron/config.json": {
            "autoUpdateTexthook": False,
            "OCR": {
                "language": "en",
                "advancedMode": False,
                "useOnlineOcr": False,
                "scanRate": 0.5,
                "scanRate_basic": 0.5,
                "areaSelectOcrHotkey": "Ctrl+Shift+O",
                "ocr1": "screenai",
                "ocr2": "screenai",
            },
        },
        "gsm_overlay/settings.json": {
            "customPageEnabled": True,
            "customPageUrl": "http://127.0.0.1:17841/",
            "customPageHotkey": "Alt+Shift+U",
        },
    }
    for filename, contents in defaults.items():
        path = profile / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf8") as f:
                json.dump(contents, f, indent=2)
        except FileExistsError:
            pass
    data = home / "data"
    data.mkdir(exist_ok=True)
    (data / "gsm-path.txt").write_text(str(profile / "gsm.db"), encoding="utf8")
    return profile


if __name__ == "__main__":
    exe = Path(sys.argv[1]).resolve(strict=True)
    home = workspace()
    subprocess.Popen(
        [str(exe), "--user-data-dir=" + str(home / "cache/electron"), "-profile", str(prepare(home))],
        cwd=exe.parent,
        env=environment(home),
    )
