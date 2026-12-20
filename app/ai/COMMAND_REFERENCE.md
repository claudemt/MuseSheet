# MuseSheet 编辑命令参考（通过 score.propose_commands 提交）

推荐通过 MCP 工具 `score.propose_commands` 提交命令：`commands` 是命令数组，或 `{"commands": [...]}`，或单个命令对象，也可以是 `{"type": "batch", "commands": [...]}`；不需要修改时不要调用工具。只读审查不要提交命令。

所有命令都只作用于当前草稿快照；MuseSheet 会先用 core 校验整组命令，校验通过后生成待确认的 `score_commands` Change，由用户确认才应用到草稿（可撤销，不会自动保存）。上下文目录为只读参考，请勿直接编辑任何文件。

## 基本约定

- 音符 id 格式：`partIndex:measureIndex:ordinal`，全部从 **0** 开始。
  - `partIndex`：声部/谱表组序号（对应 score-outline.md 的 `Part N` / `partIndex`）。
  - `measureIndex`：小节索引（0 开始，**不是**谱面印刷的小节号 number）。
  - `ordinal`：该小节 XML 中 `<note>` 的顺序（包含和弦成员与休止符）。
- 一个和弦由多个 note 组成：主音（不带 chord 标记）和成员（`"chord": true`）。要移动整个和弦时，通常只需修改主音音高或用 `transpose` 指向主音；修改和弦成员时使用成员的 id。
- 时值单位：四分音符 = 1；二分 = 2；全音符 = 4；八分 = 0.5；十六分 = 0.25；附点二分 = 3；附点四分 = 1.5。`onset`、`duration` 用该单位的有理数字符串。
- `step` 为 A–G；`alter` 为 -2、-1、-0.5、0、0.5、1、2（分别表示重降、降、四分降、还原、四分升、升、重升）；`octave` 为 0–9。
- 整组命令会自动重排符梁并重新索引 note id；**一组 batch 中后面的命令必须使用前面命令执行后的 note id**（如果前面命令改变了音符数量/顺序，先用 `document` 重新读取或把改动拆成多次建议）。
- `transpose_score`（整曲移调）、`metadata` 和 `measure`（插入/删除小节）必须作为**单独的一条命令**，不能和其它命令一起放进 batch，一次也只能有一条。

## AI 工作区与定位

- `selection.json`：当前选区、焦点音符、焦点小节与分组；用户说“选区/这里/这几小节”时以此为准。
- `score-outline.md`：全谱可读大纲；`score-index.json`：精简机器可读索引（省略重复/派生字段，适合 Grep/Read 精确查询）。
- `info.json`：曲目、版本、谱表、速度与参考文件摘要。
- `skills/<name>/SKILL.md`：全谱精修、片段改写、逆向校谱、谱面审查等技能流程，动手前先读。
- `reference/`：只读原谱参考文件（原始 PDF/图片、`-ocr.xml`、`-photoscore.xml` 等），只读不改。
- 上下文目录只读；不要编辑任何文件、不要运行 shell 命令。乐谱修改只通过 MCP 工具 `score.propose_commands`（或 `changes.propose` 仅传 `commands`/`score_commands`）提交。

## 常用命令

### 1. 修改音高 `pitch`
```json
{"type": "pitch", "id": "0:3:2", "step": "F", "alter": 1, "octave": 4}
{"type": "pitch", "id": "0:3:2", "delta": 2}
{"type": "pitch", "id": "0:3:2", "step": "E", "alter": 0, "octave": 4, "tie": "detach"}
```
- `delta` 为半音移调（-127..127）；指定 `step`/`alter`/`octave` 为绝对记谱音高。
- 不能直接对休止符使用 `pitch`；请用 `insert` 把休止替换为音符。
- `tie: "detach"` 会先断开与该音相连的延音线。

### 2. 显式临时记号 `accidental`
```json
{"type": "accidental", "id": "0:3:2", "step": "F", "alter": 1, "octave": 4}
```
- 与 `pitch` 类似，但会写出对应的临时记号。
- `clear-accidental`: `{"type": "clear-accidental", "id": "..."}` 清除显示临时记号并按上下文重新推算。
- `respell`: `{"type": "respell", "id": "..."}` 等音转换（如 F# ↔ Gb）。
- `accidental-style`: `{"type": "accidental-style", "id": "...", "style": "cautionary", "value": "yes"}`；`style` 为 `cautionary`（提醒记号）或 `parentheses`（括号），`value` 为 `yes`/`no`，省略则切换。
- 选定范围移调：`{"type": "transpose", "ids": ["0:0:0", "0:0:1"], "delta": 2}`。

### 整曲移调 `transpose_score`
```json
{"type": "transpose_score", "delta": 2}
{"type": "transpose_score", "delta": -1, "fifths": 4}
```
- 作用于全曲所有 part、谱表、和弦成员、延音链与装饰音；节奏、时值、连音、力度、歌词与其他记号不变。
- `delta` 为非零整数半音（-127..127；界面提供 ±1..12，可重复执行）；`fifths` 可选，为 -7..7 的目标调号升降数，仅用于单一调号的曲目，且必须与 `delta` 的音程一致。
- 调号与各音的等音拼写会一起重算：自动选择不超过 7 个升降号的调性与记谱音程，清掉旧临时记号，只在偏离新调号或小节内先前记谱时写出必要的还原/升降记号。
- 整曲移调必须是单独一条命令（不能和其它命令一起放进 batch），一次应用形成一个可撤销的原子编辑；MIDI 音高越界（0–127）会整条拒绝并报错。
- 移调后必须按新音高重新执行 `audit-score`：重点核对人声音域/八度告警与 `vocal_qa.json`，并重新生成 PDF 与音频；不能把旧的渲染或 PDF 证据当作有效结果。

### 3. 节奏与录入
`rhythm`：修改现有音符/休止符时值。
```json
{"type": "rhythm", "id": "0:0:0", "duration": 1.5}
```
- `duration` 为单个可书写时值（0.25、0.5、0.75、1、1.5、2、3、4 等）；结束位置后面必须有同声部空间，`"overwrite": true` 可覆盖后面的休止/音符（不能覆盖和弦、连音、带记号音符）。
- 和弦所有成员时值必须一致；带延音线或连音组的音符不能直接改时值。
- 时值变短时自动用休止补足；时值变长需要后续空间。

`insert`：把休止符替换成音符，或输入和弦成员/倚音基础。
```json
{"type": "insert", "id": "0:0:2", "step": "C", "alter": 0, "octave": 5, "duration": 1}
{"type": "insert", "id": "0:0:0", "step": "E", "alter": 0, "octave": 4, "chord": true}
```
- 目标为休止符时必须提供 `step`/`octave`；可带 `duration` 先设置时值。
- `"chord": true` 表示在和弦主音上添加一个和弦成员（目标 id 是主音），不能对休止使用。
- 可选附加：`articulations`（最多 4 个，值如 `staccato`/`accent`/`tenuto`/`strong-accent`）、`marks`（`[{"mark":"trill-mark"},{"mark":"fermata","orientation":"inverted"},{"mark":"tremolo","strokes":3}]`）、`dynamic`（如 `mf`）、`text`（表情文字）、`explicit: true`（写出临时记号）。

`rest` / `delete`：把音符变成休止或删除。
```json
{"type": "rest", "id": "0:0:2"}
{"type": "rest", "id": "0:0:0", "wholeChord": true}
{"type": "delete", "id": "0:0:2"}
```
- `rest` 可带 `duration` 先改时值；`wholeChord: true` 把整个和弦变成一个休止。
- 普通音符建议用 `rest`；`delete` 也会把普通音符变成休止，但倚音会被直接移除。

`clear`：把一组音符/一小节片段清成休止。
```json
{"type": "clear", "ids": ["0:0:0", "0:0:1", "0:0:2"]}
{"type": "clear-passage", "range": {"start": 3, "end": 5, "staves": [[1, 1], [1, 2]]}}
```
- `clear` 也可用 `id` + `end` 清除同一小节同声部连续区间；`bars: true` + `id`/`end` 清除小节范围内该谱表；`system: true` 清除所有谱表。
- `clear-passage` 按小节范围与谱表列表清空为整小节休止；`staves` 为 `[partIndex, staff]`（staff 从 1 开始）。

`tuplet`：建立连音组。
```json
{"type": "tuplet", "id": "0:1:0", "end": "0:1:2", "actual": 3, "normal": 2}
```
- `end` 可省略（单个音符会被均分成 actual 个连音位置）；起止必须同小节、同声部、同拍值且连续。
- 不能包含已有连音或延音线的音符。

`rebeam`：整理符梁。
```json
{"type": "rebeam", "mode": "reset", "ids": ["0:0:0", "0:0:1", "0:0:2"]}
{"type": "rebeam", "mode": "fill", "range": {"start": 0, "end": 3, "staves": [[0, 1]]}}
```
- `mode` 为 `reset`（按拍子重新分组）或 `fill`（补齐可连梁的音群）。

### 4. 整段重写 `write-passage`（片段改写 / 整小节校谱推荐）
```json
{"type": "write-passage",
 "range": {"start": 4, "end": 5, "staves": [[0, 1]]},
 "events": [
   {"measure": 4, "at": 0, "duration": 1, "pitch": "C4", "lyric": "La", "syllabic": "begin",
    "articulations": ["staccato"], "dynamic": "mf", "text": "dolce", "stem": "up"},
   {"measure": 4, "at": 1, "duration": 1, "pitch": "E4", "chord": ["G4", "C5"]},
   {"measure": 4, "at": 2, "duration": 2, "rest": true},
   {"measure": 5, "at": 0, "duration": 3, "pitch": "F#4", "voice": "1"},
   {"measure": 5, "at": 3, "duration": 1, "rest": true}
 ],
 "spans": [
   {"mark": "slur", "from": {"measure": 4, "staff": 1, "at": 0},
    "to": {"measure": 4, "staff": 1, "at": 1}, "placement": "above"}
 ]}
```
- 语义：先清空 `range` 指定的小节范围与谱表，再按 `events` 写入新内容；未在 `events` 中出现的已清空“谱表+小节”会保留整小节休止。
- `range` 与 `clear-passage` 相同：`start`/`end` 为 0 起始小节索引（单次最多 128 小节）；`staves` 为 `[partIndex, staff]`，staff 从 1 开始。
- `events` 最多 4096 项。每项字段：
  - `measure`：必填，小节索引（必须落在 `range.start..range.end` 内）。
  - `part` / `staff`：可选；目标范围内只有一个声部/谱表时可省略，否则必须明确。
  - `at`：小节内起点（单位同 duration），默认 0；`duration`：必填，单个可书写时值（休止符可自动拆分长时值）。
  - `pitch`：音名字符串（`"C4"`、`"F#4"`、`"Bb3"`、`"F##4"`、`"Bbb3"`）或 `{"step":"C","alter":1,"octave":4}`；或写 `"rest": true` 表示休止。
  - `chord`：与主音同时发声的音名数组（最多 15 个），如 `["E4","G4","C5"]`。
  - `voice`：可选；**同一谱表、同一小节目前只支持一个声部**，同一组事件里 voice 必须一致。
  - 可选：`lyric`、`verse`、`syllabic`、`extend`、`elision`（歌词）；`articulations`、`marks`、`dynamic`、`text`、`explicit`（同 `insert`）；`stem`: `"up"`/`"down"`。
- 完整覆盖：同一谱表+小节中给出的事件必须从拍点 `0` 开始、首尾相接，合计时值等于该小节长度；出现空缺、重叠或不足一整小节会报错。
- `spans` 最多 256 项；`from`/`to` 端点写 `{"measure": 0, "staff": 1, "voice": "1", "part": 0, "at": 0}`（`part`/`staff`/`voice` 在无歧义时可省略，`at` 默认 0）；`mark` 与 `span` 命令一致（`tie`/`slur`/`glissando`/`slide`/`tremolo`/`crescendo`/`diminuendo`/`pedal`/`8va`/`8vb`/`15ma`/`15mb`），可带 `placement`、`remove` 等。
- 写入后会自动整理受影响声部的符梁，并完整重排 note id；后续命令若引用新写入的音符，请基于重排后的 id 或改为拆分为多次生成。
- 只清空用 `clear-passage`；只改几个音用 `pitch`/`rhythm`/`lyric` 等更轻量。

### 5. 歌词 `lyric`
```json
{"type": "lyric", "id": "0:0:0", "text": "晨光", "verse": "1", "syllabic": "begin"}
{"type": "lyric", "id": "0:0:1", "text": "", "verse": "1"}
{"type": "lyric", "id": "0:0:2", "text": "光", "verse": "1", "extend": true}
{"type": "lyric", "id": "0:0:3", "text": "", "verse": "1", "elision": ["一", "起"]}
```
- `verse` 默认 `"1"`；`syllabic` 为 `single`/`begin`/`middle`/`end`。
- `text` 为空且无 `extend`/`elision` 时删除该行歌词；`extend` 可为 `true`/`false` 或 `start`/`continue`/`stop`。
- 休止符不能直接加歌词；`unpitched` 音符可以。

### 6. 记号、力度、文字与速度 `mark`
```json
{"type": "mark", "id": "0:0:0", "mark": "staccato"}
{"type": "mark", "id": "0:0:0", "mark": "trill-mark", "placement": "above"}
{"type": "mark", "id": "0:0:0", "mark": "staccato", "remove": true}
{"type": "mark", "id": "0:0:0", "mark": "mf"}
{"type": "mark", "id": "0:0:0", "mark": "words", "text": "dolce", "placement": "above"}
{"type": "mark", "id": "0:0:0", "mark": "tempo", "bpm": 72, "beatUnit": "quarter"}
{"type": "mark", "id": "0:0:0", "mark": "tempo", "beatUnit": "half", "dots": 1, "bpm": 60}
{"type": "mark", "id": "0:0:0", "mark": "mf", "remove": true}
```
- 发音记号：`accent`、`strong-accent`、`staccato`、`staccatissimo`、`tenuto`、`detached-legato`、`spiccato`、`breath-mark`、`caesura`、`falloff`、`doit`。
- 装饰音记号：`trill-mark`（别名 `trill`）、`mordent`、`inverted-mordent`、`turn`、`inverted-turn`、`delayed-turn`、`tremolo`（`strokes`: 1–8）。`tremolo` 对已有单音震音再次设置可修改线数。
- 其他记号：`fermata`（`orientation`: `upright`/`inverted`，可放在休止上）、`arpeggiate`（别名 `arpeggio`，`direction`: `up`/`down`）、`non-arpeggiate`（`orientation`: `top`/`bottom`）。
- 力度记号：`p, pp, ppp, pppp, ppppp, pppppp, f, ff, fff, ffff, fffff, ffffff, mp, mf, sf, sfp, sfpp, fp, rf, rfz, sfz, sffz, fz, n, pf, sfzp`；默认放在下方，可带 `"placement": "above"`。
- 文字记号：`mark: "words"`（或 `"text"`）配合 `"text"`；默认在上方，可带 `"placement"`。
- 速度记号：`mark: "tempo"`，目标音符的 onset 就是速度位置，也可用 `"at"` 指定小节内拍位。`bpm` 是四分音符速度（15–500），除非指定 `beatUnit` + `dots`（此时 `bpm` 是该拍值的速度）；也支持 `perMinute` 直接写印刷值。例如二分音符=60 写 `{"beatUnit":"half","bpm":60}` 或 `{"beatUnit":"half","dots":1,"bpm":60}`。
- `"remove": true` 移除对应记号（动态只移除该位置对应的那个力度；tempo 会移除该拍位速度）。

### 7. 连线与跨音记号 `span`
```json
{"type": "span", "id": "0:0:0", "end": "0:0:1", "mark": "tie"}
{"type": "span", "id": "0:0:0", "end": "0:2:3", "mark": "slur"}
{"type": "span", "id": "0:0:0", "end": "0:3:0", "mark": "crescendo"}
{"type": "span", "id": "1:4:0", "end": "1:6:2", "mark": "pedal"}
{"type": "span", "id": "0:8:0", "end": "0:10:3", "mark": "8va", "placement": "above"}
{"type": "span", "id": "0:0:0", "end": "0:1:0", "mark": "slur", "remove": true}
```
- `mark` 可用：`tie`、`slur`、`glissando`、`slide`、`tremolo`、`crescendo`、`diminuendo`、`pedal`、`8va`、`8vb`、`15ma`、`15mb`。
- 起止必须同一声部；`tie` 只能连接同声部、同音高、紧邻（前音结束 = 后音开始）的音符；`tremolo` 端点需同声部、同时值、相邻。
- `crescendo`/`diminuendo`/`pedal`/`8va`/`8vb`/`15ma`/`15mb` 按起止拍位跨小节；两端在同一谱表和声部。
- 若该起止位置已有相同线条，再执行同一条命令会移除它；`"remove": true` 只在能精确匹配时移除。
- `placement` 可指定 `above`/`below`。

### 8. 谱号、调号、拍号 `attribute`
```json
{"type": "attribute", "id": "0:0:0", "mark": "key", "fifths": -1, "mode": "major"}
{"type": "attribute", "id": "0:0:0", "mark": "time", "beats": "4", "beatType": 4}
{"type": "attribute", "id": "0:0:0", "mark": "time", "beats": "3+2", "beatType": 8}
{"type": "attribute", "id": "1:0:0", "mark": "clef", "sign": "F", "line": 4}
{"type": "attribute", "id": "1:0:0", "mark": "clef", "sign": "G", "line": 2, "octaveChange": -1}
```
- `key`: `fifths` 为 -7..7，`mode` 可选 major/minor/none/dorian/phrygian/lydian/mixolydian/aeolian/ionian/locrian；作用于所有声部该小节。
- `time`: `beats` 为整数或 `3+2` 组合，`beatType` 为 2 的幂（1–64）；作用于所有声部，要求后续小节拍长兼容（不兼容时需先调整）。可选 `"scope": "selection"` 只改变选区拍号。
- `clef`: `sign` 为 `G`/`F`/`C`/`percussion`；`line` 1–5；`octaveChange` -2..2。作用于目标音符所在谱表。

### 9. 小节线 `barline`
```json
{"type": "barline", "id": "0:3:0", "mark": "repeat-end"}
{"type": "barline", "id": "0:0:0", "mark": "ending-start", "number": "1"}
{"type": "barline", "id": "0:0:0", "mark": "repeat-end", "remove": true}
```
- `mark`: `repeat-start`、`repeat-end`、`ending-start`、`ending-stop`、`ending-discontinue`、`double`、`final`。
- `number` 仅用于房子记号（`"1"` 或 `"2"`）。作用于所有声部的对应小节。

### 10. 乐段结构与反复跳转 `structure`
```json
{"type": "structure", "start": 3, "end": 6, "mark": "repeat"}
{"type": "structure", "start": 3, "end": 3, "mark": "ending-1"}
{"type": "structure", "start": 7, "end": 7, "mark": "ending-2"}
{"type": "structure", "start": 11, "end": 11, "mark": "final"}
{"type": "structure", "start": 7, "end": 7, "mark": "segno"}
{"type": "structure", "start": 15, "end": 15, "mark": "to-coda"}
{"type": "structure", "start": 20, "end": 20, "mark": "fine"}
{"type": "structure", "start": 0, "end": 0, "mark": "dc-fine"}
{"type": "structure", "start": 3, "end": 5, "mark": "clear"}
```
- `start`/`end` 为 0 起始小节索引（作用于所有声部）。
- `mark`: `repeat`、`ending-1`、`ending-2`、`double`、`final`、`segno`、`coda`、`fine`、`to-coda`、`dc-fine`、`ds-fine`、`dc-coda`、`ds-coda`、`clear`。
- 跳转记号放在 `end` 所在小节（`segno`/`coda` 放在 `start` 所在小节）；`clear` 清除 `start..end` 内反复/房子/跳转。

### 11. 小节增删 `measure`（必须单独使用）
```json
{"type": "measure", "id": "0:3:0", "action": "insert-after"}
{"type": "measure", "id": "0:3:0", "action": "insert-before"}
{"type": "measure", "id": "0:3:0", "action": "delete"}
{"type": "measure", "id": "0:3:0", "end": "0:5:0", "action": "delete"}
```
- `id` 指向目标小节内任意音符；`delete` 可带 `end` 指定范围（至少保留一个小节）。
- 要求所有乐器声部小节数对齐；删除区域不能包含反复边界/跳转/跨小节延音线/连线；插入位置不能有跨小节延音线。
- 不能和其它命令放在同一 batch。

### 12. 声部与符干
```json
{"type": "voice", "id": "1:2:0", "voice": 2}
{"type": "stem", "id": "0:0:0", "value": "up"}
{"type": "stem", "id": "0:0:0"}
```
- `voice`: 1–16；目标声部在该时段不能已有音符/休止；带延音线或圆滑线的音符需先处理连线。
- `stem`: `value` 为 `up`/`down`，省略则切换；作用于整个和弦。

### 13. 曲目信息 `metadata`（必须单独使用）
```json
{"type": "metadata", "title": "新标题", "subtitle": "第一行\n第二行", "composer": "作曲者", "credits": ["词：...", "曲：..."], "openingWords": "Andante", "replaceOpeningWords": "原谱首提示"}
```
- 支持字段：`title`（≤100 字，非空）、`subtitle`（多行，每行 ≤120 字，最多 6 行，空则清除）、`composer`（多行，每行 ≤100 字，最多 12 行）、`credits`（多行列表或换行字符串，每行 ≤120 字，最多 12 行）、`openingWords`（≤80 字，谱首演奏提示）、`replaceOpeningWords`（替换前确认的旧提示）。
- `metadata` 必须是整组命令中唯一的一条。

### 14. 乐器/音色 `instrument`
```json
{"type": "instrument", "part": "P2", "program": 0}
{"type": "instrument", "part": "P1", "staff": 1, "program": "voice-female"}
{"type": "instrument", "part": "P2", "program": null}
```
- `part` 为 index.parts[].id（如 `P1`），`staff` 可选（1 起始）；`program` 为 MIDI 音色编号、`voice-male`/`voice-female` 或 `null` 清除覆盖。用于改变回放音色，不改变记谱内容。

## 批量与错误处理

- `{"type": "batch", "commands": [ ... ]}`：1–4096 条顺序执行；若某条失败整批不生效。单次提交的命令 JSON 上限 2 MB。
- 预校验失败时不会产生待应用修改；请根据错误修正命令后重新调用 `score.propose_commands`。常见原因：note id 不存在（改用了印刷小节号而非 0 起始索引）、对休止符用了 `pitch`、时值不可书写/后续空间不足、拍号与后续小节长度冲突、连音线/连线端点不合法、`metadata`/`measure` 放进了 batch。
- 若不确定目标，请重新阅读 selection.json 与 score-outline.md，不要猜测 id。
