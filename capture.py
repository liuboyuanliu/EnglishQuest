"""Lifecycle of the optional local Windows OCR worker."""

import json
import math
import os
import subprocess
import uuid
from pathlib import Path

from locations import environment


class WindowsCapture:
    def __init__(self, root):
        self.root = root
        self.process = None
        self.output = None
        self.log = root / "logs" / "windows-ocr.log"

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)
        self.process = None

    def start(self, interval):
        if not math.isfinite(interval) or not 0.25 <= interval <= 10:
            raise ValueError("识别间隔必须在 0.25 至 10 秒之间")
        self.stop()
        session = "capture-" + uuid.uuid4().hex
        self.output = self.root / "data" / (session + ".json")
        self.log.parent.mkdir(parents=True, exist_ok=True)
        script = Path(__file__).with_name("Windows-OCR.ps1")
        with self.log.open("ab") as log:
            self.process = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-STA",
                    "-File",
                    str(script),
                    "-Interval",
                    str(interval),
                    "-Session",
                    session,
                    "-Owner",
                    str(os.getpid()),
                ],
                env=environment(self.root),
                stdout=log,
                stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        return True

    def start_narcissu(self, interval, diagnostic=False):
        if not math.isfinite(interval) or not 0.25 <= interval <= 10:
            raise ValueError("识别间隔超出范围")
        self.stop()
        self.output = self.root / "data" / ("narcissu-" + uuid.uuid4().hex + ".json")
        if not diagnostic:
            # V0.2.2 Policy: Narcissu default-disables main dialogue OCR; text comes from Direct Hook / Engine Reader
            self.output.write_text(
                json.dumps(
                    {
                        "status": "hook_active",
                        "game": "Narcissu Side 2nd",
                        "mode": "direct_hook",
                        "ocr": "disabled",
                        "message": "Narcissu 默认采用 The Seed Direct Hook / 引擎读取器，已关闭全屏 OCR 以防止污染与延迟。",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf8",
            )
            return True
        gsm_home = self.root
        if os.environ.get("ENGLISHQUEST_TEST_ROOT") and os.environ.get("ENGLISHQUEST_GSM_TEST_PROFILE"):
            from locations import ROOT

            gsm_home = Path(os.environ["ENGLISHQUEST_GSM_TEST_PROFILE"]).resolve()
            if not gsm_home.is_relative_to(ROOT / "tests"):
                raise ValueError("无效 GSM 测试配置")
        profile = gsm_home / "data/gsm-profile"
        runtime = gsm_home / "data/gsm-shared/python_venv/Scripts/python.exe"
        if not runtime.is_file() or not (profile / "gsm.db").is_file():
            raise ValueError("请先启动 EnglishQuest 的 GSM 配置并完成安装")
        env = environment(gsm_home)
        env.update(GSM_PROFILE_DIR=str(profile), GSM_DATA_DIR=str(profile), PYTHONIOENCODING="utf8")
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open("ab") as log:
            self.process = subprocess.Popen(
                [
                    str(runtime),
                    "-B",
                    str(Path(__file__).with_name("narcissu_setup.py")),
                    str(profile),
                    str(self.output),
                    str(os.getpid()),
                    str(interval),
                    "--diagnostic",
                ],
                env=env,
                stdout=log,
                stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        return True

    def latest(self):
        if self.process.poll() is not None:
            return {"status": "采集进程已退出，详情见 logs/windows-ocr.log。"}
        try:
            return json.loads(self.output.read_text(encoding="utf8"))
        except (OSError, ValueError):
            return {"status": "等待新台词。使用 Narcissu 专用模式时请确认 GSM 的自动 OCR 已启动。"}
