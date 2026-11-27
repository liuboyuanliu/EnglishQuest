# V0.1.1-QA 自动回归 · 2026-11-21

Python unittest 共 8 项通过。覆盖分词、词形和短语、收藏持久化、媒体归档、GSM 只读桥接、路径、隔离配置和非法采集间隔。原始输出位于 F:\英语\tests\Narcissu\logs\unit-final.log。

上游 Overlay 和日语文本处理的 Node 回归共 16 项通过（含 3 个日语换行或 OCR 空白用例）。原始输出位于 F:\英语\tests\v011-upstream-final.log。日语游戏端到端实机状态为 NOT TESTED。

游戏专项在真实 narci2.exe 上执行，记录见 QA-GAME.md。英文听写、完整 Listening 页面、FSRS 和 EnglishQuest Anki 导出均未在该候选版本验收。

最终安装器在全新 F 盘目录执行 --extract 成功。对解包的服务执行 Edge 回归，核对 went → go、中文释义、拖选 give up、手动修正和收藏。结束进程并重新启动，页面可重新显示保存的例句。输出见 tests/Narcissu/logs/installed-browser.log。此项覆盖解包和启动，安装确认对话框未经人工点击。最后一次日语及 Overlay 测试输出位于 tests/Narcissu/logs/upstream-overlay-final.log。
