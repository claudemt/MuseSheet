# 第三方声库与前端资源归属清单

本清单对应 `config/voicebanks.yaml` 与 `config/asset-sources.json`，用于声库许可核验与发布前核对。声库二进制、训练语料与立绘均不随本项目代码仓库或发布包分发。

## 发布与分发总原则

- 代码以 MIT 发布；`runtime/`、`content/`、`config/config.yaml` 不进入代码包，也不提交到 git。
- **仅链接（link_only）**：不打包、不镜像。用户在声库作者发布页自行下载并安装到 `runtime/assets/runtime/Singers/<install_dir>/`。
- **仅本地（local_only）**：仅保留在已核验的本地运行环境中，不进入资产包，不向第三方再分发；目录缺失时安装/渲染给出明确提示，不阻断其他功能。
- **可再分发（redistributable）**：若后续引入，必须在 `config/asset-sources.json` 登记组件、SHA-256 与 marker，并随包附带 `terms` / `credits` / `LICENSE` 与归属清单。当前仓库未登记任何可再分发声库组件。
- 不删除、不改写声库目录内的 `terms.txt`、`credits.txt`、`credit.txt`、`LICENSE`、`NOTICE` 或作者署名；不提取/复用声库插画或立绘；不修改模型文件与音素表来伪造语言支持。
- 现有本地安装目录中的私有 `runtime/assets/sources.json` 保留原声库组件记录，供已安装环境校验；提交到仓库的 `config/asset-sources.json` 仅含运行环境与乐器组件，不含受限声库。

## 本地已核验声库（11 个）

### 1. Chiaki v1.5（默认多语综合库）

| 项目 | 内容 |
|------|------|
| 标识 / 安装目录 | `Chiaki` / `Singers/Chiaki/` |
| 作者 / 声源 | Chiaki（Chiaki.C） |
| 版本 | v1.5（`character.txt` 为 `Chiaki v1.5`） |
| 来源 | 作者发布页 <https://chiaki.ch>（见 `config/voicebanks.yaml`） |
| 许可 / 规约 | Chiaki 利用規約（`terms.txt`，2026-11-23）；声码器 `chiaki_vocoder 2026.11` 为 Apache-2.0（`dsvocoder/LICENSE`、`dsvocoder/NOTICE.txt`） |
| 语言能力 | `num_lang: 14`，训练语言 ar/de/en/es/fr/it/ja/ko/pl/pt/ru/th/uk/zh；未训练语言（be/bg/ca/eo/fi/gl/haw/hbs/id/la/lo/mi/ms/sw）可经外挂音素器使用但口音明显；fi/la 需 DiffSinger Finnish/Latin 音素器插件 |
| 音色 / 角色 | 单一声库 `01: Chiaki`；`roles` 支持 soprano/alto/tenor/baritone/bass 属声部适配映射，低声部通过音调/音色偏移近似，并非原生男声；建议音域 MIDI 36–88 |
| 多语默认计划 | Chiaki 已接入 `config/config.yaml` 与 `config/config.example.yaml` 的 `voices_by_language` 默认计划：已训练且本项目音素器支持的 en/ja/es/fr/de/it/ko/pt/ru 五声部均用 Chiaki，参数取自 `voicebanks.ROLE_PRESETS`；la 为未训练语言，仅外挂音素器尝试并会触发“非训练支持”告警；yue（粤语）目前无本地声库登记 |
| 训练数据署名 | VocalSet（Julia Wilkins、Prem Seetharaman、Alison Wahl、Bryan Pardo，CC BY 4.0）；Nitech Japanese Speech Database NIT SONG070 F001（Nagoya Institute of Technology，CC BY 3.0）；Chiaki.C 自行录制内容；训练代码 openvpi/SingingVocoders（MIT）、CQT 判别器 Amphion（MIT） |
| 声码器 | NSF-HiFiGAN by Chiaki.C，从头训练，Apache-2.0；商业/修改/再分发允许，需保留 LICENSE/NOTICE；其反逆向与禁止单独再分发条款不适用于声码器 |
| 规约要点 | 允许制作/销售歌曲与商用（含 R-18/政治题材）；须标注 `Vocal: Chiaki`；允许用产出训练衍生模型（免费公开；衍生模型研究/非营利，商用需联系作者）；禁止冒充、诽谤、逆向权重、单独出售/再分发声库本体（应分享官方链接）、提取/复用 shONe 插画或图标、声称官方 |
| 再分发 | **否**，`release_policy: link_only`；仅通过官方发布页链接获取，不进入资产包 |
| 推荐渲染步数 | Acoustic 20、Variance 40、Pitch 10；SHFC 共振峰偏移不建议低于 -7 半音 |

### 2. TIGER DS v106

| 项目 | 内容 |
|------|------|
| 标识 / 安装目录 | `TIGER_DS_v106` / `Singers/TIGER_DS_v106/` |
| 作者 | tigermeat |
| 版本 | v106 |
| 来源 | <https://tigermeat.xyz/#tiger-ds> |
| 许可 / 规约 | 目录附 `credit.txt`，无独立 LICENSE；本地仅用于获准的个人非商业版本 |
| 语言能力 | `use_lang_id: false`，`num_lang: 3`，训练语言 en/ja/zh；实验性语言 es/it/pt/fr 仅词典引用（dictionary_languages 含 en/en-tgm/ja/zh/es/it/pt/fr），dsdict 仅约 4 条词条，G2P 覆盖不足，未在这些语言上训练 |
| 音色 | 01 Fresh / 02 Disco / 03 Electric / 04 Vinyl / 05 Mystic / 06 Glam / 07 Royal |
| 训练数据署名 | 与 Millefeuille（utaufrance）一同训练；Tiny Italian Spanish Dataset（gnloop）；PJS Corpus 标签由 UtaUtaUtau 整理、tigermeat 修订；Kitane Sno Korean Corpus；M4Singer 小部分片段 |
| 再分发 | **否**，`release_policy: local_only`，`commercial_use: false` |

### 3. Alemon (CN&EN&JP) v3.5

| 项目 | 内容 |
|------|------|
| 标识 / 安装目录 | `Alemon` / `Singers/Alemon/` |
| 作者 | Alemon / UG / 久嘉 |
| 版本 | 3.5 |
| 来源 | `character.txt` 指向 <https://github.com/openvpi/DiffSinger>（项目页而非声库单独发布页，需以作者原始发布为准） |
| 许可 / 规约 | 本地目录未附 `terms` / `credits` / `LICENSE`；再分发与商用条款**未核实** |
| 语言能力 | `use_lang_id: true`，`num_lang: 3`，训练语言 zh/en/ja；词典语言 zh/en/ja；默认音素器字段为 `DiffsingerMandarinPhonemizer`，本流程中文使用 `DiffSingerChinesePhonemizer` |
| 推荐音域 | MIDI 48–86，按声部/角色保守估算，尚未经试听实测复核，正式使用前需逐声域校验 |
| 音色 | 1-Amber（normal）、2-Airy（falsetto） |
| 声码器 | `pc_nsf_hifigan_44.1k_hop512_128bin_2025.02`（目录内未附独立声码器许可文件，随 OpenUtau 运行时资产一并核验） |
| 再分发 | **否**，`release_policy: local_only`，`commercial_use: false` |

### 4–11. 中文二游角色声库（8 个）

八个目录共用同一作者与来源，均为普通话单语声库（`use_lang_id: false`、`num_lang: 1`，`DiffSingerChinesePhonemizer`），语言列表即使含 en/ja/ko 字典引用也只按中文能力登记使用。

| 标识 / 安装目录 | 角色名 | 版本 | 音色色名 |
|------|------|------|------|
| `bai2_zhu2` | 白术 | 2.0 | 默认 |
| `di2_lu2_ke4` | 迪卢克 | 2.0 | 默认 |
| `jiu3_tiao2_sha1_luo2` | 九条裟罗 | 2.0 | 默认 |
| `na4_wei2_lai2_te4` | 那维莱特 | 2.0 | 默认 |
| `ning2_guang1` | 凝光 | 2.0 | 默认 |
| `wen1_di2` | 温迪 | 2.0 | 默认 |
| `xiao1` | 魈 | 2.0 | 默认 |
| `zhong1_li2` | 钟离 | 2.0 | 默认 |

- 作者：红血球AE3803；来源：<https://www.ai-hobbyist.com>（`character.txt`）。
- 语言登记：训练语言仅 zh；词典含 en/ja/ko 引用但未训练，非中文语言不做能力承诺。
- 推荐音域（估算，待试听实测复核）：女声库（九条裟罗、凝光）MIDI 55–86；男声库（白术、迪卢克、那维莱特、温迪、魈、钟离）MIDI 40–78。
- 许可 / 规约：目录内未附 `terms` / `credits` / `LICENSE`；角色名称与形象涉及第三方作品，再分发与商用条款**未核实**，一律按 `local_only` 处理，不得再分发、不得作为可下载资产包、不用于商业发布。
- 声码器：NSF-HiFiGAN 系列（`nsf_hifigan_44.1k_hop512_128b` 等）；目录内未附独立声码器许可，随 OpenUtau 运行时依赖核验。
- 说明：以上声库仅用于本地已有安装，不修改目录内任何文件与立绘。

## 开源声库外部评估（未下载 / 未打包）

本节记录联网检索到的外部候选与逐份许可核验状态；**未下载、未打包、未引入**任何外部声库，本地登记表维持 11 个。以下候选均为社区自有条款（custom TOU），无 OSI 标准开源许可；除注明外，包内 `character.yaml` / `dsconfig.yaml` 与声码器依赖均未解压核实。

### 候选对比（核实日期：2026-12-20）

| 候选 | 来源 | 语言 / 声部 | 许可与使用限制（已核实） | 体积 / 获取 | 风险与状态 |
|------|------|-------------|--------------------------|-------------|------------|
| Lotte V — Hoshino Hanami ~AI❤dol~ for DiffSinger | 博客 <https://lottev.moe/author/lottev/>；仓库 <https://github.com/lottev1991/LotteV-Voicebank-Update-Repo>；数据集 <https://github.com/lottev1991/Project-AIdol-Public-English-Dataset> | 女高音；en ≈2h、ja ≈40min 为主记录语言；de/ko/es/zh/la/fr 数据量极小；yue/vi 非官方 | 仓库 `LICENSE-voicebank` + `ToU_EN.md`（GitHub 标 NOASSERTION/Other）：任何创作含商用免事前许可；须署名；不得修改/再分发原始音频；不得整包重新上传（引用原始链接）；移植版分发与商业移植需许可；禁政治/仇恨/非法内容，成人内容须标注且角色 18+。数据集为 CC-BY-SA-4.0，另附条款：未经许可不得公开带该音色的模型、禁 RVC、禁名人/宗教组织关联 | beta DS 包 511.2 MB（GitHub release `v0.0.2b`，HTTP 200）；v1.0 仅 MediaFire，bot 访问 403，可用性未实测 | **建议登记为 link_only 外部推荐**；其余语言试听前不得写入 trained_languages；作者 2026-07 起无限期休更 |
| LIEE : Immortal Idol 'Lilia' / JubiLIEE 2025（MM2.8） | 主页 <https://immortal-idol.carrd.co/>；发布页 <https://github.com/julieraptor/DIFFSINGER-LIEE-Immortal-Idol/releases/tag/MM2.8>；规约 <https://docs.google.com/document/d/1t13WKc7VA2Q3G_MppznbAwhl3vLIL2MNPyjVN3kWDDg/edit?tab=t.0> | 中性角色（genderless），alto/contralto；标称 C3–D5（发布表最佳 C3–G5）；原生 en/fil/ja/es（JubiLIEE 含 la），附加 ko/it/pt/pl/vi/fr/zh；de/ru/it 仅计划或语料提及 | 自有 TOU（2026-11-11 更新，可不经通知变更）：个人/商业/企业使用声库允许，导出音频商用须署名 "LIEE"；**禁售声库本体；未经书面许可不得托管/再分发原始数据或声库**（付费托管须谈分成）；禁用于 AI 变声器/采样包/另建声库；**"不得用于 AI 生成音乐及其他生成式 AI 场景"**；禁色情/政治/宗教立场/仇恨/非法内容。仓库无 LICENSE 文件 | 581.0 MB（GitHub release MM2.8，HTTP 200） | **不引入**，仅保留评估登记；"AI 生成音乐"条款与歌声合成场景存在解释张力，再分发受限 |
| Qixuan 绮萱 v2.7.0 | 仓库 <https://github.com/yqzhishen/qixuan-diffsinger>；规约 <https://github.com/yqzhishen/qixuan-diffsinger/blob/main/terms_of_use/Terms_of_Use.zh-CN.md> | 少女音女声；zh/ja/en，中文为主 | 自有 TOU v2.7.0（中文为准）：产出可商用；公开作品须披露 AI 合成并署名"绮萱"+"DiffSinger"；产出不得入他人训练集/采样；权重（.onnx/.emb）禁逆向/修改/微调/拆分/合并/蒸馏；允许完整副本再分发但不得改权重/须知/人物图，整包分发，配置修改须披露并提供原版；禁售卖或付费订阅合成；仓库无 LICENSE 文件 | 401.2 MB（GitHub release v2.7.0，HTTP 200） | **观察备选**；与现有 8 个中文库定位重叠，暂不引入 |
| Nishiren Gard v2.1 | 仓库 <https://github.com/Gardanana/Nishiren-AI-Diffsinger>；主页 <https://gardanana.nekoweb.org/>；规约 <https://github.com/Gardanana/Nishiren-AI-Diffsinger/blob/main/terms-of-service.md> | 女低音 contralto G3–D5；原生 en/ja；zh/ko/th/id/tl/es/it/pt/fr/de/ru 为 XLS 跨语言外推 | 自有 ToS（TUBS 生成）：**商用须逐次取得作者审批**，非商用免审批；再分发仅限未编辑整包+署名；移植其他程序须审批；禁 SVC 输入；禁 NFT/加密货币；政治/宗教内容禁止；性/暴力内容须许可；作者可随时要求下架；仓库无 LICENSE 文件 | 594.9 MB（GitHub release v2.1，HTTP 200） | **不引入**；商业审批前置、再分发受限；th/id/pt-br 音素器为第三方插件，未随运行时就位 |
| ~~nyaru_diffsinger（HuggingFace）~~ | <https://huggingface.co/fox7005/nyaru_diffsinger> | 未标注 | 无许可；仅 381.3 MB `.ckpt`（PyTorch 权重），无 `character.yaml`/`dsconfig.yaml`/ONNX 模型 | 381.3 MB | **排除**：OpenUtau 运行时不兼容、许可缺失 |
| BRAPA 男声 Reo / Kyoumishii / Umidaji | <https://www.teambrapa.com.br/reo> ；<https://www.teambrapa.com.br/kyoumishii> ；索引 <https://github.com/openutau/svs-index> | 男声/中性，pt/en/ja/es；索引标签 male | 模型站与 GitHub `Team-BRAPA` 模型仓库均未附许可文件，条款原文本轮未核实 | 未取包 | **不引入**；列为后续许可核查项；项目男声 en/ja 缺口目前仍无已核实候选 |

### 评估口径与结论

- 本轮只记录公开发布页、仓库与规约原文；未点击下载、未复制到 `runtime/`、未在 `config/asset-sources.json` 登记。
- **无候选达到 `redistributable` 标准**：均为自有条款，禁止原样再分发或需审批；`asset-sources.json` 继续不登记任何 `singer-*` 组件。
- 当前唯一合规的外部推荐路径为 **`link_only`**：仅登记作者发布页链接，由用户自行下载安装到 `runtime/assets/runtime/Singers/<install_dir>/`，不打包、不镜像。本轮可登记候选为 Lotte V Hanami；LIEE、Nishiren Gard、Qixuan 暂不引入。
- 后续若考虑引入任一外部声库，须先补齐：原始许可条款、商用与再分发权、训练语料来源、音素器/词典覆盖；下载后核对 `character.yaml`/`dsconfig.yaml`/模型与音素清单完整性，样句试听确认咬字后再把对应语言写入 `trained_languages`；受限或条款不明者继续保持 `link_only` / `local_only`，不进入代码包。

## 运行时与依赖归属

- OpenUtau 无头运行时、Piper、NSF-HiFiGAN 声码器、Python 科学计算栈等依赖的许可沿用 `runtime/` 内各目录的 `LICENSE` / `NOTICE` 与 `app/web/vendor/` 现有归属声明，不在本清单重复。
- OpenUtau 内嵌音素器类名沿用上游实际字符串，例如 `DiffSingerFrenchMillfeuillePhonemizer`、`DiDiffSingerGermanMarzipanPhonemizerr`；不修改运行时 DLL。

## G2P、词典与发音数据归属（可选前端）

以下组件仅作为可选后端或参考数据。未安装额外 Python 包时自动退回内置规则与随项目提供的试听样例 `config/pronunciation-examples.yaml`。本机（2026-12-20）已安装：gruut 2.4.0（含 `gruut_lang_{en,fr,de,es,it,pt,ru}` 语言包）、phonemizer 3.6.0、espeak-ng 1.52.0（winget 安装，`C:\Program Files\eSpeak NG`，GPL-3.0）。epitran 因 `editdistance` 需 MSVC 编译且无 cp313 Windows wheel 未能安装，仍走回退。
> 注：gruut 2.4.0 / gruut-ipa 0.13.0 的 wheel 误带顶层 `tests/` 包，会遮蔽本项目 `tests`；已在两套 Python 环境中把该目录改名为 `_tests_shadow_gruut`（升级 gruut 后需重做）。

| 组件 | 许可 | 用途与归属 |
|------|------|------|
| epitran | MIT | 多语字形到 IPA 规则 G2P，可选后端 |
| gruut | MIT | 多语音素与韵律，可选后端 |
| espeak-ng / phonemizer | 开源（espeak-ng GPL-3.0；phonemizer GPL-3.0） | 100+ 语言 G2P 兜底，可选后端；仅在用户环境自行安装时调用 |
| CMUDict | BSD 风格 | 英语整词发音词典，可选数据 |
| WikiPron | CC BY-SA 4.0 | 多语（含粤语/中文）发音词典参考，可选数据；派生数据须保留相同许可与署名 |
| CLDR / IPA 通行描述 | Unicode CLDR 许可 / 公开标准 | 语言区域、字符与音系规则参考 |

使用任一可选后端时，须在其发布物中保留对应 LICENSE 与署名；不要将 WikiPron 派生词典以不兼容许可混入 MIT 代码包。

## 选库与告警约束

- 语言 × 声部选库优先级：逐曲显式 `voices` → 语言计划 `voices_by_language` → 配置默认计划 → `voicebanks.resolve_default()` → 内置兜底计划；每次回退、无匹配、音色未知、音域越界或实验性字典覆盖都在渲染前汇总为明确告警。
- 不静默用中文声库替代非中文请求：无匹配时告警并说明回退来源；中文声库只在中文或无语言标记的兜底路径使用。
- 声库缺失时仅提示安装目录与 `voicebanks.yaml` 中登记的来源，不自动下载受限声库。

## 发布前核对

1. `config/asset-sources.json` 不含任何受限 `singer-*` 组件；每个保留组件均有 `url`、`sha256` 与 `marker`。
2. 代码包无 `runtime/`、`content/`、`config/config.yaml` 或声库二进制。
3. 本地 `runtime/assets/runtime/Singers/*/terms.txt`、`credits.txt`、`credit.txt`、`LICENSE`、`NOTICE` 原样保留。
4. 曲目使用 Chiaki 时，作品说明或导出元数据保留 `Vocal: Chiaki` 署名。
5. 本清单与 `config/voicebanks.yaml` 的许可、语言、再分发字段一致。
