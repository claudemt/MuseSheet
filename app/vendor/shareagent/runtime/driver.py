from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import backend_command, load_global_config, qoder_env


class DriverCancelled(RuntimeError):
    pass


@dataclass(slots=True)
class DriverResult:
    output: str = ''
    session_id: str = ''
    cancelled: bool = False
    is_error: bool = False
    returncode: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


class StreamTranslator:
    """Translate Claude/Qoder stream-json events into ShareAgent UI events."""

    def __init__(self) -> None:
        self.text_seen = False
        self.thinking_seen = False
        self.session_id = ''

    def feed(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(event, dict):
            return []
        kind = str(event.get('type') or '')
        out: list[dict[str, Any]] = []
        if kind == 'system':
            session_id = str(event.get('session_id') or '')
            if session_id:
                self.session_id = session_id
            if event.get('subtype') == 'init':
                out.append({
                    'type': 'system',
                    'session_id': session_id,
                    'model': str(event.get('model') or ''),
                    'backend': str(event.get('backend') or ''),
                })
            return out
        if kind == 'stream_event':
            inner = event.get('event') or {}
            if isinstance(inner, dict):
                if inner.get('type') == 'content_block_delta':
                    delta = inner.get('delta') or {}
                    if delta.get('type') == 'text_delta':
                        text = str(delta.get('text') or '')
                        if text:
                            self.text_seen = True
                            out.append({'type': 'text_delta', 'text': text})
                    elif delta.get('type') == 'thinking_delta':
                        text = str(delta.get('text') or '')
                        if text:
                            self.thinking_seen = True
                            out.append({'type': 'thinking_delta', 'text': text})
            return out
        if kind == 'assistant':
            message = event.get('message') or {}
            content = message.get('content') if isinstance(message, dict) else None
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get('type')
                    if btype == 'tool_use':
                        out.append({
                            'type': 'tool_start',
                            'id': str(block.get('id') or ''),
                            'name': str(block.get('name') or ''),
                            'input': block.get('input') if isinstance(block.get('input'), (dict, list, str)) else {},
                        })
                    elif btype == 'text' and not self.text_seen:
                        text = str(block.get('text') or '')
                        if text:
                            out.append({'type': 'text', 'text': text})
            return out
        if kind == 'user':
            message = event.get('message') or {}
            content = message.get('content') if isinstance(message, dict) else None
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get('type') == 'tool_result':
                        raw = block.get('content')
                        if isinstance(raw, list):
                            text = ' '.join(
                                str(item.get('text') or '') for item in raw
                                if isinstance(item, dict) and item.get('type') == 'text'
                            )
                        else:
                            text = str(raw or '')
                        out.append({
                            'type': 'tool_result',
                            'tool_use_id': str(block.get('tool_use_id') or ''),
                            'is_error': bool(block.get('is_error')),
                            'content': text[:4000],
                        })
            return out
        if kind == 'result':
            return out
        return out

    def finish(self) -> list[dict[str, Any]]:
        return []


def build_driver_command(
    backend: str,
    *,
    mcp_config: str | Path,
    model: str,
    effort: str,
    max_turns: int,
    session_uuid: str = '',
    resume_id: str = '',
    config: dict[str, Any] | None = None,
) -> tuple[list[str], dict[str, str]]:
    cfg = config or load_global_config()
    cmd = backend_command(backend, cfg)
    if not cmd:
        raise RuntimeError(f'未找到后端命令：{backend}')
    env = _child_env(backend)
    if backend == 'claude':
        args = [
            *cmd, '-p',
            '--output-format', 'stream-json', '--verbose', '--include-partial-messages',
            '--mcp-config', str(mcp_config), '--strict-mcp-config',
            '--tools', 'Read,Glob,Grep',
            '--permission-mode', 'acceptEdits',
            '--allowedTools', 'Read,Glob,Grep,mcp__shareagent',
        ]
        if model:
            args += ['--model', model]
        if max_turns:
            args += ['--max-turns', str(max_turns)]
        if resume_id:
            args += ['--resume', resume_id]
        elif session_uuid:
            args += ['--session-id', session_uuid]
        return args, env
    args = [
        *cmd,
        '--permission-mode', 'dont_ask',
        '--allowed-mcp-server-names', 'shareagent',
        '--allowed-tools', 'mcp__shareagent',
        '--output-format', 'stream-json',
        '--include-partial-messages',
        '--mcp-config', str(mcp_config), '--strict-mcp-config',
        '--tools', 'Read,Glob,Grep,mcp_list,mcp_get,mcp_call',
    ]
    if max_turns:
        args += ['--max-turns', str(max_turns)]
    # Qoder 本机配置把 DeepSeek-Flash 作为本地默认模型；显式传该名称会被判为不可用并退回 auto。
    if model and model.strip().lower() not in {'deepseek-flash', 'deepseek-v4-flash'}:
        args += ['--model', model]
    if effort:
        args += ['--reasoning-effort', effort]
    if resume_id:
        args += ['--resume', resume_id]
    elif session_uuid:
        args += ['--session-id', session_uuid]
    args += ['-p']
    return args, env


def _child_env(backend: str) -> dict[str, str]:
    allow_exact = {
        'PATH', 'PATHEXT', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC',
        'USERPROFILE', 'HOME', 'HOMEDRIVE', 'HOMEPATH', 'USERNAME', 'APPDATA',
        'LOCALAPPDATA', 'TEMP', 'TMP', 'TMPDIR', 'NUMBER_OF_PROCESSORS',
        'PROCESSOR_ARCHITECTURE', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMDATA',
        'OS', 'LANG', 'LC_ALL', 'PYTHONUTF8', 'PYTHONPATH', 'PYTHONIOENCODING',
    }
    allow_prefix = ('ANTHROPIC_', 'CLAUDE_', 'QODERCN_', 'SHAREAGENT_')
    base = qoder_env() if backend == 'qoder' else dict(os.environ)
    env: dict[str, str] = {}
    for key, value in base.items():
        upper = key.upper()
        if upper in allow_exact or upper.startswith(allow_prefix):
            env[key] = value
    env.setdefault('PYTHONUTF8', '1')
    env.setdefault('PYTHONIOENCODING', 'utf-8')
    return env


class CLIDriver:
    def __init__(
        self,
        root: str | Path,
        *,
        backend: str = '',
        config: dict[str, Any] | None = None,
    ):
        self.root = Path(root).resolve()
        self.config = config or load_global_config()
        self.backend = (backend or str(self.config.get('backend') or 'qoder')).strip().lower()
        self._process: subprocess.Popen[str] | None = None
        self._cancel_event = threading.Event()
        self._lock = threading.RLock()

    def available(self) -> tuple[bool, str]:
        backend = self.backend
        if backend == 'claude':
            cmd = backend_command('claude', self.config)
            label = 'Claude'
        elif backend == 'qoder':
            cmd = backend_command('qoder', self.config)
            label = 'Qoder CN CLI'
        else:
            return False, f'未知后端：{backend}'
        if not cmd:
            return False, f'未找到 {label} 可执行文件'
        if not Path(cmd[0]).exists() and not os.access(cmd[0], os.X_OK):
            return False, f'未找到 {label} 可执行文件：{cmd[0]}'
        return True, f'{label} 可用'

    def cancel(self) -> bool:
        self._cancel_event.set()
        with self._lock:
            process = self._process
        if process is None or process.poll() is not None:
            return False
        _kill_process(process)
        return True

    def run(
        self,
        prompt: str,
        *,
        mcp_config: str | Path,
        session_uuid: str = '',
        resume_id: str = '',
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> DriverResult:
        if self._cancel_event.is_set():
            raise DriverCancelled('任务已取消')
        translator = StreamTranslator()
        args, env = build_driver_command(
            self.backend,
            mcp_config=mcp_config,
            model=str(self.config.get('model') or ''),
            effort=str(self.config.get('reasoning_effort') or 'high'),
            max_turns=int(self.config.get('max_turns') or 0),
            session_uuid=session_uuid,
            resume_id=resume_id,
            config=self.config,
        )
        timeout = float(self.config.get('timeout_seconds') or 0) or 1800.0
        creationflags = 0
        if os.name == 'nt':
            creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        process = subprocess.Popen(
            args,
            cwd=str(self.root),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            creationflags=creationflags,
        )
        with self._lock:
            self._process = process
        state: dict[str, Any] = {'output': '', 'session_id': '', 'is_error': False, 'meta': {}}
        stderr_chunks: list[str] = []

        def feed_stdin() -> None:
            try:
                if process.stdin:
                    process.stdin.write(prompt)
                    process.stdin.close()
            except Exception:
                pass

        threading.Thread(target=feed_stdin, daemon=True, name='shareagent-stdin').start()

        def read_stderr() -> None:
            try:
                for line in process.stderr or ():
                    if len(stderr_chunks) < 200:
                        stderr_chunks.append(line.rstrip('\n'))
            except Exception:
                pass

        stderr_thread = threading.Thread(target=read_stderr, daemon=True, name='shareagent-stderr')
        stderr_thread.start()
        timed_out = threading.Event()

        def watchdog() -> None:
            deadline = time.monotonic() + timeout
            while process.poll() is None:
                if self._cancel_event.is_set():
                    return
                if time.monotonic() >= deadline:
                    timed_out.set()
                    _kill_process(process)
                    return
                time.sleep(0.2)

        watchdog_thread = threading.Thread(target=watchdog, daemon=True, name='shareagent-watchdog')
        watchdog_thread.start()
        try:
            for raw_line in process.stdout or ():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get('type') == 'result':
                    state['output'] = str(event.get('result') or '')
                    state['session_id'] = str(event.get('session_id') or translator.session_id)
                    state['is_error'] = bool(event.get('is_error'))
                    state['meta'] = {
                        key: event.get(key)
                        for key in ('num_turns', 'total_cost_usd', 'total_credits', 'usage', 'permission_denials')
                        if key in event
                    }
                elif event.get('type') == 'system' and event.get('subtype') == 'init':
                    state['session_id'] = state['session_id'] or str(event.get('session_id') or '')
                    event = {**event, 'backend': self.backend}
                for item in translator.feed(event):
                    if on_event:
                        on_event(item)
            returncode = process.wait()
            if self._cancel_event.is_set():
                raise DriverCancelled('任务已取消')
            if timed_out.is_set():
                raise RuntimeError(f'任务超时（{int(timeout)} 秒）')
            if not state['session_id']:
                state['session_id'] = translator.session_id
            if not state['output'] and returncode != 0:
                detail = '\n'.join(stderr_chunks[-20:]).strip()
                raise RuntimeError(f'后端退出码 {returncode}' + (f'：{detail}' if detail else ''))
            if state['is_error'] and not state['output']:
                raise RuntimeError('后端返回错误')
            return DriverResult(
                output=str(state['output']).strip(),
                session_id=str(state['session_id'] or ''),
                returncode=returncode,
                is_error=bool(state['is_error']),
                meta=dict(state['meta']),
            )
        except BaseException:
            if process.poll() is None:
                _kill_process(process)
            raise
        finally:
            with self._lock:
                if self._process is process:
                    self._process = None
            try:
                process.stdout.close() if process.stdout else None
            except Exception:
                pass


def _kill_process(process: subprocess.Popen[Any]) -> None:
    try:
        if os.name == 'nt':
            subprocess.run(
                ['taskkill', '/F', '/T', '/PID', str(process.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
            )
        else:
            process.terminate()
    except Exception:
        try:
            process.kill()
        except Exception:
            pass
