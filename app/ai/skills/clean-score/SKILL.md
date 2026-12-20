---
name: clean-score
label: 全谱精修
description: 从头到尾检查并清理整份乐谱的打谱/OCR 问题，批量修正节奏、音高、临时记号、连线、歌词与排版标记。
allowed-tools: Read, Glob, Grep, mcp_list, mcp_get, mcp_call
---
# 全谱精修

用于用户要求“清理全谱 / 精修整份谱子 / 检查所有小节 / 打谱收尾”。用户未选定小节时也可以覆盖全谱。

## 步骤
1. 读 `info.json`、`selection.json`，确认曲目、版本、当前选区与用户是否只要求局部处理。
2. 读 `score-outline.md` 快速掌握结构；需要精确定位时读 `score-index.json` 或 `score.context`，核对真实 note id、小节索引与谱表。
3. 若 `reference/` 存在，优先对照其中的原始 PDF、OCR/PhotoScore XML 或 MIDI。
4. 先读 `skills/audit-score/SKILL.md` 的 QA 清单，按其中七类核对当前上下文与已有 QA 证据：XML 结构/节奏、歌词与语言、音素器、音域与音高、重叠起音、渲染状态、PDF 出版质量。发现阻断项先报告，不提交绕过修复；不得靠改音符时值掩盖重叠起音。
5. 命令语法与限制见 `COMMAND_REFERENCE.md`；逐项检查以下问题：
   - 小节时值是否与小节长度、拍号一致；休止、连音、符梁是否符合拍点。
   - 音高/临时记号/调号拼写：多余升降号用 `clear-accidental` 或 `respell`，整段移调用 `transpose`，整曲移调用 `transpose_score`（单独一条命令）；移调后必须按新音高复核人声音域并重新生成 PDF/音频。
   - 连线系统：延音线、圆滑线、渐强渐弱、八度线、踏板线是否成对且范围合理。
   - 表情与文字：力度、速度、演奏法、装饰音、歌词是否有 OCR 残留、重复或错位；歌词与语言切换、音素器回退与 `words_unknown` 需逐项说明。
   - 节奏明显损坏且逐音修改成本高时，用 `write-passage` 一次写回整小节/整段。
6. 全谱同类的简单修复优先合并为一个 `batch`（最多 4096 条命令）；复杂重写可按小节段拆成多个 `write-passage`，仍放在同一组命令中，通过 MCP 工具 `score.propose_commands` 提交。
7. 提交后给出只读审查结论：列出仍存在的阻断/告警与需在命令行执行的复核（`wash check`、`wash audit`、`wash pdf`、`quality_audit pdf`、`score2audio.cli pipeline`）；没有证据时标“未验证”，不声称渲染或 PDF 已通过。

## 输出
- 不改动作曲意图；没有把握的音符/和声不要凭空重写，保留并在回复里按小节（印刷编号与小节索引）说明疑点。
- 修复必须可验证：只使用当前草稿确实存在的音符 ID、小节范围与谱表。
- 回复用简洁中文，按“已修改 / 发现但未改 / 审查结论 / 建议下一步”列出小节范围与改动摘要；不要粘贴整份 JSON 或命令列表。
