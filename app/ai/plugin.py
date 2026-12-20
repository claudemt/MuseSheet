from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from ..storage import draft_lock
from . import context as score_context
from ..vendor.shareagent.runtime import APIError, PluginBase, util
from ..vendor.shareagent.runtime.changes import public_change as _public_change


MAX_COMMANDS = 4096
MAX_COMMANDS_BYTES = 2 * 1024 * 1024
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\Z")
HASH_RE = re.compile(r"[0-9a-f]{64}\Z")
MAX_REFS_BYTES = 200 * 1024 * 1024
MAX_REF_BYTES = 80 * 1024 * 1024


def _alter_text(alter: Any) -> str:
    mapping = {"-2": "♭♭", "-1": "♭", "-0.5": "𝄳", "0": "", "0.5": "𝄲", "1": "♯", "2": "♯♯"}
    try:
        value = float(alter or 0)
    except (TypeError, ValueError):
        return ""
    return mapping.get(str(int(value) if value.is_integer() else value), "")


def _pitch_text(command: dict) -> str:
    if "delta" in command:
        try:
            delta = int(command["delta"])
        except (TypeError, ValueError):
            return f"移调 {command.get('delta')}"
        sign = "+" if delta >= 0 else ""
        return f"移调 {sign}{delta} 半音"
    step = command.get("step", "?")
    return f"{step}{_alter_text(command.get('alter'))}{command.get('octave', '?')}"


def _describe_command(command: dict) -> str:
    kind = str(command.get("type") or "")
    target = command.get("id") or ""
    if kind == "pitch":
        return f"修改音高 {target} → {_pitch_text(command)}"
    if kind == "accidental":
        return f"写入临时记号 {target} → {_pitch_text(command)}"
    if kind == "transpose":
        ids = command.get("ids") if isinstance(command.get("ids"), list) else []
        return f"批量移调 {len(ids)} 个音符 {command.get('delta')} 半音"
    if kind in ("transpose_score", "transpose-score"):
        delta = command.get("delta")
        sign = "+" if isinstance(delta, int) and delta >= 0 else ""
        suffix = f"，目标调 fifths={command.get('fifths')}" if command.get("fifths") is not None else ""
        return f"整曲移调 {sign}{delta} 半音{suffix}（全部声部，单独一条命令）"
    if kind == "lyric":
        text = command.get("text", "")
        verse = command.get("verse", "1")
        if text:
            return f"设置第 {verse} 段歌词 {target} → “{text}”"
        return f"清除第 {verse} 段歌词 {target}"
    if kind == "rhythm":
        return f"修改时值 {target} → {command.get('duration')} 拍"
    if kind == "insert":
        if command.get("chord"):
            return f"添加和弦音 {target} → {_pitch_text(command)}"
        return f"录入音符 {target} → {_pitch_text(command)}"
    if kind == "rest":
        suffix = "（整个和弦）" if command.get("wholeChord") else ""
        return f"改为休止 {target}{suffix}"
    if kind == "delete":
        return f"删除 {target}"
    if kind == "clear":
        ids = command.get("ids")
        if isinstance(ids, list):
            return f"清除 {len(ids)} 个音符为休止"
        return f"清除声部片段 {target}"
    if kind == "clear-passage":
        rng = command.get("range") or {}
        return f"清空第 {rng.get('start')}–{rng.get('end')} 小节选中谱表"
    if kind == "write-passage":
        rng = command.get("range") or {}
        events = command.get("events") if isinstance(command.get("events"), list) else []
        spans = command.get("spans") if isinstance(command.get("spans"), list) else []
        suffix = f"，{len(spans)} 条连线" if spans else ""
        return f"重写第 {rng.get('start')}–{rng.get('end')} 小节选中谱表（{len(events)} 个事件{suffix}）"
    if kind == "mark":
        mark = command.get("mark")
        if command.get("remove"):
            return f"移除记号 {mark} {target}"
        if mark == "tempo":
            unit = command.get("beatUnit") or command.get("beat_unit") or "quarter"
            dots = command.get("dots", 0)
            value = command.get("bpm") if command.get("bpm") is not None else command.get("perMinute")
            return f"设置速度 {target} → {unit}{'.' * int(dots or 0) if isinstance(dots, int) else ''} = {value}"
        if mark in ("words", "text"):
            return f"添加文字记号 {target} → “{command.get('text', '')}”"
        return f"设置记号 {mark} {target}"
    if kind == "span":
        return f"设置{command.get('mark')} {target} → {command.get('end', '')}"
    if kind == "tuplet":
        end = f" → {command.get('end')}" if command.get("end") else ""
        return f"建立 {command.get('actual', 3)}:{command.get('normal', 2)} 连音 {target}{end}"
    if kind == "attribute":
        mark = command.get("mark")
        if mark == "key":
            return f"设置调号 {target} 小节 fifths={command.get('fifths')}"
        if mark == "time":
            return f"设置拍号 {target} → {command.get('beats')}/{command.get('beatType')}"
        if mark == "clef":
            return f"设置谱号 {target} → {command.get('sign')} 线 {command.get('line', '')}"
        return f"修改属性 {target}"
    if kind == "barline":
        return f"设置小节线 {target} → {command.get('mark')}"
    if kind == "voice":
        return f"调整声部 {target} → {command.get('voice')}"
    if kind == "measure":
        action = command.get("action")
        labels = {"insert-after": "之后插入小节", "insert-before": "之前插入小节", "delete": "删除小节"}
        return f"{labels.get(action, action)}（{target}）"
    if kind == "metadata":
        fields = [key for key in ("title", "subtitle", "composer", "credits", "openingWords")
                  if key in command]
        return "修改曲目信息：" + "、".join(fields) if fields else "修改曲目信息"
    if kind == "instrument":
        return f"调整乐器音色 {command.get('part', '')} → {command.get('program')}"
    if kind == "structure":
        return f"设置乐段结构 第 {command.get('start')}–{command.get('end', command.get('start'))} 小节 → {command.get('mark')}"
    if kind == "stem":
        return f"调整符干 {target} → {command.get('value') or '切换'}"
    if kind == "respell":
        return f"等音转换 {target}"
    if kind == "accidental-style":
        return f"临时记号样式 {target} → {command.get('style')}"
    if kind == "rebeam":
        return f"整理符梁（{command.get('mode', 'reset')}）"
    if kind == "clear-accidental":
        return f"清除临时记号 {target}"
    if kind == "paste" or kind == "paste-passage":
        return f"粘贴谱段 {target}"
    if kind == "move-span":
        return f"移动连线端点 {target}"
    return str(kind) + (f" {target}" if target else "")


def _summary_lines(commands: list[dict]) -> list[str]:
    lines: list[str] = []
    for command in commands:
        if isinstance(command, dict) and command.get("type") == "batch" and isinstance(command.get("commands"), list):
            inner = command["commands"]
        else:
            inner = [command]
        for item in inner:
            if isinstance(item, dict):
                lines.append(_describe_command(item))
    if len(lines) > 60:
        return [*lines[:60], f"… 另有 {len(lines) - 60} 项修改"]
    return lines


class MuseSheetPlugin(PluginBase):

    def __init__(self, root: str | Path, host: Any = None):
        super().__init__(root, host=host)
        self._run_meta: dict[str, dict[str, Any]] = {}
        self._meta_lock = threading.RLock()

    def _asset_path(self, *parts: str) -> Path | None:
        path = self.root.joinpath(*parts)
        try:
            if path.is_file() and not path.is_symlink():
                return path
        except OSError:
            pass
        return None

    def _asset_text(self, *parts: str) -> str:
        path = self._asset_path(*parts)
        if path is None:
            return ""
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def _runtime(self):
        host = self.host
        runtime = getattr(host, "runtime", None) if host is not None else None
        if runtime is None:
            raise APIError(503, "项目服务未运行。", "host_unavailable")
        return runtime

    def _resolve_draft(self, *, session_id: str = "", song: str = "", run_id: str = ""):
        meta = self._run_meta.get(str(run_id or "")) if run_id else None
        if meta is not None:
            draft = meta.get("draft")
            if draft is not None:
                if song and getattr(getattr(draft, "song", None), "name", None) != song:
                    raise APIError(409, "草稿曲目不一致，重新打开曲目。", "ai_song")
                return draft
            session_id = session_id or str(meta.get("session") or "")
            song = song or str(meta.get("song") or "")
        host = self.host
        workspace = getattr(host, "workspace", None) if host is not None else None
        if workspace is not None:
            drafts = getattr(workspace, "sessions", None)
            if session_id:
                if isinstance(drafts, dict) and session_id in drafts:
                    return drafts[session_id]
                lookup = getattr(workspace, "session", None)
                if callable(lookup):
                    try:
                        return lookup(session_id)
                    except Exception as exc:
                        message = str(exc) or "未打开曲目。"
                        raise APIError(404, message, "ai_session") from exc
                raise APIError(404, "未打开曲目。", "ai_session")
            if song and isinstance(drafts, dict):
                for draft in drafts.values():
                    if getattr(getattr(draft, "song", None), "name", None) == song:
                        return draft
            current = getattr(workspace, "current", None)
            if current is not None:
                return current
            if isinstance(drafts, dict) and len(drafts) == 1:
                return next(iter(drafts.values()))
        host = self.host
        if host is not None:
            draft = getattr(host, "draft", None)
            if callable(draft):
                draft = draft()
            if draft is not None:
                return draft
        raise APIError(409, "未打开曲目。", "ai_session")

    @staticmethod
    def _state_draft(draft) -> tuple[dict, bytes]:
        data = getattr(draft, "data", None)
        if not isinstance(data, dict) or "history" not in data:
            raise APIError(409, "未打开曲目。", "ai_session")
        state = draft.state()
        return state, draft.bytes()

    def _preview_dir(self) -> Path:
        host = self.host
        runtime = getattr(host, "runtime", None) if host is not None else None
        if runtime is not None:
            cache = (Path(runtime.state_dir) / "cache" / "previews").resolve()
        else:
            cache = (self.root / ".shareagent" / "cache" / "previews").resolve()
        cache.mkdir(parents=True, exist_ok=True)
        return cache

    def _cache_paths(self, change_id: Any) -> tuple[Path | None, Path | None]:
        raw = str(change_id or "").strip()
        if not raw or not SAFE_ID.fullmatch(raw) or ".." in raw:
            return None, None
        try:
            cache = self._preview_dir()
        except Exception:
            return None, None
        xml_path = (cache / f"{raw}.musicxml").resolve()
        meta_path = (cache / f"{raw}.json").resolve()
        if xml_path.parent != cache or meta_path.parent != cache:
            return None, None
        return xml_path, meta_path

    def _cleanup_preview(self, change_id: Any) -> None:
        xml_path, meta_path = self._cache_paths(change_id)
        if xml_path is None:
            return
        for path in (xml_path, meta_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def project(self) -> dict[str, Any]:
        return {
            "id": "musesheet",
            "name": "MuseSheet",
            "label": "MuseSheet",
            "description": "乐谱编辑器 AI 助手：读取当前草稿上下文，通过乐谱命令提议修改，经用户确认后应用到草稿，可撤销且不自动保存。",
            "kind": "score_editor",
            "tools": [item["name"] for item in self.tools()],
            "workflows": [item["id"] for item in self.workflows()],
            "skills": ["clean-score", "rewrite-passage", "transcribe-score", "audit-score"],
        }

    def instructions(self) -> str:
        return (
            "项目：MuseSheet 乐谱编辑器。当前曲目的编辑会话（Draft）是操作对象，权威 MusicXML 文件只有用户显式点击“保存”才会更新。\n"
            "工作方式：\n"
            "1. 先读相关技能（skills.read 或上下文目录 skills/<name>/SKILL.md）和命令规范（上下文目录 COMMAND_REFERENCE.md 或 files.read），"
            "再用 score.context / info.json / selection.json / score-outline.md / score-index.json 核对真实 note id（partIndex:measureIndex:ordinal，均从 0 开始）、小节索引、谱表与选区；"
            "需要时可充分读取 reference/ 原谱资料与当前草稿的任意小节。\n"
            "2. 乐谱修改通过 MCP 工具 score.propose_commands 提交乐谱命令数组（或 batch 对象；单次 ≤4096 条命令，总大小 ≤2 MB）；"
            "也可以用 changes.propose 并只提供 commands/score_commands。整段重写用 write-passage，metadata/measure 必须单独一条命令。"
            "整曲移调用 transpose_score（单独一条命令，delta 为非零整数，可带 fifths 目标调），提交后必须按新音高复核人声音域并提示重新生成 PDF/音频。\n"
            "3. 不要直接创建/修改/删除任何文件（包括 draft.musicxml、reference/ 与 skills/），不要保存草稿；"
            "修改只会生成为待确认的 Change（score_commands），用户点击“应用”后才写入当前草稿，可撤销。\n"
            "4. 未确认的修改请描述为待确认提议，不要声称已经应用、已保存或已改好。只读审查（audit-score）不要提交 Change。\n"
            "5. 每次修改或审查都必须先读 skills/audit-score/SKILL.md 并按七类 QA 清单执行审查：XML 结构与节奏、歌词与语言、音素器、音域与音高、重叠起音、渲染状态（report.json/vocal_qa.json）、PDF 出版质量（editor-pdf-proof.json）。"
            "有阻断项先报告，不提交绕过修复；缺失 QA 证据时标“未验证”，不声称渲染、音频或 PDF 已通过。\n"
            "6. 回复使用简洁中文，说明涉及的小节范围（印刷小节号与索引）、修改摘要与审查结论；不要粘贴整份 JSON 或命令列表。"
        )

    def tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "score.context",
                "title": "乐谱上下文",
                "description": "读取当前 MuseSheet 草稿与选区上下文（曲目、版本、revision、选区摘要、谱表/小节索引、参考文件与运行上下文目录）。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "session": {"type": "string", "description": "可选：MuseSheet 草稿会话 id（默认当前运行的草稿）。"},
                        "song": {"type": "string", "description": "可选：曲目名称。"},
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "score.propose_commands",
                "title": "提议乐谱命令",
                "description": (
                    "校验并提议一组 MuseSheet 乐谱命令：提交 commands 数组或 batch 对象（{\"type\":\"batch\",\"commands\":[...]}）。"
                    "命令会针对当前草稿基线用 core 完整校验并缓存预览；生成待确认的 score_commands Change，不会直接修改草稿或文件。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "commands": {
                            "oneOf": [
                                {"type": "array", "items": {"type": "object"}},
                                {"type": "object"},
                            ],
                            "description": "乐谱命令数组，或 batch 对象 {\"type\":\"batch\",\"commands\":[...]}。",
                        },
                        "score_commands": {
                            "oneOf": [
                                {"type": "array", "items": {"type": "object"}},
                                {"type": "object"},
                            ],
                            "description": "commands 的别名，便于通过 changes.propose 转发。",
                        },
                        "title": {"type": "string", "description": "可选的修改标题（显示在 Change 卡片上）。"},
                        "summary": {"type": "string", "description": "可选的修改摘要。"},
                        "reason": {"type": "string", "description": "可选的修改原因。"},
                    },
                    "anyOf": [{"required": ["commands"]}, {"required": ["score_commands"]}],
                },
            },
        ]

    def call_tool(self, name: str, args: dict[str, Any], ctx: dict[str, Any]) -> Any:
        arguments = dict(args or {}) if isinstance(args, dict) else {}
        context = dict(ctx or {})
        if name == "score.context":
            return self._tool_context(arguments, context)
        if name == "score.propose_commands":
            if not arguments or not any(key in arguments for key in ("commands", "score_commands", "type")):
                raise APIError(422, "需要 commands 数组或 batch。", "validation")
            change = self._build_score_change(arguments, context)
            runtime = self._runtime()
            try:
                created = runtime.changes.create(change)
            except Exception:
                self._cleanup_preview(change.get("id"))
                raise
            public = _public_change(created)
            return {
                "ok": True,
                "change": public,
                "id": public["id"],
                "kind": public["kind"],
                "status": public["status"],
                "title": public["title"],
                "summary": public["summary"],
                "payload": public.get("payload") or {},
            }
        raise KeyError(f"未知工具：{name}")

    def _tool_context(self, args: dict[str, Any], ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        run_id = str((ctx or {}).get("run_id") or (args or {}).get("run_id") or "")
        meta = self._run_meta.get(run_id) if run_id else None
        if meta is not None:
            info = meta.get("info") or {}
            return {
                "ok": True,
                "run_id": run_id,
                "song": meta.get("song") or "",
                "session": meta.get("session") or "",
                "title": info.get("title") or "",
                "version": meta.get("base_version"),
                "revision": meta.get("base_revision") or "",
                "base_version": meta.get("base_version"),
                "base_revision": meta.get("base_revision") or "",
                "summary": meta.get("summary") or "",
                "selection": meta.get("snapshot") or {},
                "references": meta.get("references") or [],
                "skills": meta.get("all_skills") or [],
                "selected_skills": meta.get("selected_skills") or [],
                "context_dir": meta.get("context_dir_rel") or "",
                "dirty": info.get("dirty"),
            }
        draft = self._resolve_draft(session_id=str((args or {}).get("session") or ""),
                                    song=str((args or {}).get("song") or ""))
        runtime = self._runtime()
        with draft.lock, draft_lock(draft.song.work):
            draft._load()
            state, base_xml = self._state_draft(draft)
        raw_context = {}
        try:
            raw_context = runtime.context_payload() if hasattr(runtime, "context_payload") else {}
        except Exception:
            raw_context = {}
        snapshot, summary = score_context.build_context(state.get("index") or {}, raw_context)
        info = score_context.build_info(state.get("index") or {}, state, summary)
        return {
            "ok": True,
            "run_id": "",
            "song": state.get("song") or "",
            "session": state.get("session") or "",
            "title": info.get("title") or "",
            "version": state.get("version"),
            "revision": state.get("revision") or "",
            "base_version": state.get("version"),
            "base_revision": state.get("revision") or "",
            "summary": summary,
            "selection": snapshot,
            "references": [],
            "skills": [],
            "selected_skills": [],
            "context_dir": "",
            "dirty": state.get("dirty"),
        }

    @staticmethod
    def _extract_raw_commands(args: dict[str, Any], *, allow_bare: bool = False) -> Any:
        if "commands" in args:
            return args.get("commands")
        if "score_commands" in args:
            raw = args.get("score_commands")
            if isinstance(raw, dict) and not raw.get("type") and "commands" in raw:
                return raw.get("commands")
            return raw
        if allow_bare and "type" in args:
            return {key: value for key, value in args.items() if key not in ("title", "summary", "reason")}
        return None

    @staticmethod
    def _normalize_commands(raw: Any) -> tuple[list[dict], dict]:
        if isinstance(raw, dict):
            if raw.get("type") == "batch" or ("commands" in raw and not raw.get("type")):
                commands = raw.get("commands")
                if not isinstance(commands, list):
                    raise APIError(422, "commands 字段须为命令数组。", "command")
            elif isinstance(raw.get("type"), str):
                commands = [raw]
            elif "commands" in raw:
                commands = raw.get("commands")
                if not isinstance(commands, list):
                    raise APIError(422, "commands 字段须为命令数组。", "command")
            else:
                raise APIError(422, "命令须为命令数组、单条命令或 {\"commands\": [...]}。", "command")
        elif isinstance(raw, list):
            commands = raw
        else:
            raise APIError(422, "命令须为命令数组、单条命令或 {\"commands\": [...]}。", "command")
        if not commands:
            raise APIError(422, "没有可应用命令。", "command")
        if len(commands) > MAX_COMMANDS:
            raise APIError(422, f"一次最多应用 {MAX_COMMANDS} 条命令。", "command")
        for item in commands:
            if not isinstance(item, dict) or not isinstance(item.get("type"), str) or not item.get("type"):
                raise APIError(422, "每条命令都须是带 type 的对象。", "command")
        payload_size = len(json.dumps({"commands": commands}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if payload_size > MAX_COMMANDS_BYTES:
            raise APIError(422, "命令数据超过 2 MB。", "command")
        command = commands[0] if len(commands) == 1 else {"type": "batch", "commands": commands}
        return commands, command

    @staticmethod
    def _evaluate_commands(base_xml: bytes, command: dict) -> tuple[bytes, dict]:
        from ..editor import core

        try:
            output, new_index = core.apply_with_index(base_xml, command, prior_index=None)
        except (ValueError, KeyError, TypeError) as exc:
            raise APIError(422, str(exc) or "乐谱命令无效。", "command") from exc
        except Exception as exc:
            raise APIError(422, f"命令校验失败：{exc}", "command") from exc
        if output == base_xml:
            raise APIError(422, "命令未改变草稿。", "command")
        if new_index is None:
            try:
                new_index = core.inspect(output)
            except Exception:
                new_index = {}
        return output, new_index

    def _build_score_change(self, args: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        raw = self._extract_raw_commands(args, allow_bare=("commands" not in args and "score_commands" not in args))
        if raw is None:
            raise APIError(422, "需要 commands 数组或 batch。", "validation")
        commands, command = self._normalize_commands(raw)
        run_id = str((ctx or {}).get("run_id") or "")
        with self._meta_lock:
            meta = dict(self._run_meta.get(run_id) or {}) if run_id else {}
        draft = meta.get("draft") if meta else None
        if draft is None:
            draft = self._resolve_draft(
                session_id=str(args.get("session") or args.get("draft_session") or ""),
                song=str(args.get("song") or ""),
                run_id=run_id,
            )
        if meta and meta.get("base_xml") is not None and meta.get("base_revision"):
            base_xml = meta["base_xml"]
            base_revision = str(meta["base_revision"])
            base_version = meta.get("base_version")
            source_hash = str(meta.get("source_hash") or "")
            session_key = str(meta.get("session") or "")
            song_name = str(meta.get("song") or "")
            if song_name and getattr(getattr(draft, "song", None), "name", None) != song_name:
                raise APIError(409, "草稿曲目不一致，重新打开曲目。", "ai_song")
        else:
            with draft.lock, draft_lock(draft.song.work):
                draft._load()
                state, base_xml = self._state_draft(draft)
            base_revision = str(state.get("revision") or "")
            base_version = state.get("version")
            source_hash = str(state.get("source_hash") or "")
            session_key = str(state.get("session") or "")
            song_name = str(state.get("song") or "")
        output, new_index = self._evaluate_commands(base_xml, command)
        lines = _summary_lines(commands)
        types = [str(item.get("type") or "") for item in commands]
        fingerprint = hashlib.sha256(output).hexdigest()[:16]
        title = str(args.get("title") or "").strip()[:120] or "乐谱修改"
        reason = str(args.get("reason") or "").strip()[:500]
        summary_text = str(args.get("summary") or "").strip()
        if not summary_text:
            summary_text = "；".join(lines)
        if len(summary_text) > 600:
            summary_text = summary_text[:599] + "…"
        change_id = util.new_id("chg")
        payload = {
            "commands": commands,
            "command": command,
            "base_revision": base_revision,
            "base_version": base_version,
            "source_hash": source_hash,
            "session": session_key,
            "song": song_name,
            "count": len(commands),
            "types": types,
            "summary": lines,
            "title": title,
            "reason": reason,
            "fingerprint": fingerprint,
        }
        change = {
            "id": change_id,
            "kind": "score_commands",
            "status": "proposed",
            "title": title,
            "summary": summary_text,
            "files": [],
            "payload": payload,
            "run_id": run_id,
            "session_id": str((ctx or {}).get("session_id") or ""),
        }
        self.validate_change(change)
        xml_path, meta_path = self._cache_paths(change_id)
        if xml_path is None or meta_path is None:
            raise APIError(500, "预览缓存路径失败。", "preview")
        try:
            util.atomic_write_bytes(xml_path, output)
            util.write_json(meta_path, {
                "id": change_id,
                "fingerprint": fingerprint,
                "count": len(commands),
                "types": types,
                "summary": lines,
                "base_version": base_version,
                "base_revision": base_revision,
                "source_hash": source_hash,
                "session": session_key,
                "song": song_name,
                "index": new_index,
            })
        except OSError as exc:
            self._cleanup_preview(change_id)
            raise APIError(500, f"预览缓存保存失败：{exc}", "preview") from exc
        return change

    def propose_change(self, args: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(args, dict):
            return None
        if "commands" not in args and "score_commands" not in args:
            return None
        return self._build_score_change(args, ctx or {})

    def validate_change(self, change: dict[str, Any]) -> None:
        kind = str(change.get("kind") or "")
        if kind == "text_files":
            super().validate_change(change)
            for item in change.get("files") or []:
                self.check_write_path(str(item.get("path") or ""), str(item.get("action") or "write"))
            return
        if kind != "score_commands":
            raise APIError(422, f"不支持的修改类型：{kind or '（空）'}", "validation")
        if change.get("files"):
            raise APIError(422, "score_commands 修改不允许携带文件写入。", "validation")
        change_id = str(change.get("id") or "")
        if change_id and (not SAFE_ID.fullmatch(change_id) or ".." in change_id):
            raise APIError(422, f"无效的 Change ID：{change_id}", "validation")
        payload = change.get("payload")
        if not isinstance(payload, dict):
            raise APIError(422, "score_commands 修改缺少 payload。", "validation")
        commands = payload.get("commands")
        command = payload.get("command")
        if commands is None and command is None:
            raise APIError(422, "score_commands 修改缺少乐谱命令。", "validation")
        if commands is not None:
            if not isinstance(commands, list) or not commands:
                raise APIError(422, "score_commands 修改的 commands 须为非空数组。", "validation")
            if len(commands) > MAX_COMMANDS:
                raise APIError(422, f"一次最多应用 {MAX_COMMANDS} 条命令。", "command")
            for item in commands:
                if not isinstance(item, dict) or not isinstance(item.get("type"), str) or not item.get("type"):
                    raise APIError(422, "每条命令都须是带 type 的对象。", "command")
            size = len(json.dumps({"commands": commands}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if size > MAX_COMMANDS_BYTES:
                raise APIError(422, "命令数据超过 2 MB。", "command")
        if command is not None:
            if not isinstance(command, dict) or not isinstance(command.get("type"), str) or not command.get("type"):
                raise APIError(422, "乐谱命令须为带 type 的对象。", "command")
            if command.get("type") == "batch":
                inner = command.get("commands")
                if not isinstance(inner, list) or not inner:
                    raise APIError(422, "batch 命令须包含非空 commands 数组。", "command")
                if len(inner) > MAX_COMMANDS:
                    raise APIError(422, f"一次最多应用 {MAX_COMMANDS} 条命令。", "command")
                for item in inner:
                    if not isinstance(item, dict) or not isinstance(item.get("type"), str) or not item.get("type"):
                        raise APIError(422, "每条命令都须是带 type 的对象。", "command")
        base_revision = payload.get("base_revision")
        if not isinstance(base_revision, str) or not HASH_RE.fullmatch(base_revision):
            raise APIError(422, "score_commands 修改缺少有效的 base_revision。", "validation")
        base_version = payload.get("base_version")
        if type(base_version) is not int or base_version < 0:
            raise APIError(422, "score_commands 修改缺少有效的 base_version。", "validation")

    def apply_change(self, change: dict[str, Any], body: dict[str, Any] | None) -> dict[str, Any] | None:
        if str(change.get("kind") or "") != "score_commands":
            return None
        self.validate_change(change)
        payload = change.get("payload") or {}
        draft = self._resolve_draft(session_id=str(payload.get("session") or ""),
                                    song=str(payload.get("song") or ""))
        command = payload.get("command")
        if command is None:
            commands = payload.get("commands") or []
            command = commands[0] if len(commands) == 1 else {"type": "batch", "commands": commands}
        body = body if isinstance(body, dict) else {}
        with draft.lock, draft_lock(draft.song.work):
            draft._load()
            data = getattr(draft, "data", None)
            if not isinstance(data, dict) or "history" not in data:
                raise APIError(409, "未打开曲目。", "ai_session")
            if payload.get("song") and draft.song.name != payload.get("song"):
                raise APIError(409, "草稿曲目不一致，重新打开曲目。", "ai_song")
            if payload.get("session") and draft.song.key != payload.get("session"):
                raise APIError(409, "编辑会话不一致，重新打开曲目。", "ai_session")
            conflict_details = {
                "version": data.get("version"),
                "revision": draft.revision,
                "base_version": payload.get("base_version"),
                "base_revision": payload.get("base_revision"),
            }
            if draft.revision != payload.get("base_revision"):
                raise APIError(409, "草稿已变化，丢弃此修改或重新生成。",
                               "ai_conflict", **conflict_details)
            if payload.get("base_version") != data.get("version"):
                raise APIError(409, "编辑会话已更新，重新打开曲目。", "ai_conflict", **conflict_details)
            if body.get("version") is not None:
                submitted = body.get("version")
                if type(submitted) is not int or submitted != data.get("version"):
                    raise APIError(409, "编辑会话已更新，重新打开曲目。", "draft_version",
                                   version=data.get("version"))
            previous = draft.revision
            try:
                draft._apply(command)
            except ValueError as exc:
                raise APIError(422, str(exc) or "乐谱命令无效。", "command") from exc
            if draft.revision == previous:
                raise APIError(409, "修改未改变草稿。", "ai_noop")
            state = draft.state()
        title = str(change.get("title") or "乐谱修改")
        result = {
            **state,
            "ok": True,
            "ai_applied": True,
            "change_id": change.get("id") or "",
            "message": f"已应用：{title}（未保存）",
        }
        self._cleanup_preview(change.get("id"))
        return result

    def discard_change(self, change: dict[str, Any]) -> None:
        self._cleanup_preview((change or {}).get("id"))

    def undo_change(self, change: dict[str, Any]) -> None:
        self._cleanup_preview((change or {}).get("id"))

    def preview_change(self, change: dict[str, Any], query: dict[str, Any] | None) -> dict[str, Any] | None:
        if str(change.get("kind") or "") != "score_commands":
            return None
        if str(change.get("status") or "proposed") not in ("proposed", "failed"):
            return None
        query = query if isinstance(query, dict) else {}

        def pick(name: str, default: Any) -> Any:
            value = query.get(name, default)
            if isinstance(value, list):
                return value[-1] if value else default
            return value

        try:
            start = int(pick("start", 0))
            count = int(pick("count", 64))
        except (TypeError, ValueError) as exc:
            raise APIError(400, "曲谱范围无效。", "window") from exc
        if start < 0 or not 1 <= count <= 96:
            raise APIError(400, "曲谱范围无效。", "window")
        xml_path, meta_path = self._cache_paths(change.get("id"))
        if xml_path is None or not xml_path.is_file():
            return None
        try:
            xml = xml_path.read_bytes()
            meta = util.read_json(meta_path, {}) if meta_path is not None and meta_path.is_file() else {}
        except OSError:
            return None
        if not isinstance(meta, dict):
            meta = {}
        from ..editor import core
        from ..editor.passages import span_index

        try:
            window_xml = core.render_window(xml, start, count).decode("utf-8")
            spans = span_index(xml, start, count).get("spans") or []
        except Exception as exc:
            raise APIError(422, f"预览渲染失败：{exc}", "preview_unavailable") from exc
        index = meta.get("index")
        if not isinstance(index, dict):
            try:
                index = core.inspect(xml)
            except Exception:
                index = {}
        payload = change.get("payload") or {}
        return {
            "fingerprint": meta.get("fingerprint") or payload.get("fingerprint") or hashlib.sha256(xml).hexdigest()[:16],
            "count": meta.get("count", payload.get("count", 0)),
            "types": meta.get("types") or payload.get("types") or [],
            "summary": meta.get("summary") or payload.get("summary") or [],
            "base_version": meta.get("base_version", payload.get("base_version")),
            "base_revision": meta.get("base_revision", payload.get("base_revision")),
            "live": False,
            "xml": window_xml,
            "spans": spans,
            "index": index,
            "change_id": str(change.get("id") or ""),
        }

    def _skill_name(self, skill: Any) -> str:
        if isinstance(skill, str):
            return skill
        if isinstance(skill, dict):
            return str(skill.get("name") or "")
        return str(getattr(skill, "name", "") or "")

    def _all_skills(self) -> list[Any]:
        try:
            runtime = self._runtime()
            return list(runtime.skills())
        except Exception:
            return []

    def _reference_sources(self, song_obj) -> list[dict[str, Any]]:
        directory = Path(song_obj.directory)
        name = song_obj.name
        if not directory.is_dir() or directory.is_symlink():
            return []
        entries = []
        try:
            children = sorted(directory.iterdir(), key=lambda item: item.name)
        except OSError:
            return []
        for path in children:
            if path.is_symlink() or not path.is_file():
                continue
            lower = path.name.lower()
            if not lower.startswith(name.lower()):
                continue
            suffix = path.name[len(name):]
            if not (suffix.startswith("-orig.") or suffix in ("-ocr.xml", "-photoscore.xml", "-ocr.txt", "-scan.xml")):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if not 0 < size <= MAX_REF_BYTES:
                continue
            entries.append((path, size))
        chosen = []
        total = 0
        for path, size in entries:
            if total + size > MAX_REFS_BYTES:
                continue
            chosen.append((path, size))
            total += size
        return [{"name": path.name, "origin": f"reference/{path.name}", "bytes": size}
                for path, size in chosen]

    def _write_context(self, runtime, run_id: str, draft, base_xml: bytes,
                       index: dict, snapshot: dict, summary: str,
                       references: list[dict[str, Any]], info: dict) -> tuple[Path, str]:
        if not SAFE_ID.fullmatch(run_id) or ".." in run_id:
            raise ValueError("运行 ID 无效。")
        context_dir = runtime.state_dir / "runs" / run_id / "context"
        context_dir.mkdir(parents=True, exist_ok=True)
        for folder in ("reference", "skills"):
            stale = context_dir / folder
            if stale.exists():
                shutil.rmtree(stale, ignore_errors=True)
        util.atomic_write_bytes(context_dir / "draft.musicxml", base_xml)
        util.write_json(context_dir / "selection.json", snapshot)
        util.atomic_write_text(context_dir / "score-outline.md", score_context.build_outline(index, summary))
        util.write_json(context_dir / "score-index.json", score_context.build_score_index(index))
        util.write_json(context_dir / "info.json", info)
        directory = Path(draft.song.directory)
        reference_dir = context_dir / "reference"
        reference_dir.mkdir(parents=True, exist_ok=True)
        manifest = []
        for item in references:
            name = str(item.get("name") or "")
            if not name or Path(name).name != name or "/" in name or "\\" in name:
                continue
            source = directory / name
            if source.is_symlink() or not source.is_file() or source.resolve().parent != directory.resolve():
                continue
            try:
                util.atomic_write_bytes(reference_dir / name, source.read_bytes())
            except OSError:
                continue
            manifest.append({"name": name, "bytes": item.get("bytes")})
        util.write_json(reference_dir / "manifest.json", {
            "song": draft.song.name,
            "files": manifest,
            "note": "只读原谱参考；请勿修改本目录。",
        })
        skills_dir = self.root / "app" / "ai" / "skills"
        if skills_dir.is_dir():
            for skill_dir in sorted(skills_dir.iterdir(), key=lambda item: item.name):
                if not skill_dir.is_dir() or skill_dir.is_symlink() or skill_dir.name.startswith("."):
                    continue
                target = context_dir / "skills" / skill_dir.name
                for source in sorted(skill_dir.rglob("*")):
                    if source.is_symlink() or not source.is_file():
                        continue
                    rel = source.relative_to(skill_dir)
                    if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                        continue
                    destination = target / rel
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        util.atomic_write_bytes(destination, source.read_bytes())
                    except OSError:
                        continue
        reference_text = self._asset_text("app", "ai", "COMMAND_REFERENCE.md")
        if reference_text:
            util.atomic_write_text(context_dir / "COMMAND_REFERENCE.md", reference_text)
        workflow_text = self._asset_text("docs", "AI_SCORE_WORKFLOW.md")
        if workflow_text:
            util.atomic_write_text(context_dir / "AI_SCORE_WORKFLOW.md", workflow_text)
        try:
            relative = context_dir.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            relative = str(context_dir)
        return context_dir, relative

    def prepare_run(self, run: dict[str, Any], message: str, context: dict[str, Any],
                    skills: list[Any]) -> dict[str, Any]:
        runtime = self._runtime()
        run_id = str((run or {}).get("id") or "")
        ctx = dict(context or {})
        draft = self._resolve_draft(
            session_id=str(ctx.get("session") or ctx.get("draft_session") or ""),
            song=str(ctx.get("song") or ""),
        )
        if ctx.get("song") and draft.song.name != ctx.get("song"):
            raise ValueError("草稿曲目不一致，重新打开曲目。")
        with draft.lock, draft_lock(draft.song.work):
            draft._load()
            state, base_xml = self._state_draft(draft)
        index = state.get("index") or {}
        snapshot, summary = score_context.build_context(index, ctx)
        references = self._reference_sources(draft.song)
        snapshot["reference"] = list(references)
        all_specs = self._all_skills()
        all_skills = [self._skill_name(spec) for spec in all_specs]
        selected_skills = [self._skill_name(spec) for spec in (skills or [])]
        selected_name = selected_skills[0] if selected_skills else None
        info = score_context.build_info(index, state, summary)
        info["skill"] = selected_name
        info["skills"] = all_skills
        info["selectedSkills"] = selected_skills
        info["references"] = [{"name": item["name"], "bytes": item["bytes"]} for item in references]
        info["runId"] = run_id
        info["workflowId"] = str((run or {}).get("workflow_id") or "")
        context_dir, rel_dir = self._write_context(
            runtime, run_id, draft, base_xml, index, snapshot, summary, references, info,
        )
        ctx_text = (
            f"- 曲目：{info.get('title') or draft.song.name}（song={state.get('song')}）\n"
            f"- 草稿版本：{state.get('version')} · revision：{state.get('revision')}\n"
            f"- 选区摘要：{summary}\n"
            f"- 只读上下文目录：{rel_dir}/\n"
            f"- 上下文文件：{rel_dir}/info.json、selection.json、score-outline.md、score-index.json、"
            f"draft.musicxml、COMMAND_REFERENCE.md、AI_SCORE_WORKFLOW.md、skills/<名称>/SKILL.md、reference/（如有）\n"
            f"- 原谱参考：{'、'.join(item['name'] for item in references) if references else '（无）'}\n"
            f"- 可用技能：{'、'.join(all_skills) if all_skills else '（无）'}\n"
            f"- 本轮技能：{'、'.join(selected_skills) if selected_skills else '（未指定，先按任务读取对应技能）'}\n"
            f"- 工作流：{info.get('workflowId') or '（自由对话）'}"
        )
        instructions = (
            "本轮按 MuseSheet 乐谱命令流程工作：\n"
            f"- 先读相关技能（skills.read 或 {rel_dir}/skills/<名称>/SKILL.md）与 {rel_dir}/COMMAND_REFERENCE.md，"
            f"并用 score.context 或 {rel_dir}/ 下的 info.json / selection.json / score-outline.md / score-index.json 核对真实 note id、小节与谱表。\n"
            "- 修改只能通过 score.propose_commands（或 changes.propose 只传 commands/score_commands）提交；"
            "整段重写用 write-passage；不要直接写文件、不要保存草稿，等待用户确认应用。\n"
            "- 只读审查不要提交 Change；不要声称已应用或已保存。"
        )
        with self._meta_lock:
            self._run_meta[run_id] = {
                "draft": draft,
                "session": str(state.get("session") or ""),
                "song": str(state.get("song") or ""),
                "base_version": state.get("version"),
                "base_revision": str(state.get("revision") or ""),
                "source_hash": str(state.get("source_hash") or ""),
                "base_xml": base_xml,
                "summary": summary,
                "snapshot": snapshot,
                "info": info,
                "references": references,
                "all_skills": all_skills,
                "selected_skills": selected_skills,
                "context_dir": str(context_dir),
                "context_dir_rel": rel_dir,
            }
            if len(self._run_meta) > 60:
                for old in list(self._run_meta.keys())[:-40]:
                    self._run_meta.pop(old, None)
        return {"instructions": instructions, "context": ctx_text}

    def workflows(self) -> list[dict[str, Any]]:
        return [
            {
                "id": "clean-score",
                "label": "全谱精修",
                "description": "从头到尾检查并清理整份乐谱的打谱/OCR 问题，提交待确认修改。",
                "kind": "ai",
                "skill": "clean-score",
                "prompt_template": "请按「全谱精修」技能流程检查并清理当前乐谱草稿，优先修复可验证的节奏、音高、临时记号、连线、歌词与表情问题；提交前按 audit-score 的七类 QA 清单自审并在回复中给出审查结论。",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "id": "rewrite-passage",
                "label": "片段改写",
                "description": "按选区或指定小节重写/编配乐谱片段，保持拍号、调号、声部与歌词约束。",
                "kind": "ai",
                "skill": "rewrite-passage",
                "prompt_template": "请按「片段改写」技能流程，根据当前选区或我指定的小节重写乐谱片段，并提交待确认的乐谱命令修改；提交前按 audit-score 的七类 QA 清单自审并在回复中给出审查结论。",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "id": "transcribe-score",
                "label": "逆向校谱",
                "description": "对照 reference/ 中的原谱资料修复当前草稿。",
                "kind": "ai",
                "skill": "transcribe-score",
                "prompt_template": "请按「逆向校谱」技能流程，对照 reference/ 中的原谱参考资料校对并修复当前乐谱草稿；提交前按 audit-score 的七类 QA 清单自审并在回复中给出审查结论。",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]

    def completion(self) -> dict[str, Any]:
        return {
            "files": [
                "app/ai/COMMAND_REFERENCE.md",
                "docs/AI_SCORE_WORKFLOW.md",
            ]
        }


def create_plugin(root: str | Path, host: Any = None) -> MuseSheetPlugin:
    return MuseSheetPlugin(root, host=host)
