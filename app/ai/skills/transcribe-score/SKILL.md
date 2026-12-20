---
name: transcribe-score
label: 逆向校谱
description: 对照 reference/ 中的原始 PDF、图片、OCR/PhotoScore XML 或 MIDI 修复当前草稿，适合从乐谱 PDF 逆向还原与校谱。
allowed-tools: Read, Glob, Grep, mcp_list, mcp_get, mcp_call
---
# 逆向校谱

用于用户提供原始 PDF / 图片 / OCR 文件，要求按原谱还原或校对当前 MusicXML 草稿。

## 步骤
1. 读 `info.json`、`selection.json`，确认目标范围（全谱或选区）。
2. 查看 `reference/` 目录及其 `manifest.json`（如存在），读取其中可读的 XML/文本/PDF/图片。
3. 读 `score-outline.md`、`score-index.json` 或 `score.context`，了解当前草稿的每个小节与音符 ID。
4. 先读 `skills/audit-score/SKILL.md` 的 QA 清单，按七类核对原谱与草稿：XML 结构/节奏、歌词与语言、音素器、音域与音高、重叠起音、渲染状态、PDF 出版质量；阻断项先报告，不凭空补音或改时值绕过重叠。
5. 关键命令细节见 `COMMAND_REFERENCE.md`；按以下顺序校对并通过 MCP 工具 `score.propose_commands` 提交：
   - 结构：小节数量、拍号、调号、反复/结尾、速度标记（注意速度单位可能是附点四分音符/二分音符，`beatUnit` 与 `dots` 不能丢）。
   - 逐系统、逐小节比对：音高、临时记号、时值、附点、连音、和弦、声部。
   - 标记：歌词、圆滑线、延音线、渐强渐弱、力度、演奏法、文字。
   - 某小节错误过多时用 `write-passage` 重写整小节；零散错误用 `batch` 内的 `pitch` / `rhythm` / `lyric` / `mark` / `span` 等命令修复。

## 输出
- 不凭空补写原谱看不到的音符；模糊/被遮挡处保留现状并说明不确定。
- 每次提出修改都基于当前草稿的真实小节索引、谱表与音符 ID。
- 回复用简洁中文，说明已核对的小节范围、确定修正、仍需人工确认的地方与“审查结论”；列出需在命令行执行的复核命令（`wash check`、`wash audit`、`wash pdf`、`quality_audit pdf`、音频 pipeline），没有证据则标“未验证”。
