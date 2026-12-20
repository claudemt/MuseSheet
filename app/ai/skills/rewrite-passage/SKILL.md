---
name: rewrite-passage
label: 片段改写
description: 按选区或指定小节重写/编配某一段音乐，保持拍号、调号、声部与歌词约束，生成可直接应用的完整命令。
allowed-tools: Read, Glob, Grep, mcp_list, mcp_get, mcp_call
---
# 片段改写

用于用户要求“改写这几小节 / 重新编配选中的旋律 / 作曲续写 / 换一种和声或织体”。

## 步骤
1. 读 `selection.json` 与 `info.json`。若用户说“这里 / 选中 / 这几小节”，默认目标就是选区摘要中的小节范围与谱表；不要把改写扩展到选区之外，除非用户明确要求。
2. 读 `score-outline.md` / `score-index.json` 或 `score.context` 核对目标小节的拍号、调号、速度、现有声部与歌词。
3. 若目标小节有多个谱表，只改 `selection.json` 中选中的谱表；未选中的谱表保持原样。
4. 先读 `skills/audit-score/SKILL.md` 的 QA 清单，核对目标片段的拍号/时值、歌词与语言、音素器、音域与重叠起音；重叠起音必须拆声部或保持单声部，不得改变音符时值掩盖冲突。
5. 命令细节见 `COMMAND_REFERENCE.md`，通过 MCP 工具 `score.propose_commands` 提交：
   - 整段重写用高层命令 `write-passage`：`range` 指定小节起止与谱表，`events` 从每小节拍点 `0` 开始连续覆盖到小节长度，`spans` 写圆滑线/渐强/踏板等。
   - 每个事件可含：`measure`、`at`（默认 0）、`duration`（必须是可写成单个音符的时值）、`pitch`（如 `"C4"`、`"F#4"`、`"Bb3"`）、`chord`（同时发声的音名数组）、`rest`、`voice`、`lyric/verse/syllabic/extend`、`articulations`、`marks`、`dynamic`、`text`、`explicit`、`stem`。
   - 同一谱表同一小节只用一个声部；需要休止时给 `rest: true`，长休止会自动拆分。
   - 小改动不必整段重写：可组合 `pitch`、`rhythm`、`insert`、`delete`、`transpose`、`rebeam`、`mark`、`span`、`lyric` 等精确命令。
   - 只清空用 `clear-passage`。

## 输出
- 尊重调性、拍号、速度、乐器音域与既有旋律动机；旋律、低音与和声进行要合理。
- 原文有歌词时保留歌词对位，除非用户要求改写歌词。
- 回复用简洁中文说明改写了哪些小节、核心音高/和声/节奏变化与“审查结论”，不要粘贴整份 JSON 或命令列表；仍需命令行复核 `wash check`、`wash audit`、`wash pdf`、`quality_audit pdf` 与音频 pipeline 时逐项标明，没有证据则写“未验证”。
