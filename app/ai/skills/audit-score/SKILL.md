---
name: audit-score
label: 谱面审查
description: 只读执行发布前质量审查：检查 MusicXML 结构、歌词与语言、音素器、音域、重叠起音、渲染状态与 PDF 出版质量，按严重级别给出诊断与处理建议，不生成编辑命令。
allowed-tools: Read, Glob, Grep, mcp_list, mcp_get, mcp_call
---
# 谱面审查

用于“看看哪里有问题 / 审查整份谱子 / 交付前验收 / 检查为什么渲染或导出失败”。本技能只读，不提交 Change，不修改任何文件。

## 取证

1. 读 `info.json`、`selection.json`、`score-outline.md`、`score-index.json` 或 `score.context`，确认曲名、草稿版本、revision、选区与谱表。
2. 读 `reference/`（如存在）核对原谱、OCR 或 MIDI 依据。
3. 检查上下文目录或运行目录中可读的 QA 证据：`report.json`、`vocal_qa.json`、`delivery.json`、`editor-pdf-proof.json`、`quality-audit.json`。记录证据是否存在、是否对应当前 MusicXML 与最终成品；不能读取时明确标为“未验证”。

## 必查类别

| 类别 | 检查点 | 阻断条件 |
|------|--------|----------|
| XML 结构与节奏 | `score-partwise` 可解析；`divisions`、`duration`、`backup`、`forward`、`offset` 一致；各小节时值等于拍号；各 part 小节数一致；无非法符值、和弦混休止、声部缺口或叠加；延音、圆滑、连音、符梁、八度线、踏板线端点正常 | `TIMELINE_ERRORS`、解析失败、小节时值不符、`hard` 项 |
| 歌词与语言 | 歌词逐音对应、`syllabic`/`extend` 正确、重复词行按需 `print-object="no"`；无乱码或占位字；`vocal_languages` 覆盖全曲；多语切换与 `pronunciations`/`english_pronunciations`/`mandarin_pronunciations` 命中 | `TEXT_ERRORS`、歌词与词行错位、语言缺失、未解释的 `words_unknown` |
| 音素器 | 核对语言到音素器/映射的接线、回退语言与范围、缺失 phoneme 或音素边界；不把自动回退静默视为通过 | 音素器不可用、关键歌词无音素、未说明的回退 |
| 音域与音高 | 按声部、谱号、八度移位核对实际发声音高与声库音域；整曲移调后必须按新音高重新核对声库音域与八度告警；检查越界、八度错位、未定音高打击乐/说白 | 超出声库音域、八度错位、应发声却无音高 |
| 重叠起音 | 同谱表同 `voice` 的同拍重叠、和弦内多声部、分声部起音；需要时使用 `divisi`/`vocal_unison` 正确分轨，不得靠改音符时值掩盖 | 未拆分重叠导致渲染阻断、声部被覆盖 |
| 渲染状态 | `report.status` 必须为 `ok` 或 `ok-with-warnings`；检查 `vocal_qa.json` 的 errors、octave、glissandi_unverified 与音频 QA 的时长、LUFS、静音、首尾、削波 | `blocked:preflight`、`blocked:analyze`、`blocked:render`、`blocked:verify`、`blocked:vocal-qa`、`blocked:qa`、vocal QA 错误、成品摘要 stale |
| PDF 出版质量 | `editor-pdf-proof.json` 的 `renderer` 为 `editor-a4`；`source_sha256` 与当前 MusicXML 一致、`pdf_sha256` 与当前 PDF 一致；`validation.ok` 为 true 且 A4 页面、字体嵌入、纯矢量、无缺字、页内不溢出、首页标题、页码、小节号全部通过；阻断性 `engraving_findings` 为空（`short_engraved_wedge` 可记告警），`bar_numbers_not_detected` 等告警逐页确认是否为标题页/无小节页；另目检标题、作曲/作词、页边距、连谱线、连梁、歌词对齐 | 校验未通过、阻断性 findings 非空、摘要不一致、缺字体/位图/缺字/越界/缺页码、未重新生成 PDF |

## 命令行复核

在项目根目录由命令行或具备 shell 的执行者运行；AI 在编辑器内不运行 shell，不能伪造结果。

```powershell
runtime\.venv\Scripts\python.exe -m app.tools.check_compat "content\<曲名>\<曲名>.musicxml" --publish
runtime\.venv\Scripts\python.exe -m app.tools.wash check "<曲名>"
runtime\.venv\Scripts\python.exe -m app.tools.wash audit "<曲名>"
runtime\.venv\Scripts\python.exe -m app.tools.wash pdf "<曲名>"
runtime\.venv\Scripts\python.exe -m app.tools.quality_audit pdf "<曲名>"
```

- `wash pdf` 内部执行 `check_compat --publish`、编辑器 A4 渲染与 PDF 出版级校验；校验失败时不得覆盖旧 PDF。
- `quality_audit pdf` 既校验 PDF 本体，也校验校样报告与当前 MusicXML/PDF 摘要是否一致；不带曲名时检查全库。
- 音频交付另核对 `python -m app.score2audio.cli pipeline "<content 下的 musicxml>"` 生成的 `report.json` 与 `vocal_qa.json`。

## 判定与输出

- 先给结论：`通过`、`有告警通过` 或 `阻断`。
- 用固定表格按“类别 / 结果 / 证据与位置 / 处理建议”汇报上述七类；未验证项写明缺失证据与需执行的复核命令。
- 所有阻断项优先列出，精确到印刷小节号与内部小节索引、谱表/声部、part 与字段；告警项逐条说明接受理由或需人工确认之处。
- `ok-with-warnings` 不算阻断，但必须列出每条告警；`blocked:*`、校验失败或证据过期一律视为阻断。
- 只读审查不提交 Change，不声称已修改、已保存或已重新导出；需要修改时只给建议或另起修改流程。