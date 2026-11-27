"""Stage 4 TDD tests for SmartVramScheduler with hysteresis, frame-time awareness, and 3 resource modes."""

from __future__ import annotations

import unittest

from language_engine.vram_scheduler import (
    GpuTelemetrySnapshot,
    SmartVramScheduler,
)


class SmartVramSchedulerTest(unittest.TestCase):
    def test_01_lightweight_vn_allows_hy_mt3_and_qwen3_gpu_coexistence_in_balanced_mode(self):
        sched = SmartVramScheduler(min_dwell_sec=45.0)
        # Mirrors exact Stage-1 Narcissu RTX 4060 telemetry: Hy-MT3 loaded, 3780 MiB free, game 9 MiB VRAM
        snap = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=4170,
            vram_free_mib=3780,
            gpu_util_pct=36,
            game_vram_mib=9,
            game_fps=60.0,
            frame_time_avg_ms=16.6,
            frame_time_p95_ms=17.4,
            sys_ram_free_mib=8192,
            active_translation_model="hy-mt3-1.8b",
            telemetry_live=True,
        )
        decision = sched.decide_qwen_layers("balanced", snap, now=100.0)
        self.assertGreaterEqual(decision.gpu_layers, 12)
        self.assertEqual(decision.device, "GPU")
        self.assertTrue(decision.coexistence_allowed)

    def test_02_heavy_3d_game_forces_qwen3_to_cpu_to_protect_fps(self):
        sched = SmartVramScheduler(min_dwell_sec=45.0)
        snap = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=5600,
            vram_free_mib=2588,
            gpu_util_pct=84,
            game_vram_mib=3200,
            game_fps=48.0,
            frame_time_avg_ms=20.8,
            frame_time_p95_ms=27.5,
            sys_ram_free_mib=6144,
            active_translation_model="hy-mt3-1.8b",
            telemetry_live=True,
        )
        decision = sched.decide_qwen_layers("balanced", snap, now=100.0)
        self.assertEqual(decision.gpu_layers, 0)
        self.assertEqual(decision.device, "CPU")

    def test_03_sakura_7b_active_leaves_insufficient_headroom_so_qwen_uses_cpu(self):
        sched = SmartVramScheduler(min_dwell_sec=45.0)
        # Sakura 7B uses ~3.64 GiB -> only ~1.9 GiB free on 8GB RTX 4060
        snap = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=6100,
            vram_free_mib=1880,
            gpu_util_pct=30,
            game_vram_mib=180,
            game_fps=60.0,
            frame_time_avg_ms=16.6,
            frame_time_p95_ms=17.1,
            sys_ram_free_mib=8192,
            active_translation_model="sakura-7b",
            telemetry_live=True,
        )
        decision = sched.decide_qwen_layers("balanced", snap, now=100.0)
        self.assertEqual(decision.gpu_layers, 0)

    def test_04_hysteresis_prevents_oscillation_and_frequent_reloads(self):
        sched = SmartVramScheduler(min_dwell_sec=45.0)
        healthy = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=4100,
            vram_free_mib=3900,
            gpu_util_pct=32,
            game_vram_mib=20,
            game_fps=60.0,
            frame_time_avg_ms=16.6,
            frame_time_p95_ms=17.2,
            sys_ram_free_mib=8192,
            active_translation_model="hy-mt3-1.8b",
            telemetry_live=True,
        )
        d1 = sched.decide_qwen_layers("balanced", healthy, now=100.0)
        self.assertGreaterEqual(d1.gpu_layers, 14)

        # Brief 300 MiB VRAM dip within dwell window (t=110s) MUST NOT trigger reload/switch to CPU!
        mild_dip = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=4450,
            vram_free_mib=3400,
            gpu_util_pct=65,
            game_vram_mib=25,
            game_fps=58.0,
            frame_time_avg_ms=17.2,
            frame_time_p95_ms=19.5,
            sys_ram_free_mib=8192,
            active_translation_model="hy-mt3-1.8b",
            telemetry_live=True,
        )
        d2 = sched.decide_qwen_layers("balanced", mild_dip, now=110.0)
        self.assertEqual(d2.gpu_layers, d1.gpu_layers)
        self.assertFalse(d2.should_reload)

        # Single spike right after dwell window -> still held by downgrade streak confirmation (=2)
        pressure = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=6700,
            vram_free_mib=1250,
            gpu_util_pct=82,
            game_vram_mib=1600,
            game_fps=46.0,
            frame_time_avg_ms=21.7,
            frame_time_p95_ms=26.0,
            sys_ram_free_mib=6000,
            active_translation_model="hy-mt3-1.8b",
            telemetry_live=True,
        )
        d3 = sched.decide_qwen_layers("balanced", pressure, now=150.0)
        self.assertEqual(d3.gpu_layers, d1.gpu_layers)  # 1st sample held by streak

        # 2nd consecutive pressure sample after dwell -> cleanly switches to CPU
        d4 = sched.decide_qwen_layers("balanced", pressure, now=152.0)
        self.assertEqual(d4.gpu_layers, 0)
        self.assertTrue(d4.should_reload)

    def test_05_emergency_low_vram_downgrades_immediately_even_inside_dwell(self):
        sched = SmartVramScheduler(min_dwell_sec=45.0)
        healthy = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=4000,
            vram_free_mib=4000,
            gpu_util_pct=25,
            game_vram_mib=15,
            game_fps=60.0,
            frame_time_avg_ms=16.6,
            frame_time_p95_ms=17.0,
            sys_ram_free_mib=8192,
            active_translation_model="hy-mt3-1.8b",
            telemetry_live=True,
        )
        d1 = sched.decide_qwen_layers("balanced", healthy, now=100.0)
        self.assertGreater(d1.gpu_layers, 0)

        emergency = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=7600,
            vram_free_mib=500,
            gpu_util_pct=96,
            game_vram_mib=4200,
            game_fps=28.0,
            frame_time_avg_ms=35.7,
            frame_time_p95_ms=44.0,
            sys_ram_free_mib=4096,
            active_translation_model="hy-mt3-1.8b",
            telemetry_live=True,
        )
        d2 = sched.decide_qwen_layers("balanced", emergency, now=105.0)
        self.assertEqual(d2.gpu_layers, 0)
        self.assertTrue(d2.emergency_downgrade)

    def test_06_performance_and_quality_modes_differ_appropriately(self):
        sched_perf = SmartVramScheduler()
        sched_qual = SmartVramScheduler()
        snap = GpuTelemetrySnapshot(
            vram_total_mib=8188,
            vram_used_mib=3600,
            vram_free_mib=4500,
            gpu_util_pct=40,
            game_vram_mib=120,
            game_fps=60.0,
            frame_time_avg_ms=16.6,
            frame_time_p95_ms=17.5,
            sys_ram_free_mib=8192,
            active_translation_model="hy-mt3-1.8b",
            telemetry_live=True,
        )
        dp = sched_perf.decide_qwen_layers("performance", snap, now=100.0)
        dq = sched_qual.decide_qwen_layers("quality", snap, now=100.0)
        self.assertGreaterEqual(dp.gpu_layers, 18)
        self.assertGreaterEqual(dq.gpu_layers, 14)

    def test_07_unconfirmed_telemetry_stays_safe_cpu_in_balanced_mode(self):
        sched = SmartVramScheduler()
        snap = GpuTelemetrySnapshot(vram_free_mib=7000, telemetry_live=False)
        d = sched.decide_qwen_layers("balanced", snap, now=100.0)
        self.assertEqual(d.gpu_layers, 0)


if __name__ == "__main__":
    unittest.main()
