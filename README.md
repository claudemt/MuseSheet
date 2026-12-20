<p align="center">
  <img src="https://img.shields.io/badge/Windows-支持-blue?logo=windows" alt="Windows | 支持">
  <img src="https://img.shields.io/badge/AI-MCP%E6%8E%A5%E5%8F%A3-7c3aed" alt="AI | MCP接口">
  <img src="https://img.shields.io/badge/本地-工作台-16a34a" alt="本地 | 工作台">
</p>

<h1 align="center">MuseSheet</h1>
<p align="center"><b>乐谱编辑与导出工作台</b></p>

---

## ✨ 功能

| 功能 | 说明 |
|------|------|
| 📄 **原谱与成品预览** | 内置离线 PDF.js，统一预览原谱 PDF、现有成品 PDF 和所选谱表 PDF；原谱也支持图片与下载 |
| 🎼 **网页校谱** | A4 浏览器谱面，支持键盘与 MIDI 录入、和弦、歌词面板、结构记号和段落剪贴 |
| 🔍 **谱面审查** | 检查拍数、实际排版碰撞、力度线端点、疑似漏词和页边溢出，定位到具体小节 |
| 🎧 **播放试听** | 顶栏单击播放/暂停与声部选择，从最近选中的音符或小节开始播放，自动滚动当前系统并显示播放线 |
| 📥 **导出成品** | 默认导出 PDF、MP3、MP4、MIDI；PDF 可只打印所选谱表，编辑器与打印共用同一套渲染器 |

---

## 🚀 快速上手

**Windows：** 安装 Python 3.13，并准备 Edge 或 Chrome。

```bash
git clone https://github.com/claudemt/MuseSheet.git
cd MuseSheet
install.bat
start.bat
```

首次运行 `install.bat` 会创建 `runtime/.venv` 并安装依赖；之后运行 `start.bat` 启动本地服务，就绪后打开 `http://127.0.0.1:8765/`。服务窗口需保留，按 `Ctrl+C` 停止。

把原谱与 MusicXML 放入 `content/<曲名>/`，再从浏览器曲库打开：

```text
content/<曲名>/
  <曲名>.musicxml      权威谱
  <曲名>-orig.pdf      原谱（也可为 .png / .mid / .midi / .sib）
  <曲名>.pdf           导出成品（同名生成 MIDI、MP3、MP4）
```

英文曲名按空格分词并逐词首字母大写，例如 `As Long As I Have Music`。个人设置位于 `config/config.yaml`，运行时资产位于 `runtime/assets/`。

编辑器操作、导出规则、命令行洗谱与记谱排版要求见 [docs/AI_SCORE_WORKFLOW.md](docs/AI_SCORE_WORKFLOW.md)，源码分层与入口见 [docs/架构.md](docs/架构.md)。

混音导出默认在开头保留 1.0 秒前导静音，避免首个起音被截断；可在 `config/config.yaml` 的 `mix.pre_roll` 调整。

---

## 🤝 贡献

识谱纠错、排版细节、键盘操作和声库适配，都欢迎提 Issue 和 PR。

---

<p align="center">
  <b>如果这个项目对你有帮助，欢迎 ⭐ Star ⭐ 让更多人看到</b>
</p>
