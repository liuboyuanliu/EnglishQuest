# EnglishQuest

> **Windows 本地英日双语沉浸式游戏阅读学习工具（V0.8.1 Intelligent Inference）**  
> *Local-first Windows English/Japanese immersive game reading & language-learning overlay powered by adaptive contextual translation, sub-second streaming sentence analysis, and smart VRAM scheduling.*

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Platform: Windows x64](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D6.svg)](#环境要求)
[![Python 3.11–3.13](https://img.shields.io/badge/Python-3.11%E2%80%933.13-3776AB.svg)](#从源码运行)
[![Automated Tests](https://img.shields.io/badge/Tests-132%2F132%20PASS-2ea44f.svg)](#测试与开发)

---

## 核心特性

- **原位沉浸式查词与短语识别**：在游戏对白上直接悬停/点击查词、拖拽查短语，内置 ECDICT + CEFR-J / Octanove 词频分层、7 类英语搭配/习语识别、词形还原、语境释义排序与 FSRS 间隔复习。
- **自适应上下文双语翻译（`AdaptiveContextSelector`）**：
  - 自动区分 **7 类句型**（独立句、多义词句、代词指代句、日语省略主语句、连续对白、术语敏感句、多角色对话）。
  - 普通句优先单句高速直译，仅在存在真实语境依赖时按相关性精选历史对白与游戏术语表，主动过滤中性第三人称旁白以抑制日译中无依据增译「他/她」。
- **亚秒级首字响应的本地深度句子分析（Qwen3-4B 流式管线）**：
  - 点击句子分析后立即展示原文、自然译文与本地基础语法，后台通过增量 JSON 校验状态机逐字段异步推送深度句法、搭配与易错点（**绝不向界面渲染未校验的半截 JSON**）。
  - 内置分析缓存、低优先级后台预分析、同请求去重合并、按需单短语「精讲」与切句即时取消。
- **带施密特迟滞的智能显存调度（`SmartVramScheduler`）**：
  - 实时监测 GPU 显存、利用率、单进程游戏显存、DWM 帧时间（Avg / P95）与系统内存。
  - 提供 `performance` / `balanced` / `quality` 三档模式与 45s 驻留迟滞，轻量视觉小说下支持 `Hy-MT3 1.8B + Qwen3-4B` GPU 共存；大型高负载游戏或 `Sakura 7B` 占用高时自动保护帧率，游戏退出后自动回收显存。
- **透明诚实的多游戏分级适配**：
  - 绝不将普通 OCR 回退虚标为精准原生 Hook，按引擎与能力如实划分 **Tier A / B / C** 并在启动器详情页完整呈现。
  - **零游戏本体修改**，严格只读访问游戏脚本与存档。

---

## 界面预览

### 游戏内句子分析面板（`InGameAnalysisPanel`）

| 英文紧凑面板（短语联动高亮 + 进度条） | 句法结构可视化图谱（S→V→O + 从句树） | 日文固定旧对白（`Yu Gothic UI` + 切换新句） |
| :---: | :---: | :---: |
| ![EN Translation Panel](docs/assets/panel-en-trans.png) | ![EN Structure Panel](docs/assets/panel-en-structure.png) | ![JA Pinned Panel](docs/assets/panel-ja-pinned.png) |

### 启动器游戏详情页（诚实呈现 Tier A / B / C 适配能力）

| Tier A · Narcissu（PONScripter2 原生 Hook） | Tier B · Higurashi Ep.5（Unity Mono Hook） | Tier C · Danganronpa 1（变更门控 OCR + 官方 WAD 索引） |
| :---: | :---: | :---: |
| ![Narcissu Tier A](docs/assets/detail-narcissu-tierA.png) | ![Higurashi Tier B](docs/assets/detail-higurashi-tierB.png) | ![Danganronpa Tier C](docs/assets/detail-danganronpa-tierC.png) |

---

## 本地三模型架构与实测参考（RTX 4060 Laptop 8GB · CUDA 12.4）

> **重要声明**：本仓库**不包含任何模型权重（`.gguf`）、CUDA 二进制包或商业游戏脚本**。模型均由用户自行从官方仓库下载并经由内置工具 `deploy_local_models.py` 校验 SHA-256 后本地加载，全部推理严格监听 `127.0.0.1` 回环地址。

| 角色 | 推荐模型 | 量化 | 许可证 | 实测性能（RTX 4060 8GB） |
| :--- | :--- | :--- | :--- | :--- |
| **英文主力 / 日文备用** | Tencent **Hy-MT3 1.8B** (`tencent/Hy-MT3-1.8B-GGUF`) | `Q4_K_M` | Apache-2.0 | P50 **`113 ms`**（独立 35 句自动评估 `35/35 = 100%`） |
| **日文主力** | **Sakura 7B Qwen2.5 v1.0** (`SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF`) | `IQ4_XS` | **CC BY-NC-SA 4.0**（仅限个人非商用） | P50 **`732 ms`**（独立 35 句自动评估 `34/35 = 97.1%`） |
| **深度句子分析** | **Qwen3-4B-Instruct-2507** (`bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF`) | `Q4_K_M` | Apache-2.0 | 热首字段 TTFT **`994 ms` (EN) / `961 ms` (JA)**，缓存 **`0.18 ms`**，单短语精讲 **`2.49 s`** |
| **本地推理后端** | `llama.cpp` (`b12774` Win x64 CUDA 12.4) | — | MIT | 仅绑定 `127.0.0.1:17843`（翻译）与 `17844`（分析） |

*(注：上述 70 句独立评估数据为脚本化自动指标 `auto_eval`，具体部署与模型校验命令详见 [docs/LOCAL_BILINGUAL_DEPLOYMENT.md](docs/LOCAL_BILINGUAL_DEPLOYMENT.md)。)*

---

## 已审计真实游戏适配矩阵

| 游戏 | 引擎与架构 | Hook 支持 | OCR 回退 / 脚本索引 | 诚实分级 |
| :--- | :--- | :--- | :--- | :---: |
| **Narcissu 1st & 2nd** | PONScripter2 (x86, SDL 1.2) | 精准原生 LunaHook32（已验证 45+ 分钟实机） | 默认关闭 OCR；支持 `0.utf` 只读校准与 `f[fil]+` 连字恢复 | **Tier A** |
| **Higurashi Ep.5 Meakashi** | Unity 5.5.3p1 Mono (x86) | Unity Mono LunaHook32（自动过滤 UI 噪音线程） | 只读索引 `Update/*.txt` 剧本边界 + 变更门控 OCR 回退 | **Tier B** |
| **Raging Loop（人狼村之谜）** | Unity Mono (`UnityEngine.UI`, x86) | Unity Mono LunaHook32（`AutoSelectCallbackStream`） | 变更门控 OCR 回退 | **Tier B** |
| **Danganronpa 1 / 2** | Spike Chunsoft (x86, SDL2/OpenGL/WAD) | 无专有引擎 Hook | 变更门控 ROI OCR + 只读索引官方繁中 WAD（繁转简） | **Tier C** |

---

## 快速开始

### 环境要求

- Windows 10 / 11 (x64)
- Python 3.11–3.13（仅使用标准库 + 仓库内附轻量 `vendor/`，无需安装重型框架）
- 构建桌面壳与悬浮阅读层需系统自带 `.NET Framework 4.x` (`csc.exe`) 与 Microsoft Edge WebView2 Runtime
- 本地 AI 推理可选：NVIDIA GPU (CUDA 12.4) + `llama.cpp`（无 GPU 时支持 CPU 回退与离线词典/语法分析）

### 路径与目录布局（通用便携模式）

EnglishQuest 通过 `locations.py` 自动定位数据与模型根目录，按以下顺序生效：

1. 环境变量 `ENGLISHQUEST_HOME`（若设置）
2. 环境变量 `EQ_ROOT`（兼容别名）
3. 默认使用程序/仓库所在目录（无需特定盘符）

数据、模型与缓存将自动归档在 `<ENGLISHQUEST_HOME>/` 下的 `data/`、`models/`、`runtime/`、`cache/`、`diagnostics/` 中。

### 从源码运行

```powershell
# 1. 克隆仓库
git clone https://github.com/liuboyuanliu/EnglishQuest.git
cd EnglishQuest

# 2. （可选）构建本地 ECDICT 离线词典（从 https://github.com/skywind3000/ECDICT 获取 ecdict.csv）
python core.py path\to\ecdict.csv ecdict.db

# 3. 启动本地回环服务（默认监听 http://127.0.0.1:17841）
python server.py
```

### 构建独立安装包（Windows x64）

准备官方 `ecdict.csv` 与 `python-3.12.10-embed-amd64.zip` 后运行：

```powershell
python build.py path\to\ecdict.csv path\to\python-3.12.10-embed-amd64.zip .\dist --version 0.8.1-Intelligent-Inference
```

产物位于 `.\dist\EnglishQuest-0.8.1-Intelligent-Inference-x64.exe`（不包含任何 `.gguf` 模型权重）。

---

## 测试与开发

仓库内置自包含迷你词典夹具（`_test_fixtures.py`），**克隆后无需下载 `ecdict.csv` 或模型权重即可直接跑通全部 132 项自动化测试**：

```powershell
# 运行全部 132 项单元测试（隔离临时目录）
python -m unittest discover -s . -p "test_*.py" -v

# 代码规范检查（Ruff）
ruff check .
```

C# 四个原生组件（`EnglishQuest.cs`、`ReadingLayer.cs`、`GameCard.cs`、`Setup.cs`）均需保持 `.NET Framework 4.x csc.exe /warnaserror` 零警告通过。

---

## 仓库目录结构

```text
├── EnglishQuest.cs              # Edge WebView2 原生桌面启动器壳
├── ReadingLayer.cs              # 游戏内悬浮阅读层、查词弹窗与 InGameAnalysisPanel
├── GameCard.cs / Setup.cs       # 游戏卡片与独立自解压安装器
├── server.py / games.py         # 本地回环 HTTP 服务与多游戏 Hook 监管
├── locations.py                 # 通用便携路径解析（ENGLISHQUEST_HOME）
├── language_engine/             # 语境翻译、AdaptiveContextSelector、Qwen3 流式分析、SmartVramScheduler
├── adapters/                    # Narcissu / Higurashi / Raging Loop / Danganronpa 独立适配器与分级注册表
├── texthook/                    # LunaHook32 协议流与 Unity Mono 自动线程筛选
├── launcher/                    # 游戏库 SQLite、Steam 扫描、封面缓存与进程会话管理
├── ui/                          # 启动器前端界面（HTML/CSS/JS）
├── golden_datasets/             # 独立双语上下文与搭配评估测试集
├── qa/                          # 真实硬件基准评估脚本（A/B/C/D 上下文与 Qwen3/VRAM）
├── assets/texthook/             # LunaHook 第三方许可与组件清单
├── docs/                        # 部署文档、CEFR 数据源说明、UI 截图与历史归档
├── THIRD-PARTY.md               # 第三方开源组件、词典与模型许可声明
└── LICENSE                      # GNU General Public License v3.0
```

---

## 许可证与第三方致谢

本项目代码遵循 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 开源。  
完整第三方组件、词典、Hook 工具与可选本地模型的许可证及来源声明请查阅 **[THIRD-PARTY.md](THIRD-PARTY.md)**。
