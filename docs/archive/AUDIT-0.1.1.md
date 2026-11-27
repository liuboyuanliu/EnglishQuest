# EnglishQuest V0.1.1-QA 现状审计

2026-11-21，在 F:\英语 开始审计。Git 工作树干净，起点为 englishquest/v0.1，完整提交 862daac92594e63e9968abdafa093c98cfc511c0。新分支 englishquest/v0.1.1-qa。修改范围为该分支的 englishquest 子目录。

## 原交付物与备份

修改前以 robocopy /E /XJ 复制工作区至 F:\英语\backups\baseline-20261121-171337\workspace，日志报告约 1.127 GB、失败 0。包含两个源码目录、Git 元数据、原始发行物、ECDICT、Python 嵌入包及 4 个既有 QA 学习库。检查了原学习服务使用的 LocalAppData 路径，未发现独立的已安装用户学习库。原工作区与备份中的下列文件 SHA-256 相同。

| 原文件 | SHA-256 |
|---|---|
| dist/EnglishQuest-0.1-x64.exe | CA91E7C3AA64E5C10AA1FADE48790C1F844DED10B1FE2D8FF42E437DD86E5081 |
| dist/EnglishQuest-0.1-source.zip | FDB9D860478C8B818371679B522800D81846DA65B7CB4C1CE6A15DAF672A4EB4 |
| englishquest/README.md | 133974A0551BCA489CCB3646E619EF183C020536CBC1B9F66FB2322B33845D2D |
| englishquest/TESTS.md | CE995FC85EF4665C90DCF060C3C6D157264577C2B4DBE3E31F6EBB0A25001ECB |

V0.1 的交互安装默认指向 LocalAppData，并创建桌面快捷方式。学习库也使用 LocalAppData。浏览器端轮询把重复台词的新行 ID 视为新句。异步分词请求可能恰好在开始选词后替换台词。原 TESTS.md 有模拟数据库和浏览器回归记录，没有真实游戏验收记录。

## GSM 安装核对

安装记录、常见用户安装目录及 D/E/F 盘文件检索均未定位到预先安装的 GameSentenceMiner.exe。E:\steam 中存在 Portal 2 等游戏。选用单独运行的开源发行游戏 A Dark Room 与隔离存档进行验收。

官方发布标签 v2026.11.0 与 GSM 源码 package.json 版本一致。下载 Windows unpacked ZIP 至 F:\英语\cache，核对发布 API 提供的 SHA-256 后解包，实际路径 F:\英语\cache\gsm-2026.11.0\GameSentenceMiner.exe，文件版本 2026.11.0.0。压缩包有 405950299 字节，SHA-256 为 c0f2db6eb760416e24f31ac970ae8f851cc8f19c847d2cd00d7be0218015f01f。专用 QA 配置在 F:\英语\tests\gsm-qa。实机启动了 GSM 桌面，托管后端安装版本为 2026.11.0.post2，OBS 回环接口返回 33.0.2。

该版官方便携包未附 resources/.python-version，导致依赖验证报 ENOENT。仅在解包运行副本中补入同版源码的 .python-version（3.13.2）并重启 QA 实例，随后后端启动并创建 gsm.db。下载的 ZIP 保留原样。上游发布页 https://github.com/bpwhelan/GameSentenceMiner/releases/tag/v2026.11.0 。
