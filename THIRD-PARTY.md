# Third-Party Licenses & Attributions

EnglishQuest is released under the **GNU General Public License v3.0** (`LICENSE`).  
This document lists all bundled third-party libraries, reference projects, datasets, and optional user-downloaded local AI components.

---

## 1. Bundled Vendored Components

| Component | Path in Repository | Upstream | License |
| :--- | :--- | :--- | :--- |
| **Microsoft Edge WebView2 SDK** | `vendor/webview2/` | Microsoft (`Microsoft.Web.WebView2`) | Microsoft WebView2 License (`vendor/webview2/LICENSE.txt`) |
| **py-fsrs** (6.3.0) | `vendor/fsrs/` | [open-spaced-repetition/py-fsrs](https://github.com/open-spaced-repetition/py-fsrs) | MIT (`vendor/FSRS-6.3.0-LICENSE.txt`) |
| **typing_extensions** | `vendor/typing_extensions.py` | Python Software Foundation | PSF-2.0 (`vendor/typing-extensions-LICENSE.txt`) |
| **websocket-client** | `vendor/websocket/` | [websocket-client/websocket-client](https://github.com/websocket-client/websocket-client) | Apache-2.0 (`vendor/websocket/LICENSE.txt`) |
| **CEFR-J Vocabulary Profile 1.5** | `cefrj-vocabulary-profile-1.5.csv` | Tono Laboratory, TUFS ([CEFR-J](http://www.cefr-j.org/)) | Free with attribution (see `docs/CEFR-SOURCES.md`) |
| **Octanove Vocabulary Profile C1/C2 1.0** | `octanove-vocabulary-profile-c1c2-1.0.csv` | [Octanove Labs](http://www.octanove.com/) / Open Language Profiles | CC BY-SA 4.0 (see `docs/CEFR-SOURCES.md`) |

---

## 2. External / Runtime-Optional Components (Not Bundled as Weights/Binaries)

| Component | Role | Upstream | License |
| :--- | :--- | :--- | :--- |
| **GameSentenceMiner (GSM)** | Original reference architecture & optional OCR/OBS bridge | [bpwhelan/GameSentenceMiner](https://github.com/bpwhelan/GameSentenceMiner) | GPL-3.0 / LGPL-3.0 |
| **LunaHook / LunaHostCLI** | Native x86/x64 game text hooking (`assets/texthook/NOTICE.md`) | [HIllya51/LunaTranslator](https://github.com/HIllya51/LunaTranslator) | GPL-3.0 |
| **ECDICT** | Offline English-Chinese dictionary CSV (`ecdict.csv` downloaded separately) | [skywind3000/ECDICT](https://github.com/skywind3000/ECDICT) | MIT (`ECDICT-LICENSE.txt`) |
| **llama.cpp** | Local CUDA/CPU GGUF inference server (`llama-server.exe`) | [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) | MIT |
| **Hy-MT3 1.8B GGUF** | Optional local EN→ZH (and JA fallback) translation model | [tencent/Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) | Apache-2.0 |
| **Qwen3-4B-Instruct-2507 GGUF** | Optional local deep sentence analysis model | [bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF](https://huggingface.co/bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF) | Apache-2.0 |
| **Sakura 7B Qwen2.5 v1.0 GGUF** | Optional local JA→ZH visual novel translation model | [SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF](https://huggingface.co/SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF) | **CC BY-NC-SA 4.0** (Personal / Non-Commercial use only) |

> **Weight Distribution Policy**: EnglishQuest does **not** redistribute any `.gguf` model weights, CUDA runtime binaries, or commercial game scripts/WAD archives in this repository or in release installers. Users download and verify optional models locally under each upstream model's own license.
