"""Stage 4 Smart VRAM & Frame-Time Scheduler with Hysteresis.

Dynamically decides Qwen3 CPU/GPU offload layers across `performance`, `balanced`, and `quality`
modes based on:
  1. Active game actual VRAM usage (`game_vram_mib`)
  2. GPU utilization (`gpu_util_pct`)
  3. Real game FPS & P95 frame time (`game_fps`, `frame_time_avg_ms`, `frame_time_p95_ms`)
  4. Active translation model (`hy-mt3-1.8b`, `sakura-7b`, or none)
  5. Qwen3 required VRAM footprint
  6. Free system RAM (`sys_ram_free_mib`)
  7. VRAM safety margin (`safety_margin_mib`)

Enforces Schmitt-trigger hysteresis + minimum dwell window (`min_dwell_sec`) so minor VRAM or GPU
fluctuations NEVER trigger repeated model reloads.
"""

from __future__ import annotations

import ctypes
import subprocess
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass

# Empirical RTX 4060 Laptop 8GB Qwen3-4B Q4_K_M VRAM requirements (MiB)
QWEN_VRAM_NEED_MIB = {
    0: 0,
    12: 1680,
    14: 1860,
    16: 2040,
    18: 2220,
    24: 2700,
    28: 3050,
}

SAFETY_MARGIN_MIB = {
    "performance": 850,
    "balanced": 1250,
    "quality": 1050,
}


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _UNSIGNED_RATIO(ctypes.Structure):
    _fields_ = [("uiNumerator", ctypes.c_uint32), ("uiDenominator", ctypes.c_uint32)]


class _DWM_TIMING_INFO(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("rateRefresh", _UNSIGNED_RATIO),
        ("qpcRefreshPeriod", ctypes.c_uint64),
        ("rateCompose", _UNSIGNED_RATIO),
        ("qpcVBlank", ctypes.c_uint64),
        ("cRefresh", ctypes.c_uint64),
        ("cDXRefresh", ctypes.c_uint32),
        ("qpcCompose", ctypes.c_uint64),
        ("cFrame", ctypes.c_uint64),
        ("cDXPresent", ctypes.c_uint32),
        ("cRefreshFrame", ctypes.c_uint64),
        ("cFrameSubmitted", ctypes.c_uint64),
        ("cDXPresentSubmitted", ctypes.c_uint32),
        ("cFrameConfirmed", ctypes.c_uint64),
        ("cDXPresentConfirmed", ctypes.c_uint32),
        ("cRefreshConfirmed", ctypes.c_uint64),
        ("cDXRefreshConfirmed", ctypes.c_uint32),
        ("cFramesLate", ctypes.c_uint64),
        ("cFramesOutstanding", ctypes.c_uint32),
        ("cFrameDisplayed", ctypes.c_uint64),
        ("qpcFrameDisplayed", ctypes.c_uint64),
        ("cRefreshFrameDisplayed", ctypes.c_uint64),
        ("cFrameComplete", ctypes.c_uint64),
        ("qpcFrameComplete", ctypes.c_uint64),
        ("cFramePending", ctypes.c_uint64),
        ("qpcFramePending", ctypes.c_uint64),
        ("cFramesDisplayed", ctypes.c_uint64),
        ("cFramesComplete", ctypes.c_uint64),
        ("cFramesPending", ctypes.c_uint64),
        ("cFramesAvailable", ctypes.c_uint64),
        ("cFramesDropped", ctypes.c_uint64),
        ("cFramesMissed", ctypes.c_uint64),
        ("cRefreshNextDisplayed", ctypes.c_uint64),
        ("cRefreshNextPresented", ctypes.c_uint64),
        ("cRefreshesDisplayed", ctypes.c_uint64),
        ("cRefreshesPresented", ctypes.c_uint64),
        ("cRefreshStarted", ctypes.c_uint64),
        ("cPixelsReceived", ctypes.c_uint64),
        ("cPixelsDrawn", ctypes.c_uint64),
        ("cBuffersEmpty", ctypes.c_uint64),
    ]


@dataclass
class GpuTelemetrySnapshot:
    vram_total_mib: int = 0
    vram_used_mib: int = 0
    vram_free_mib: int = 0
    gpu_util_pct: int = 0
    game_vram_mib: int = 0
    game_fps: float = 60.0
    frame_time_avg_ms: float = 16.6
    frame_time_p95_ms: float = 16.6
    dropped_frames_delta: int = 0
    sys_ram_free_mib: int = 4096
    active_translation_model: str = ""
    active_game_pid: int = 0
    telemetry_live: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class OffloadDecision:
    gpu_layers: int
    device: str  # "GPU" | "CPU"
    resource_mode: str
    coexistence_allowed: bool
    should_reload: bool
    hysteresis_held: bool
    emergency_downgrade: bool
    reason: str
    safety_margin_mib: int
    estimated_qwen_vram_mib: int

    def to_dict(self) -> dict:
        return asdict(self)


class SystemTelemetryProbe:
    """Lightweight Windows system telemetry sampler (nvidia-smi, RAM, DWM frame-time, optional per-PID VRAM)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last_dwm: tuple[_DWM_TIMING_INFO, float] | None = None
        self._frame_times: deque[float] = deque(maxlen=30)
        self._qpc_freq = self._read_qpc_freq()
        self._cached_pid_vram: tuple[int, float, int] = (0, 0.0, 0)  # (pid, mono, mib)

    @staticmethod
    def _read_qpc_freq() -> int:
        try:
            freq = ctypes.c_int64()
            ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(freq))
            return int(freq.value) or 10_000_000
        except (AttributeError, OSError):
            return 10_000_000

    @staticmethod
    def read_sys_ram_free_mib() -> int:
        try:
            ms = _MEMORYSTATUSEX(dwLength=ctypes.sizeof(_MEMORYSTATUSEX))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                return int(ms.ullAvailPhys // (1024 * 1024))
        except (AttributeError, OSError):
            pass
        return 4096

    @staticmethod
    def read_nvidia_gpu() -> tuple[int, int, int, int, bool]:
        """Returns (total_mib, used_mib, free_mib, util_pct, ok)."""
        try:
            run = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=memory.total,memory.used,memory.free,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=2.0,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            parts = [int(x.strip()) for x in run.stdout.splitlines()[0].split(",")[:4]]
            return parts[0], parts[1], parts[2], parts[3], True
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return 0, 0, 0, 0, False

    def read_game_vram_mib(self, game_pid: int) -> int:
        """Cached (10s TTL) Windows WDDM per-process dedicated VRAM probe for active game PID."""
        if not game_pid:
            return 0
        now = time.monotonic()
        with self._lock:
            pid, ts, val = self._cached_pid_vram
            if pid == game_pid and (now - ts) < 10.0:
                return val
        mib = 0
        try:
            ps = (
                f"(Get-Counter '\\GPU Process Memory(pid_{game_pid}_*)\\Dedicated Usage' "
                "-ErrorAction SilentlyContinue).CounterSamples | Measure-Object -Property CookedValue -Sum | "
                "Select-Object -ExpandProperty Sum"
            )
            run = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", ps],
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=3.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            raw = (run.stdout or "").strip()
            if raw:
                mib = max(0, round(float(raw) / (1024 * 1024)))
        except (OSError, ValueError, subprocess.SubprocessError):
            mib = 0
        with self._lock:
            self._cached_pid_vram = (game_pid, now, mib)
        return mib

    def sample_dwm_frame_timing(self) -> tuple[float, float, float, int]:
        """Return (fps, avg_frame_ms, p95_frame_ms, dropped_delta) from DWM composition timing."""
        try:
            ti = _DWM_TIMING_INFO(cbSize=ctypes.sizeof(_DWM_TIMING_INFO))
            hr = ctypes.windll.dwmapi.DwmGetCompositionTimingInfo(None, ctypes.byref(ti))
            if hr != 0:
                return 60.0, 16.6, 16.6, 0
            now = time.monotonic()
            with self._lock:
                prev = self._last_dwm
                self._last_dwm = (ti, now)
                if prev is None:
                    return 60.0, 16.6, 16.6, 0
                p_ti, p_ts = prev
                dt = (
                    (ti.qpcCompose - p_ti.qpcCompose) / self._qpc_freq
                    if ti.qpcCompose > p_ti.qpcCompose
                    else (now - p_ts)
                )
                df = max(0, int(ti.cFrame - p_ti.cFrame))
                dropped = max(0, int(ti.cFramesDropped - p_ti.cFramesDropped))
                # Static visual novel frames compose sparsely when screen is idle (e.g. 1-3 FPS desktop idle)
                # Distinguish truly smooth low-activity VN (0 dropped frames) from frame-starved heavy 3D game
                if dt > 0.05 and df >= 10:
                    fps = round(df / dt, 1)
                    avg_ms = round((dt * 1000.0) / df, 2)
                    self._frame_times.append(avg_ms)
                else:
                    fps = 60.0 if dropped == 0 else max(20.0, 60.0 - dropped * 5.0)
                    avg_ms = 16.6 if dropped == 0 else round(1000.0 / fps, 2)
                    self._frame_times.append(avg_ms)
                ft_sorted = sorted(self._frame_times)
                p95_ms = ft_sorted[min(len(ft_sorted) - 1, int(len(ft_sorted) * 0.95))]
                return fps, round(sum(ft_sorted) / len(ft_sorted), 2), round(p95_ms, 2), dropped
        except (AttributeError, OSError):
            return 60.0, 16.6, 16.6, 0

    def sample(self, *, active_translation_model: str = "", active_game_pid: int = 0) -> GpuTelemetrySnapshot:
        total, used, free, util, ok = self.read_nvidia_gpu()
        ram_free = self.read_sys_ram_free_mib()
        fps, avg_ms, p95_ms, dropped = self.sample_dwm_frame_timing()
        game_vram = self.read_game_vram_mib(active_game_pid) if active_game_pid else 0
        return GpuTelemetrySnapshot(
            vram_total_mib=total,
            vram_used_mib=used,
            vram_free_mib=free,
            gpu_util_pct=util,
            game_vram_mib=game_vram,
            game_fps=fps,
            frame_time_avg_ms=avg_ms,
            frame_time_p95_ms=p95_ms,
            dropped_frames_delta=dropped,
            sys_ram_free_mib=ram_free,
            active_translation_model=active_translation_model,
            active_game_pid=active_game_pid,
            telemetry_live=ok,
        )


class SmartVramScheduler:
    """Hysteresis-stabilized GPU/CPU offload controller for Qwen3 analysis alongside active games."""

    def __init__(self, *, min_dwell_sec: float = 45.0, downgrade_confirm_samples: int = 2):
        self.min_dwell_sec = max(5.0, float(min_dwell_sec))
        self.downgrade_confirm_samples = max(1, int(downgrade_confirm_samples))
        self._lock = threading.Lock()
        self._current_layers: int | None = None
        self._last_switch_mono: float = 0.0
        self._downgrade_streak: int = 0
        self._upgrade_streak: int = 0
        self._suppressed_reloads: int = 0
        self._total_switches: int = 0
        self._history: deque[dict] = deque(maxlen=64)

    def reset(self) -> None:
        with self._lock:
            self._current_layers = None
            self._last_switch_mono = 0.0
            self._downgrade_streak = 0
            self._upgrade_streak = 0

    def _raw_target_layers(self, mode: str, snap: GpuTelemetrySnapshot) -> tuple[int, bool, str]:
        """Compute ideal Qwen3 GPU layers before hysteresis filtering."""
        margin = SAFETY_MARGIN_MIB.get(mode, 1250)

        # Conservative safe default when live telemetry is not confirmed (e.g. no GPU or unmeasured load)
        if not snap.telemetry_live:
            if mode == "performance" and not snap.active_translation_model and snap.vram_free_mib >= 4800:
                return 18, False, "performance 模式空闲显存充足，启用 Qwen3 GPU 18 层"
            return 0, False, "未获取实时 GPU 负载遥测，安全回退至 CPU"

        # 1. Heavy 3D game / frame-time protection ALWAYS takes top priority in balanced & quality modes
        heavy_game = (
            snap.game_vram_mib >= 1500
            or snap.gpu_util_pct >= 74
            or snap.game_fps < 50.0
            or snap.frame_time_p95_ms >= 22.5
        )
        if heavy_game and mode != "performance":
            return (
                0,
                False,
                (
                    f"检测到高负载游戏（游戏显存 {snap.game_vram_mib} MiB / GPU {snap.gpu_util_pct}% / "
                    f"FPS {snap.game_fps:.0f} / P95 {snap.frame_time_p95_ms:.1f}ms），优先保障游戏帧率，Qwen3 保持 CPU"
                ),
            )

        # 2. System RAM guard (CPU fallback needs ~2.5 GiB RAM, GPU partial offload still needs ~1.8 GiB RAM)
        if snap.sys_ram_free_mib < 1200:
            return 0, False, f"系统可用内存偏低（{snap.sys_ram_free_mib} MiB），保守使用 CPU 避免换页抖动"

        # 3. Compute available VRAM budget after safety margin
        # Note: if Qwen3 is ALREADY loaded on GPU, snap.vram_free_mib already reflects its VRAM!
        already_gpu_mib = QWEN_VRAM_NEED_MIB.get(self._current_layers or 0, 0) if (self._current_layers or 0) > 0 else 0
        effective_free = snap.vram_free_mib + already_gpu_mib
        budget = effective_free - margin

        # Sakura 7B uses ~3.64 GiB -> on 8GB RTX 4060 budget is typically <1000 MiB -> stays CPU naturally
        coexist = bool(snap.active_translation_model)

        if mode == "performance":
            # Aggressive GPU acceleration unless VRAM is critically tight
            for layers in (24, 18, 16, 14, 12):
                if budget >= QWEN_VRAM_NEED_MIB[layers]:
                    return layers, coexist, f"performance 模式：可用预算 {budget} MiB，Qwen3 卸载 {layers} 层至 GPU"
            return 0, False, f"performance 模式显存预算不足（{budget} MiB），Qwen3 回退 CPU"

        if mode == "quality":
            # Quality prioritizes translation quality + fast GPU analysis when VN VRAM is light
            if snap.game_vram_mib <= 700 and snap.gpu_util_pct <= 65:
                for layers in (18, 16, 14, 12):
                    if budget >= QWEN_VRAM_NEED_MIB[layers]:
                        return (
                            layers,
                            coexist,
                            f"quality 模式：轻量游戏 + 预算 {budget} MiB，Qwen3 卸载 {layers} 层至 GPU",
                        )
            return 0, False, f"quality 模式显存预算 {budget} MiB 不足，Qwen3 保持 CPU"

        # Balanced mode: smart coexistence for lightweight VNs (e.g. Narcissu/Higurashi + Hy-MT3)!
        lightweight_vn = snap.game_vram_mib <= 512 and snap.gpu_util_pct <= 62 and snap.game_fps >= 52.0
        if lightweight_vn:
            for layers in (18, 16, 14, 12):
                if budget >= QWEN_VRAM_NEED_MIB[layers]:
                    return (
                        layers,
                        coexist,
                        (
                            f"balanced 模式：轻量游戏（{snap.game_vram_mib} MiB，GPU {snap.gpu_util_pct}%，FPS {snap.game_fps:.0f}）"
                            f"+ 剩余显存 {snap.vram_free_mib} MiB，允许与 {snap.active_translation_model or '空闲'} 共存 GPU（{layers} 层）"
                        ),
                    )
        return (
            0,
            False,
            f"balanced 模式：可用显存预算 {budget} MiB（剩余 {snap.vram_free_mib} MiB，安全余量 {margin} MiB），Qwen3 保持 CPU",
        )

    def decide_qwen_layers(
        self,
        resource_mode: str,
        snap: GpuTelemetrySnapshot,
        *,
        now: float | None = None,
    ) -> OffloadDecision:
        """Apply Schmitt-trigger hysteresis & minimum dwell window to avoid repeated model reloads."""
        mode = resource_mode if resource_mode in SAFETY_MARGIN_MIB else "balanced"
        margin = SAFETY_MARGIN_MIB[mode]
        ts = time.monotonic() if now is None else float(now)

        with self._lock:
            raw_layers, coexist, reason = self._raw_target_layers(mode, snap)

            # First decision (initial load) -> apply directly without waiting for dwell
            if self._current_layers is None:
                self._current_layers = raw_layers
                self._last_switch_mono = ts
                self._downgrade_streak = 0
                self._upgrade_streak = 0
                decision = OffloadDecision(
                    gpu_layers=raw_layers,
                    device="GPU" if raw_layers > 0 else "CPU",
                    resource_mode=mode,
                    coexistence_allowed=coexist and raw_layers > 0,
                    should_reload=False,
                    hysteresis_held=False,
                    emergency_downgrade=False,
                    reason=reason,
                    safety_margin_mib=margin,
                    estimated_qwen_vram_mib=QWEN_VRAM_NEED_MIB.get(raw_layers, 0),
                )
                self._record(ts, snap, decision)
                return decision

            cur = self._current_layers
            dwell_elapsed = ts - self._last_switch_mono

            # Emergency override: immediate GPU -> CPU downgrade if VRAM critically low or FPS collapses
            emergency = (
                cur > 0
                and snap.telemetry_live
                and (snap.vram_free_mib < 700 or snap.game_fps < 35.0 or snap.frame_time_p95_ms > 33.0)
            )
            if emergency:
                self._current_layers = 0
                self._last_switch_mono = ts
                self._downgrade_streak = 0
                self._upgrade_streak = 0
                self._total_switches += 1
                decision = OffloadDecision(
                    gpu_layers=0,
                    device="CPU",
                    resource_mode=mode,
                    coexistence_allowed=False,
                    should_reload=True,
                    hysteresis_held=False,
                    emergency_downgrade=True,
                    reason=f"紧急帧率/显存保护触发（剩余 {snap.vram_free_mib} MiB / FPS {snap.game_fps:.0f} / P95 {snap.frame_time_p95_ms:.1f}ms），立即降级 Qwen3 至 CPU",
                    safety_margin_mib=margin,
                    estimated_qwen_vram_mib=0,
                )
                self._record(ts, snap, decision)
                return decision

            # Same device (both GPU or both CPU): NEVER reload for minor layer delta (e.g. 16 vs 18)!
            if (cur > 0 and raw_layers > 0) or (cur == 0 and raw_layers == 0):
                self._downgrade_streak = 0
                self._upgrade_streak = 0
                held = cur != raw_layers
                if held:
                    self._suppressed_reloads += 1
                decision = OffloadDecision(
                    gpu_layers=cur,
                    device="GPU" if cur > 0 else "CPU",
                    resource_mode=mode,
                    coexistence_allowed=bool(snap.active_translation_model) and cur > 0,
                    should_reload=False,
                    hysteresis_held=held,
                    emergency_downgrade=False,
                    reason=f"迟滞保持当前设备（{cur} 层），避免轻微波动触发重载" if held else reason,
                    safety_margin_mib=margin,
                    estimated_qwen_vram_mib=QWEN_VRAM_NEED_MIB.get(cur, 0),
                )
                self._record(ts, snap, decision)
                return decision

            # Cross-device transition requested (GPU -> CPU or CPU -> GPU)
            if cur > 0 and raw_layers == 0:
                self._upgrade_streak = 0
                # Check if inside dwell window OR pressure is only mild (Schmitt lower band)
                mild_pressure = (
                    snap.vram_free_mib >= max(750, margin - 250)
                    and snap.gpu_util_pct < 76
                    and snap.game_vram_mib < 1400
                    and snap.frame_time_p95_ms < 23.0
                )
                if dwell_elapsed < self.min_dwell_sec or mild_pressure:
                    self._suppressed_reloads += 1
                    decision = OffloadDecision(
                        gpu_layers=cur,
                        device="GPU",
                        resource_mode=mode,
                        coexistence_allowed=bool(snap.active_translation_model),
                        should_reload=False,
                        hysteresis_held=True,
                        emergency_downgrade=False,
                        reason=f"迟滞保护保持 GPU {cur} 层（驻留 {dwell_elapsed:.0f}s/{self.min_dwell_sec:.0f}s），抑制轻微波动重载",
                        safety_margin_mib=margin,
                        estimated_qwen_vram_mib=QWEN_VRAM_NEED_MIB.get(cur, 0),
                    )
                    self._record(ts, snap, decision)
                    return decision

                self._downgrade_streak += 1
                if self._downgrade_streak < self.downgrade_confirm_samples:
                    self._suppressed_reloads += 1
                    decision = OffloadDecision(
                        gpu_layers=cur,
                        device="GPU",
                        resource_mode=mode,
                        coexistence_allowed=bool(snap.active_translation_model),
                        should_reload=False,
                        hysteresis_held=True,
                        emergency_downgrade=False,
                        reason=f"降级确认 {self._downgrade_streak}/{self.downgrade_confirm_samples}，暂保持 GPU {cur} 层防抖动",
                        safety_margin_mib=margin,
                        estimated_qwen_vram_mib=QWEN_VRAM_NEED_MIB.get(cur, 0),
                    )
                    self._record(ts, snap, decision)
                    return decision

                # Confirmed downgrade GPU -> CPU
                self._current_layers = 0
                self._last_switch_mono = ts
                self._downgrade_streak = 0
                self._total_switches += 1
                decision = OffloadDecision(
                    gpu_layers=0,
                    device="CPU",
                    resource_mode=mode,
                    coexistence_allowed=False,
                    should_reload=True,
                    hysteresis_held=False,
                    emergency_downgrade=False,
                    reason=f"连续确认显存/GPU 压力，已平稳切换 Qwen3 至 CPU：{reason}",
                    safety_margin_mib=margin,
                    estimated_qwen_vram_mib=0,
                )
                self._record(ts, snap, decision)
                return decision

            # CPU -> GPU upgrade: require dwell elapsed + extra +350 MiB Schmitt hysteresis headroom
            self._downgrade_streak = 0
            need_with_hyst = QWEN_VRAM_NEED_MIB.get(raw_layers, 2000) + margin + 350
            if dwell_elapsed < self.min_dwell_sec or snap.vram_free_mib < need_with_hyst or snap.gpu_util_pct > 58:
                self._suppressed_reloads += 1
                decision = OffloadDecision(
                    gpu_layers=0,
                    device="CPU",
                    resource_mode=mode,
                    coexistence_allowed=False,
                    should_reload=False,
                    hysteresis_held=True,
                    emergency_downgrade=False,
                    reason=f"升级迟滞保持 CPU（驻留 {dwell_elapsed:.0f}s/{self.min_dwell_sec:.0f}s，需剩余 {need_with_hyst} MiB）",
                    safety_margin_mib=margin,
                    estimated_qwen_vram_mib=0,
                )
                self._record(ts, snap, decision)
                return decision

            self._current_layers = raw_layers
            self._last_switch_mono = ts
            self._upgrade_streak = 0
            self._total_switches += 1
            decision = OffloadDecision(
                gpu_layers=raw_layers,
                device="GPU",
                resource_mode=mode,
                coexistence_allowed=coexist,
                should_reload=True,
                hysteresis_held=False,
                emergency_downgrade=False,
                reason=f"显存与帧率持续充裕，平滑升级 Qwen3 至 GPU {raw_layers} 层",
                safety_margin_mib=margin,
                estimated_qwen_vram_mib=QWEN_VRAM_NEED_MIB.get(raw_layers, 0),
            )
            self._record(ts, snap, decision)
            return decision

    def _record(self, ts: float, snap: GpuTelemetrySnapshot, decision: OffloadDecision) -> None:
        self._history.append(
            {
                "ts": round(ts, 2),
                "vram_free_mib": snap.vram_free_mib,
                "game_vram_mib": snap.game_vram_mib,
                "gpu_util_pct": snap.gpu_util_pct,
                "game_fps": snap.game_fps,
                "frame_time_p95_ms": snap.frame_time_p95_ms,
                "gpu_layers": decision.gpu_layers,
                "device": decision.device,
                "hysteresis_held": decision.hysteresis_held,
                "should_reload": decision.should_reload,
            }
        )

    def stats(self) -> dict:
        with self._lock:
            return {
                "current_qwen_layers": self._current_layers,
                "min_dwell_sec": self.min_dwell_sec,
                "suppressed_reloads": self._suppressed_reloads,
                "total_switches": self._total_switches,
                "recent_decisions": list(self._history)[-8:],
            }
