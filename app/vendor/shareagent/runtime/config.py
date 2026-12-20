from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from .util import read_json

DEFAULT_CONFIG: dict[str, Any] = {
    'backend': 'qoder',
    'model': 'deepseek-flash',
    'reasoning_effort': 'high',
    'max_turns': 100,
    'timeout_seconds': 1800,
    'qoder_command': '',
    'claude_command': 'claude',
    'max_prompt_chars': 60_000,
}
ALLOWED_EFFORTS = {'low', 'medium', 'high', 'xhigh', 'max', 'ultracode', 'auto'}


def global_config_path() -> Path:
    return Path.home() / '.shareagent' / 'config.json'


def _qoder_default() -> str:
    candidate = Path('D:/QoderData/qoder-cn/bin/qoderclicn/qoderclicn.exe')
    if candidate.is_file():
        return str(candidate)
    return shutil.which('qoderclicn') or 'qoderclicn'


def load_global_config() -> dict[str, Any]:
    data = dict(DEFAULT_CONFIG)
    loaded = read_json(global_config_path(), {})
    if isinstance(loaded, dict):
        data.update({key: value for key, value in loaded.items() if key in DEFAULT_CONFIG})
    for key, env_name in (
        ('qoder_command', 'SHAREAGENT_QODER_CLI'),
        ('claude_command', 'SHAREAGENT_CLAUDE_CLI'),
        ('model', 'SHAREAGENT_MODEL'),
        ('backend', 'SHAREAGENT_BACKEND'),
    ):
        value = os.environ.get(env_name, '').strip()
        if value:
            data[key] = value
    if not str(data.get('qoder_command') or '').strip():
        data['qoder_command'] = _qoder_default()
    effort = str(data.get('reasoning_effort') or 'high').strip().lower()
    if effort not in ALLOWED_EFFORTS:
        effort = 'high'
    data['reasoning_effort'] = effort
    try:
        data['max_turns'] = max(0, min(10_000, int(data.get('max_turns') or 0)))
    except (TypeError, ValueError):
        data['max_turns'] = 100
    try:
        timeout = float(data.get('timeout_seconds') or 0)
        data['timeout_seconds'] = timeout if timeout > 0 and timeout == timeout else 1800.0
    except (TypeError, ValueError):
        data['timeout_seconds'] = 1800.0
    return data


def save_global_config(updates: dict[str, Any]) -> dict[str, Any]:
    data = load_global_config()
    for key, value in (updates or {}).items():
        if key not in DEFAULT_CONFIG:
            continue
        data[key] = value
    path = global_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    return load_global_config()


def load_manifest(root: str | Path) -> dict[str, Any]:
    root_path = Path(root).expanduser().resolve()
    base: dict[str, Any] = {
        'api': 1,
        'name': root_path.name,
        'label': root_path.name,
        'description': '',
        'runtime_dir': '.shareagent',
        'skills': 'app/ai/skills',
        'ignored_paths': [],
    }
    manifest_path = root_path / 'app' / 'ai' / 'project.yaml'
    if manifest_path.is_file():
        try:
            import yaml  # type: ignore
            loaded = yaml.safe_load(manifest_path.read_text(encoding='utf-8'))
        except Exception:
            loaded = None
        if isinstance(loaded, dict):
            base.update(loaded)
    return base


def backend_command(backend: str, config: dict[str, Any] | None = None) -> list[str]:
    cfg = config or load_global_config()
    if backend == 'claude':
        raw = str(cfg.get('claude_command') or 'claude').strip()
    else:
        raw = str(cfg.get('qoder_command') or _qoder_default()).strip()
    if not raw:
        return []
    path = Path(raw)
    if path.is_file():
        return [str(path)]
    found = shutil.which(raw)
    if found:
        return [found]
    if raw.lower().endswith(('.exe', '.cmd', '.bat')):
        return [raw]
    return []


def qoder_env() -> dict[str, str]:
    env = dict(os.environ)
    config_dir = os.environ.get('QODERCN_CONFIG_DIR', '').strip()
    if not config_dir:
        default = Path('D:/QoderData/qoder-cn-d')
        if default.is_dir():
            config_dir = str(default)
    if config_dir:
        env['QODERCN_CONFIG_DIR'] = config_dir
        token_path = Path(config_dir) / 'token.txt'
        if token_path.is_file() and not env.get('QODERCN_PERSONAL_ACCESS_TOKEN'):
            try:
                token = token_path.read_text(encoding='utf-8').strip()
            except OSError:
                token = ''
            if token:
                env['QODERCN_PERSONAL_ACCESS_TOKEN'] = token
    return env
