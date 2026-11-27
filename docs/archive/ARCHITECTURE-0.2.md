# V0.2 沉浸阅读架构审计和迁移方案

基线为 EnglishQuest 9503d92。Narcissu 验收时记录过 23 条收藏，本次只读检查该测试库实际已有 36 条例句。基线分支、发行文件、媒体目录和历史报告均可作为回滚依据。审计材料固定在 MeguLit 25b466ffb46318b192d91cf8dc88e160329ab9df。[上游快照](https://github.com/ilynthn/MeguLit/tree/25b466ffb46318b192d91cf8dc88e160329ab9df)

| 子系统 | MeguLit 的实现依据 | GSM / EnglishQuest 现状与迁移选择 |
|---|---|---|
| LunaHook 与文本流 | native/megulithook、core/hook-reader.js 分离引擎事件和阅读显示。文本事件与稍后到达的分页事件按标识关联。 | GSM 已有 game_lines 读接口，可接入其已配置文本源。保留该入口。对能提供官方日志的游戏优先读取日志。 |
| 引擎读取器 | core/engines.cjs、services/original-engines/ 按引擎识别脚本、封包和版本。静态脚本单独使用时缺少当前句位置。 | Narcissu 是 PONScripter 游戏，0.utf 有英文文本。本构建没有已验收的 Hook；优先验证可执行程序自己的调试输出，失败时使用已测 OBS/OCR。 |
| The Seed | core/game-diff.cjs 和 The Seed/README.md 将通用设置、作品配置、按 EXE 哈希定位的版本差分分层，接受纯数据。 | 以游戏路径或 Steam 身份关联本机设置。引擎特定坐标和适配信息随构建验证。 |
| 游戏内画字 | core/engine-draw.cjs 与 native/EmbedTextPolicy.cs 处理引擎绘制能力。 | V0.2 首版实现游戏窗口外的常驻阅读层。内嵌作为需独立发布和验收的引擎适配。 |
| 阅读层 | native/ReaderLayerPolicy.cs 与 web/reader/ 把宿主窗口策略和排版分开。 | 原生 WinForms 现已随安装包分发，复用该栈，在游戏前台时显示。OBS、截图、VAD、Anki 仍由 GSM 提供。 |
| 点击与拖选 | ReaderPointerGate 区分命中区域，跟踪按下至释放。 | 由独立窗口接收阅读区的鼠标事件；拖动时固定句子，区外留给游戏。需单独验证轮询鼠标的游戏。 |
| 焦点与关闭 | 上游以窗口状态和命中区域控制指针传递。 | 原 GameCard 依赖激活。改为非激活窗口，只在卡片打开且游戏前台时接管 Esc，Alt+T 调布局。 |
| 语境、词典和翻译 | hook-reader 按对白身份聚合页面，reader/modules/interaction.js 负责阅读手势。 | 收藏绑定当前句快照、来源和媒体；复用 ECDICT，先匹配句中词组，再展示词条。在线请求由用户单次触发。 |
| 启动器和库 | services/library-scan.cjs、core/library.cjs 分离发现与资料管理。 | 先绑定本地安装游戏与阅读层。按 Steam manifest 识别，目录扫描保留可核对的启动路径。 |
| 学习与制卡 | core/anki.cjs 及 services/anki-* 隔离媒体和学习记录。 | 继续读写既有 vocabulary、example 和媒体路径，保留上游 AnkiConnect 入口。 |

## 复用和授权

MeguLit 新代码标注 GPL-3.0-or-later，THIRD-PARTY.md 分列 LunaHook、MinHook、字典、脚本解析与前端素材。单个兼容 GPL 文件可在核清来源、随附声明和对应源码后复用。整包纳入还需逐项核查第三方授权。本次独立实现阅读 UI，参考分层和交互语义，不分发 MeguLit 的二进制、代码、游戏脚本、词典和美术。[第三方声明](https://github.com/ilynthn/MeguLit/blob/25b466ffb46318b192d91cf8dc88e160329ab9df/THIRD-PARTY.md) · [GSM](https://github.com/bpwhelan/GameSentenceMiner)

## 迁移与回滚

1. 以 9503d92 创建 englishquest/v0.2-reading，保留旧分支和独立安装目录。在 F 盘备份现有应用代码、学习库和测试索引。
2. 用同一个句子数据结构接收 GSM 数据行、游戏文本或 OCR，阅读层独立消费。保留来源游戏、原句、截图和原声。
3. 新增配置单独存储。继续读取旧库的词条和例句，测试使用其独立副本。旧版可直接读取兼容表。回滚时退出新服务，从旧安装目录启动。若需要还原完全相同的时间点，先另存当前学习库及媒体，再从备份恢复，避免抹掉新收藏。
4. 依次检验安装、离线查词、真实游戏的焦点与句子变化、重连和历史恢复。人工正确率沿用原验收状态。多引擎内嵌、跨供应商在线质量和外部数据集覆盖需各自验收。
