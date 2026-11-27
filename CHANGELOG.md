# EnglishQuest Changelog

## V0.8.1 Intelligent Inference (2026-11-27)

### Intelligent Context, Fast Streaming Analysis, Smart VRAM & Honest Multi-Game Adapters
- **Adaptive Contextual Translation (`language_engine/context_selector.py`)**:
  - Classifies 7 dialogue categories (standalone, ambiguous word, pronoun reference, Japanese omitted subject, continuous dialogue, glossary-sensitive, multi-speaker).
  - Translates standalone sentences directly without noisy history and suppresses ungrounded third-person pronoun insertion on Japanese spoken dialogue.
  - Verified on an independent 70-line benchmark (35 EN + 35 JA): Hy-MT3 reaches 35/35 (100%, P50 113 ms) and Sakura 7B reaches 34/35 (97.1%, P50 732 ms) with adaptive context + glossary (`auto_eval`).
- **Sub-Second TTFT Qwen3 Analysis (`language_engine/analysis_pipeline.py`)**:
  - Incremental validated JSON state machine streams verified fields progressively (never rendering unvalidated partial JSON).
  - Adds analysis cache (`0.18 ms`), low-priority background pre-analysis (`0.19 ms`), on-demand single-phrase deep dive (`2.49 s`), in-flight deduplication, and stale-request cancellation (`0.75 ms`).
  - Warm Qwen3 TTFT reduced from `19.7 s` (V0.8.0 CPU lock) to **`994 ms` (EN) / `961 ms` (JA)**.
- **Smart VRAM Scheduler (`language_engine/vram_scheduler.py`)**:
  - Combines GPU VRAM, utilization, per-process game VRAM, DWM frame-time avg/P95, and system RAM with 45s Schmitt hysteresis to prevent reload thrashing.
  - Enables `Hy-MT3 (ngl=99)` + `Qwen3 (ngl=18)` GPU coexistence for lightweight visual novels in `balanced` mode while protecting FPS for heavy games.
- **In-Game Analysis Panel Polish (`ReadingLayer.cs`)**:
  - Compact 372dip default width, script-aware EN/JA/ZH typography (`Yu Gothic UI` / `Segoe UI` / `Microsoft YaHei UI`), visual `S→V→O` syntax chain & clause tree, exact substring phrase highlighting (including spaceless Japanese), interactive scrollbar with zero footer text bleed, pinned old dialogue mode, and quick switch to new dialogue.
  - Fixed Stage-1 real-game issues: blinking `▼` cursor alignment storm, numeric-only line DP rejection, PONScripter2 `f[fil]+` ligature recovery (`trafc → traffic`), and non-Tier-A opaque overlay guard.
- **Honest Multi-Game Adapters (`adapters/`)**:
  - Added read-only audited adapters for **Narcissu** (Tier A), **Higurashi Ep.5** (Tier B, Unity Mono + read-only `Update/*.txt` boundary indexer), **Raging Loop** (Tier B, Unity Mono `AutoSelectCallbackStream`), and **Danganronpa 1 / 2** (Tier C, change-gated OCR + official WAD Trad→Simp index), displayed transparently on the game detail page.
- **Portable Public Release**:
  - Generalized all runtime, installer, and test paths via `ENGLISHQUEST_HOME` / portable directory resolution and self-contained test fixtures (`132/132` unit tests pass out of the box on fresh clones).

## V0.8.0 Local AI Edition (2026-11-27)

### Local Bilingual AI Deployment & CUDA 12.4 Inference
- **Verified Local Model Import & Manifest (`F:\英语\models\model-manifest.json`)**:
  - **English Primary / Japanese Fallback**: Tencent **Hy-MT3 1.8B Q4_K_M** (`tencent/Hy-MT3-1.8B-GGUF`, Apache-2.0, `hunyuan-dense`, 1.35 GB, SHA-256 verified against Hugging Face LFS API; 86–119 ms on RTX 4060 CUDA `ngl=99`, 120–131 tok/s, +1,707 MiB VRAM).
  - **Japanese Primary**: **Sakura 7B Qwen2.5 v1.0 IQ4_XS** (`SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF`, CC BY-NC-SA 4.0, personal non-commercial local deployment, 4.25 GB, SHA-256 verified; 312 ms @ `ngl=24` balanced / 189 ms @ `ngl=29` performance).
  - **Deep Sentence Analysis**: **Qwen3-4B-Instruct-2507 Q4_K_M** (`bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF`, Apache-2.0, 2.50 GB, SHA-256 verified; direct `llama.cpp` GGUF execution without mandatory Ollama dependency; 13-field structured JSON Schema + source-text grounding validator; 7.3–9.2 s warm @ `ngl=18` / 11.7–17.0 s on CPU `ngl=0`).
- **CUDA Runtime (`F:\英语\runtime\llama.cpp-cuda`)**: Deployed official `llama.cpp` `b12774` (`171527522`) + `cudart-12.4` (56 files, SHA-256 & CRC verified, RTX 4060 Laptop GPU detected via CUDA0).

### Architecture, Routing, Glossary & Overlay Enhancements
- **RTX 4060 8GB Resource Management (`language_engine/local_models.py`)**:
  - Dedicated loopback-only translation server (`127.0.0.1:17843`) and warm keep-alive analysis server (`127.0.0.1:17844`, 180 s idle auto-unload) so sentence analysis never interrupts game translation.
  - Added `performance` / `balanced` (default) / `quality` resource modes, dynamic GPU offload layer selection, automatic port collision resilience, crash auto-recovery, and rotating `diagnostics/local-models/inference-trace.jsonl`.
  - Automatic model resource cleanup when all launched games exit (`launcher/runner.py`).
- **Contextual Translation & Glossary (`language_engine/translator.py`, `dialogue.py`)**:
  - Upgraded cache keys to include resolved model fingerprint, `PROMPT_VERSION`, `glossary_version`, bounded prior dialogue, speaker/gender/style, and resource parameters.
  - Added per-game glossary metadata (`category`, `gender`, `locked`, `notes`) + `/v08/glossary` API and contextual domain/idiom disambiguation hints.
- **Collocations & Stage-1/Stage-2 In-Game Analysis (`collocations.py`, `reading_lookup.py`, `analyzer.py`, `ReadingLayer.cs`)**:
  - Expanded verified collocation KB + embedded wh-clause detection (`couldn't help but wonder` + `what she was thinking`), fixed contraction hover ranking in `reading_lookup.py`.
  - Added fast Stage-1 Japanese grammatical analysis (助词/动词活用/主语省略/敬语/句末语气) and Stage-2 asynchronous Qwen3 13-field structured merge inside `InGameAnalysisPanel` (preserving `Pinned` state).
- **Local AI Models Management UI (`ui/app.js`, `server.py`)**:
  - Added full Settings →「本地 AI 模型」dashboard: CUDA runtime & live VRAM readout, resource mode switch, per-model SHA-256/backend/device/layer/latency/state badges, Start/Reload/Unload, Scan, Manual GGUF Import, Test Translation, and Test Sentence Analysis.
- **Verification**: 97/97 automated unit/integration tests PASS (including `test_profile` Windows directory junction), C# 4/4 `/warnaserror` 0 warnings, Ruff 0 errors on modified modules, real 60 EN + 60 JA + 40 EN collocations + 40 JA grammar + 20 Qwen3 + E2E HTTP pipeline verified.

## V0.8.0 Contextual Translation (2026-11-26)
- Added unified `TranslationService`, persistent CTranslate2 worker, 7-category collocation ranking, Priority #1 `OfficialScriptStore` (Danganronpa 1/2 WAD + Narcissu), `InGameAnalysisPanel`, width-aware DP pixel-blob alignment, and `token-layout.jsonl` deduplication & 2 MB rotation.

## V0.7.3 Hit-Test Precision Fix (2026-11-25)
- Unified `DialogueToken`, `CoordinateMapper`, `HoverStateManager` (`request_generation` async guard), pixel-blob alignment, and 6-file `diagnostics/hit-test/` telemetry.

## V0.7.2 Overlay & WebView2 Shell (2026-11-25)
- Embedded Microsoft Edge WebView2 native desktop shell in `EnglishQuest.exe` (zero external browser dependency), 7-state `DialogueLifecycleManager`, compact/expandable zero-occlusion popover, and 144 DPI text clipping fix.

## V0.7.0 – V0.7.1 Universal Launcher & UI Redesign (2026-11-25)
- Single-entry `EnglishQuest.exe`, dark commercial UI redesign, Steam/folder scanners, artwork cache, 520×288 native `Setup.cs` installer, SDL/PONScripter window focus protection, and `Ctrl+Shift+F12` recovery.
