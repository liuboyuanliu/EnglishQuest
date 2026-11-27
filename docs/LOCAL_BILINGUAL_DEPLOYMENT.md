# EnglishQuest V0.8.0 Local AI Edition — 本地英日双语模型部署文档

> **最后更新**：2026-11-27
> **开发分支**：`englishquest/v0.8-local-bilingual`
> **硬件实测环境**：Intel Core i7-13650HX + NVIDIA GeForce RTX 4060 Laptop GPU（8188 MiB VRAM，Driver 581.57）+ 32 GB RAM
> **路径约束**：全部模型权重、CUDA 运行时、缓存、日志、测试与发行包均严格位于 `F:\英语`。

---

## 一、已校验并部署的本地模型与 CUDA 运行时

所有 5 份文件均已通过 Hugging Face / GitHub 官方 API 核对字节数与 SHA-256（5/5 精确匹配）、GGUF Metadata/张量边界完整性校验及 RTX 4060 真实推理验证，清单固化于 `F:\英语\models\model-manifest.json`。

| 组件 | 实际模型与来源 | 量化 / 构建 | 大小 (Bytes) | 官方 SHA-256（精确匹配） | 许可证 | 本机部署路径 |
| :--- | :--- | :--- | ---: | :--- | :--- | :--- |
| **英文主力 / 日文备用** | Tencent **Hy-MT3 1.8B** (`tencent/Hy-MT3-1.8B-GGUF`, `Hy MT3 1.8B 1118`) | `Q4_K_M` (`hunyuan-dense`) | 1,348,432,160 | `bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942` | Apache-2.0 | `F:\英语\models\translation\hy-mt3-1.8b\Hy-MT3-1.8B-Q4_K_M.gguf` |
| **日文主力** | **Sakura 7B Qwen2.5 v1.0** (`SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF`) | `IQ4_XS` (`qwen2`) | 4,250,298,208 | `30e82ca13bc1e321f4f7b77459d533d483d46200522dc5c31eef9d2f2a6335d6` | CC BY-NC-SA 4.0（个人非商用） | `F:\英语\models\translation\sakura-7b\sakura-7b-qwen2.5-v1.0-iq4xs.gguf` |
| **深度句子分析** | **Qwen3-4B-Instruct-2507** (`bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF`) | `Q4_K_M` (`qwen3`) | 2,497,280,736 | `2fde00ce69dd4899c70d020845e2638353015bba0fdf161b3eb965f2bca4464e` | Apache-2.0 | `F:\英语\models\analysis\qwen3-4b\Qwen_Qwen3-4B-Instruct-2507-Q4_K_M.gguf` |
| **CUDA 主程序** | `ggml-org/llama.cpp` `b12774` (`171527522`) | CUDA 12.4 Win x64 | 357,985,904 | `7c2f8e99f7ffe244e5cba92e6c2b65f1d04fbabe8d4eb304d3fa200778ccf8f3` | MIT | `F:\英语\runtime\llama.cpp-cuda\` |
| **CUDA 运行时依赖** | `cudart-llama-bin-win-cuda-12.4-x64.zip` | CUDA 12.4 (`cublas/cudart`) | 391,443,627 | `8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6` | NVIDIA EULA | `F:\英语\runtime\llama.cpp-cuda\` |

> **说明**：`Hy-MT3-1.8B-Q4_K_M.gguf` 张量组成为标准 `F32/Q4_K/Q6_K/Q8_0`（无 ARM 专用 STQ1_0 算子），与 `Sakura 7B`、`Qwen3-4B` 共用同一份 `F:\英语\runtime\llama.cpp-cuda` 即可全部稳定加载；Qwen3 直接由 `llama-server.exe` 加载，不再强制依赖 Ollama。

---

## 二、RTX 4060 8GB 调度策略与实测基准

- **服务端口隔离（仅监听 `127.0.0.1` + 随机 Bearer Key）**：
  - 实时游戏翻译：`127.0.0.1:17843`（英文自动路由 `hy-mt3-1.8b`，日文自动路由 `sakura-7b` 并以 `hy-mt3-1.8b` 为备用）。
  - 深度句子分析：`127.0.0.1:17844`（按需启动，180 秒空闲自动释放，绝不中断游戏翻译服务）。
- **默认资源策略（`balanced` 平衡模式）**：
  - **Hy-MT3 1.8B**：`ngl=99` 全卸载 GPU（显存增量 **+1,707 MiB**，热推理 **86–119 ms**，120–131 tok/s）。
  - **Sakura 7B**：`ngl=24` 混合卸载（显存增量 **+3,636 MiB**，热推理 **~312 ms**，36.3 tok/s，为游戏预留 ~4.5 GB 显存）；切换「性能优先」模式可自动升至 `ngl=29`（+4,252 MiB，**~189 ms**，53 tok/s）。
  - **Qwen3-4B**：平衡模式默认 CPU（`ngl=0`，0 MiB 显存，11.7–17.0 s）；性能优先且空闲显存充足时使用部分 GPU `ngl=18`（**7.3–9.2 s**，10/10 英文 + 10/10 日文 13 字段 JSON Schema 100% 通过）。
- **退出清理**：当所有由启动器托管的游戏退出时，`GameSessionManager` 自动回调释放 `llama-server.exe` 进程与显存。

---

## 三、常用校验与维护命令

在 `F:\英语\EnglishQuest` 下执行：

```powershell
# 查看本地模型与 CUDA 运行时状态
.\.venv\Scripts\python.exe .\englishquest\deploy_local_models.py

# 重新校验三份权重 SHA-256、GGUF 元数据并刷新 F:\英语\models\model-manifest.json
.\.venv\Scripts\python.exe .\englishquest\deploy_local_models.py --write-manifest

# 对三个模型分别执行单句真实推理探针
.\.venv\Scripts\python.exe .\englishquest\deploy_local_models.py --probe hy-mt3-1.8b
.\.venv\Scripts\python.exe .\englishquest\deploy_local_models.py --probe sakura-7b
.\.venv\Scripts\python.exe .\englishquest\deploy_local_models.py --probe qwen3-4b-instruct-2507
```

---

## 四、实机与质量交付产物

完整测试报告、60 英 + 60 日逐句质量对照、40 搭配 + 40 日语语法核验、RTX 4060 显存延迟报告、模型管理 UI 截图、安装包、源码包与 SHA-256 清单位于：

`F:\英语\dist\v0.8-local-ai\`

> 自动化回归 **97/97 PASS**（含 `test_profile` Windows 目录联接测试实测通过）、C# 4/4 `/warnaserror` 0 警告。真实游戏 30 分钟长稳与实拍截图需由用户在桌面手动推进剧情验收（严守禁止合成鼠标点击约束）。
