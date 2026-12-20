# 校谱与工作流

[浏览器校谱](#浏览器校谱) · [AI 助手与技能](#ai-助手与技能) · [命令行工作流](#命令行工作流) · [文件与恢复](#文件与恢复) · [记谱与排版](#记谱与排版) · [人声与渲染](#人声与渲染)

MuseSheet 以每首曲目的 MusicXML 为唯一权威谱。编辑、打印 PDF、MP4 和成品预览共用同一套浏览器 A4 渲染器与 PDF.js 预览页面。

## 浏览器校谱

### 曲目与预览

- 曲目位于 `content/<曲名>/`，权威谱为 `<曲名>.musicxml`，成品与曲目同名。原件使用 `-orig.pdf`、`-orig.png`、`-orig.mid`、`-orig.midi` 或 `-orig.sib`。
- 英文曲名按空格分词，每词首字母大写；中文保留原题。识谱初稿可另存为 `-ocr.xml`。
- 「原谱」面板展示原件：PDF 使用内置 PDF.js 查看器，支持翻页、缩放、适宽/适页、双页、文本层与键盘导航；图片直接显示；MIDI 与 Sibelius 工程提供下载。
- 曲库、任务输出和成品 PDF 都通过同一查看器打开，不依赖浏览器内置 PDF 插件。

### 编辑与试听

- 单击曲库或按 `Ctrl+O` 打开曲目；单击谱面选择音符、休止或小节。
- `A`–`G` 连续录入，`N` 进入录入，`Esc` 结束；方向键移动或改音，`Shift` 扩选，`Ctrl+↑/↓` 改八度。
- 小键盘 `1`–`6` 为时值（三十二分到全音符），`7/8/9` 为还原、升、降奏，`0` 为休止，`.` 为附点。`Ctrl+Alt+K` 打开悬浮小键盘，`F7`–`F12` 切换布局。
- `Ctrl+Alt` 加键或属性对话框编辑谱号、速度、拍号和调号；`S`、`H`、`Shift+H` 创建圆滑线与渐强/渐弱线。
- 整曲移调用「移调」按钮：按半音数（`Alt+Shift+↑/↓` 每次 ±1 半音）或目标调移调；移调按新调号重算各声部调号、等音拼写与临时记号作用域，整次操作可一步撤销，应用后自动复核音域告警。
- 单击空白选小节，`Shift` 扩展，`Ctrl` 选全谱小节；拖框跨谱表选段。`Ctrl+C/X/V` 复制、剪切、粘贴段落；`Delete` 清空音符，双击 `Delete` 删除小节。
- `L` 或 `Ctrl+L` 编辑歌词；歌词面板可按声部、词行逐音编辑或粘贴整段填入，支持音节、延续与中文逐字分配。
- 和弦用 `Shift+A`–`G` 加音，`Alt+1`–`9` 加上方音程，配合 `Shift` 加下方音程；MIDI 同时按多个音可一次输入和弦。
- 顶栏仅保留播放/暂停按钮与声部选择。播放从最近一次选中的音符或小节起点开始（`Home` 从头播放，`Esc` 停止），不会从上一次暂停处续播；试听过程自动跟踪当前系统并显示播放线。导出 MP3 时可在对话框选择声部、电平及有无唱词。
- 「审查」检查拍数、记号端点、实际排版碰撞与页边溢出；「原谱」中的「词位」可定位当前歌词对应的符头。
- 「声部」控制显示与导出的谱表；「乐器」分配各谱表音色。谱页按 A4 纵向显示，`Ctrl+滚轮` 或 `Ctrl++/−` 缩放，`Ctrl+0` 恢复 100%。

### 保存与导出

- 「保存」将草稿写回权威 MusicXML；磁盘文件被外部修改时先确认冲突。「重载」读取磁盘新版本，未保存草稿仍可恢复。
- 「导出」默认勾选 PDF、MP3、MP4、MIDI，按需取消；题目、作曲、作词和演奏提示统一排版，速度、拍号、谱号等标题信息由编辑器维护。
- 选定部分谱表时，PDF 只包含所选谱表，其余格式覆盖全谱；预览、打印和导出使用同一窗口划分与排版参数。
- 成品不带编辑者或软件署名；曲目目录只保留同名成品，任务产物位于 `runtime/editor/`。

## AI 助手与技能

- AI 功能运行在共享运行时 ShareAgent（`app/vendor/shareagent/`，服务端适配层为 `app/ai/project.yaml`、`app/ai/plugin.py`；stdio MCP 桥接为 `app/vendor/shareagent/runtime/mcp.py`）。顶栏 AI 按钮打开侧栏面板（`/vendor/shareagent/shareagent.js`），支持对话、技能与 AI 工作流（全谱精修 `clean-score`、片段改写 `rewrite-passage`、逆向校谱 `transcribe-score`、只读谱面审查 `audit-score`）；直接选中小节、音符或跨谱表片段时，面板会把选区摘要与当前草稿会话/版本/revision 一并作为请求上下文发送。对话与运行状态保存在项目目录 `.shareagent/`（服务发现文件 `.shareagent/server.json`）。
- 每次运行（对话或工作流）会在 `.shareagent/runs/<run_id>/context/` 下生成只读上下文快照：`info.json`、`selection.json`、`score-outline.md`、精简 `score-index.json`、`draft.musicxml`、`COMMAND_REFERENCE.md`、`AI_SCORE_WORKFLOW.md`、`skills/<name>/SKILL.md` 与只读原谱参考 `reference/`（`-orig.*`、`-ocr.xml`、`-photoscore.xml` 等）；选区快照与索引仍做了字段精简与上限控制。
- 运行通过 stdio MCP 桥接（`python -u app/vendor/shareagent/runtime/mcp.py --root .`）访问通用 MCP 工具（`project.info`、`skills.*`、`files.*`、`changes.*`、`workflows.*`、`web.*`）与项目 MCP 工具：`score.context`（当前任务上下文）、`score.propose_commands`（校验并提议乐谱命令）；`changes.propose` 仅传 `commands`/`score_commands` 时也会转发到乐谱命令流程。命令参考 `COMMAND_REFERENCE.md` 随运行上下文提供，可通过 `files.read` 读取。AI 不直接写文件、不运行 shell、不保存草稿；只读上下文与 `reference/` 和 `skills/` 均不可写。
- 乐谱修改以自定义 Change（`kind: "score_commands"`）提议：插件在草稿锁下使用 core 对基线 `draft.musicxml` 完整校验命令（`batch` 最多 4096 条、命令数据上限 2 MB；整段重写用 `write-passage`；整曲移调用 `transpose_score`，须单独一条命令），校验失败直接拒绝；通过后把结果 MusicXML 缓存到 `.shareagent/cache/previews/<change_id>.musicxml`（及索引/摘要元数据），供主编辑器待确认预览与预览窗口（`/api/ai/changes/<id>/preview?start=&count=`）渲染只读谱面。新提议的 `score_commands` Change 会自动在主编辑器中显示为待确认的 AI 修改预览（横幅注明尚未应用、只读），不会修改草稿。
- 修改不会自动应用：用户在 Change 卡片点击“预览效果”查看待应用谱面（可翻页），点击“应用”时插件校验草稿 revision/version 是否仍与生成基线一致，冲突则报错且绝不覆盖较新的编辑；成功则在草稿锁下调用编辑器 `Draft._apply` 写入当前草稿（可撤销、保留历史），随后清理预览缓存并刷新主编辑器为已应用的草稿。保存仍由顶部“保存”按钮显式落盘，不会自动改动 `content/` 中的权威谱；丢弃修改会在清理预览缓存后让主编辑器恢复真实草稿，撤销修改也会清理预览缓存。
- 内置技能位于 `app/ai/skills/<name>/SKILL.md`：`clean-score`（全谱清理/打谱收尾）、`rewrite-passage`（选区片段改写/作曲）、`transcribe-score`（对照 PDF/OCR 逆向校谱）、`audit-score`（只读发布前 QA）；技能只提供建议性操作指引，只读参考。完整命令协议见 `app/ai/COMMAND_REFERENCE.md`。
- 所有 AI 修改与审查都必须自动执行 `audit-score` 的七类 QA 清单（见下节“质量审查（QA）”），提交前自审并在回复中给出“审查结论”；阻断项先报告，不得用改时值等方式绕过；没有 QA 证据时标“未验证”。

### 质量审查（QA）

发布前按以下七类逐项审查，阻断项必须先解决，告警项必须逐条列出并说明处理。`audit-score` 技能、各修改技能与 AI 通用说明均已固化这套流程。

| 类别 | 审查内容 | 复核入口 |
|------|----------|----------|
| XML 结构与节奏 | `score-partwise` 可解析；`divisions`/`duration`/`backup`/`forward`/`offset` 一致；逐小节时值等于拍号；part 小节数、符值、和弦休止、声部缺口/叠加、连线与符梁端点 | `check_compat --publish`、`wash check`、`wash audit` |
| 歌词与语言 | 逐音歌词对齐、`syllabic`/`extend`、重复词行 `print-object="no"`；乱码/占位字；`vocal_languages` 全曲覆盖与多语切换；发音登记是否命中；`words_unknown` 逐条解释 | `check_compat --publish`、`wash audit`、音频 pipeline 报告 |
| 音素器 | 语言到音素器/映射的接线、回退语言与范围、缺失 phoneme、音素边界；回退必须显式记录 | 音频 pipeline 日志与 `report.json` |
| 音域与音高 | 按声部、谱号、八度移位核对实际发声音高与声库音域；越界、八度错位、未定音高打击乐/说白单列 | `check_compat --publish`、`vocal_qa.json`、`report.json` |
| 重叠起音 | 同谱表同 `voice` 的同拍重叠、和弦分声部；需要时用 `divisi`/`vocal_unison` 正确分轨，不得改音符时值掩盖 | `wash audit`、音频 preflight/render 日志 |
| 渲染状态 | `report.status` 仅接受 `ok` 或 `ok-with-warnings`；`blocked:preflight/analyze/render/verify/vocal-qa/qa` 为阻断；检查 `vocal_qa.json` 的 errors/octave/glissandi_unverified、音频 QA 的时长/LUFS/静音/首尾/削波与 `delivery.json` 摘要一致性 | `python -m app.score2audio.cli pipeline <musicxml>`、`wash audit` |
| PDF 出版质量 | `editor-pdf-proof.json` 的 `renderer=editor-a4`，源/PDF 摘要与当前文件一致，阻断性 `engraving_findings` 为空（`short_engraved_wedge` 可记告警）；`validation.ok=true` 且 A4 页面、字体嵌入、纯矢量无位图、无缺字、页内不溢出、首页标题、页码、小节号全部通过，`bar_numbers_not_detected` 等告警逐页确认；目检标题/署名/页边距/连谱线/连梁/歌词对齐 | `wash pdf`（自动校验）、`python -m app.tools.quality_audit pdf [曲名]` |

- 阻断项：解析失败、`TIMELINE_ERRORS`/`TEXT_ERRORS`、`hard` 项、任何 `blocked:*`、`vocal_qa` 错误或未验证的八度/滑音、`pdf_validation` 失败、阻断性 `engraving_findings`、PDF 与当前 MusicXML 摘要不一致、缺页码/缺字体/位图/缺字/越界/缺标题；`short_engraved_wedge`、`bar_numbers_not_detected` 等告警必须逐条列出并人工确认。
- 告警项：`voice_not_padded`、`duplicate_lyric_row`、`playback_symbol_review`、`words_unknown`、`ok-with-warnings` 的音频 QA 告警；必须在审查结论中按小节、谱表与声部逐条列出接受理由。
- 验收顺序：`check_compat --publish`/`wash check` → `wash audit` → 音频 pipeline（含 `vocal_qa.json`）→ `wash pdf`（内部自动校验）→ `quality_audit pdf` 全库或单曲 → 逐页目检 PDF；任何一步没有运行证据都写“未验证”，不得声称通过。

## 命令行工作流

在项目目录激活虚拟环境（`runtime\.venv\Scripts\activate`），或把 `python` 换成 `runtime\.venv\Scripts\python.exe`。命令中的 `<曲名>` 按实际曲目替换，含空格时加引号。

```powershell
python -m app.tools.wash status                  # 查看曲目与成品状态
python -m app.tools.wash audit "<曲名>"           # 生成单曲或全库质量审阅
python -m app.tools.wash import "<曲名>" --src "<粗谱.musicxml>"
python -m app.tools.wash inspect "<曲名>"         # 生成谱表裁切与复核资料
python -m app.tools.wash fix "<曲名>" --fixes "<fixes.csv>"
python -m app.tools.wash check "<曲名>"           # 检查 MusicXML 导入往返与兼容性
python -m app.tools.wash layout "<曲名>"          # 统一版面与换行
python -m app.tools.wash pdf "<曲名>"             # 用共享 A4 渲染器打印 PDF 并自动执行出版级校验
python -m app.tools.quality_audit pdf "<曲名>"            # 独立复核单曲或全库 PDF 本体与摘要一致性
python -m app.tools.wash midi "<曲名>"            # 生成 MIDI
python -m app.tools.wash publish "<曲名>" --stage-only
python -m app.tools.wash publish "<曲名>" --run --from-stage "<暂存目录>"
python -m app.tools.score_review transpose "<曲名>.musicxml" 2 --fifths 1 -o "out/transpose-check/<曲名>-G大调.musicxml"
```

- `transpose` 按半音数整曲移调，`--fifths` 可锁定目标调号（仅单调号曲目且须与半音数一致）；调号、等音拼写与临时记号按新调性重算，移调后须复核人声音域并重新生成 PDF 与音频。
- `fix` 的 CSV 表头为 `measure,part,idx,old_pitch,new_pitch,comment`；`idx` 按该小节该声部有音高符头顺序计数，`old_pitch` 用于校验，`new_pitch` 可写音名、MIDI 音高或半音偏移。
- 识谱与扫描：`python -m app.tools.wash extract "<曲名>"` 提取矢量谱；`python -m app.tools.wash scan "<曲名>"` 裁切扫描页和谱表。需要时按单曲标定字体与谱表位置。
- `python -m app.tools.wash --help` 列出全部子命令；`app/tools/` 还提供 `check_compat`、`score_review`、`normalize_layout` 等独立检查工具。
- `publish --stage-only` 生成整套暂存成品与校验；`--run` 完成正式发布。发布要求权威谱、演奏配置、外部输入与成品摘要一致，并保留 `delivery.json` 供曲库判断成品是否最新。

## 文件与恢复

- 曲目目录保留权威谱、原件与成功交付的成品；草稿与撤销记录、日志、暂存文件和任务状态位于 `runtime/editor/`。
- 运行配置 `config/config.yaml` 首次安装时由 `config/config.example.yaml` 创建；逐曲表演配置位于 `content/.performances.yaml`。
- 声库、刻谱器和合成引擎位于 `runtime/assets/`，可由 `app/build/install.ps1 -Only <组件>` 安装；完整资产可用 `MUSESHEET_ASSET_RELEASE` 或 `runtime/assets/_release/`。
- 启动和任务日志显示在 `start.bat` 窗口或编辑器「任务」面板；停止服务按 `Ctrl+C`。

## 记谱与排版

### MusicXML 与音乐内容

- 使用 `score-partwise`；按 `divisions` 统一换算 `duration`、`backup`、`forward` 与 `offset`。逐声部核对起音、时值、拍号和弱起，临时升降号与 `alter` 一致。
- 整曲移调按新调号重算各声部 `<key>`，按最近八度与等音拼写改写音高；临时记号按小节、谱表、音名八度作用域重写，避免残留还原号、多余升降号与错误拼写。
- 谱号八度用 `clef-octave-change`，乐段八度用成对 `octave-shift`；实际发声音高写入 `pitch`。核对低八度高音谱号与打击乐谱。
- 钢琴等多声部按谱表和 `voice` 核对；和弦成员共享起音，旋律与伴奏不得错位或重叠。跨谱表符梁须属同一 part 与逻辑 voice。
- 符梁、连音组和 `time-modification` 按原谱核对，保留原印分组；装饰音、倚音、琶音、震音、滑音、踏板和延音分别检查起止锚点。
- 唱词按符头逐音对照，使用 `syllabic` 与 `extend` 表示音节和延音；词行按谱表、声部和 `lyric@number` 对齐，必要时用 `print-object="no"` 隐藏重复词行。
- 说白、演唱、拍手等用演奏方式区分并保持独立声部；速度按印刷拍单位换算，附点拍单位须保留；发卡线、力度和表情按实际拍点与谱表归属核对。
- 反复、结尾、Segno、Fine、Coda、To Coda 与 D.C./D.S. 同时核对印刷标记和播放展开顺序。

### 版式与验收

- 编辑、PDF 与 MP4 共用 A4 页面；中文优先宋体，拉丁文字优先 Times New Roman，缺字体时使用系统衬线字体。
- 谱首统一排列标题、副标题、作曲/作词、演奏提示与首拍速度；演奏提示位于速度之后，作曲者右对齐。
- 钢琴大谱表用大括号并标注乐器名；可隐藏整组休止谱表，但需要标明完整编制时保留开场谱表。
- 文字、力度、连线和八度线避开符头、歌词与页边；页内分配可通过逐曲 `engraving` 参数及 `system_starts`、`page_starts` 调整。
- 每次修订先核对编辑器预览与最新 PDF，再逐页放大检查密排、跨页、记号端点和文字遮挡。`wash pdf` 的校样报告包含 `renderer`、谱源与成品摘要、`engraving_findings` 与 `validation`（A4 页面、字体嵌入、纯矢量无位图、无缺字、页边距与页内不溢出、首页标题、页码、小节号）；PDF 校验未通过时 `wash pdf` 失败且不覆盖旧成品。交付前另跑 `python -m app.tools.quality_audit pdf` 复核 PDF 本体与摘要一致性，报告应分别说明静态检查结果、自动校验结果与人工目检结论。
- 打印页脚居中显示“当前页 / 总页数”，正文下边距预留 15mm，页码距下边缘 6.5mm；标题、副标题、作曲/作词、演奏提示位于谱首，小节号位于各系统开头，连谱线与连梁、歌词对齐按逐曲 `engraving` 参数验收。
- 分页后每页系统在可用高度内纵向均分：系统间距从 2.5mm 起弹性增加（常规页上限 34mm、带标题首页上限 70mm），多余留白上下均分，单系统页垂直居中；不拉伸谱表本体、不溢出页面且不压页码。
- 未闭合的渐强/渐弱线在起始小节末补闭合，避免延续成长斜线横穿后续系统并遮挡文字或小节号。

## 人声与渲染

- 逐曲设置在 `content/.performances.yaml`，全局设置在 `config/config.yaml`。常用项包括 `divisi`、`vocal_unison`、`vocal_languages`、`rhythmic_voice`、`english_pronunciations`、`mandarin_pronunciations`、`subharmonics` 和 `engraving`。
- `divisi` 按谱表与 `voice` 分轨，同 voice 和弦分音可用文件小节、拍点、谱表与 MIDI 音高定位；共用词行时各声部保留各自词位。
- `vocal_languages` 指定语言及按小节、tick 切换的区间；说白可由本地语音或系统音色按节奏合成，整曲任务串行执行。
- 验收分别检查谱面、逐音 MIDI、分轨音频与最终混音；稳定半频等已定位问题登记到 `subharmonics` 并复测。

转写底稿、比较图、复核裁切和报告放在 `runtime/editor/`。保留原件、权威谱、现有成品与交付校验；草稿与任务资料可由编辑器随时重建。
