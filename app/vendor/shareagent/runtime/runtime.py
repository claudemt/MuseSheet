from __future__ import annotations

import hmac
import importlib
import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .changes import ChangeStore, public_change, public_change_summary
from .config import ALLOWED_EFFORTS, load_global_config, load_manifest, save_global_config
from .driver import CLIDriver, DriverCancelled
from .plugin import PLUGIN_API, PluginBase
from .sessions import SessionStore
from .skills import get_skill, list_skills, resolve_selected_skills
from .util import (
    atomic_write_bytes, is_readable_rel, list_project_files, make_diff,
    new_id, normalize_ignore_prefixes, normalize_rel, now_iso, read_json,
    resolve_inside, sha256_bytes, strip_private, write_json,
)
from .webtools import ToolError, WebTools
from .workflows import WorkflowContext, WorkflowStore

MAX_MESSAGE_CHARS = 20_000
MAX_CONTEXT_CHARS = 60_000
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_FILE_READ_CHARS = 60_000
MCP_PROTOCOL_VERSIONS = ('2025-06-18', '2025-03-26', '2024-11-05')
MCP_PROTOCOL_DEFAULT = '2025-03-26'
_TOOL_NAME_RE = re.compile(r'^[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)+$')
_READ_ONLY_VERBS = {'list', 'get', 'info', 'search', 'read', 'around', 'details', 'leg', 'status', 'review_metadata', 'preview', 'context'}


class APIError(Exception):
    def __init__(self, status: int, message: str, code: str = 'error', **extra: Any):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.extra = extra

    def payload(self) -> dict[str, Any]:
        return {'ok': False, 'error': self.message, 'message': self.message, 'code': self.code, **self.extra}


def load_plugin(root: str | Path, host: Any = None) -> PluginBase:
    root_path = Path(root).expanduser().resolve()
    if str(root_path) not in sys.path:
        sys.path.insert(0, str(root_path))
    try:
        module = importlib.import_module('app.ai.plugin')
        factory = getattr(module, 'create_plugin', None)
        if callable(factory):
            plugin = factory(root_path)
            if host is not None:
                try:
                    plugin.host = host
                except Exception:
                    pass
            return plugin
        plugin_cls = getattr(module, 'Plugin', None)
        if plugin_cls is not None:
            return plugin_cls(root_path, host=host)
    except ModuleNotFoundError as exc:
        if exc.name not in {'app.ai.plugin', 'app.ai'}:
            raise
    return PluginBase(root_path, host=host)


class Runtime:
    def __init__(self, root: str | Path, *, plugin: PluginBase | None = None, host: Any = None,
                 state_dir: str | Path | None = None, config: dict[str, Any] | None = None):
        self.root = Path(root).expanduser().resolve()
        self.manifest = load_manifest(self.root)
        ignored = self.manifest.get('ignored_paths')
        if isinstance(ignored, str):
            ignored = [ignored]
        self._ignored_prefixes = normalize_ignore_prefixes(ignored if isinstance(ignored, list) else [])
        api = int(self.manifest.get('api') or 1)
        if api != 1:
            raise RuntimeError(f'不支持的 ShareAgent 项目清单版本：{api}')
        runtime_dir = str(self.manifest.get('runtime_dir') or '.shareagent')
        self.state_dir = Path(state_dir).resolve() if state_dir else (self.root / runtime_dir).resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        for sub in ('sessions', 'changes', 'runs', 'workflows', 'backups', 'cache', 'cache/previews', 'tmp'):
            (self.state_dir / sub).mkdir(parents=True, exist_ok=True)
        self.plugin = plugin or load_plugin(self.root, host)
        plugin_api = int(getattr(self.plugin, 'api_version', PLUGIN_API) or PLUGIN_API)
        if plugin_api != PLUGIN_API:
            raise RuntimeError(f'项目插件 api_version={plugin_api} 与运行时 PLUGIN_API={PLUGIN_API} 不兼容。')
        self._web_tools: WebTools | None = None
        self.sessions = SessionStore(self.state_dir)
        self.changes = ChangeStore(self.state_dir)
        self.workflows = WorkflowStore(self.state_dir)
        self.config = config or load_global_config()
        self.token = new_id('tok')
        self._lock = threading.RLock()
        self._runs: dict[str, dict[str, Any]] = {}
        self._drivers: dict[str, CLIDriver] = {}
        self._active_run_id = ''
        self._workflow_cancel: dict[str, threading.Event] = {}
        self._apply_lock = threading.RLock()
        self._context_path = self.state_dir / 'context.json'
        self._server_path = self.state_dir / 'server.json'

    # ---------------- paths / endpoint publishing ----------------
    def publish_server(self, base_url: str) -> None:
        base = str(base_url or '').rstrip('/')
        payload = {
            'base_url': base,
            'token': self.token,
            'pid': os.getpid(),
            'updated_at': now_iso(),
        }
        write_json(self._server_path, payload)

    def server_info(self) -> dict[str, Any]:
        data = read_json(self._server_path, {})
        return data if isinstance(data, dict) else {}

    # ---------------- skills / completion ----------------
    def skills(self) -> list[Any]:
        return list_skills(self.root, self.manifest)

    def skills_payload(self) -> dict[str, Any]:
        return {'ok': True, 'skills': [spec.public() for spec in self.skills()]}

    def completion_payload(self) -> dict[str, Any]:
        specs = self.skills()
        try:
            plugin_extra = self.plugin.completion() or {}
        except Exception:
            plugin_extra = {}
        if isinstance(plugin_extra, dict) and 'files' in plugin_extra:
            files = sorted({str(item) for item in (plugin_extra.get('files') or [])}, key=str.casefold)
        else:
            files = self._project_files(limit=5000)
        return {
            'ok': True,
            'files': files,
            'skills': [spec.name for spec in specs],
            'skill_details': [spec.public() for spec in specs],
        }

    # ---------------- sessions ----------------
    def list_sessions_payload(self) -> dict[str, Any]:
        active = self._active_run()
        backend = self.backend_info()
        return {
            'ok': True,
            'sessions': self.sessions.list(),
            'revision': list(self.sessions.revision()),
            'running': bool(active),
            'active_run': active['id'] if active else '',
            'backend': backend,
        }

    def session_payload(self, session_id: str) -> dict[str, Any]:
        info = self.sessions.info(session_id)
        if info is None:
            raise APIError(404, '会话不存在或已删除。', 'session_missing')
        records = self.sessions.read(session_id)
        messages = []
        for record in records:
            role = str(record.get('role') or '')
            if role not in {'user', 'assistant', 'system'}:
                continue
            messages.append({
                'role': role,
                'content': str(record.get('content') or ''),
                'ts': str(record.get('ts') or ''),
                'automatic': bool(record.get('automatic')),
                'skills': record.get('skills') or [],
                'run_id': str(record.get('run_id') or ''),
            })
        return {'ok': True, 'id': session_id, 'title': info.get('title') or '', 'messages': messages}

    def rename_session(self, session_id: str, title: str) -> dict[str, Any]:
        title = str(title or '').strip()
        if not title:
            raise APIError(422, '标题不能为空。', 'validation')
        if self.sessions.info(session_id) is None:
            raise APIError(404, '会话不存在或已删除。', 'session_missing')
        info = self.sessions.rename(session_id, title)
        return {'ok': True, 'title': info.get('title') or title, 'session': info}

    def delete_session(self, session_id: str) -> dict[str, Any]:
        active = self._active_run()
        if active and str(active.get('session_id') or '') == str(session_id):
            raise APIError(409, '任务进行中。', 'busy')
        if self.sessions.info(session_id) is None:
            raise APIError(404, '会话不存在或已删除。', 'session_missing')
        self.sessions.delete(session_id)
        return {'ok': True, 'message': '已删除当前对话'}

    # ---------------- backend / config ----------------
    def backend_info(self) -> dict[str, Any]:
        backend = str(self.config.get('backend') or 'qoder').lower()
        label = 'Qoder' if backend == 'qoder' else ('Claude' if backend == 'claude' else backend)
        try:
            ok, message = CLIDriver(self.root, backend=backend, config=self.config).available()
        except Exception as exc:
            ok, message = False, str(exc)
        return {
            'id': backend,
            'label': label,
            'available': bool(ok),
            'message': message,
            'model': str(self.config.get('model') or ''),
            'effort': str(self.config.get('reasoning_effort') or 'high'),
        }

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        data = payload or {}
        if 'backend' in data:
            backend = str(data.get('backend') or '').strip().lower()
            if backend not in {'qoder', 'claude'}:
                raise APIError(422, '不支持的 AI 后端。', 'validation')
            updates['backend'] = backend
        if 'model' in data:
            model = str(data.get('model') or '').strip()
            if '\n' in model or '\r' in model:
                raise APIError(422, '模型名不能包含换行。', 'validation')
            updates['model'] = model[:200]
        if 'reasoning_effort' in data:
            effort = str(data.get('reasoning_effort') or '').strip().lower()
            if effort not in ALLOWED_EFFORTS:
                raise APIError(422, '不支持的 reasoning effort。', 'validation')
            updates['reasoning_effort'] = effort
        if 'max_turns' in data:
            try:
                turns = int(data.get('max_turns'))
            except (TypeError, ValueError) as exc:
                raise APIError(422, 'max_turns 必须是整数。', 'validation') from exc
            if not 0 <= turns <= 10_000:
                raise APIError(422, 'max_turns 必须在 0-10000 之间。', 'validation')
            updates['max_turns'] = turns
        if 'timeout_seconds' in data:
            try:
                timeout = float(data.get('timeout_seconds'))
            except (TypeError, ValueError) as exc:
                raise APIError(422, 'timeout_seconds 必须是数字。', 'validation') from exc
            if timeout <= 0:
                raise APIError(422, 'timeout_seconds 必须大于 0。', 'validation')
            updates['timeout_seconds'] = timeout
        if updates:
            try:
                self.config = save_global_config(updates)
            except OSError:
                self.config.update(updates)
        return {'ok': True, 'config': self.config_payload(), 'backend': self.backend_info()}

    def config_payload(self) -> dict[str, Any]:
        return {key: self.config.get(key) for key in (
            'backend', 'model', 'reasoning_effort', 'max_turns', 'timeout_seconds',
            'max_prompt_chars', 'qoder_command', 'claude_command',
        )}

    def context_payload(self) -> dict[str, Any]:
        data = read_json(self._context_path, {})
        return data if isinstance(data, dict) else {}

    def set_context(self, payload: dict[str, Any]) -> dict[str, Any]:
        context = dict(payload or {})
        write_json(self._context_path, {'updated_at': now_iso(), **context})
        return {'ok': True}

    # ---------------- runs ----------------
    def _annotate_event(self, event: dict[str, Any]) -> dict[str, Any]:
        return {'ts': now_iso(), **event}

    def _run_path(self, run_id: str) -> Path:
        return self.state_dir / 'runs' / f'{run_id}.json'

    def _save_run(self, run: dict[str, Any]) -> None:
        try:
            write_json(self._run_path(run['id']), run)
        except OSError:
            pass

    def _active_run(self) -> dict[str, Any] | None:
        with self._lock:
            run_id = self._active_run_id
            if not run_id:
                return None
            run = self._runs.get(run_id)
            if run is None:
                run = read_json(self._run_path(run_id), None)
            if run and run.get('status') == 'running':
                return run
            return None

    def active_run(self) -> dict[str, Any] | None:
        return self._active_run()

    def _run_dir(self, run_id: str) -> Path:
        path = self.state_dir / 'runs' / run_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _mcp_server_script(self) -> str:
        candidate = Path(__file__).resolve().with_name('mcp.py')
        if not candidate.is_file():
            raise RuntimeError('缺少 runtime/mcp.py，重新同步 vendor。')
        return str(candidate)

    def _write_mcp_config(self, run_id: str, session_id: str) -> tuple[Path, str]:
        server_script = self._mcp_server_script()
        path = self._run_dir(run_id) / 'mcp.json'
        env = {
            'PYTHONPATH': str(self.root),
            'PYTHONUTF8': '1',
            'SHAREAGENT_RUN_ID': run_id,
            'SHAREAGENT_SESSION_ID': session_id or '',
        }
        config = {
            'mcpServers': {
                'shareagent': {
                    'command': sys.executable,
                    'args': ['-u', server_script, '--root', str(self.root)],
                    'env': env,
                }
            }
        }
        write_json(path, config)
        return path, str(path)

    def _project_files(self, *, prefix: str = '', limit: int = 5000) -> list[str]:
        return list_project_files(
            self.root, limit=limit, prefix=prefix, ignore_prefixes=self._ignored_prefixes,
        )

    def _project_map(self, files: list[str] | None = None, *, max_chars: int = 3200) -> str:
        all_files = files if files is not None else self._project_files(limit=5000)
        if not all_files:
            return ''
        groups: dict[str, list[str]] = {}
        for rel in all_files:
            directory, _, name = rel.rpartition('/')
            groups.setdefault(directory or '.', []).append(name)
        lines = [
            f'项目内共有 {len(all_files)} 个可读文件（已排除依赖、构建产物与隐藏目录）。'
            '优先根据目录地图定位，再用 files.* 精确读取。'
        ]
        directories = sorted(groups.keys(), key=str.casefold)
        shown = 0
        for directory in directories:
            names = groups[directory]
            label = './' if directory == '.' else directory + '/'
            sample = names[:6]
            suffix = f' 等 {len(names)} 个文件' if len(names) > len(sample) else ''
            line = f'- {label} {", ".join(sample)}{suffix}'
            if len('\n'.join(lines)) + len(line) + 1 > max_chars:
                lines.append(f'- ... 另有 {len(directories) - shown} 个目录未展开，可用 files.list(prefix=...) 查看。')
                break
            lines.append(line)
            shown += 1
        return '\n'.join(lines)

    @staticmethod
    def _with_read_only(plugin_extra: dict[str, Any] | None, read_only: bool) -> dict[str, Any]:
        extra = dict(plugin_extra or {})
        if read_only:
            extra['instructions'] = (
                str(extra.get('instructions') or '') +
                '\n这是只读任务：不要提交任何 Change，只返回结果。'
            ).strip()
        return extra

    def _prompt_header(self) -> str:
        manifest = self.manifest
        return (
            f'你是「{manifest.get("label") or manifest.get("name") or self.root.name}」项目的 AI 助手，'
            '通过 ShareAgent 共享运行时工作。\n'
            f'项目根目录：{self.root}\n'
        )

    def _build_prompt(
        self,
        *,
        message: str,
        session_id: str,
        skills: list[Any],
        plugin_extra: dict[str, Any] | None = None,
        workflow_id: str = '',
    ) -> str:
        blocks: list[tuple[str, str]] = [('header', self._prompt_header())]
        blocks.append(('rules',
            '## 工作方式\n'
            '1. 你拥有完整的工具链：用 project.info 了解项目、文件地图与可用领域工具；用 skills.list / skills.read 学习操作手册；'
            '用 files.list / files.search / files.read 探索代码与文档；用领域工具（如 score.*、paper.*、place.*、route.*）完成专业操作；'
            '需要外部资料时用 web.search / web.fetch；也可配合 Read / Glob / Grep 等只读工具。\n'
            '2. 高效探索：先读项目文件地图、技能与本轮上下文，确定目标后再深入。'
            '大目录用 files.list(prefix, limit)，找关键字用 files.search(query, prefix, regex)，'
            '大文件用 files.read(path, start_line, end_line, max_chars) 分段读取并利用返回的 next_start_line。\n'
            '3. 修改项目时用 Change 提议：文本文件修改用 changes.propose（提供完整内容或删除路径，并写清 title、summary、reason）；'
            '领域修改用对应领域工具（例如 score.propose_commands、route.propose），也可通过 changes.propose 提交项目的自定义 kind/payload。'
            '用户在界面确认后系统才会写回；纯分析或问答直接给结论即可。\n'
            '4. 可以一次提交涉及多个文件的完整方案，主动完成需要的读取、检索、计算与领域工具调用，不需要为每个只读动作征求确认。\n'
            '5. 完成后用简洁中文说明你做了什么、结果是什么、提议了哪些改动以及还需要用户确认什么；'
            '未确认的提议请明确描述为“待确认”，不要描述成已经保存或应用。\n'
        ))
        auto_map = self._project_map()
        if auto_map:
            blocks.append(('map', '## 项目文件地图\n' + auto_map))
        instructions = str(self.plugin.instructions() or '').strip()
        if instructions:
            blocks.append(('instructions', '## 项目说明\n' + instructions))
        if workflow_id:
            blocks.append(('workflow', f'## 当前工作流\n{workflow_id}'))
        if skills:
            for spec in skills:
                try:
                    content = spec.content().strip()
                except Exception:
                    content = ''
                blocks.append(('skill', f'## 技能：{spec.name}\n{content}'))
        else:
            catalogue = '\n'.join(f'- {spec.name}: {spec.description}' for spec in self.skills())
            if catalogue:
                blocks.append(('skill_catalogue', '## 可用技能\n可以先用 MCP 工具 skills.read 阅读需要的技能，再按技能执行。\n' + catalogue))
        extra = plugin_extra or {}
        extra_instructions = str(extra.get('instructions') or '').strip()
        if extra_instructions:
            blocks.append(('extra_instructions', '## 本轮补充说明\n' + extra_instructions))
        extra_context = str(extra.get('context') or '').strip()
        if extra_context:
            blocks.append(('extra_context', '## 本轮上下文\n' + extra_context[:MAX_CONTEXT_CHARS]))
        blocks.append(('message', '## 用户请求\n' + message))
        budget = max(4000, int(self.config.get('max_prompt_chars') or 60_000))

        def total_len() -> int:
            return len('\n\n'.join(text for _, text in blocks if text))

        for key in ('extra_context', 'extra_instructions', 'map', 'skill_catalogue', 'skill', 'instructions'):
            if total_len() <= budget:
                break
            excess = total_len() - budget
            for index, (block_key, text) in enumerate(blocks):
                if block_key != key or not text:
                    continue
                keep = len(text) - excess
                if keep > 300:
                    blocks[index] = (block_key, text[:keep] + '\n... (已按预算截断)')
                else:
                    blocks[index] = (block_key, '')
                break
        prompt = '\n\n'.join(text for _, text in blocks if text)
        if len(prompt) <= budget:
            return prompt
        message_block = blocks[-1][1]
        head = '\n\n'.join(text for _, text in blocks[:-1] if text)
        keep_head = budget - len(message_block) - (2 if head else 0)
        if keep_head <= 0:
            return message_block[:budget]
        return (head[:keep_head] + ('\n\n' if head else '') + message_block)[:budget]

    def start_run(
        self,
        message: str,
        *,
        session_id: str | None = None,
        skills: list[str] | tuple[str, ...] | None = None,
        context: dict[str, Any] | None = None,
        workflow_id: str = '',
        read_only: bool = False,
    ) -> dict[str, Any]:
        text = str(message or '').strip()
        if not text:
            raise APIError(422, '消息为空。', 'validation')
        if len(text) > MAX_MESSAGE_CHARS:
            raise APIError(422, f'消息过长（上限 {MAX_MESSAGE_CHARS} 字符）。', 'validation')
        selected = resolve_selected_skills(list(skills or []), self.root, self.manifest)
        with self._lock:
            active = self._active_run()
            if active is not None:
                raise APIError(409, '任务进行中。', 'busy', run_id=active['id'])
            if session_id:
                info = self.sessions.info(str(session_id))
                if info is None:
                    raise APIError(404, '会话不存在或已删除。', 'session_missing')
                sid = str(session_id)
            else:
                info = self.sessions.create(text[:40])
                sid = info['id']
            run_id = new_id('run')
            self.sessions.append(sid, 'user', text, skills=[spec.name for spec in selected])
            run = {
                'id': run_id,
                'status': 'running',
                'session_id': sid,
                'workflow_id': workflow_id,
                'skills': [spec.name for spec in selected],
                'message': text,
                'created_at': now_iso(),
                'updated_at': now_iso(),
                'events': [],
                'output': '',
                'error': '',
                'changes': [],
                'automatic': False,
            }
            try:
                plugin_extra = self.plugin.prepare_run(run, text, dict(context or {}), selected) or {}
            except Exception as exc:
                plugin_extra = {}
                self.sessions.append(sid, 'assistant', f'上下文准备失败：{exc}', run_id=run_id)
                raise APIError(500, f'上下文准备失败：{exc}', 'prepare_failed') from exc
            plugin_extra = self._with_read_only(plugin_extra, read_only)
            prompt = self._build_prompt(
                message=text, session_id=sid, skills=selected,
                plugin_extra=plugin_extra, workflow_id=workflow_id,
            )
            mcp_path, mcp_ref = self._write_mcp_config(run_id, sid)
            run['_prompt'] = prompt
            run['_mcp_config'] = mcp_ref
            self._runs[run_id] = run
            self._active_run_id = run_id
            self._save_run(run)
            info = self.sessions.info(sid) or {}
            native_id = str(info.get('native_session_id') or '')
        thread = threading.Thread(
            target=self._run_worker,
            args=(run_id, sid, prompt, mcp_path, native_id),
            daemon=True,
            name=f'shareagent-{run_id}',
        )
        thread.start()
        return {
            'ok': True,
            'run': {'id': run_id, 'status': 'running', 'session_id': sid, 'workflow_id': workflow_id},
        }

    def _run_driver(self, run_id: str, prompt: str, mcp_path: Path, *,
                    session_uuid: str = '', resume_id: str = '') -> tuple[Any, str]:
        driver = CLIDriver(self.root, backend=str(self.config.get('backend') or 'qoder'), config=self.config)
        with self._lock:
            self._drivers[run_id] = driver
        text_acc: list[str] = []

        def on_event(event: dict[str, Any]) -> None:
            if event.get('type') == 'text_delta':
                text_acc.append(str(event.get('text') or ''))
            self.append_run_event(run_id, event)

        try:
            result = driver.run(
                prompt,
                mcp_config=mcp_path,
                session_uuid=session_uuid,
                resume_id=resume_id,
                on_event=on_event,
            )
        finally:
            with self._lock:
                if self._drivers.get(run_id) is driver:
                    self._drivers.pop(run_id, None)
        output = str(result.output or '').strip() or ''.join(text_acc).strip()
        return result, output

    def _complete_run(self, run_id: str, status: str, *, output: str | None = None,
                      changes: list[dict[str, Any]] | None = None, native_session_id: str = '',
                      error: str = '', event: dict[str, Any] | None = None) -> None:
        with self._lock:
            run = self._runs.get(run_id) or read_json(self._run_path(run_id), {}) or {}
            run['status'] = status
            if output is not None:
                run['output'] = output
            if changes is not None:
                run['changes'] = [item['id'] for item in changes]
            if native_session_id:
                run['native_session_id'] = native_session_id
            if error:
                run['error'] = error
            if event is not None:
                run.setdefault('events', []).append(self._annotate_event(event))
            run['_prompt'] = ''
            run['_mcp_config'] = ''
            run['updated_at'] = now_iso()
            self._runs[run_id] = run
            self._save_run(run)
            if self._active_run_id == run_id:
                self._active_run_id = ''

    def _run_worker(self, run_id: str, session_id: str, prompt: str, mcp_path: Path, native_id: str) -> None:
        try:
            result, output = self._run_driver(
                run_id, prompt, mcp_path, session_uuid=session_id, resume_id=native_id,
            )
            if result.session_id:
                self.sessions.set_native_session(session_id, result.session_id)
            if output:
                self.sessions.append(session_id, 'assistant', output, run_id=run_id)
            changes = [public_change(item) for item in self.changes.list(run_id=run_id)]
            self._complete_run(
                run_id, 'done', output=output, changes=changes,
                native_session_id=result.session_id,
                event={'type': 'done', 'session_id': session_id, 'output': output,
                       'changes': changes, 'meta': result.meta},
            )
        except DriverCancelled:
            self._complete_run(
                run_id, 'cancelled',
                event={'type': 'cancelled', 'message': '已取消，未应用改动。'},
            )
        except Exception as exc:
            message = str(exc) or '任务失败'
            self._complete_run(
                run_id, 'error', error=message,
                event={'type': 'error', 'message': message},
            )

    def append_run_event(self, run_id: str, event: dict[str, Any], *, terminal: str = '') -> None:
        with self._lock:
            run = self._runs.get(run_id) or read_json(self._run_path(run_id), None)
            if not isinstance(run, dict):
                return
            events = list(run.get('events') or [])
            events.append(self._annotate_event(event))
            run['events'] = events[-3000:]
            run['updated_at'] = now_iso()
            if terminal:
                run['status'] = terminal
            self._runs[run_id] = run
            self._save_run(run)

    def run_payload(self, run_id: str, after: int = 0) -> dict[str, Any]:
        with self._lock:
            stored = self._runs.get(run_id)
            if stored is None:
                stored = read_json(self._run_path(run_id), None)
            if not isinstance(stored, dict):
                raise APIError(404, '任务不存在或已过期。', 'run_missing')
            status = stored.get('status') or 'running'
            events = [dict(item) if isinstance(item, dict) else item
                      for item in (stored.get('events') or [])]
            output = stored.get('output') or ''
            error = stored.get('error') or ''
            session_id = stored.get('session_id') or ''
            workflow_id = stored.get('workflow_id') or ''
        after = max(0, int(after))
        changes = [public_change(item) for item in self.changes.list(run_id=run_id)]
        return {
            'ok': True,
            'id': run_id,
            'status': status,
            'events': events[after:],
            'next': len(events),
            'output': output,
            'error': error,
            'session_id': session_id,
            'workflow_id': workflow_id,
            'changes': changes,
        }

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            driver = self._drivers.get(run_id)
        if driver is None:
            raise APIError(404, '任务不存在或已过期。', 'run_missing')
        stopping = False
        try:
            stopping = bool(driver.cancel())
        except Exception:
            stopping = False
        return {'ok': True, 'stopping': stopping}

    def run_sync(
        self,
        message: str,
        *,
        skills: list[str] | tuple[str, ...] | None = None,
        context: dict[str, Any] | None = None,
        read_only: bool = False,
        label: str = '',
    ) -> dict[str, Any]:
        text = str(message or '').strip()
        if not text:
            raise ValueError('消息为空。')
        selected = resolve_selected_skills(list(skills or []), self.root, self.manifest)
        run_id = new_id('run')
        run = {
            'id': run_id, 'status': 'running', 'session_id': '', 'workflow_id': '',
            'skills': [spec.name for spec in selected], 'message': text,
            'created_at': now_iso(), 'updated_at': now_iso(), 'events': [], 'output': '',
            'error': '', 'changes': [], 'automatic': True, 'label': label,
        }
        plugin_extra = self.plugin.prepare_run(run, text, dict(context or {}), selected) or {}
        plugin_extra = self._with_read_only(plugin_extra, read_only)
        prompt = self._build_prompt(message=text, session_id='', skills=selected, plugin_extra=plugin_extra)
        mcp_path, _ = self._write_mcp_config(run_id, '')
        self._save_run(run)
        try:
            result, output = self._run_driver(run_id, prompt, mcp_path)
            changes = self.changes.list(run_id=run_id)
            run['status'] = 'done'
            run['output'] = output
            run['changes'] = [item['id'] for item in changes]
            run['updated_at'] = now_iso()
            self._save_run(run)
            return {'ok': True, 'run_id': run_id, 'output': output, 'session_id': result.session_id,
                    'changes': changes, 'meta': result.meta}
        except Exception as exc:
            run['status'] = 'cancelled' if isinstance(exc, DriverCancelled) else 'error'
            run['error'] = str(exc)
            run['updated_at'] = now_iso()
            self._save_run(run)
            raise
        finally:
            with self._lock:
                self._drivers.pop(run_id, None)

    # ---------------- changes ----------------
    def _reject_manifest_ignored(self, rel: str) -> None:
        for prefix in self._ignored_prefixes:
            if rel == prefix or rel.startswith(prefix + '/'):
                raise ValueError(f'该路径已通过项目清单忽略：{rel}')

    def _rel_read(self, rel: str) -> tuple[str, Path]:
        normalized = self.plugin.check_read_path(str(rel))
        self._reject_manifest_ignored(normalized)
        target = resolve_inside(self.root, normalized)
        if target.is_symlink():
            raise APIError(422, f'不允许读取符号链接：{rel}', 'validation')
        return normalized, target

    def _check_symlink_chain(self, rel: str, *, status: int, code: str) -> None:
        cursor = self.root
        for part in Path(rel).parts:
            cursor = cursor / part
            try:
                if cursor.is_symlink():
                    raise APIError(status, f'不允许处理符号链接：{rel}', code)
            except OSError:
                continue

    def _read_current_text(self, rel: str) -> tuple[bool, str | None, str | None]:
        self._check_symlink_chain(rel, status=422, code='validation')
        try:
            target = resolve_inside(self.root, rel)
        except ValueError as exc:
            raise APIError(422, str(exc), 'validation') from exc
        if not target.exists():
            return False, None, None
        if not target.is_file():
            raise APIError(422, f'目标不是普通文件：{rel}', 'validation')
        data = target.read_bytes()
        if len(data) > MAX_FILE_BYTES:
            raise APIError(413, f'文件过大（上限 {MAX_FILE_BYTES // (1024 * 1024)} MiB）：{rel}', 'validation')
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise APIError(422, f'仅支持 UTF-8 文本文件：{rel}', 'validation') from exc
        return True, text, sha256_bytes(data)

    def create_file_proposal(
        self,
        *,
        files: list[dict[str, Any]] | dict[str, Any] | None = None,
        deletes: list[str] | None = None,
        title: str = '',
        summary: str = '',
        reason: str = '',
        run_id: str = '',
        session_id: str = '',
    ) -> dict[str, Any]:
        entries: list[dict[str, Any]] = []
        raw_files = files or []
        if isinstance(raw_files, dict):
            items = [{'path': path, 'content': content} for path, content in raw_files.items()]
        elif isinstance(raw_files, list):
            items = [dict(item) for item in raw_files if isinstance(item, dict)]
        else:
            raise APIError(422, 'files 必须是对象或数组。', 'validation')
        for item in items:
            rel = normalize_rel(str(item.get('path') or ''))
            normalized = self.plugin.check_write_path(rel, 'write')
            self._reject_manifest_ignored(normalized)
            content = item.get('content')
            if content is None:
                content = ''
            if not isinstance(content, str):
                raise APIError(422, f'文件内容必须是字符串：{rel}', 'validation')
            if len(content.encode('utf-8')) > MAX_FILE_BYTES:
                raise APIError(413, f'文件内容过大：{rel}', 'validation')
            entries.append({
                'path': normalized,
                'action': 'write',
                'content': content,
                'reason': str(item.get('reason') or reason or ''),
            })
        for raw in deletes or []:
            rel = normalize_rel(str(raw))
            normalized = self.plugin.check_write_path(rel, 'delete')
            self._reject_manifest_ignored(normalized)
            entries.append({'path': normalized, 'action': 'delete', 'content': None, 'reason': reason})
        if not entries:
            raise APIError(422, '没有提供任何文件改动。', 'validation')
        seen: set[str] = set()
        files_out: list[dict[str, Any]] = []
        for entry in entries:
            key = entry['path'].casefold()
            if key in seen:
                raise APIError(422, f'改动列表存在重复路径：{entry["path"]}', 'validation')
            seen.add(key)
            exists, before, base_sha = self._read_current_text(entry['path'])
            if entry['action'] == 'delete':
                if not exists:
                    raise APIError(422, f'要删除的文件不存在：{entry["path"]}', 'validation')
                after = None
            else:
                if exists and before == entry['content']:
                    continue
                after = entry['content']
            files_out.append({
                'path': entry['path'],
                'action': entry['action'],
                'content': after,
                'base_exists': exists,
                'base_sha256': base_sha,
                'before_text': before,
                'reason': entry['reason'],
                'diff': make_diff(entry['path'], before, after),
            })
        if not files_out:
            raise APIError(422, '内容无变化。', 'noop')
        change_data = {
            'kind': 'text_files',
            'title': str(title or '').strip() or '文件修改',
            'summary': str(summary or '').strip() or f'{len(files_out)} 个文件',
            'files': files_out,
            'payload': {},
            'run_id': run_id,
            'session_id': session_id,
        }
        self.plugin.validate_change(change_data)
        return self.changes.create(change_data)

    def propose_change(self, args: dict[str, Any], ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        data = dict(args or {})
        context = ctx or {}
        if not data.get('files') and not data.get('delete') and not data.get('deletes'):
            custom = self.plugin.propose_change(data, context)
            if custom is not None:
                custom.setdefault('run_id', context.get('run_id') or '')
                custom.setdefault('session_id', context.get('session_id') or '')
                self.plugin.validate_change(custom)
                change = self.changes.create(custom)
                return public_change(change)
            raise APIError(422, 'changes.propose 需要提供 files 或 delete。', 'validation')
        change = self.create_file_proposal(
            files=data.get('files'),
            deletes=list(data.get('delete') or []) + list(data.get('deletes') or []),
            title=str(data.get('title') or ''),
            summary=str(data.get('summary') or ''),
            reason=str(data.get('reason') or ''),
            run_id=str(context.get('run_id') or data.get('run_id') or ''),
            session_id=str(context.get('session_id') or data.get('session_id') or ''),
        )
        return public_change(change)

    def _apply_text_files(self, change: dict[str, Any]) -> dict[str, Any]:
        change_id = change['id']
        files = list(change.get('files') or [])
        if not files:
            raise APIError(422, '没有可写回的改动。', 'validation')
        backup_root = self.changes.backup_dir(change_id)
        backup_files = backup_root / 'files'
        manifest_entries: list[dict[str, Any]] = []
        ops: list[dict[str, Any]] = []
        for item in files:
            rel = normalize_rel(str(item.get('path') or ''))
            normalized = self.plugin.check_write_path(rel, str(item.get('action') or 'write'))
            self._reject_manifest_ignored(normalized)
            self._check_symlink_chain(normalized, status=409, code='conflict')
            target = resolve_inside(self.root, normalized)
            exists = target.exists()
            if exists and not target.is_file():
                raise APIError(409, f'目标不是普通文件：{normalized}', 'conflict')
            current_sha = sha256_bytes(target.read_bytes()) if exists else None
            expected_sha = item.get('base_sha256')
            if exists != bool(item.get('base_exists', expected_sha is not None)):
                raise APIError(409, f'文件在提议后发生变化：{normalized}', 'conflict')
            if current_sha != expected_sha:
                raise APIError(409, f'文件在提议后被外部修改，拒绝覆盖：{normalized}', 'conflict')
            action = str(item.get('action') or 'write')
            content = item.get('content')
            if action == 'delete':
                after = None
            else:
                if content is None:
                    raise APIError(422, f'缺少文件内容：{normalized}', 'validation')
                after = str(content).encode('utf-8')
            ops.append({
                'path': normalized,
                'action': action,
                'target': target,
                'exists': exists,
                'before_bytes': target.read_bytes() if exists else None,
                'after_bytes': after,
            })
        # backup
        for op in ops:
            if op['exists']:
                blob = backup_files / Path(op['path'])
                atomic_write_bytes(blob, op['before_bytes'] or b'')
            manifest_entries.append({
                'path': op['path'],
                'action': op['action'],
                'existed': op['exists'],
                'before_sha256': sha256_bytes(op['before_bytes']) if op['exists'] else None,
                'after_sha256': sha256_bytes(op['after_bytes']) if op['after_bytes'] is not None else None,
            })
        write_json(backup_root / 'manifest.json', {
            'change_id': change_id, 'created_at': now_iso(), 'files': manifest_entries,
        })
        created: list[str] = []
        applied: list[str] = []
        try:
            for op in ops:
                target: Path = op['target']
                if op['action'] == 'delete':
                    if target.exists():
                        target.unlink()
                else:
                    if not op['exists']:
                        created.append(op['path'])
                    atomic_write_bytes(target, op['after_bytes'] or b'')
                applied.append(op['path'])
        except BaseException:
            for path in reversed(created):
                try:
                    (self.root / Path(path)).unlink()
                except OSError:
                    pass
            for op in ops:
                if op['path'] in applied and op['exists']:
                    try:
                        atomic_write_bytes(op['target'], op['before_bytes'] or b'')
                    except OSError:
                        pass
            raise
        if change.get('kind') == 'text_files':
            # drop heavy before text from persisted change
            for item in files:
                item.pop('before_text', None)
        return {
            'applied': len(ops),
            'files': [op['path'] for op in ops],
            'backups': str(backup_root),
        }

    def apply_change(self, change_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._apply_lock:
            change = self.changes.get(change_id)
            if change is None:
                raise APIError(404, 'Change 不存在或已过期。', 'change_missing')
            status = str(change.get('status') or 'proposed')
            if status == 'applied':
                raise APIError(409, '该修改已经应用。', 'already_applied')
            if status == 'discarded':
                raise APIError(409, '该修改已丢弃。', 'discarded')
            if status == 'applying':
                raise APIError(409, '该修改正在写回中。', 'busy')
            if status == 'undone':
                raise APIError(409, '该修改已撤销。', 'undone')
            previous_status = status
            change = self.changes.update(change_id, status='applying', error='')
            try:
                self.plugin.validate_change(change)
                result = self.plugin.apply_change(change, body or {})
                if result is None:
                    result = self._apply_text_files(change)
                if not isinstance(result, dict):
                    result = {'result': result}
                change = self.changes.update(change_id, status='applied', result=result, error='', applied_at=now_iso())
                try:
                    post = self.plugin.post_apply(change, dict(result)) or result
                except Exception as exc:
                    post = {**result, 'post_apply_error': str(exc)}
                if post != result:
                    change = self.changes.update(change_id, result=post)
                message = str(post.get('message') or f'已应用修改（{change.get("title") or change_id}）')
                return {
                    'ok': True,
                    'change': public_change(change),
                    'result': change.get('result') or {},
                    'message': message,
                }
            except APIError as exc:
                self.changes.update(change_id, status=previous_status, error=exc.message)
                raise
            except Exception as exc:
                self.changes.update(change_id, status=previous_status, error=str(exc))
                raise APIError(422, str(exc) or '应用修改失败', 'apply_failed') from exc

    def discard_change(self, change_id: str) -> dict[str, Any]:
        with self._apply_lock:
            change = self.changes.get(change_id)
            if change is None:
                return {'ok': True}
            status = str(change.get('status') or 'proposed')
            if status == 'applied':
                raise APIError(409, '已应用的修改不能丢弃。', 'applied')
            if status == 'applying':
                raise APIError(409, '正在写回中，暂时不能丢弃。', 'busy')
            try:
                self.plugin.discard_change(change)
            finally:
                change = self.changes.update(change_id, status='discarded')
            return {'ok': True, 'change': public_change(change)}

    def preview_change(self, change_id: str, query: dict[str, Any] | None = None) -> dict[str, Any]:
        change = self.changes.get(change_id)
        if change is None:
            raise APIError(404, 'Change 不存在或已过期。', 'change_missing')
        result = self.plugin.preview_change(change, query or {})
        if result is None:
            raise APIError(404, '该修改没有预览。', 'preview_unavailable')
        return {'ok': True, 'change_id': change_id, 'preview': result}

    def undo_state(self) -> dict[str, Any]:
        applied = [item for item in self.changes.list(status='applied', limit=200)
                   if item.get('kind') == 'text_files' and self._backup_exists(item['id'])]
        undone = self.changes.list(status='undone', limit=1)
        if applied:
            latest = applied[0]
            return {'ok': True, 'available': True, 'already_undone': False,
                    'id': latest['id'], 'title': latest.get('title') or ''}
        return {'ok': True, 'available': False, 'already_undone': bool(undone),
                'id': undone[0]['id'] if undone else '', 'title': ''}

    def _backup_exists(self, change_id: str) -> bool:
        return (self.state_dir / 'backups' / str(change_id) / 'manifest.json').is_file()

    def undo_latest(self) -> dict[str, Any]:
        with self._apply_lock:
            applied = [item for item in self.changes.list(status='applied', limit=200)
                       if item.get('kind') == 'text_files' and self._backup_exists(item['id'])]
            if not applied:
                undone = self.changes.list(status='undone', limit=1)
                message = '最近一次写回已撤销。' if undone else '没有可撤销的写回。'
                return {'ok': True, 'restored': [], 'message': message}
            change = applied[0]
            change_id = change['id']
            backup_root = self.changes.backup_dir(change_id)
            manifest = read_json(backup_root / 'manifest.json', {}) or {}
            restored: list[str] = []
            for entry in manifest.get('files') or []:
                rel = str(entry.get('path') or '')
                target = resolve_inside(self.root, rel)
                if entry.get('existed'):
                    blob = backup_root / 'files' / Path(rel)
                    if blob.is_file():
                        atomic_write_bytes(target, blob.read_bytes())
                        restored.append(rel)
                else:
                    try:
                        if target.exists() and target.is_file():
                            target.unlink()
                            restored.append(rel)
                    except OSError:
                        pass
            change = self.changes.update(change_id, status='undone', undone_at=now_iso())
            try:
                self.plugin.undo_change(change)
            except Exception:
                pass
            return {'ok': True, 'restored': restored, 'id': change_id,
                    'message': f'已撤销 {len(restored)} 个文件'}

    # ---------------- built-in tools ----------------
    def _web(self) -> WebTools:
        if self._web_tools is None:
            self._web_tools = WebTools(searx_url=os.environ.get('SHAREAGENT_SEARX_URL', '').strip())
        return self._web_tools

    @staticmethod
    def _builtin_tool(name: str, title: str, description: str, schema: dict[str, Any], *,
                      read_only: bool, destructive: bool = False, idempotent: bool | None = None,
                      open_world: bool = False) -> dict[str, Any]:
        return {
            'name': name,
            'title': title,
            'description': description,
            'inputSchema': schema,
            'annotations': {
                'title': title,
                'readOnlyHint': read_only,
                'destructiveHint': destructive,
                'idempotentHint': read_only if idempotent is None else idempotent,
                'openWorldHint': open_world,
            },
        }

    def _normalize_plugin_tool(self, spec: Any, seen: set[str]) -> dict[str, Any]:
        if not isinstance(spec, dict):
            raise ValueError('插件工具定义必须是对象。')
        name = str(spec.get('name') or '').strip()
        if not _TOOL_NAME_RE.fullmatch(name):
            raise ValueError(f'插件工具名不符合 namespace.action 规范：{name!r}')
        if name in seen:
            raise ValueError(f'MCP 工具名重复或与内置工具冲突：{name}')
        description = str(spec.get('description') or '').strip()
        if not description:
            raise ValueError(f'插件工具缺少 description：{name}')
        schema = spec.get('inputSchema')
        if schema is None:
            schema = {'type': 'object', 'properties': {}}
        if not isinstance(schema, dict) or schema.get('type') != 'object':
            raise ValueError(f'插件工具 {name} 的 inputSchema 必须是 type=object 的 JSON Schema。')
        item = dict(spec)
        item.pop('handler', None)
        title = str(spec.get('title') or name).strip() or name
        verb = name.rsplit('.', 1)[-1]
        raw_annotations = spec.get('annotations') if isinstance(spec.get('annotations'), dict) else {}
        read_only = bool(raw_annotations.get('readOnlyHint', verb in _READ_ONLY_VERBS))
        item.update({
            'name': name,
            'title': title,
            'description': description,
            'inputSchema': schema,
            'annotations': {
                'title': str(raw_annotations.get('title') or title),
                'readOnlyHint': read_only,
                'destructiveHint': bool(raw_annotations.get('destructiveHint', False)),
                'idempotentHint': bool(raw_annotations.get('idempotentHint', read_only)),
                'openWorldHint': bool(raw_annotations.get('openWorldHint', False)),
            },
        })
        return item

    def tool_definitions(self) -> list[dict[str, Any]]:
        make = self._builtin_tool
        tools: list[dict[str, Any]] = [
            make('project.info', '项目信息', '了解当前项目：基本信息、项目文件地图、可用技能、工作流与领域工具。开始新任务或不确定项目结构时先调用它。',
                 {'type': 'object', 'properties': {}, 'additionalProperties': False}, read_only=True),
            make('skills.list', '技能列表', '列出项目技能及其适用场景。遇到复杂或项目专属任务时先用它挑选并阅读对应技能。',
                 {'type': 'object', 'properties': {}, 'additionalProperties': False}, read_only=True),
            make('skills.read', '读取技能', '读取指定技能的完整操作手册（步骤、工具用法、输出规范）。按技能执行能少走弯路。',
                 {'type': 'object', 'properties': {'name': {'type': 'string'}}, 'required': ['name']}, read_only=True),
            make('files.list', '文件列表', '列出项目内可读文件（相对路径）。大项目用 prefix 限定目录（例如 app/、papers/Demo），limit 控制条数；隐藏与敏感目录会自动过滤。',
                 {'type': 'object', 'properties': {'prefix': {'type': 'string'}, 'limit': {'type': 'integer'}}},
                 read_only=True),
            make('files.read', '读取文件', '读取项目内 UTF-8 文本文件。大文件用 start_line / end_line 或 max_chars 分段读取；返回总行数、当前范围与 next_start_line，便于继续读取。',
                 {'type': 'object', 'properties': {
                     'path': {'type': 'string'}, 'start_line': {'type': 'integer'},
                     'end_line': {'type': 'integer'}, 'max_chars': {'type': 'integer'},
                 }, 'required': ['path']}, read_only=True),
            make('files.search', '搜索文件', '在项目文本文件中搜索字符串或正则（regex=true），可用 prefix 限定范围；适合快速定位代码、配置、公式、关键词与引用位置。',
                 {'type': 'object', 'properties': {
                     'query': {'type': 'string'}, 'prefix': {'type': 'string'},
                     'regex': {'type': 'boolean'}, 'max_results': {'type': 'integer'},
                 }, 'required': ['query']}, read_only=True),
            make('changes.list', 'Change 列表',
                 '列出当前的 Change 提议摘要及其状态（不含完整 diff/payload；需要详情时用 changes.get）。',
                 {'type': 'object', 'properties': {
                     'run_id': {'type': 'string'}, 'session_id': {'type': 'string'},
                     'status': {'type': 'string'}, 'kind': {'type': 'string'},
                     'limit': {'type': 'integer'},
                 }}, read_only=True),
            make('changes.get', '读取 Change', '读取一个 Change 的完整信息（含 diff 与 payload）；需要核对已提交提议内容时使用。',
                 {'type': 'object', 'properties': {'id': {'type': 'string'}}, 'required': ['id']}, read_only=True),
            make('changes.propose', '提交 Change 提议',
                 '向用户提议修改并生成待确认 Change（用户点击“应用”后写入）。文本修改提供 files（每项含 path、完整 content、可选 reason）和/或 delete 路径列表；'
                 '领域工具也可通过此入口提交自定义 kind 与 payload。可一次提交多个文件；写清 title、summary 与 reason 便于用户审查。',
                 {'type': 'object', 'properties': {
                     'title': {'type': 'string'},
                     'summary': {'type': 'string'},
                     'reason': {'type': 'string'},
                     'kind': {'type': 'string'},
                     'files': {
                         'type': 'array',
                         'items': {
                             'type': 'object',
                             'properties': {
                                 'path': {'type': 'string'}, 'content': {'type': 'string'},
                                 'reason': {'type': 'string'},
                             },
                             'required': ['path', 'content'],
                         },
                     },
                     'delete': {'type': 'array', 'items': {'type': 'string'}},
                     'deletes': {'type': 'array', 'items': {'type': 'string'}},
                     'payload': {'type': 'object'},
                 }, 'additionalProperties': True}, read_only=False, idempotent=False),
            make('workflows.list', '工作流列表', '列出项目注册的工作流及其用途；若已有匹配的端到端流程，可直接用 workflows.run 启动。',
                 {'type': 'object', 'properties': {}, 'additionalProperties': False}, read_only=True),
            make('workflows.run', '运行工作流', '启动一个项目工作流（AI 工作流或程序工作流），通过 args / context 传入本轮参数；适合复用项目内置的标准流程。',
                 {'type': 'object', 'properties': {
                     'id': {'type': 'string'}, 'args': {'type': 'object'}, 'context': {'type': 'object'},
                 }, 'required': ['id']}, read_only=False, idempotent=False),
            make('workflows.status', '工作流状态', '查看工作流运行状态。',
                 {'type': 'object', 'properties': {'run_id': {'type': 'string'}}, 'required': ['run_id']}, read_only=True),
            make('workflows.cancel', '取消工作流', '取消正在运行的工作流。',
                 {'type': 'object', 'properties': {'run_id': {'type': 'string'}}, 'required': ['run_id']},
                 read_only=False, idempotent=True),
            make('web.search', '联网搜索',
                 '联网搜索公开网页（可选 SearXNG、DuckDuckGo、维基百科回退），返回标题、URL 与摘要。',
                 {'type': 'object', 'properties': {
                     'query': {'type': 'string', 'description': '搜索关键词'},
                     'count': {'type': 'integer', 'minimum': 1, 'maximum': 10, 'description': '返回结果数，默认 6'},
                 }, 'required': ['query']}, read_only=True, open_world=True),
            make('web.fetch', '抓取网页',
                 '抓取公网网页并提取可读正文（自动去除脚本/样式，SSRF 防护，只允许公网 http/https）。',
                 {'type': 'object', 'properties': {
                     'url': {'type': 'string', 'description': '公网 http/https URL'},
                     'max_chars': {'type': 'integer', 'minimum': 500, 'maximum': 30000, 'description': '正文最大字符数，默认 8000'},
                 }, 'required': ['url']}, read_only=True, open_world=True),
        ]
        seen = {str(item['name']) for item in tools}
        for spec in self.plugin.tools() or []:
            item = self._normalize_plugin_tool(spec, seen)
            seen.add(item['name'])
            tools.append(item)
        return tools

    def _call_web_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        try:
            if name == 'web.search':
                query = str(arguments.get('query') or '').strip()
                if not query:
                    raise APIError(422, 'query 不能为空。', 'validation')
                try:
                    count = int(arguments.get('count') or 6)
                except (TypeError, ValueError) as exc:
                    raise APIError(422, 'count 必须是整数。', 'validation') from exc
                return self._web().web_search(query, count)
            if name == 'web.fetch':
                url = str(arguments.get('url') or '').strip()
                if not url:
                    raise APIError(422, 'url 不能为空。', 'validation')
                try:
                    max_chars = int(arguments.get('max_chars') or 8000)
                except (TypeError, ValueError) as exc:
                    raise APIError(422, 'max_chars 必须是整数。', 'validation') from exc
                return self._web().web_fetch(url, max_chars)
        except APIError:
            raise
        except ToolError as exc:
            raise APIError(422, str(exc), 'tool_error', tool=name) from exc
        raise KeyError(f'未知工具：{name}')

    def call_tool(self, name: str, args: dict[str, Any] | None, ctx: dict[str, Any] | None = None) -> Any:
        arguments = dict(args or {})
        context = dict(ctx or {})
        if name == 'project.info':
            return {
                'root': str(self.root),
                'manifest': strip_private(self.manifest),
                'project': strip_private(self.plugin.project() or {}),
                'instructions': self.plugin.instructions(),
                'skills': [spec.public() for spec in self.skills()],
                'workflows': self.list_workflows(),
                'project_map': self._project_map(),
            }
        if name == 'skills.list':
            return {'skills': [spec.public() for spec in self.skills()]}
        if name == 'skills.read':
            spec = get_skill(str(arguments.get('name') or ''), self.root, self.manifest)
            if spec is None:
                raise ValueError(f'未知技能：{arguments.get("name")}')
            return {'name': spec.name, 'description': spec.description, 'path': str(spec.path),
                    'content': spec.content()}
        if name == 'files.list':
            prefix = normalize_rel(str(arguments.get('prefix'))) if str(arguments.get('prefix') or '').strip() else ''
            limit = max(1, min(2000, int(arguments.get('limit') or 500)))
            files = self._project_files(prefix=prefix, limit=20000)
            return {'files': files[:limit], 'truncated': len(files) > limit}
        if name == 'files.read':
            normalized, target = self._rel_read(str(arguments.get('path') or ''))
            if not target.is_file():
                raise FileNotFoundError(f'文件不存在：{normalized}')
            data = target.read_bytes()
            if len(data) > MAX_FILE_BYTES:
                raise ValueError(f'文件过大：{normalized}')
            try:
                text = data.decode('utf-8')
            except UnicodeDecodeError:
                raise ValueError(f'不是 UTF-8 文本文件：{normalized}')
            all_lines = text.splitlines()
            total_lines = len(all_lines)
            start = arguments.get('start_line')
            end = arguments.get('end_line')
            first = max(1, int(start or 1))
            last = min(total_lines, int(end or total_lines))
            if last < first:
                selected: list[str] = []
            else:
                selected = all_lines[first - 1:last]
            joined = '\n'.join(selected)
            max_chars = int(arguments.get('max_chars') or MAX_FILE_READ_CHARS)
            max_chars = max(1000, min(200_000, max_chars))
            content = joined
            if len(content) > max_chars:
                content = content[:max_chars]
                newline = content.rfind('\n')
                if newline >= 0:
                    content = content[:newline]
            returned_lines = len(content.splitlines()) if content else 0
            truncated = len(content) < len(joined) or (last < total_lines)
            next_start_line = (first + returned_lines) if truncated and returned_lines else None
            return {
                'path': normalized,
                'content': content,
                'lines': returned_lines,
                'total_lines': total_lines,
                'start_line': first if returned_lines else 0,
                'end_line': (first + returned_lines - 1) if returned_lines else 0,
                'truncated': truncated,
                'next_start_line': next_start_line,
            }
        if name == 'files.search':
            query = str(arguments.get('query') or '')
            if not query:
                raise ValueError('query 不能为空。')
            prefix = str(arguments.get('prefix') or '').strip('/')
            use_regex = bool(arguments.get('regex'))
            max_results = max(1, min(200, int(arguments.get('max_results') or 50)))
            pattern = re.compile(query) if use_regex else None
            matches: list[dict[str, Any]] = []
            files = self._project_files(prefix=prefix, limit=20000)
            scan_truncated = len(files) >= 20000
            for rel in files:
                target = resolve_inside(self.root, rel)
                if not is_readable_rel(rel, self._ignored_prefixes) or not target.is_file():
                    continue
                try:
                    if target.stat().st_size > 2 * 1024 * 1024:
                        continue
                    text = target.read_text(encoding='utf-8')
                except (OSError, UnicodeDecodeError):
                    continue
                for lineno, line in enumerate(text.splitlines(), 1):
                    hit = bool(pattern.search(line)) if pattern else (query in line)
                    if hit:
                        matches.append({'path': rel, 'line': lineno, 'text': line[:400]})
                        if len(matches) >= max_results:
                            return {'matches': matches, 'truncated': True}
            return {'matches': matches, 'truncated': scan_truncated}
        if name == 'changes.list':
            limit = max(1, min(200, int(arguments.get('limit') or 100)))
            if any(key in arguments for key in ('run_id', 'session_id', 'status', 'kind')):
                items = self.changes.list(
                    run_id=str(arguments.get('run_id') or ''),
                    session_id=str(arguments.get('session_id') or ''),
                    status=str(arguments.get('status') or ''),
                    kind=str(arguments.get('kind') or ''),
                    limit=limit,
                )
            else:
                items = self.changes.list(limit=limit)
            return {'changes': [public_change_summary(item) for item in items]}
        if name == 'changes.propose':
            return self.propose_change(arguments, context)
        if name == 'changes.get':
            change = self.changes.get(str(arguments.get('id') or ''))
            if change is None:
                raise KeyError('Change 不存在')
            return {'change': public_change(change)}
        if name == 'workflows.list':
            return {'workflows': self.list_workflows()}
        if name == 'workflows.run':
            return self.start_workflow(str(arguments.get('id') or ''), dict(arguments.get('args') or {}),
                                       session_id=str(context.get('session_id') or ''),
                                       context=dict(arguments.get('context') or {}))
        if name == 'workflows.status':
            run = self.workflows.get(str(arguments.get('run_id') or ''))
            if run is None:
                raise KeyError('工作流运行不存在')
            return {'run': run}
        if name == 'workflows.cancel':
            return self.cancel_workflow(str(arguments.get('run_id') or ''))
        if name in {'web.search', 'web.fetch'}:
            return self._call_web_tool(name, arguments)
        domain_names = {str(item.get('name') or ''): item for item in (self.plugin.tools() or [])}
        if name in domain_names:
            return self.plugin.call_tool(name, arguments, context)
        raise KeyError(f'未知工具：{name}')

    # ---------------- workflows ----------------
    def list_workflows(self) -> list[dict[str, Any]]:
        raw = self.plugin.workflows() or []
        result: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get('id'):
                continue
            result.append({
                'id': str(item['id']),
                'label': str(item.get('label') or item['id']),
                'description': str(item.get('description') or ''),
                'kind': str(item.get('kind') or 'ai'),
                'skill': str(item.get('skill') or ''),
                'inputSchema': item.get('inputSchema') or {'type': 'object', 'properties': {}},
                'prompt_template': str(item.get('prompt_template') or ''),
            })
        return result

    def _workflow_spec(self, workflow_id: str) -> dict[str, Any]:
        for item in self.plugin.workflows() or []:
            if str(item.get('id') or '') == str(workflow_id):
                return item
        raise APIError(404, f'未知工作流：{workflow_id}', 'workflow_missing')

    def start_workflow(self, workflow_id: str, args: dict[str, Any] | None = None,
                       *, session_id: str = '', context: dict[str, Any] | None = None) -> dict[str, Any]:
        spec = self._workflow_spec(workflow_id)
        data = dict(args or {})
        kind = str(spec.get('kind') or 'ai')
        if kind == 'ai':
            supplied = str(data.get('message') or data.get('prompt') or '').strip()
            template = str(spec.get('prompt_template') or '').strip()
            if template:
                try:
                    rendered = template.format_map(_SafeFormat(data, workflow=workflow_id,
                                                               label=spec.get('label') or workflow_id))
                except Exception:
                    rendered = template
                if supplied and '{message}' not in template and '{prompt}' not in template:
                    message = rendered + '\n\n补充说明：' + supplied
                else:
                    message = rendered
            elif supplied:
                message = supplied
            else:
                message = f'执行工作流「{spec.get("label") or workflow_id}」。'
            skill = str(spec.get('skill') or '')
            skills = [skill] if skill else []
            run_result = self.start_run(
                message, session_id=session_id or None, skills=skills,
                context={**data, **(context or {})}, workflow_id=workflow_id,
            )
            return {'ok': True, 'kind': 'ai', 'workflow': workflow_id, 'run': run_result['run']}
        run = self.workflows.create(workflow_id, data)
        cancel_event = threading.Event()
        self._workflow_cancel[run['id']] = cancel_event
        wctx = WorkflowContext(self, run, cancel_event)

        def worker() -> None:
            try:
                handler = spec.get('handler')
                if handler is None and hasattr(self.plugin, 'handle_workflow'):
                    handler = lambda a, c: self.plugin.handle_workflow(workflow_id, a, c)
                if handler is None:
                    raise RuntimeError(f'工作流 {workflow_id} 没有可执行处理器')
                result = handler(data, wctx) or {}
                if not isinstance(result, dict):
                    result = {'value': result}
                self.workflows.update(run['id'], status='done', result=result)
            except InterruptedError as exc:
                self.workflows.update(run['id'], status='cancelled', error=str(exc))
            except Exception as exc:
                self.workflows.update(run['id'], status='error', error=str(exc) or '工作流失败')
            finally:
                self._workflow_cancel.pop(run['id'], None)

        threading.Thread(target=worker, daemon=True, name=f'shareagent-wf-{run["id"]}').start()
        return {'ok': True, 'kind': 'program', 'workflow': workflow_id, 'run': run}

    def cancel_workflow(self, run_id: str) -> dict[str, Any]:
        event = self._workflow_cancel.get(run_id)
        if event is not None:
            event.set()
            return {'ok': True, 'stopping': True}
        run = self.workflows.get(run_id)
        if not run:
            raise APIError(404, '工作流运行不存在。', 'workflow_missing')
        return {'ok': True, 'stopping': False}

    # ---------------- MCP ----------------
    def handle_mcp_rpc(self, payload: dict[str, Any], ctx: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if not isinstance(payload, dict):
            return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid Request'}}
        request_id = payload.get('id')
        method = str(payload.get('method') or '')
        params = payload.get('params') if isinstance(payload.get('params'), dict) else {}
        context = dict(ctx or {})
        if request_id is None and method.startswith('notifications/'):
            return None
        try:
            if method == 'initialize':
                requested = str(params.get('protocolVersion') or MCP_PROTOCOL_DEFAULT).strip()
                negotiated = requested if requested in MCP_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSIONS[0]
                result = {
                    'protocolVersion': negotiated,
                    'capabilities': {'tools': {'listChanged': False}, 'resources': {}, 'prompts': {}},
                    'serverInfo': {
                        'name': 'shareagent',
                        'version': str(self.manifest.get('shareagent_version') or '1.0.0'),
                    },
                    'instructions': (
                        str(self.plugin.instructions() or '') +
                        '\n所有项目修改必须通过 changes.propose 或项目领域工具提交为 Change 提议，'
                        '等待用户在界面确认后应用，绝不能直接写盘。'
                    ).strip(),
                }
            elif method == 'ping':
                result = {}
            elif method == 'tools/list':
                result = {'tools': self.tool_definitions()}
            elif method == 'tools/call':
                name = str(params.get('name') or '')
                arguments = params.get('arguments') if isinstance(params.get('arguments'), dict) else {}
                try:
                    value = self.call_tool(name, arguments, context)
                    text = json.dumps(value, ensure_ascii=False, default=str)
                    result = {
                        'content': [{'type': 'text', 'text': text}],
                        'structuredContent': value if isinstance(value, dict) else {'value': value},
                        'isError': False,
                    }
                except Exception as exc:
                    result = {
                        'content': [{'type': 'text', 'text': f'{type(exc).__name__}: {exc}'}],
                        'isError': True,
                    }
            elif method == 'resources/list':
                resources = [{
                    'uri': 'shareagent://project/info', 'name': 'project-info',
                    'description': '项目与技能信息', 'mimeType': 'application/json',
                }]
                for spec in self.skills():
                    resources.append({
                        'uri': f'shareagent://skills/{spec.name}', 'name': spec.name,
                        'description': spec.description, 'mimeType': 'text/markdown',
                    })
                result = {'resources': resources}
            elif method == 'resources/read':
                uri = str(params.get('uri') or '')
                if uri == 'shareagent://project/info':
                    text = json.dumps(self.call_tool('project.info', {}, context), ensure_ascii=False, indent=2)
                    mime = 'application/json'
                elif uri.startswith('shareagent://skills/'):
                    name = uri[len('shareagent://skills/'):]
                    spec = get_skill(name, self.root, self.manifest)
                    if spec is None:
                        raise KeyError(f'未知资源：{uri}')
                    text = spec.content()
                    mime = 'text/markdown'
                else:
                    raise KeyError(f'未知资源：{uri}')
                result = {'contents': [{'uri': uri, 'mimeType': mime, 'text': text}]}
            elif method == 'prompts/list':
                result = {'prompts': [
                    {'name': spec.name, 'description': spec.description} for spec in self.skills()
                ]}
            elif method == 'prompts/get':
                spec = get_skill(str(params.get('name') or ''), self.root, self.manifest)
                if spec is None:
                    raise KeyError(f'未知提示：{params.get("name")}')
                result = {
                    'description': spec.description,
                    'messages': [{'role': 'user', 'content': {'type': 'text', 'text': spec.content()}}],
                }
            elif method in {'notifications/initialized', 'notifications/cancelled'}:
                return None
            elif method == 'shutdown':
                result = {}
            else:
                return {'jsonrpc': '2.0', 'id': request_id,
                        'error': {'code': -32601, 'message': f'Method not found: {method}'}}
            return {'jsonrpc': '2.0', 'id': request_id, 'result': result}
        except Exception as exc:
            return {'jsonrpc': '2.0', 'id': request_id,
                    'error': {'code': -32603, 'message': str(exc)}}

    def handle_mcp_http(self, payload: Any, headers: dict[str, str] | None = None,
                        context: dict[str, Any] | None = None) -> Any:
        hdrs = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        auth = hdrs.get('authorization', '')
        token = auth[7:].strip() if auth.lower().startswith('bearer ') else hdrs.get('x-shareagent-token', '')
        if not hmac.compare_digest(token, self.token):
            raise PermissionError('无效的 ShareAgent MCP token')
        ctx = {
            'run_id': hdrs.get('x-shareagent-run', ''),
            'session_id': hdrs.get('x-shareagent-session', ''),
            **(context or {}),
        }
        if isinstance(payload, list):
            responses = [item for item in (self.handle_mcp_rpc(entry, ctx) for entry in payload) if item is not None]
            return responses
        response = self.handle_mcp_rpc(payload, ctx)
        return response if response is not None else {'jsonrpc': '2.0', 'id': None, 'result': {}}

    # ---------------- HTTP API ----------------
    def handle_api(self, method: str, path: str, query: dict[str, Any] | None = None,
                   body: Any = None, headers: dict[str, str] | None = None) -> Any:
        url = urlsplit(path)
        parts = [unquote(part) for part in url.path.strip('/').split('/') if part]
        qs = parse_qs(url.query) if query is None else query
        verb = str(method or 'GET').upper()
        if parts[:2] != ['api', 'ai']:
            raise APIError(404, '未找到此接口。', 'route')
        tail = parts[2:]
        if tail == ['mcp'] and verb == 'POST':
            return self.handle_mcp_http(body if body is not None else {}, headers)
        if body is not None and not isinstance(body, dict):
            raise APIError(400, '请求体必须是 JSON 对象。', 'validation')
        data = dict(body or {})

        def first(name: str, default: str = '') -> str:
            value = qs.get(name)
            if isinstance(value, list):
                return str(value[0]) if value else default
            return str(value) if value is not None else default
        if verb == 'GET':
            if tail == ['status']:
                active = self._active_run()
                return {
                    'ok': True,
                    'project': strip_private(self.plugin.project() or {}),
                    'manifest': strip_private(self.manifest),
                    'backend': self.backend_info(),
                    'running': bool(active),
                    'active_run': active['id'] if active else '',
                    'skills': [spec.public() for spec in self.skills()],
                    'workflows': self.list_workflows(),
                }
            if tail == ['sessions']:
                return self.list_sessions_payload()
            if tail == ['skills']:
                return self.skills_payload()
            if tail == ['completion']:
                return self.completion_payload()
            if tail == ['undo-state']:
                return self.undo_state()
            if tail == ['config']:
                return {'ok': True, 'config': self.config_payload(), 'backend': self.backend_info()}
            if tail == ['context']:
                return {'ok': True, 'context': self.context_payload()}
            if tail == ['workflows']:
                return {'ok': True, 'workflows': self.list_workflows()}
            if len(tail) == 2 and tail[0] == 'session':
                return self.session_payload(tail[1])
            if len(tail) == 2 and tail[0] == 'run':
                try:
                    after = int(first('after', '0'))
                except ValueError as exc:
                    raise APIError(400, 'after 须为非负整数。', 'cursor') from exc
                return self.run_payload(tail[1], after)
            if tail == ['changes']:
                items = self.changes.list(
                    run_id=first('run_id'), session_id=first('session_id'),
                    status=first('status'), kind=first('kind'),
                    limit=max(1, min(200, int(first('limit', '100') or 100))),
                )
                return {'ok': True, 'changes': [public_change(item) for item in items]}
            if len(tail) == 2 and tail[0] == 'changes':
                change = self.changes.get(tail[1])
                if change is None:
                    raise APIError(404, 'Change 不存在或已过期。', 'change_missing')
                return {'ok': True, 'change': public_change(change)}
            if len(tail) == 3 and tail[0] == 'changes' and tail[2] == 'preview':
                query_map = {key: values[-1] if isinstance(values, list) and values else values
                             for key, values in qs.items()}
                return self.preview_change(tail[1], query_map)
            if len(tail) == 3 and tail[0] == 'workflows' and tail[1] == 'runs':
                run = self.workflows.get(tail[2])
                if run is None:
                    raise APIError(404, '工作流运行不存在。', 'workflow_missing')
                return {'ok': True, 'run': run}
            if tail == ['workflows', 'runs']:
                return {'ok': True, 'runs': self.workflows.list()}
        if verb == 'POST':
            if tail == ['run']:
                return self.start_run(
                    str(data.get('message') or ''),
                    session_id=str(data.get('session_id') or '') or None,
                    skills=list(data.get('skills') or data.get('extra_skills') or []),
                    context=data.get('context') if isinstance(data.get('context'), dict) else {},
                )
            if len(tail) == 3 and tail[0] == 'run' and tail[2] == 'cancel':
                return self.cancel_run(tail[1])
            if tail == ['session', 'rename']:
                return self.rename_session(str(data.get('session_id') or data.get('id') or ''),
                                           str(data.get('title') or ''))
            if tail == ['session', 'delete']:
                return self.delete_session(str(data.get('session_id') or data.get('id') or ''))
            if tail == ['undo']:
                return self.undo_latest()
            if tail == ['context']:
                return self.set_context(data)
            if tail == ['config']:
                return self.update_config(data)
            if len(tail) == 3 and tail[0] == 'changes' and tail[2] == 'apply':
                return self.apply_change(tail[1], data)
            if len(tail) == 3 and tail[0] == 'changes' and tail[2] == 'discard':
                return self.discard_change(tail[1])
            if len(tail) == 3 and tail[0] == 'workflows' and tail[2] == 'run':
                return self.start_workflow(tail[1], data.get('args') if isinstance(data.get('args'), dict) else data,
                                           session_id=str(data.get('session_id') or ''),
                                           context=data.get('context') if isinstance(data.get('context'), dict) else {})
            if len(tail) == 4 and tail[0] == 'workflows' and tail[1] == 'runs' and tail[3] == 'cancel':
                return self.cancel_workflow(tail[2])
        raise APIError(404, '未找到此接口。', 'route')


class _SafeFormat(dict):
    def __init__(self, data: dict[str, Any], **extra: Any):
        super().__init__({**data, **extra})

    def __missing__(self, key: str) -> str:
        return ''
